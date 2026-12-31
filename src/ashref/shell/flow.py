"""Flow in the shell: writes down what is open (ashref.core.flow), brings it back, and offers that after a restart."""
from __future__ import annotations

import os
import time
from pathlib import Path

from ..core import flow, together, ui
from ..core.ui import Gio, GLib

SETTLE = 12          # seconds after the last change before it is written down
SOON = 1             # after a change it is learned what is open together; the offer itself comes with the window
COMING = 20          # seconds in which something that was offered and accepted counts as open
PATIENCE = 30        # seconds a program that was started may take until its window is there
OWN = "org.ashrefos."


def files_of(pid: int) -> list[str]:
    try:
        return flow.of_command(Path(f"/proc/{int(pid)}/cmdline").read_bytes().decode("utf-8", "replace").split("\0"), Path.home()) if pid else []
    except (OSError, ValueError):
        return []


class Flow:
    def __init__(self, shell):
        self.shell, self.store, self.timer, self.ending, self.waiting, self.asked = shell, flow.Moments(), 0, False, [], 0
        try:
            self.session = str(os.stat(os.environ.get("WAYFIRE_SOCKET", "")).st_mtime_ns)            # a new one with every sign-in
        except OSError:
            self.session = str(time.time_ns())
        self.pairs, self.pair_timer, self.offered_ = together.Together(), 0, 0
        self.met: set[int] = set()                       # the windows that were there at the last look
        self.coming: dict[str, float] = {}               # what was started from an offer, until when it is waited for
        self.told: dict[str, float] = {}                 # for what something was offered, and when
        self.lacks: list[str] = []                       # what the offer on the screen is about
        if not shell.settings.get("flow.together"):          # off means that nothing is kept
            self.pairs.forget()
        self.before = self.store.before(self.session) if self.on() else None
        shell.windows.connect("changed", lambda *_: (self.newcomers(), self.touch(), self.arrived()))
        shell.windows.connect("moved", lambda *_: self.touch())
        try:
            Gio.bus_get_sync(Gio.BusType.SYSTEM, None).signal_subscribe("org.freedesktop.login1", "org.freedesktop.login1.Manager", "PrepareForShutdown", "/org/freedesktop/login1", None, Gio.DBusSignalFlags.NONE,
                                                                        lambda *a: self.leave(a[5].unpack()[0]))
        except GLib.Error as e:
            shell.log.info("flow: %s", e)
        if self.before and shell.settings.get("flow.landing"):
            GLib.timeout_add_seconds(5, self.offer)

    def on(self) -> bool:
        return bool(self.shell.settings.get("flow.moments"))

    # -- writing down
    def touch(self):
        if self.ending:
            return
        if self.on():
            self.timer = self.timer or GLib.timeout_add_seconds(SETTLE, self.look)          # not put off again, or a title that keeps changing would have it never written
        if self.shell.settings.get("flow.together"):
            self.pair_timer = self.pair_timer or GLib.timeout_add_seconds(SOON, self.look_pairs)          # not put off again: something always changes

    # -- what is always opened together
    def newcomers(self):
        """A window has just appeared: what belongs to its application is offered with it, not when everything has been asked what it holds."""
        views = self.shell.windows.views
        new, self.met = set(views) - self.met, set(views)
        if not new or self.ending or self.waiting or not self.shell.settings.get("flow.together"):
            return
        apps = {i: v["app-id"] for i, v in views.items()}
        for i in sorted(new):
            try:
                self.coming.pop(together.APP + apps[i], None)
                self.offer_with(together.APP + apps[i], self.pairs.expect(apps[i], i, apps, self.session))
            except OSError as e:
                self.shell.log.warning("together: %s", e)
        here = {together.APP + a for a in apps.values()}
        if self.offered_ and self.lacks and all(o in here for o in self.lacks):       # they were opened by hand meanwhile
            self.shell.notifications.close(self.offered_, 3)
            self.offered_, self.lacks = 0, []

    def belongs(self, app: str) -> bool:
        return bool((info := ui.find_app(app)) and info.should_show())

    def offer_with(self, one: str, others: list[str]):
        now = time.monotonic()
        self.coming = {n: t for n, t in self.coming.items() if t > now}
        others = [o for o in others if o not in self.coming and (not o.startswith(together.APP) or self.belongs(o.removeprefix(together.APP)))]
        if not others:
            return
        self.pairs.offered(one, others)
        self.told[one], self.lacks = now, others
        words = [self.called(o) for o in others]
        if self.offered_:
            self.shell.notifications.close(self.offered_, 3)
        self.offered_ = self.shell.notifications.post("Open what belongs to it?" if len(others) > 1 else f"Open {words[0]} too?", f"You usually open {', '.join(words)} with {self.called(one)}.", "document-open-symbolic",
                                                      actions=(("Open them" if len(others) > 1 else "Open it", lambda: [self.start(o) for o in others]), ("Settings", lambda: self.shell.settings_page("apps"))))

    def look_pairs(self):
        self.pair_timer = 0
        if not self.waiting:
            self.gather(self.pair)
        return False

    def pair(self, held: dict):
        if self.ending or not self.shell.settings.get("flow.together"):
            return
        try:
            for one, others in self.pairs.see(together.names(self.windows(held), self.belongs), self.session).items():
                if time.monotonic() - self.told.get(one, -99) > 5:       # not said already when its window appeared
                    return self.offer_with(one, others)
        except OSError as e:
            self.shell.log.warning("together: %s", e)

    @staticmethod
    def called(name: str) -> str:
        if name.startswith(together.APP):
            info = ui.find_app(name.removeprefix(together.APP))
            return info.get_display_name() if info else name.removeprefix(together.APP)
        return GLib.uri_unescape_string(name.rsplit("/", 1)[-1], None) or name

    def start(self, name: str):
        self.coming[name] = time.monotonic() + COMING
        if not name.startswith(together.APP):
            self.shell.open_uri(name)
        elif info := ui.find_app(name.removeprefix(together.APP)):
            self.shell.launch(info)

    def look(self):
        self.timer = 0
        if not self.waiting:                         # nothing half brought back
            self.gather(lambda held: self.write(held))
        else:
            self.touch()
        return False

    def write(self, held: dict):
        if self.ending or not self.on():
            return
        try:
            self.store.add(self.windows(held), self.session)
        except OSError as e:
            self.shell.log.warning("flow: %s", e)

    def leave(self, really: bool = True):
        """The session ends: what the programs close now is not what the person closed. (A shutdown can be called off.)"""
        self.ending = really

    def windows(self, held: dict, only=None) -> list[dict]:
        views = [v for v in self.shell.windows.views.values() if only is None or v["id"] in only]
        return flow.capture(views, self.shell.windows.outputs, held, files_of)

    def gather(self, done):
        """Ask our own applications what they have open. One that doesn't answer within a second is taken as having nothing."""
        names = sorted({v["app-id"] for v in self.shell.windows.views.values() if v["app-id"].startswith(OWN)})
        held, left = {}, set(names)
        if not names:
            done(held)
            return
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

        def answer(_bus, res, name):
            try:
                held[name] = bus.call_finish(res).unpack()[0]
            except GLib.Error:                           # an older one, or one that is busy
                pass
            left.discard(name)
            if not left:
                done(held)
        for name in names:
            bus.call(name, "/org/ashrefos/Holds", "org.ashrefos.Holds", "Now", None, GLib.VariantType("(a(sas))"), Gio.DBusCallFlags.NO_AUTO_START, 1000, None, answer, name)

    # -- bringing back
    def bring(self, windows: list[dict], desk: int = 0, said: str = ""):
        """`desk`: all of them go there, for a space that has moved to another desktop meanwhile."""
        windows = [w | {"desk": desk} if desk else w for w in windows]

        def ready(held):
            self.shell.windows.reload()
            lost, wait = [], 0
            for step in flow.plan(windows, self.windows(held)):
                w, there = step["window"], [u for u in step["open"] if flow.exists(u)]
                lost += [u for u in step["open"] if u not in there]
                if step["view"] is not None:
                    self.put(step["view"], w)
                    if not there:
                        continue
                info = ui.find_app(w["app"])
                if info is None:
                    lost.append(w["app"])
                    continue
                if step["view"] is None:
                    self.waiting.append({"window": w, "until": time.monotonic() + PATIENCE + wait / 1000, "known": set(self.shell.windows.views)})
                GLib.timeout_add(wait, lambda info=info, there=there: self.shell.launch(info, True, there) or False)
                wait += 250
            if self.waiting:
                GLib.timeout_add_seconds(PATIENCE + 2 + wait // 1000, lambda: self.arrived() or False)
            if lost:
                names = ", ".join(dict.fromkeys(GLib.uri_unescape_string(u.rstrip("/").rsplit("/", 1)[-1], None) or u for u in lost))
                self.shell.notifications.post("Not everything could come back", f"This is no longer there: {names}", "dialog-information-symbolic", sure=True)
            elif said:
                self.shell.osd.flash("document-open-recent-symbolic", None, said)
        self.gather(ready)

    def arrived(self):
        """A window that was waited for is there: it goes to its place."""
        now = time.monotonic()
        self.waiting = [w for w in self.waiting if w["until"] > now]
        for view in list(self.shell.windows.views.values()):
            one = next((w for w in self.waiting if w["window"]["app"].lower() == view["app-id"].lower() and view["id"] not in w["known"]), None)
            if one:
                self.waiting.remove(one)
                for other in self.waiting:
                    other["known"].add(view["id"])
                GLib.timeout_add(350, lambda i=view["id"], w=one["window"]: self.put(i, w) or False)      # once it has the size it asked for

    def put(self, ident: int, w: dict):
        view = self.shell.windows.views.get(ident)
        screens = self.shell.windows.outputs
        screen = next((o for o in screens if o["name"] == w["output"]), None) or next((o for o in screens if view and o["id"] == view.get("output-id")), None)
        if not view or not screen:
            return
        windows, wf = self.shell.windows, self.shell.windows.wf
        if view.get("fullscreen"):
            windows._try(wf.fullscreen, ident, False)
        if view.get("minimized") and not w["hidden"]:
            windows._try(wf.minimize, ident, False)
        if w["tiled"] or view.get("tiled-edges"):
            windows._try(wf.tile, ident, flow.TILES.get(w["tiled"], ""))

        def there():
            fresh = next((o for o in windows.wf.outputs() if o["id"] == screen["id"]), screen)            # the desktop in front may have changed
            wf.place(ident, *flow.place(w, fresh))
            if w["hidden"]:
                wf.minimize(ident, True)
        # A tile is laid on the desktop in front; its own desktop comes after that.
        GLib.timeout_add(260 if w["tiled"] or view.get("tiled-edges") else 10, lambda: windows._try(there) or False)

    def do(self, action: str):
        verb, _, rest = action.removeprefix("flow-").partition(" ")
        if self.asked:                               # answered, here or there
            self.shell.notifications.close(self.asked, 3)
            self.asked = 0
        if verb == "back":
            if (m := self.store.get(int(rest)) if rest.isdigit() else self.before or self.last()) and m["windows"]:
                self.bring(m["windows"], said="Everything is back")
            else:
                self.shell.osd.flash("document-open-recent-symbolic", None, "Nothing to go back to")
        elif verb == "forget":
            self.store.forget(int(rest) if rest.isdigit() else None)
            self.before = None

    def last(self) -> dict | None:
        """The newest moment that has something which is not open now."""
        now = flow.keys(self.windows({}))
        return next((m for m in reversed(self.store.load()) if {k[0] for k in flow.keys(m["windows"])} - {k[0] for k in now}), None)

    def offer(self):
        """After a restart: go back to where it was, if the person wants that. Not when all of it is there already."""
        m = self.before
        there = {v["app-id"].lower() for v in self.shell.windows.views.values()}
        names = [ui.find_app(a) for a in dict.fromkeys(w["app"] for w in m["windows"]) if a.lower() not in there]
        names = [i.get_display_name() for i in names if i]
        if names and self.on():
            text = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
            self.asked = self.shell.notifications.post("Go back to where you were?", f"{text}, as they lay before.", "document-open-recent-symbolic", actions=(("Bring it back", lambda: self.do("flow-back")),))
        return False

    def changed(self, key: str):
        """The switches in the Workspace application."""
        if key == "flow.moments":
            if self.on():
                self.touch()
            else:
                self.do("flow-forget")
        elif key == "flow.together" and not self.shell.settings.get(key):
            self.pairs.forget()
