"""What the desktop does for the optional parts and for laptops: it says when something finished while its window was closed, runs
the phone link, points out NVIDIA's driver once, and saves power when a battery runs low."""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from ..core import ollama, paths, sets
from ..core.ui import Gio, GLib, run_async

log = logging.getLogger(__name__)
SAVED, LOOKED = paths.STATE / "power-before", paths.STATE / "power-looked"
LOW, EMPTY = 10, 5                      # percent at which the battery is mentioned


def quick_now(battery: dict, wished: str, used: bool) -> bool:
    """Whether the processor is to have its full speed without the charger: while somebody uses the computer, or always where that is wished,
    and as long as enough is left. With the charger it has it anyway."""
    return not battery["charging"] and battery["percent"] > 20 and (wished == "always" or wished == "use" and used)


def boost_now(battery: dict | None, wished: str, busy: bool, profile: str) -> bool:
    """Whether the processor is to be at its fastest right now: while somebody presses, pulls or scrolls in the balanced mode, with the
    charger or as long as enough is left. A line that is pulled or a window that opens is a short piece of work, over before the processor would
    have sped up by itself. It costs half as much energy again, so it ends with the hand's work."""
    return busy and wished != "never" and profile == "balanced" and (battery is None or battery["charging"] or battery["percent"] > 20)


def saver(battery: dict | None, at: int, profile: str, profiles: list[str], before: str) -> tuple[str, str]:
    """Which power mode to switch to ("" for none) and which one to come back to later. `before` is the mode the saver has replaced."""
    if battery is None or "power-saver" not in profiles:
        return "", before
    if at and not battery["charging"] and battery["percent"] <= at:
        return ("power-saver", profile) if profile != "power-saver" and not before else ("", before)
    if before and (battery["charging"] or battery["percent"] > at + 10):         # it may have been charged while the computer was off
        return (before if profile == "power-saver" else ""), ""
    return "", before


def saved_mode() -> str:
    """The power mode the saver has replaced. It outlives the session: the service keeps the saver over a restart, and somebody has to know
    that it was not chosen by hand."""
    try:
        name = SAVED.read_text().strip()
    except OSError:
        return ""
    return name if name in ("balanced", "performance") else ""


def save_mode(name: str) -> None:
    try:
        if name:
            SAVED.parent.mkdir(parents=True, exist_ok=True)
            SAVED.write_text(name)
        else:
            SAVED.unlink(missing_ok=True)
    except OSError as e:
        log.warning("power mode: %s", e)


class Extras:
    still = 0.0                               # so long a program starts, and nothing is made ready beside it
    until, start = 0.0, False                 # so long somebody waits for something that starts (monotonic), and whether that is the desktop

    def __init__(self, shell):
        self.shell, self.before, self.told = shell, saved_mode(), set()
        self.seen = {"sets": sets.state().get("time", 0), "ollama": ollama.state().get("time", 0)}
        self.watches, self.first = [], False
        self.boost = False                    # whether it is at its fastest because a hand is at work
        self.quick = None                     # what the power service was told last
        self.fed = None                       # whether the charger was connected when last looked
        for name, path in (("sets", sets.STATE), ("ollama", ollama.STATE)):
            watch = Gio.File.new_for_path(str(path)).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
            watch.connect("changed", lambda *_a, name=name: self.news(name))
            self.watches.append(watch)
        shell.status.connect("changed", lambda *_: self.power())
        shell.windows.connect("in-use", lambda *_: self.speed())
        shell.windows.connect("opened", lambda *_: self.arrived())
        self.waited = 0
        self.hurry(12, True)                  # what starts together with the desktop
        self.phone()
        run_async(ollama.on_demand)
        GLib.timeout_add_seconds(3, self.came_back)
        GLib.timeout_add_seconds(6, self.offer_driver)

    def hurry(self, seconds: float, start: bool = False):
        """Something starts, and somebody waits for it: the full speed until it is there, for so long at the most."""
        if not start:
            self.still = time.monotonic() + seconds
        if time.monotonic() + seconds <= self.until:
            return
        self.until, self.start = time.monotonic() + seconds, start
        if self.waited:
            GLib.source_remove(self.waited)

        def over():
            self.waited = 0
            self.speed()
            return False
        self.waited = GLib.timeout_add(round(seconds * 1000) + 20, over)
        self.speed()

    def arrived(self):
        """A window has opened: it still has to fill itself."""
        self.still = time.monotonic() + 1.5
        if not self.start and self.until > time.monotonic() + 1.5:
            self.until = 0.0
            self.hurry(1.5)

    # -- installed or fetched while nobody looked
    def news(self, name: str):
        now = (sets if name == "sets" else ollama).state()
        if name == "sets" and now.get("first") and now.get("on"):
            names = [n for n in now.get("names", []) if n in sets.SETS]
            if now.get("phase") == "download" and not self.first and names:
                self.first = True
                page = sets.SETS[names[0]].group
                self.shell.notifications.post("Your programs are on the way", ", ".join(sets.SETS[n].title for n in names) + ". You can use the computer meanwhile.", "ashref-bag-symbolic",
                                              actions=(("Show", lambda: self.shell.settings_page("developer" if page == "designer" else page)),))
            if now.get("phase") == "failed" and len(names) > 1:           # they are tried again one by one
                return
        if now.get("phase") not in ("done", "failed") or now.get("time", 0) <= self.seen[name]:
            return
        self.seen[name] = now["time"]
        post, failed = self.shell.notifications.post, now["phase"] == "failed"
        if name == "ollama":
            show = (("Ask something", lambda: self.shell.toggle("assistant")),) if not failed else (("Show", lambda: self.shell.settings_page("assistant")),)
            return post("The offline assistant isn't ready" if failed else "The offline assistant is ready",
                        now.get("error", "") if failed else "It works without internet now. Super + Space opens it.", "ashref-spark-symbolic", actions=show)
        names = [n for n in now.get("names", []) if n in sets.SETS]
        page = {"phone": "phone", "driver": "driver"}.get(sets.SETS[names[0]].group, "developer") if names else "developer"
        what = ", ".join(sets.SETS[n].title for n in names)
        show = (("Show", lambda: self.shell.settings_page(page)),)
        if failed:
            post("That didn't work", now.get("error", ""), "dialog-warning-symbolic", 2, actions=show)
        elif now.get("restart"):
            post("Restart to finish", f"{what} is {'installed' if now.get('on') else 'removed'}." + (" Read the code in Settings first; the next start asks for it." if now.get("code") else ""), "ashref-chip-symbolic", 2, actions=show, sure=True)
        else:
            post("Installed" if now.get("on") else "Removed", what, "ashref-code-symbolic", actions=show)
        self.phone()

    def phone(self):
        """The phone link runs when it is installed and wanted."""
        there = Path("/usr/bin/kdeconnect-cli").exists()
        self.shell.unit("start" if there and self.shell.settings.get("phone.on") else "stop", "ashref-phone.service")

    # -- the driver
    def came_back(self) -> bool:
        """After a crash of the compositor (ashref-session): say what happened, and what helps."""
        mark = Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent")) / "ashref-came-back"
        if not mark.exists():
            return False
        mark.unlink(missing_ok=True)

        def tell(card):
            post = self.shell.notifications.post
            if card and card["driver"] == "nouveau" and (paths.STATE / "card-failed").exists():
                more = " NVIDIA's own driver prevents it." if card["fits"] else ""
                return post("The desktop started again", "The free driver of your NVIDIA card stopped. Effects are off now, which spares the card." + more, "ashref-chip-symbolic", 2,
                            actions=(("Show the driver", lambda: self.shell.settings_page("driver")),) if card["fits"] else ())
            post("The desktop started again", "It had stopped unexpectedly. Your files are safe; programs that were open have to be opened again.", "dialog-information-symbolic")
        run_async(sets.nvidia_card, tell)
        return False

    def offer_driver(self) -> bool:
        s = self.shell.settings
        if s.get("session.driver_offered") or Path("/run/live/medium").exists():
            return False

        def found(card):
            if card and card["fits"] and card["driver"] in ("nouveau", ""):
                s.set("session.driver_offered", True)
                self.shell.notifications.post("Your NVIDIA card can do more", "It runs with the free driver now. With NVIDIA's own, web pages, films and games are much smoother.", "ashref-chip-symbolic",
                                              actions=(("Show the driver", lambda: self.shell.settings_page("driver")),))
        run_async(sets.nvidia_card, found)
        return False

    # -- the battery
    def speed(self):
        st, wished = self.shell.status, self.shell.settings.get("power.quick")
        if not st.profiles:
            return
        boost = boost_now(st.battery, wished, self.shell.windows.busy or time.monotonic() < self.until, st.profile)
        if boost is not self.boost:
            self.boost = boost
            st.set_boost(boost)
        if st.battery is None:
            return
        quick = quick_now(st.battery, wished, self.shell.windows.used)
        if quick is not self.quick:
            if quick or self.quick or wished != "never":           # never touched where it is not wished
                st.set_quick(quick)
            self.quick = quick

    def power(self):
        st, s = self.shell.status, self.shell.settings
        b = st.battery
        if b is None:
            return
        if b["charging"] is not self.fed:
            self.fed = b["charging"]
            self.shell.calm_displays()
        self.speed()
        had = self.before
        if st.profiles and not LOOKED.exists():
            # Up to 5.0.0 a restart forgot what the saver had replaced, and the computer stayed slow for good. Put right once.
            if st.profile == "power-saver" and not had and b["percent"] > s.get("power.saver_at") + 10:
                self.before = "balanced"
            LOOKED.parent.mkdir(parents=True, exist_ok=True)
            LOOKED.touch()
        to, self.before = saver(b, s.get("power.saver_at"), st.profile, st.profiles, self.before)
        if self.before != had:
            save_mode(self.before)
        if to:
            st.set_profile(to)
            if to == "power-saver":
                self.shell.notifications.post("Saving power", f"The battery is at {b['percent']} %. The usual mode comes back with the charger.", "battery-caution-symbolic")
        if b["charging"]:
            self.told.clear()
            return
        for level in (EMPTY, LOW):
            if b["percent"] <= level and level not in self.told:
                self.told |= {LOW, level}
                left = f" About {b['to_empty'] // 60} minutes are left." if b.get("to_empty") else ""
                self.shell.notifications.post("The battery is almost empty" if level == EMPTY else "The battery is low", f"{b['percent']} %.{left} Connect the charger.", "battery-caution-symbolic", 2, sure=True)
                break

