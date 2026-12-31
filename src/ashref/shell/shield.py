"""The shield of the desktop: listens to the watcher (core/watcher.py), asks the person, and ends permissions that were given for a while."""
from __future__ import annotations

import json
import signal
import subprocess
import sys
import time

from ..core import guard, shield, ui, watcher
from ..core.ui import Gio, GLib

ICONS = {"spoil": "security-high-symbolic", "keyboard": "input-keyboard-symbolic", "start": "media-playback-start-symbolic", "lease": "ashref-privacy-symbolic"}


class Shield:
    def __init__(self, shell):
        self.shell, self.settings, self.log = shell, shell.settings, shield.Log()
        self.process = self.lines = None
        self.falls, self.notes = 0, {}               # what was asked -> its notification
        self.unwritten: dict[int, list] = {}         # a question the list couldn't take -> the programs it is about
        self.known = {p: shield.says(p) for p in self.start_files()}
        self.settings.on_change(lambda key, _v: key.startswith("shield.") and self.follow())
        self.follow()
        GLib.timeout_add_seconds(15, self.over)
        GLib.idle_add(lambda: self.over() and False)

    # -- the watcher
    def wanted(self) -> bool:
        return any(self.settings.get(f"shield.{k}") for k in ("brake", "starts", "keyboards"))

    def follow(self):
        if self.wanted() and not self.process:
            self.begin()
        elif not self.wanted() and self.process:
            self.process.send_signal(15)

    def begin(self) -> bool:
        if self.process or not self.wanted():
            return False
        try:
            self.process = Gio.Subprocess.new([sys.executable, "-m", "ashref.core.watcher"], Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE)
        except GLib.Error as e:
            self.shell.log.warning("the watcher didn't start: %s", e.message)
            return False
        self.lines = Gio.DataInputStream.new(self.process.get_stdout_pipe())
        self.process.wait_async(None, self.ended)
        self.next()
        return False

    def ended(self, process, _res):
        self.process = None
        if self.wanted():                                # later and later, should it fall again and again
            self.falls += 1
            self.shell.log.warning("the watcher ended (%s)", process.get_exit_status() if process.get_if_exited() else "signal")
            GLib.timeout_add_seconds(min(300, 2 ** self.falls), self.begin)

    def next(self):
        def got(stream, res):
            try:
                line, _n = stream.read_line_finish_utf8(res)
            except GLib.Error:
                return
            if line is None:
                return
            try:
                self.event(json.loads(line))
            except Exception as e:                       # whatever it was, the next report has to be read
                self.shell.log.warning("a report of the watcher wasn't understood: %s", e)
            self.next()
        self.lines.read_line_async(GLib.PRIORITY_DEFAULT, None, got)

    def say(self, words: str):
        if self.process:
            try:
                self.process.get_stdin_pipe().write_all((words + "\n").encode(), None)
            except GLib.Error as e:
                self.shell.log.info("watcher: %s", e.message)

    # -- what it reports
    @staticmethod
    def start_files() -> list[str]:
        from pathlib import Path
        out = []
        for s in map(Path, watcher.places()[1]):
            out += [str(p) for p in s.iterdir() if p.is_file()] if s.is_dir() else [str(s)] if s.exists() else []
        return out

    def event(self, e: dict):
        kind = e["kind"]
        if kind == "ready":
            self.shell.log.info("the watcher watches %s folders", e.get("folders"))
            self.falls = 0
        elif kind == "spoil":
            if not self.settings.get("shield.brake"):
                watcher.send(e.get("marks", []), 18)
                return
            self.ask(e)
        elif kind == "keyboard":
            met = self.settings.get("shield.met")
            if self.settings.get("shield.keyboards") and e["id"] not in met:
                self.settings.set("shield.met", [*met, e["id"]][-50:])
                self.tell(e)
        elif kind == "start":
            now, before = shield.says(e["path"]), self.known.get(e["path"], "")
            self.known[e["path"]] = now
            if self.settings.get("shield.starts") and now and now != before:
                self.tell(e, (("Show", self.show if not e["path"].endswith(".desktop") else lambda: self.open("settings", "apps")),))

    def tell(self, e: dict, actions=None):
        kind, title, text = shield.told(e)
        self.log.add(kind, title, text, files=[e["path"]] if "path" in e else ())
        self.shell.notifications.post(title, text, ICONS[kind], 2 if kind != "start" else 1, actions=actions or (("Show", self.show),))

    def ask(self, e: dict):
        kind, title, text = shield.told(e)
        title, text = (w.encode("utf-8", "replace").decode() for w in (title, text))              # a file's name need not be readable
        try:
            entry = self.log.add(kind, title, text, e.get("marks", ()), e.get("files", ()), "halted" if e.get("marks") else "")
        except (OSError, ValueError) as err:             # a full disk: the programs are halted, so the question is asked all the same
            self.shell.log.warning("the question couldn't be written down: %s", err)
            entry = {"id": -time.monotonic_ns()}
            self.unwritten[entry["id"]] = e.get("marks", [])
        self.shell.log.warning("%s: %s spoiled files", title, e.get("count"))
        choices = (("End it", lambda: self.settle(entry["id"], "ended")), ("Let it go on", lambda: self.settle(entry["id"], "allowed"))) if e.get("marks") else ()
        self.notes[entry["id"]] = self.shell.notifications.post(title, text, ICONS[kind], 2, 0, actions=(("Show", self.show), *choices))

    def settle(self, ident: int, state: str):
        if (note := self.notes.pop(ident, None)) is not None:
            self.shell.notifications.close(note, 3)
        if (marks := self.unwritten.pop(ident, None)) is not None:
            if state == "allowed":
                for pid, _start in marks:
                    self.say(f"allow {pid}")
            watcher.send(marks, signal.SIGKILL if state == "ended" else signal.SIGCONT)
            return
        items = {e["id"]: e for e in self.log.load()}
        if state == "allowed" and ident in items:
            for pid, _start in items[ident]["marks"]:
                self.say(f"allow {pid}")
        self.log.settle(ident, state)

    @staticmethod
    def open(app: str, page: str):
        subprocess.Popen(["ashref-app", app, "--page", page], start_new_session=True)

    def show(self):
        self.open("security", "watch")

    # -- permissions for a while
    def over(self) -> bool:
        def done(ended):
            for x in ended:
                self.told_over(x)
        if self.settings.get("privacy.leases"):
            ui.run_async(lambda: shield.due(self.settings), done, lambda e: self.shell.log.warning("permissions for a while: %s", e))
        return True

    def told_over(self, x: dict):
        info = ui.find_app(x["app"])
        name = info.get_display_name() if info else x["app"].removesuffix(".desktop")
        what = {"camera": "the camera", "microphone": "the microphone", "files": "your files", "internet": "the internet"}[x["what"]]
        title, text = f"{name} may no longer use {what}", "The time you gave it is over. If it is open now, this counts once it is closed."
        self.log.add("lease", title, text)
        self.shell.notifications.post(title, text, ICONS["lease"])

    def do(self, words: str):
        """"end ID" and "allow ID" from the Security Center."""
        verb, _, ident = words.partition(" ")
        if ident.isdigit() and verb in ("end", "allow"):
            self.settle(int(ident), "ended" if verb == "end" else "allowed")
