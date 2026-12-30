"""The finger at the sign-in screen: org.ashrefos.Finger1, a small root service that only the sign-in screen may call, and that ends with it.

It waits for a finger of the chosen account (fprintd, or the chip in the reader, compares it) and only then opens that account's sealed password
(core/seal.py) and hands it to the sign-in screen, which signs in with it as if it had been typed. PAM, the pause after wrong passwords and the saved
passwords work as always, and typing goes on working beside it. After a password was typed there, `Keep` seals it for the next start, if a finger was added.

What it tells: "on" the reader listens, "again" lay it on once more, "wrong" not recognised, "over" too many tries, "match" recognised, "open" with the
password, "off" only the password opens."""
from __future__ import annotations

import logging
import pwd
import sys
import threading

from gi.repository import Gio, GLib

from ..core.log import setup
from ..core.seal import Seal

log = logging.getLogger("ashref.fingerd")
NAME, PATH = "org.ashrefos.Finger1", "/org/ashrefos/Finger1"
PRINTS, MANAGER = "net.reactivated.Fprint", "/net/reactivated/Fprint/Manager"
DEVICE = f"{PRINTS}.Device"
MISSES, FAULTS, SOON, LATER, IDLE = 5, 20, 700, 3000, 60
XML = f"""<node><interface name="{NAME}">
  <method name="Begin"><arg type="s" direction="in"/></method>
  <method name="End"/>
  <method name="Keep"><arg type="s" direction="in"/><arg type="s" direction="in"/></method>
  <signal name="Said"><arg type="s"/><arg type="s"/></signal>
</interface></node>"""


class Reader:
    """Waits for a finger of one account. `said(what)` is told; after "match", "over" or `stop()` it has let the reader go."""

    def __init__(self, bus, user: str, misses: int, said):
        self.bus, self.user, self.misses, self.said = bus, user, misses, said
        self.path, self.claimed, self.over, self.faults, self.again = None, False, False, 0, 0
        self.heard = [bus.signal_subscribe(PRINTS, DEVICE, "VerifyStatus", None, None, Gio.DBusSignalFlags.NONE, self.on_status),
                      bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", "/org/freedesktop/DBus", PRINTS, Gio.DBusSignalFlags.NONE, self.on_owner)]
        self.begin()

    def ask(self, path, iface, method, args, then):
        def answered(bus, r):
            try:
                got = bus.call_finish(r).unpack()
            except GLib.Error as e:
                return then(None, e)
            then(got, None)
        self.bus.call(PRINTS, path, iface, method, args, None, Gio.DBusCallFlags.NONE, 10_000, None, answered)

    def tell(self, path, method):
        self.bus.call(PRINTS, path, DEVICE, method, None, None, Gio.DBusCallFlags.NONE, 5000, None, None)

    def plan(self, wait):
        if not self.over and not self.again:
            self.again = GLib.timeout_add(wait, self.begin)

    def begin(self):
        """Every round after a fault asks for the reader anew: one that has started itself again comes back under another name."""
        self.again = 0
        if self.over:
            return False
        if self.claimed:
            self.listen()
        else:
            self.ask(MANAGER, f"{PRINTS}.Manager", "GetDefaultDevice", None, self.found)
        return False

    def found(self, got, e):
        if self.over:
            return
        if e:
            return self.lost("no reader", e)
        self.path = path = got[0]
        self.ask(path, DEVICE, "Claim", GLib.Variant("(s)", (self.user,)), lambda _g, e: self.held(path, e))

    def held(self, path, e):
        if e:
            return self.lost("it is in use", e)
        if self.over:                                  # stopped while the answer was on its way
            return self.tell(path, "Release")
        self.claimed = True
        self.listen()

    def listen(self):
        path = self.path

        def begun(_got, e):
            if self.over or not self.claimed:
                return
            if e:
                self.let_go()
                return self.lost("it doesn't start", e)
            self.faults = 0
            self.said("on")
        self.ask(path, DEVICE, "VerifyStart", GLib.Variant("(s)", ("any",)), begun)

    def lost(self, what, e):
        if self.over:
            return
        self.faults += 1
        if "NoEnrolledPrints" in (Gio.DBusError.get_remote_error(e) or "") or self.faults >= FAULTS:
            log.info("the finger is not used: %s: %s", what, e.message)
            self.stop()
            return self.said("off")
        if self.faults == 1:
            log.info("%s: %s", what, e.message)
        self.plan(LATER if self.faults > 1 else SOON)

    def on_status(self, _bus, _sender, path, _iface, _name, args):
        result, done = args.unpack()
        if self.over or not self.claimed or path != self.path:
            return
        if result == "verify-match":
            self.stop()
            return self.said("match")
        if result == "verify-no-match":
            self.misses += 1
            if self.misses >= MISSES:
                self.stop()
                return self.said("over")
            self.said("wrong")
        elif result in ("verify-disconnected", "verify-unknown-error"):
            self.let_go()
            return self.plan(LATER)
        else:
            self.said("again")
        if done:
            self.tell(self.path, "VerifyStop")
            self.plan(SOON)

    def on_owner(self, _bus, _sender, _path, _iface, _name, args):
        if not args.unpack()[2] and self.claimed:      # the service has ended: what was asked of it is gone
            self.claimed = False
            self.plan(LATER)

    def let_go(self):
        if self.claimed:
            self.claimed = False
            self.tell(self.path, "VerifyStop")
            self.tell(self.path, "Release")

    def stop(self):
        if self.over:
            return
        self.over = True
        if self.again:
            GLib.source_remove(self.again)
            self.again = 0
        for h in self.heard:
            self.bus.signal_unsubscribe(h)
        self.let_go()


class Service:
    def __init__(self, bus, seal: Seal, may_call: set[int], account=None):
        self.bus, self.seal, self.may_call, self.account = bus, seal, may_call, account or self.person
        self.reader, self.caller, self.watch, self.misses, self.jobs, self.idle = None, None, 0, {}, 0, 0
        self.leave = lambda: None
        bus.register_object(PATH, Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0], self.called, None, None)
        self.rest()

    @staticmethod
    def person(user: str) -> int:
        """The number of an account that somebody signs in with."""
        uid = pwd.getpwnam(user).pw_uid
        if not 1000 <= uid < 60000:
            raise KeyError(user)
        return uid

    def called(self, bus, sender, _path, _iface, method, params, invocation):
        """Who may call is also in the rules of the bus (org.ashrefos.Finger1.conf); this is the second look."""
        def answered(b, r):
            try:
                uid = b.call_finish(r).unpack()[0]
                if uid not in self.may_call:
                    raise PermissionError("only the sign-in screen may ask")
                getattr(self, "do_" + method)(sender, *params.unpack())
            except (GLib.Error, KeyError, PermissionError) as e:
                log.warning("%s refused: %s", method, type(e).__name__)
                return invocation.return_dbus_error(NAME + ".Refused", "Not possible")
            invocation.return_value(None)
        bus.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetConnectionUnixUser", GLib.Variant("(s)", (sender,)),
                 GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, 5000, None, answered)

    def do_Begin(self, sender, user):
        uid = self.account(user)
        self.quiet()
        self.caller = sender
        self.watch = Gio.bus_watch_name_on_connection(self.bus, sender, Gio.BusNameWatcherFlags.NONE, None, lambda *_: self.do_End(sender))

        def say(what, secret=""):
            if self.caller == sender:
                self.bus.emit_signal(sender, PATH, NAME, "Said", GLib.Variant("(ss)", (what, secret)))

        def said(what):
            mine = self.reader
            self.misses[user] = mine.misses
            say(what)
            if what == "match":
                self.misses.pop(user, None)

                def taken(secret):
                    if self.reader is mine:            # nobody has chosen another account meanwhile
                        say("open", secret) if secret else say("off")
                self.work(lambda: self.seal.take(user, uid), taken)
        if self.misses.get(user, 0) >= MISSES:
            say("over")
        elif self.seal.ready(user, uid):
            self.reader = Reader(self.bus, user, self.misses.get(user, 0), said)
        else:
            say("off")

    def do_End(self, sender):
        if sender == self.caller:
            self.quiet()

    def do_Keep(self, _sender, user, password):
        uid = self.account(user)
        self.misses.pop(user, None)

        def work():
            if self.fingers(user):
                log.info("the finger opens the next start: %s", self.seal.keep(user, uid, password))
            else:
                self.seal.forget(uid)
        self.work(work, lambda _r: None)

    def fingers(self, user) -> list:
        def ask(path, iface, method, args=None):
            return self.bus.call_sync(PRINTS, path, iface, method, args, None, Gio.DBusCallFlags.NONE, 10_000, None).unpack()[0]
        try:
            return ask(ask(MANAGER, f"{PRINTS}.Manager", "GetDefaultDevice"), DEVICE, "ListEnrolledFingers", GLib.Variant("(s)", (user,)))
        except GLib.Error:
            return []

    def quiet(self):
        if self.reader:
            self.reader.stop()
        if self.watch:
            Gio.bus_unwatch_name(self.watch)
        self.reader, self.caller, self.watch = None, None, 0
        self.rest()

    def work(self, job, then):
        """The chip takes its time: beside the loop, and the service stays until it is done."""
        self.jobs += 1

        def finished(result):
            self.jobs -= 1
            then(result)
            self.rest()

        def run():
            try:
                result = job()
            except Exception as e:                     # noqa: BLE001  only its kind: the words could hold the password
                log.error("the sealed password: %s", type(e).__name__)
                result = None
            GLib.idle_add(finished, result)
        threading.Thread(target=run, daemon=True).start()

    def rest(self):
        """Ends a minute after the last sign-in screen has gone."""
        if self.idle:
            GLib.source_remove(self.idle)

        def end():
            self.idle = 0
            if not self.caller and not self.jobs:
                self.leave()
            return False
        self.idle = GLib.timeout_add_seconds(IDLE, end)


def main() -> int:
    setup("ashref-fingerd")
    try:
        may_call = {0, pwd.getpwnam("_greetd").pw_uid}
    except KeyError:
        return 1
    bus, loop = Gio.bus_get_sync(Gio.BusType.SYSTEM, None), GLib.MainLoop()
    Service(bus, Seal(), may_call).leave = loop.quit
    Gio.bus_own_name_on_connection(bus, NAME, Gio.BusNameOwnerFlags.NONE, None, lambda *_: loop.quit())
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
