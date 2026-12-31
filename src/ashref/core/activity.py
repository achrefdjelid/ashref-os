"""Something of an application that takes a while, shown by the island at the top of the screen (shell/island.py): a copy, a download, an installation.

Any program may do the same over the session's bus: org.ashrefos.Shell, method Activity(id, application, title, text, part) as often as it likes, and
ActivityOver(id) at the end. If the program ends first, the island notices."""
from __future__ import annotations

import time

from gi.repository import Gio, GLib

BUS, PATH = "org.ashrefos.Shell", "/org/ashrefos/Shell"
OFTEN = 0.2                            # seconds between two reports of how far it is
PATIENCE = 0.8                         # what takes less than this isn't worth a word


class Activity:
    def __init__(self, app: str, title: str, ident: str = "", bus=None):
        self.app, self.title, self.ident = app, title, ident or f"{time.monotonic():.6f}"
        self.begun, self.last, self.shown, self.ended = time.monotonic(), 0.0, False, False
        try:
            self.bus = bus or Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error:
            self.bus = None

    def _call(self, method: str, sig: str, *args) -> None:
        if self.bus:
            self.bus.call(BUS, PATH, BUS, method, GLib.Variant(sig, args), None, Gio.DBusCallFlags.NO_AUTO_START, 1500, None, None)

    def tell(self, part: float | None, text: str = "", title: str = "") -> None:
        """`part`: from 0 to 1, or None when nobody knows."""
        now = time.monotonic()
        self.title = title or self.title
        if self.ended or now - self.last < OFTEN or now - self.begun < PATIENCE:
            return
        self.last, self.shown = now, True
        self._call("Activity", "(ssssd)", self.ident, self.app, self.title, text, -1.0 if part is None else float(max(0.0, min(1.0, part))))

    def over(self) -> None:
        if self.shown and not self.ended:
            self._call("ActivityOver", "(s)", self.ident)
        self.ended = True
