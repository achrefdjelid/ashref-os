"""Keeps the history of changes (ashref.core.history), runs plans of several steps, and routines at their time."""
from __future__ import annotations

import threading
import time
from dataclasses import replace

from ..core import acts, ai, history, system
from ..core.ui import GLib

QUIET = 900           # milliseconds without another change before one is written down
SOUND = {"set_volume", "step_volume", "set_mute"}


class Acts:
    def __init__(self, shell):
        self.shell, self.store, self.lock = shell, history.History(), threading.Lock()
        self.known, self.timer, self.clock = shell.settings.chosen(), 0, 0
        shell.settings.on_change(self.changed)
        self.arm()

    # -- what the person changes in Settings
    def changed(self, key: str, _value):
        if key == "assistant.routines":
            self.arm()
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

    # -- what a tool does
    def kept(self, tools: list[ai.Tool], describe: dict) -> list[ai.Tool]:
        """The same tools; what they change is written down with a way back, and so is what a model reads."""
        def wrap(t: ai.Tool) -> ai.Tool:
            kind = acts.kind(t.name)

            def run(**args):
                model = getattr(ai.WHO, "model", False)
                if t.name == "undo_last" or kind != acts.CHANGE and not model:
                    return t.run(**args)
                text, before, sound = describe[t.name](args), self.shell.settings.chosen(), system.audio() if t.name in SOUND else None
                result = t.run(**args)
                if t.name == "make_plan":
                    return result
                undo = dict(result.undo) if isinstance(result, ai.Done) else {}
                after = self.shell.settings.chosen()
                if changes := history.differ(before, after):
                    undo["settings"] = changes
                    self.known = after
                if sound:
                    undo["volume"] = [sound.get("volume", 50), bool(sound.get("muted"))]
                by = "assistant" if model else getattr(ai.WHO, "by", "you")
                entry = self.note(lambda: self.store.add(text, undo, by))
                if entry and entry["undo"] and getattr(ai.WHO, "made", None) is not None:
                    ai.WHO.made.append(entry["id"])
                return result
            return replace(t, run=run)
        return [wrap(t) for t in tools]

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

    # -- plans
    def run(self, steps: list, tools: dict[str, ai.Tool], told, by: str = "you", stopped=lambda: False) -> list[int]:
        """Carry the steps out one after another, on a worker thread. `told(number, state, words)` hears of each: "now", "done", "failed".
        A step that fails doesn't stop the others. The numbers of the changes come back, for undoing all of them."""
        ai.WHO.made, ai.WHO.by = [], by
        try:
            for n, (name, args) in enumerate(steps):
                if stopped():
                    break
                told(n, "now", "")
                try:
                    result = tools[name].run(**tools[name].validate(args))
                    told(n, "done", result.text if isinstance(result, ai.Done) else result if isinstance(result, str) else "")
                except Exception as e:                   # said at its step
                    self.shell.log.info("plan, %s: %s", name, e)
                    told(n, "failed", str(e))
                time.sleep(0.12)                         # programs come up in the order they were named
            return list(ai.WHO.made)
        finally:
            ai.WHO.made = None
            ai.WHO.by = "you"

    # -- routines
    def tools(self) -> dict[str, ai.Tool]:
        return {t.name: t for t in self.shell.panel("assistant").tools if not t.model_only}

    def routines(self) -> list[dict]:
        return acts.clean(self.shell.settings.get("assistant.routines"), self.tools()) if self.shell.settings.get("assistant.routines") else []

    def start(self, ident: str):
        routine = next((r for r in self.routines() if r["id"] == ident), None)
        if routine is None:
            self.shell.log.warning("no such routine: %r", ident)
            return
        failed, tools = [], self.tools()

        def work():
            made = self.run(routine["steps"], tools, lambda n, state, words: state == "failed" and failed.append(words), "routine")
            GLib.idle_add(lambda: self.over(routine, made, failed) or False)
        threading.Thread(target=work, daemon=True).start()

    def over(self, routine: dict, made: list[int], failed: list[str]):
        def back():
            try:
                for ident in reversed(made):
                    self.undo(ident)
            except ValueError as e:
                self.shell.osd.flash("edit-undo-symbolic", None, str(e))
        self.shell.notifications.post(routine["name"], ("Not everything worked: " + "; ".join(failed)) if failed else "Done.", "ashref-spark-symbolic", 1, actions=(("Undo", back),) if made else (), sure=True)

    def arm(self):
        """Look at the clock while a routine has a time. The look is short, so that a computer that slept doesn't miss much."""
        wanted = any(isinstance(r, dict) and r.get("at") for r in self.shell.settings.get("assistant.routines"))
        if wanted and not self.clock:
            self.seen = time.strftime("%H:%M")
            self.clock = GLib.timeout_add_seconds(10, self.look)
        elif not wanted and self.clock:
            GLib.source_remove(self.clock)
            self.clock = 0

    def look(self):
        now = time.strftime("%H:%M")
        if now != self.seen:
            self.seen = now
            for r in self.routines():
                if r["at"] == now:
                    self.start(r["id"])
        return True

    def do(self, action: str):
        if action.startswith("routine "):
            self.start(action.removeprefix("routine "))
            return
        rest = action.removeprefix("undo-last").strip()
        try:
            self.shell.osd.flash("edit-undo-symbolic", None, self.undo(int(rest) if rest.isdigit() else None))
        except ValueError as e:
            self.shell.osd.flash("edit-undo-symbolic", None, str(e))
