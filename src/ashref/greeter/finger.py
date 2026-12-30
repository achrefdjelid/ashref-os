"""The sign-in screen's side of the finger (daemon/fingerd.py does the work). Where that service is missing or fails, nothing is shown and the password opens."""
from __future__ import annotations

import logging
from collections.abc import Callable

from ..core.ui import Gio, GLib

log = logging.getLogger("ashref.greeter.finger")
NAME, PATH = "org.ashrefos.Finger1", "/org/ashrefos/Finger1"


class Finger:
    def __init__(self, heard: Callable[[str, str], None]):
        """`heard(what, secret)`: see the service."""
        self.bus = None
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except GLib.Error as e:
            log.info("no bus: %s", e.message)
            return
        self.bus.signal_subscribe(NAME, NAME, "Said", PATH, None, Gio.DBusSignalFlags.NONE, lambda *a: heard(*a[5].unpack()))
        self.bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", "/org/freedesktop/DBus", NAME, Gio.DBusSignalFlags.NONE,
                                  lambda *a: a[5].unpack()[2] or heard("off", ""))

    def _tell(self, method: str, args=None):
        if self.bus:
            self.bus.call(NAME, PATH, NAME, method, args, None, Gio.DBusCallFlags.NONE, 10_000, None, self._answered)

    @staticmethod
    def _answered(bus, r):
        try:
            bus.call_finish(r)
        except GLib.Error as e:
            log.info("the finger isn't available: %s", e.message)

    def begin(self, user: str):
        self._tell("Begin", GLib.Variant("(s)", (user,)))

    def end(self):
        self._tell("End")

    def keep(self, user: str, password: str):
        """For the next start. Waits only until the service has it: this program ends right after."""
        if self.bus:
            try:
                self.bus.call_sync(NAME, PATH, NAME, "Keep", GLib.Variant("(ss)", (user, password)), None, Gio.DBusCallFlags.NONE, 1500, None)
            except GLib.Error as e:
                log.info("the password wasn't sealed: %s", e.message)
