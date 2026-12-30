"""The reader for fingerprints, through the system's own service (fprintd). Settings adds and removes fingers with this; the lock screen asks the same
service itself (src/lock/finger.c). The prints stay with that service or in the reader's own chip: nothing of them passes through here."""
from __future__ import annotations

import logging
from collections.abc import Callable

from . import system
from .ui import Gio, run_async

log = logging.getLogger("ashref.finger")
BUS, MANAGER = "net.reactivated.Fprint", "/net/reactivated/Fprint/Manager"
DEVICE = f"{BUS}.Device"
FINGERS = {f"{side}-{part}": f"{side.capitalize()} {text}" for side in ("right", "left") for part, text in (
    ("index-finger", "index finger"), ("thumb", "thumb"), ("middle-finger", "middle finger"), ("ring-finger", "ring finger"), ("little-finger", "little finger"))}
AGAIN = {"enroll-retry-scan": "That didn't work. Lay the finger on it once more", "enroll-swipe-too-short": "Too short. Leave the finger on it a little longer",
         "enroll-finger-not-centered": "Lay the middle of the finger on the reader", "enroll-remove-and-retry": "Lift the finger and lay it on again",
         "enroll-too-fast": "Too quick. Leave the finger on it a little longer"}
ENDS = {"enroll-duplicate": "This finger is known already. Take another one", "enroll-data-full": "The reader has no room for another finger",
        "enroll-disconnected": "The reader is no longer there"}
NOT_KEPT = "The reader of this computer didn't keep the finger, so it can't open the lock. Your password works as before"
TRIES = 5                                              # touches that may go wrong while a new finger is tried


def reader() -> dict | None:
    """The reader of this computer: where it is, how often a finger has to be laid on it, and whether it is swiped. None where there is none."""
    try:
        path = system.call(BUS, MANAGER, f"{BUS}.Manager", "GetDefaultDevice", timeout=10_000)
        got = system.call(BUS, path, "org.freedesktop.DBus.Properties", "GetAll", "s", DEVICE, timeout=10_000) or {}
    except system.SystemProblem:
        return None
    return {"path": path, "stages": max(1, got.get("num-enroll-stages", 5)), "swipe": got.get("scan-type") == "swipe"}


def added(path: str) -> list[str]:
    """The fingers of the person who asks. The service answers with an error when there are none."""
    try:
        return [f for f in system.call(BUS, path, DEVICE, "ListEnrolledFingers", "s", "", timeout=10_000) or [] if f in FINGERS]
    except system.SystemProblem:
        return []


def remove(path: str, finger: str) -> None:
    """Forget one finger. Only that one: the chip of a reader may also hold those of another system on this computer."""
    system.call(BUS, path, DEVICE, "Claim", "s", "", timeout=10_000)
    try:
        system.call(BUS, path, DEVICE, "DeleteEnrolledFinger", "s", finger)
    finally:
        system.call(BUS, path, DEVICE, "Release", timeout=10_000)


class Adding:
    """One finger being added, and tried at once: some readers say that all went well and keep nothing. `step(text, done, wrong)` is told after every
    touch, `end(problem)` once, with None when the reader has recognised the finger."""

    def __init__(self, found: dict, finger: str, step: Callable, end: Callable):
        self.path, self.stages, self.step, self.end = found["path"], found["stages"], step, end
        self.finger, self.count, self.wrong, self.over, self.claimed, self.asked, self.trying = finger, 0, 0, False, False, False, False
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        self.heard = [self.bus.signal_subscribe(BUS, DEVICE, name, self.path, None, Gio.DBusSignalFlags.NONE, told)
                      for name, told in (("EnrollStatus", self.on_status), ("VerifyStatus", self.on_try))]

        def begin():
            system.call(BUS, self.path, DEVICE, "Claim", "s", "", timeout=10_000)
            self.claimed = True
            system.call(BUS, self.path, DEVICE, "EnrollStart", "s", finger)           # asks for the password

        def begun(_r):
            self.asked = True
            if self.over:                              # the window was closed while the password was asked for
                self.let_go()
            elif not self.count:
                self.step("Lay your finger on the reader, and lift it again", 0.0, False)

        def refused(e):
            self.asked = True
            self.let_go() if self.over else self.finish(str(e))
        run_async(begin, begun, refused)

    def on_status(self, _bus, _sender, _path, _iface, _name, args):
        result, done = args.unpack()
        if self.over or self.trying:
            return
        if result == "enroll-completed":
            self.trying = True
            self.step("One moment", 0.97, False)
            self.try_it("EnrollStop")
        elif result == "enroll-stage-passed":
            self.count += 1
            self.step("Good. Once more, a little differently", min(0.97, self.count / self.stages), False)
        elif result in AGAIN and not done:
            self.step(AGAIN[result], min(0.97, self.count / self.stages), True)
        else:
            log.info("adding a finger ended: %s", result)
            self.finish(ENDS.get(result, "The finger wasn't added. Clean the reader and try again"))

    def try_it(self, before: str):
        """Ask the reader for the new finger, just as the lock screen does. `before` ends what it was doing."""
        self.asked = False

        def work():
            system.call(BUS, self.path, DEVICE, before, timeout=10_000)
            system.call(BUS, self.path, DEVICE, "VerifyStart", "s", self.finger, timeout=10_000)

        def begun(_r):
            self.asked = True
            if self.over:
                self.let_go()
            elif not self.wrong:
                self.step("Lift it, then lay it on once more to try it", 0.97, False)

        def refused(e):
            self.asked = True
            log.info("the new finger can't be tried: %s", e)
            self.let_go() if self.over else self.finish(NOT_KEPT)
        run_async(work, begun, refused)

    def on_try(self, _bus, _sender, _path, _iface, _name, args):
        result, done = args.unpack()
        if self.over or not self.trying:
            return
        if result == "verify-match":
            return self.finish(None)
        if result == "verify-no-match":
            self.wrong += 1
            if self.wrong >= TRIES:
                return self.finish("The reader doesn't recognise this finger. Remove it and add it again")
            self.step("Not recognised. Lay it on once more", 0.97, True)
        elif result.startswith("verify-retry") or result in ("verify-swipe-too-short", "verify-finger-not-centered", "verify-remove-and-retry", "verify-too-fast"):
            self.step(AGAIN.get(result.replace("verify", "enroll"), AGAIN["enroll-retry-scan"]), 0.97, True)
        else:
            log.info("trying the finger ended: %s", result)
            return self.finish(NOT_KEPT)
        if done:
            self.try_it("VerifyStop")

    def finish(self, problem: str | None):
        self.cancel()
        self.end(problem)

    def cancel(self):
        """Also when the window is closed in between."""
        if self.over:
            return
        self.over = True
        for heard in self.heard:
            self.bus.signal_unsubscribe(heard)
        if self.asked:                                 # else an answer is still to come, and it lets go then
            self.let_go()

    def let_go(self):
        if not self.claimed:
            return
        self.claimed = False

        def work():
            for method in ("VerifyStop" if self.trying else "EnrollStop", "Release"):
                try:
                    system.call(BUS, self.path, DEVICE, method, timeout=10_000)
                except system.SystemProblem as e:
                    log.debug("%s: %s", method, e)
        run_async(work)
