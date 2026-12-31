"""Trial Run: ashref-app trial [--app=ENTRY.desktop | FILE]. The program works on a copy (core/trial.py); then this window shows what it did there."""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

from ..core import fileops, guard, trial
from ..core.ui import Adw, AshrefApp, Gio, GLib, Gtk, Pango, box, button, find_app, label, run_async

SIGNS = {trial.NEW: ("list-add-symbolic", "New"), trial.CHANGED: ("document-edit-symbolic", "Changed"), trial.DELETED: ("user-trash-symbolic", "Deleted")}
SHOWN = 200


def program(name: str, info) -> list[str]:
    argv = [a for a in shlex.split(info.get_commandline() or "") if not (len(a) == 2 and a[0] == "%")]
    if not argv:
        raise ValueError(f"{name} doesn't say how it is started.")
    if "flatpak" in os.path.basename(argv[0]) or (hasattr(info, "get_string") and info.get_string("X-Flatpak")):
        raise ValueError(f"{name} comes from Flathub and lives in a container of its own already, so it can't be tried this way.")
    if guard.STARTER in argv:                            # the trial is narrower than any limit
        argv = argv[argv.index("--") + 1:]
    return guard.started_our_way(argv)


class TrialRun(AshrefApp):
    name = "Trial"
    size = (620, 640)

    def __init__(self):
        super().__init__(Gio.ApplicationFlags.HANDLES_COMMAND_LINE | Gio.ApplicationFlags.NON_UNIQUE)
        self.run_, self.trial, self.timer, self.found, self.ticks = None, None, 0, [], {}

    def title(self) -> str:
        return "Trial Run"

    def do_command_line(self, line):
        args = line.get_arguments()[1:]
        self.what = args[0] if args else ""
        self.activate()
        return 0

    def build(self):
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        win = self.window(self.stack, Adw.HeaderBar(show_title=False), title="Trial Run")
        win.connect("close-request", self.closing)
        old = trial.left_over()
        if old:
            self.trial = old[0]
            self.look(f"“{old[0].name}” was tried on {time.strftime('%-d %B at %H:%M', time.localtime(old[0].begun))}, and nobody has decided yet.")
        else:
            self.first()
        return win

    def page(self, widget) -> None:
        old = self.stack.get_visible_child()
        self.stack.add_child(widget)
        self.stack.set_visible_child(widget)
        if old:
            GLib.timeout_add(400, lambda: self.stack.remove(old) or False)

    # -- before
    def first(self) -> None:
        try:
            self.title_, self.argv, icon = self.resolve()
        except (OSError, ValueError) as e:
            self.page(Adw.StatusPage(icon_name="system-run-symbolic", title="Nothing to try", description=str(e)))
            return
        picture = Gtk.Image(gicon=icon, pixel_size=72, halign=Gtk.Align.CENTER)
        group = Adw.PreferencesGroup()
        self.net = Adw.SwitchRow(title="Let it use the internet", subtitle="Off: it can't reach anything outside, and can't send your files anywhere", active=False)
        group.add(self.net)
        go = button(label="Start the trial", css=("pill", "suggested-action"), click=self.start)
        go.set_halign(Gtk.Align.CENTER)
        self.page(self.body(picture, label(f"Try {self.title_} on a copy of your files", "title-2", wrap=True, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER),
                            label("It sees your files and can do with them what it wants, but the real ones stay as they are. When you close it, you see what it changed, and decide.", "dim-label", wrap=True,
                                  justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER), group, go,
                            label("Your keys and passwords, the camera, the microphone and other drives are not in there. It is no protection against software that was made to break out.", ("dim-label", "caption"), wrap=True,
                                  justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER)))

    @staticmethod
    def body(*parts) -> Gtk.Widget:
        return Adw.Clamp(child=box(*parts, vertical=True, spacing=18, margin_top=12, margin_bottom=28, margin_start=24, margin_end=24, valign=Gtk.Align.CENTER, vexpand=True), maximum_size=520)

    def resolve(self):
        if self.what.startswith("--app="):
            info = find_app(self.what.removeprefix("--app="))
            if info is None:
                raise ValueError("This application is not installed any more.")
            return info.get_display_name(), program(info.get_display_name(), info), info.get_icon() or Gio.ThemedIcon.new("application-x-executable")
        path = Path(self.what).expanduser() if self.what else None
        if path is None:
            raise ValueError("Press an application in the menu with the right button and choose “Try it on a copy of my files”, or do the same with a program in Files.")
        path = path.resolve()
        if not path.is_file():
            raise ValueError(f"{path.name} is not there.")
        if not os.access(path, os.X_OK):
            raise ValueError(f"{path.name} is not a program that can be started. If it should be one, allow it in its properties first.")
        return path.name, [str(path)], Gio.content_type_get_icon(Gio.content_type_guess(path.name, None)[0])

    # -- meanwhile
    def start(self) -> None:
        net = self.net.get_active()

        def work():
            t = trial.create(self.title_, self.argv, net)
            r = trial.Run(t)
            try:
                r.start()
            except Exception:
                trial.throw(t)
                raise
            return t, r

        def done(got):
            self.trial, self.run_ = got
            end = button(label="End it now", css=("pill",), click=lambda: run_async(self.run_.end))
            end.set_halign(Gtk.Align.CENTER)
            self.page(self.body(Gtk.Spinner(spinning=True, width_request=40, height_request=40, halign=Gtk.Align.CENTER),
                                label(f"{self.title_} works on a copy", "title-2", wrap=True, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER),
                                label("Use it as you like. When you close it, this window shows what it did.", "dim-label", wrap=True, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER), end))
            self.timer = GLib.timeout_add(400, self.watch)
        run_async(work, done, lambda e: self.error("The trial couldn't start", e))

    def watch(self) -> bool:
        if not self.run_.over():
            return True
        self.timer = 0
        words = self.run_.words()
        quick = time.time() - self.trial.begun < 4 and self.run_.code not in (0, -15)
        self.look(f"{self.title_} couldn't work in there, and ended at once." + (f"\n{words.splitlines()[-1][:200]}" if words else "") if quick else f"{self.title_} has ended. This is what it did.")
        return False

    # -- afterwards
    def look(self, said: str) -> None:
        run_async(lambda: trial.changes(self.trial), lambda found: self.show(said, found), lambda e: self.error("What it did can't be read", e))

    def show(self, said: str, found: list[trial.Change]) -> None:
        self.found, self.ticks = found, {}
        mine, own = [c for c in found if not c.own], [c for c in found if c.own]
        group = Adw.PreferencesGroup(title="Your files" if mine else "", description="" if mine else "It has changed none of your files.")
        for c in mine[:SHOWN]:
            group.add(self.row(c))
        if len(mine) > SHOWN:
            group.add(Adw.ActionRow(title=f"And {len(mine) - SHOWN} more", subtitle="They follow the switch “Everything”"))
        parts = [label(self.trial.name, "title-2", wrap=True, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER), label(said, "dim-label", wrap=True, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER)]
        self.all = self.settings_row = None
        if mine:
            first = Adw.PreferencesGroup()
            self.all = Adw.SwitchRow(title="Everything", subtitle=self.sum(mine), active=True)
            self.all.connect("notify::active", lambda r, _p: [t.set_active(r.get_active()) for t in self.ticks.values()])
            first.add(self.all)
            parts.append(first)
        parts.append(group)
        if own:
            last = Adw.PreferencesGroup()
            self.settings_row = Adw.SwitchRow(title="Its own settings and caches too", subtitle=f"{len(own)} {'file' if len(own) == 1 else 'files'} in hidden folders. Off: it starts next time as if it had never run", active=False)
            last.add(self.settings_row)
            parts.append(last)
        away = button(label="Throw it away", css=("pill",), click=self.throw)
        keep = button(label="Keep what is chosen", css=("pill", "suggested-action"), click=self.keep)
        keys = box(away, *([keep] if found else []), spacing=12, halign=Gtk.Align.CENTER, margin_top=10, margin_bottom=14)
        if not found:
            away.set_label("Done")
        body = box(*parts, vertical=True, spacing=16, margin_top=8, margin_bottom=16, margin_start=24, margin_end=24)
        self.page(box(Gtk.ScrolledWindow(child=Adw.Clamp(child=body, maximum_size=560), hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True), keys, vertical=True))

    @staticmethod
    def sum(found) -> str:
        n = {k: sum(c.kind == k for c in found) for k in SIGNS}
        return ", ".join(f"{n[k]} {SIGNS[k][1].lower()}" for k in SIGNS if n[k])

    def row(self, c: trial.Change) -> Gtk.Widget:
        icon, word = SIGNS[c.kind]
        where = str(c.path.parent).replace(str(self.trial.home), "~", 1)
        more = [word, *([fileops.human_size(c.size)] if c.size else []), where]
        row = Adw.ActionRow(title=c.path.name, subtitle=" · ".join(more) + ("\nYou have changed it too since then: " + ("yours stays" if c.kind == trial.DELETED else "both stay") if c.clash else ""), use_markup=False,
                            title_lines=1, subtitle_lines=3)
        row.add_prefix(Gtk.Image(icon_name=icon))
        if c.layer is not None and c.layer.is_file() and not c.layer.is_symlink():
            see = button("view-reveal-symbolic", tip="Look at it", css=("flat",), click=lambda: self.open_copy(c))
            see.set_valign(Gtk.Align.CENTER)
            row.add_suffix(see)
        tick = Gtk.CheckButton(active=True, valign=Gtk.Align.CENTER)
        tick.update_property([Gtk.AccessibleProperty.LABEL], [f"Keep {c.path.name}"])
        self.ticks[id(c)] = tick
        row.add_suffix(tick)
        row.set_activatable_widget(tick)
        return row

    def open_copy(self, c) -> None:
        """Only to look: pictures and texts, never a program."""
        kind = Gio.content_type_guess(c.path.name, None)[0] or ""
        app = "images" if kind.startswith("image/") else "reader" if kind == "application/pdf" else "editor" if Gio.content_type_is_a(kind, "text/plain") else ""
        if app:
            subprocess.Popen(["ashref-app", app, str(c.layer)], start_new_session=True)
        else:
            self.toast("There is no preview for this kind of file")

    def chosen(self) -> list[trial.Change]:
        rest = self.all is not None and self.all.get_active()
        return [c for c in self.found if (self.settings_row is not None and self.settings_row.get_active() if c.own else self.ticks[id(c)].get_active() if id(c) in self.ticks else rest)]

    def keep(self) -> None:
        chosen = self.chosen()
        if not chosen:
            self.toast("Nothing is chosen")
            return

        def done(bad):
            if bad:
                self.page(Adw.StatusPage(icon_name="dialog-warning-symbolic", title="Not everything could be kept", description="\n".join(bad[:8]) + "\n\nThe trial is still there. Open Trial Run again to decide about it."))
                self.trial = None
                return
            self.throw(f"Kept: {self.sum(chosen)}. What was there before is in the trash.")
        run_async(lambda: trial.keep(self.trial, chosen), done, lambda e: self.error("It couldn't be kept", e))

    def throw(self, said: str = "") -> None:
        t, self.trial = self.trial, None

        def failed(e):
            self.trial = t
            self.error("It couldn't be thrown away", e)
        run_async(lambda: trial.throw(t), lambda _r: self.page(Adw.StatusPage(icon_name="object-select-symbolic", title="Done", description=said or "Your files are as they were before.")), failed)

    def closing(self, *_):
        if self.run_ is not None and not self.run_.over():
            self.confirm("End the trial?", f"{self.title_} is still at work. After that you see here what it did.", "End it", lambda: run_async(self.run_.end))
            return True
        return False                                         # what nobody has decided about is shown again next time


if __name__ == "__main__":
    sys.exit(TrialRun().run(sys.argv))
