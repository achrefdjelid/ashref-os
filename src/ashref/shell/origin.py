"""Files that arrive in Downloads from programs that don't say where they got them: when that was, which window was in front, and in which space (core/origin.py)."""
from __future__ import annotations

from pathlib import Path

from ..core import guard, origin, spaces, ui
from ..core.ui import Gio, GLib

CALM = 2            # seconds without a change before a file counts as finished


class Origin:
    def __init__(self, shell):
        self.shell, self.waits, self.monitor = shell, {}, None
        shell.settings.on_change(lambda k, _v: k == "files.origin" and self.arm())
        self.arm()

    def arm(self) -> None:
        if self.monitor:
            self.monitor.cancel()
            self.monitor = None
        if self.shell.settings.get("files.origin"):
            try:
                self.monitor = Gio.File.new_for_path(guard.downloads()).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
                self.monitor.connect("changed", self.changed)
            except GLib.Error as e:
                self.shell.log.info("downloads aren't watched: %s", e.message)

    def changed(self, _m, f, new, event) -> None:
        if event == Gio.FileMonitorEvent.CREATED:
            path = f.get_path()
        elif event == Gio.FileMonitorEvent.RENAMED and new and f.get_basename().lower().endswith(origin.PART):       # a download that is finished
            path = new.get_path()
        elif event == Gio.FileMonitorEvent.CHANGED and f.get_path() in self.waits:
            path = f.get_path()
        else:                                            # moved in from another folder, renamed by hand, or gone
            return
        if path and not path.lower().endswith(origin.PART):
            old = self.waits.pop(path, None)
            front = old[1] if old else self.front()
            if old:
                GLib.source_remove(old[0])
            self.waits[path] = GLib.timeout_add_seconds(CALM, self.write, path), front

    def front(self) -> str:
        view = self.shell.windows.views.get(self.shell.windows.focused)
        info = ui.find_app(view["app-id"]) if view else None
        return info.get_display_name() if info else ""

    def write(self, path: str) -> bool:
        _timer, front = self.waits.pop(path)
        try:
            if origin.new_file(Path(path)):
                origin.write(path, app=front, space=spaces.front_name())
        except OSError as e:
            self.shell.log.info("origin: %s", e)
        return False
