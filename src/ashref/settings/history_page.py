"""Recent changes: what was changed on this computer, by whom, and the way back (ashref.core.history)."""
from __future__ import annotations

import datetime as dt
import subprocess

from ..core import history
from ..core.ui import Adw, Gio, GLib, Gtk, button
from .widgets import Page

BY = {"you": ("You", "avatar-default-symbolic"), "assistant": ("The assistant", "ashref-spark-symbolic"), "routine": ("A routine", "alarm-symbolic")}
SHOWN = 60


def day(at: float, today: dt.date) -> str:
    d = dt.datetime.fromtimestamp(at).date()
    return {0: "Today", 1: "Yesterday"}.get((today - d).days, f"{d:%A} {d.day} {d:%B}")


class History(Page):
    def build(self):
        self.store, self.groups, self.due = history.History(), [], 0
        self.file = Gio.File.new_for_path(str(self.store.path)).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.file.connect("changed", lambda *_: self.soon())
        self.fill()

    def shown(self):
        self.fill()

    def soon(self):
        def do():
            self.due = 0
            self.fill()
            return False
        self.due = self.due or GLib.timeout_add(150, do)

    def fill(self):
        for g in self.groups:
            self.remove(g)
        self.groups, items, today, now = [], list(reversed(self.store.load())), dt.date.today(), None
        first = Adw.PreferencesGroup(title="Recent changes", description="What was changed in Settings and by the assistant in the last 30 days. Undo takes back only that change; what was changed again since stays as it is.")
        self.add(first)
        self.groups.append(first)
        if not items:
            first.add(Adw.ActionRow(title="Nothing yet", subtitle="Change something in Settings, and it is listed here", sensitive=False))
            return
        group = first
        for e in items[:SHOWN]:
            if day(e["at"], today) != now:
                now = day(e["at"], today)
                group = Adw.PreferencesGroup(title=now)
                self.add(group)
                self.groups.append(group)
            who, icon = BY[e["by"]]
            row = Adw.ActionRow(title=GLib.markup_escape_text(e["text"]), subtitle=f"{who}, {dt.datetime.fromtimestamp(e['at']):%H:%M}" + (", undone" if e["undone"] else ""), title_lines=2)
            row.add_prefix(Gtk.Image(icon_name=icon))
            if e["undo"] and not e["undone"]:
                b = button(label="Undo", click=lambda e=e: self.undo(e))
                b.set_valign(Gtk.Align.CENTER)
                row.add_suffix(b)
            group.add(row)
        end = Adw.PreferencesGroup()
        row = Adw.ActionRow(title="Forget this list", subtitle="Everything stays as it is now")
        b = button(label="Forget…", click=lambda: self.app.confirm("Forget the list of changes?", "Nothing on the computer changes, but what is on the list can no longer be undone from here.", "Forget", lambda: (self.store.forget(), self.fill())))
        b.set_valign(Gtk.Align.CENTER)
        row.add_suffix(b)
        end.add(row)
        self.add(end)
        self.groups.append(end)

    def undo(self, entry: dict):
        """The desktop does it, as it keeps the list; the page follows the file."""
        subprocess.Popen(["busctl", "--user", "call", "org.ashrefos.Shell", "/org/ashrefos/Shell", "org.ashrefos.Shell", "Do", "s", f"undo-last {entry['id']}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


PAGES = {"history": History}
