"""Says so when somebody has typed wrong passwords for this account while the person was away: at the lock screen, or before signing in."""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from ..core import guardian, paths, system, ui
from ..core.ui import Gio, GLib


class Tries:
    def __init__(self, shell):
        self.shell, self.file = shell, paths.STATE / "tries.json"
        flag = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "ashref-locked"      # there from the locking to the unlocking (ashref-lock)
        self.flag = Gio.File.new_for_path(str(flag)).monitor_file(Gio.FileMonitorFlags.NONE, None)
        self.flag.connect("changed", lambda _m, _f, _o, what: what == Gio.FileMonitorEvent.DELETED and self.look())
        GLib.timeout_add(4000, lambda: self.look() and False)

    def since(self) -> int:
        try:
            return int(json.loads(self.file.read_text())["looked"])
        except (OSError, ValueError, KeyError, TypeError):
            return int(time.time())                      # the first time there is nothing to compare with

    def look(self):
        since, now = self.since(), int(time.time())

        def got(found):
            try:
                paths.atomic_write(self.file, json.dumps({"looked": now}))
            except OSError as e:
                self.shell.log.info("wrong passwords: %s", e)
            if said := guardian.strangers(found, now):
                self.shell.log.warning("%s", said[0])
                self.shell.notifications.post(*said, "dialog-warning-symbolic", 2, actions=(("Show", self.show),))
        ui.run_async(lambda: json.loads(system.ashrefd("WrongPasswords", "x", since)), got, lambda e: self.shell.log.info("wrong passwords: %s", e))

    @staticmethod
    def show():
        subprocess.Popen(["ashref-app", "security", "--page", "events"], start_new_session=True)
