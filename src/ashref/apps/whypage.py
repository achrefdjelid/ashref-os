"""The page "Why?" of System Monitor: core/why.py looks for a few seconds, and here is what it found, each with one thing that can be done."""
from __future__ import annotations

import subprocess
import time

from ..core import receipt, system, why
from ..core.ui import Adw, Gtk, box, button, label, run_async

SIGNS = {why.SLOW: "power-profile-performance-symbolic", why.HOT: "weather-clear-symbolic", why.BATTERY: "battery-good-symbolic"}
KEYS = {"processes": "Show it", "storage": "Look at the storage", "power-saver": "Power saver", "balanced": "Balanced", "brightness": "Half as bright"}


class Why(Gtk.Box):
    def __init__(self, app):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.app, self.busy, self.groups, self.profile = app, False, [], ""
        self.wait = Gtk.ProgressBar(visible=False, pulse_step=0.06)
        self.again = button(label="Look again", click=self.look, css=("pill",))
        self.again.set_valign(Gtk.Align.CENTER)
        head = box(box(label("Why is it slow, hot, or losing its charge?", "title-3", xalign=0, wrap=True),
                       label("This looks at the computer for a few seconds, and tells what it has seen. Nothing leaves the computer.", "dim", xalign=0, wrap=True), vertical=True, spacing=4, hexpand=True),
                   self.again, spacing=16)
        self.body = box(head, self.wait, vertical=True, spacing=18, margin_top=20, margin_bottom=24, margin_start=16, margin_end=16)
        self.append(Gtk.ScrolledWindow(child=Adw.Clamp(child=self.body, maximum_size=760), hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True))
        self.connect("map", lambda *_: self.groups or self.look())

    def look(self) -> None:
        if self.busy:
            return
        self.busy = True
        self.again.set_sensitive(False)
        self.wait.set_visible(True)
        begun = time.monotonic()

        def far(*_):
            self.wait.set_fraction(min(1.0, (time.monotonic() - begun) / (why.LOOK + 0.4)))
            return self.busy
        self.add_tick_callback(far)

        def work():
            try:
                p = system.call(system.PROFILES, system.PROFILES_AT, "org.freedesktop.DBus.Properties", "GetAll", "s", system.PROFILES, timeout=5000)
                profile = system.chosen(p["ActiveProfile"], p.get("ActiveProfileHolds", []))
            except Exception as e:                        # a computer without power modes
                self.app.log.info("no power modes: %s", e)
                profile = ""
            facts = why.measure(profile=profile)
            try:
                fell = why.falls()
            except (OSError, subprocess.SubprocessError) as e:
                self.app.log.warning("the journal can't be read: %s", e)
                fell = None
            return facts, why.causes(facts), fell
        run_async(work, lambda r: self.show(*r), self.failed)

    def done(self) -> None:
        self.busy = False
        self.again.set_sensitive(True)
        self.wait.set_visible(False)
        for g in self.groups:
            self.body.remove(g)
        self.groups = []

    def failed(self, e) -> None:
        self.done()
        self.app.error("Couldn't look at the computer", e)

    def show(self, facts, causes, fell) -> None:
        self.done()
        self.profile = facts.profile
        for question, title in why.QUESTIONS.items():
            if question == why.BATTERY and facts.battery is None:
                continue
            group = Adw.PreferencesGroup(title=title)
            found = [c for c in causes if c.question == question]
            for c in found:
                group.add(self.row(c))
            if not found:
                group.add(self.nothing(question, facts))
            self.add_group(group)
        if facts.battery is not None:
            self.add_group(self.receipt())
        group = Adw.PreferencesGroup(title="What ended badly in the last 7 days")
        for when, who, what in (fell or [])[:8]:
            group.add(self.plain(f"{who} {what}", time.strftime("%A %d %B, %H:%M", time.localtime(when)), "dialog-warning-symbolic"))
        if not fell:
            group.add(self.plain("The record can't be read" if fell is None else "Nothing that the record knows of", "", "object-select-symbolic" if fell is not None else "dialog-question-symbolic"))
        self.add_group(group)

    def add_group(self, group) -> None:
        self.groups.append(group)
        self.body.append(group)

    def receipt(self) -> Adw.PreferencesGroup:
        """What the battery was used for today."""
        group = Adw.PreferencesGroup(title="What the battery was used for today", description="An estimate: the battery tells how much it gives, and how much more when a program works.")
        data = receipt.read()
        day = data["days"].get(time.strftime("%Y-%m-%d"))
        told = receipt.bill(day, data["points"]) if day else None
        if not self.app.settings.get("power.receipt"):
            group.add(self.plain("It isn't counted", "Switch it on in Settings, Power.", "battery-good-symbolic"))
        elif not day:
            group.add(self.plain("The battery wasn't used today", "", "object-select-symbolic"))
        elif not told:
            group.add(self.plain(f"{day['minutes']:.0f} minutes so far", "What each program took can be told after some more minutes with more and with less to do.", "battery-good-symbolic"))
        else:
            items, rest = told
            least = max(1.0, day["minutes"] / 100)
            few = [i for i in items[:8] if i.minutes >= least]
            for i in few:
                group.add(self.plain(i.name, f"{i.minutes:.0f} of {day['minutes']:.0f} minutes", "application-x-executable-symbolic"))
            group.add(self.plain("The screen, and the computer itself", f"{rest + sum(i.minutes for i in items if i not in few):.0f} of {day['minutes']:.0f} minutes", "video-display-symbolic"))
        return group

    @staticmethod
    def plain(title: str, text: str, icon: str) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title, subtitle=text, use_markup=False, title_lines=0, subtitle_lines=0)
        row.add_prefix(Gtk.Image(icon_name=icon))
        return row

    def row(self, c: why.Cause) -> Adw.ActionRow:
        row = self.plain(c.title, f"{c.shows}\n{c.advice}".strip(), SIGNS[c.question])
        if c.action:
            b = button(label=KEYS[c.action], click=lambda: self.act(c.action))
            b.set_valign(Gtk.Align.CENTER)
            row.add_suffix(b)
        return row

    def nothing(self, question: str, f: why.Facts) -> Adw.ActionRow:
        if question == why.HOT:
            text = f"The processor has {f.heat:.0f} °C." if f.heat is not None else "This computer doesn't tell its temperature."
        elif question == why.BATTERY:
            text = "It is being charged, or full." if f.battery["charging"] else f"The computer uses {f.battery['watt']:.1f} W."
        else:
            text = f"Programs waited for the processor during {f.waits.get('cpu', 0):.0f} % of the time, and {f.memory_free * 100:.0f} % of the memory is free."
        return self.plain("Nothing stands out", text, "object-select-symbolic")

    # -- what can be done
    def act(self, action: str) -> None:
        if action == "processes":
            self.app.stack.set_visible_child_name("processes")
        elif action == "storage":
            subprocess.Popen(["ashref-app", "settings", "--page=storage"])
        elif action == "brightness":
            old = system.backlight()
            run_async(lambda: system.set_backlight(50), lambda _r: self.app.toast("The screen is half as bright", "Undo", lambda: run_async(lambda: system.set_backlight(old or 100))), self.failed_to)
        else:
            old, name = self.profile, KEYS[action].lower()
            run_async(lambda: system.choose_mode(action), lambda _r: self.app.toast(f"The mode is now: {name}", "Undo", lambda: run_async(lambda: system.choose_mode(old or "balanced"))), self.failed_to)

    def failed_to(self, e) -> None:
        self.app.error("That didn't work", e)
