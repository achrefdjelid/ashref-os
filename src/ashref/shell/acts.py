"""Keeps the history of changes (ashref.core.history): what the person changes in Settings, and what the assistant does for them."""
from __future__ import annotations

import threading

from ..core import history, system
from ..core.ui import GLib

QUIET = 900           # milliseconds without another change before one is written down


class Acts:
    def __init__(self, shell):
        self.shell, self.store, self.lock = shell, history.History(), threading.Lock()
        self.known, self.timer = shell.settings.chosen(), 0
        shell.settings.on_change(self.changed)

    # -- what the person changes in Settings
    def changed(self, _key: str, _value):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(QUIET, self.settled)

    def settled(self):
        self.timer = 0
        old, self.known = self.known, self.shell.settings.chosen()
        self.note(lambda: self.store.settings(history.differ(old, self.known)))
        return False

    def note(self, write):
        with self.lock:
            try:
                return write()
            except OSError as e:
                self.shell.log.warning("history: %s", e)

    # -- what the assistant does
    def remember(self, text: str, undo: dict) -> dict | None:
        """One action of the assistant with its way back. Its settings are written down here, not a second time as the person's own."""
        if undo.get("settings"):
            self.known = self.shell.settings.chosen()
        return self.note(lambda: self.store.add(text, undo, "assistant"))

    @staticmethod
    def sound_back(was):
        system.set_volume(was[0])
        system.set_mute(was[1])

    def undo(self, ident: int | None = None) -> str:
        """Take back one change, or the last one."""
        with self.lock:
            if ident is None:
                last = self.store.last()
                if last is None:
                    raise ValueError("There is nothing to undo.")
                ident, text = last["id"], last["text"]
                said = f"{self.store.undo(ident, self.shell.settings, self.sound_back)}: {text}"
            else:
                said = self.store.undo(ident, self.shell.settings, self.sound_back)
            self.known = self.shell.settings.chosen()
        return said

    def do(self, action: str):
        rest = action.removeprefix("undo-last").strip()
        try:
            self.shell.osd.flash("edit-undo-symbolic", None, self.undo(int(rest) if rest.isdigit() else None))
        except ValueError as e:
            self.shell.osd.flash("edit-undo-symbolic", None, str(e))
