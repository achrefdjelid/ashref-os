"""How the desktop moves. Every kind of movement is a setting of its own (motion.* in config.py), and one speed goes for all.

Movements are measured in time, never in frames: they take equally long on a 60 Hz and on a 240 Hz display.
"""
from __future__ import annotations

import time

EASE_OUT = "(0.23, 1, 0.32, 1)"          # answers at once and comes to rest gently: whatever appears, goes away or is pressed
SETTLE = "(0.2, 1.2, 0.4, 1)"           # a little past the mark and back: only for the small signs that show a state
PANEL, PANEL_OUT = 300, 200           # menus and the Control Center move as applications do: see "zoom" in wfconfig.py
SPEEDS = (("slow", 1.7), ("normal", 1.0), ("fast", 0.6))     # how long a movement takes compared with normal


def on(settings, kind: str) -> bool:
    """Whether a kind of movement is wanted: 'windows', 'minimize', 'panels'…"""
    return settings.get("motion.on") and settings.get(f"motion.{kind}") not in (False, "none")


def ms(settings, base: float) -> int:
    return max(1, round(base * settings.get("motion.speed")))


def ease_out(t: float) -> float:
    """Quick to answer, gentle to arrive."""
    return 1 - (1 - t) ** 4


def circle(t: float) -> float:
    """The compositor's curve for windows."""
    return (2 * t - t * t) ** 0.5


def leave(t: float) -> float:
    """For what goes away: it sets off gently. The compositor's curve begins with a leap, which looks well on something that appears; something
    large that is already there seems to break off with it."""
    return t * t * (3 - 2 * t)


def ease_in_out(t: float) -> float:
    return 4 * t ** 3 if t < 0.5 else 1 - (2 - 2 * t) ** 3 / 2


TRAVEL = {"ahead": "translateX(26px)", "back": "translateX(-26px)", "down": "translateY(16px)", "up": "translateY(-16px)", "in": "scale(0.98)"}


def travel(widget, way: str) -> None:
    """What a page shows is new: it comes in from the side it lies on. 'ahead' into a folder, 'back' out of it, 'down' and 'up' along a list of
    pages, 'in' for the rest. Only seen, never waited for: the page answers to the pointer from the first picture on. The rules are in css()."""
    again = "travel-a" if widget.has_css_class("travel-b") else "travel-b"          # the same movement starts anew only under another name
    for name in ("travel-a", "travel-b", *(f"travel-{w}" for w in TRAVEL)):
        widget.remove_css_class(name)
    widget.add_css_class(f"travel-{way}")
    widget.add_css_class(again)


def css(settings) -> str:
    """The rules that go with the settings; loaded after the style sheets."""
    if not settings.get("motion.on"):
        return "* { transition: none; animation: none; }\n"
    t = lambda base: f"{ms(settings, base)}ms"  # noqa: E731
    arrive = f"cubic-bezier{EASE_OUT}"
    out = []
    if on(settings, "notifications"):
        out.append(f".popup {{ transition: opacity {t(200)} ease-out, transform {t(300)} {arrive}; }}")
        out.append(f".popup.leaving {{ transition: opacity {t(160)} ease-out, transform {t(200)} {arrive}; }}")
    if on(settings, "panels"):
        out.append(f".nx-shaded {{ transition: background-color {t(240)} ease-out; }}")
        # A menu grows out of the place it was opened at. "again" is changed whenever one has closed, see menus().
        for name, again in (("nx-menu", ":not(.again)"), ("nx-menu-again", ".again")):
            out.append(f"popover{again} > contents {{ animation: {name} {t(150)} {arrive}; }}")
            out.append(f"@keyframes {name} {{ from {{ opacity: 0; transform: scale(0.95); }} }}")
            for side, origin in (("top", "50% 100%"), ("bottom", "50% 0%")):
                out.append(f"popover.{side}{again} > contents {{ transform-origin: {origin}; }}")
    if on(settings, "pages"):
        for way, begin in TRAVEL.items():
            for again in "ab":
                out.append(f".travel-{way}.travel-{again} {{ animation: nx-{way}-{again} {t(280)} {arrive}; }}")
                out.append(f"@keyframes nx-{way}-{again} {{ from {{ opacity: 0; transform: {begin}; }} }}")
    if on(settings, "bar_icons"):
        out.append(f".task.fresh {{ animation: nx-arrive {t(240)} {arrive}; }}")
        out.append(f".task.leaving {{ opacity: 0; transform: scale(0.9); transition: opacity {t(150)} ease-out, transform {t(180)} {arrive}; }}")
    if on(settings, "desktop"):
        out.append(f".nx-icon.fresh, .nx-widget.fresh {{ animation: nx-arrive {t(300)} {arrive}; }}")
    if not on(settings, "hover"):
        out.append("button, row, flowboxchild, gridview > child, .store-card, .task-face, .tile image, .chip { transition: none; }")
    out.append("@keyframes nx-arrive { from { opacity: 0; transform: scale(0.9); } }")
    return "\n".join(out) + "\n"


def menus() -> None:
    """Lets every menu of this program grow each time it opens, not the first time only."""
    from gi.repository import GObject, Gtk

    def closed(menu, *_):
        (menu.remove_css_class if menu.has_css_class("again") else menu.add_css_class)("again")
        return True
    Gtk.Popover()                                          # its signals are known once there has been one
    GObject.add_emission_hook(Gtk.Popover, "closed", closed)


def pace(clock, last: float) -> float:
    """The time of this frame in seconds, for something that moves; `last` is that of the frame before. A frame that shows nothing new does not
    wait for the display, so GTK begins the next one at once and keeps a processor busy: such a one waits here until 3.5 milliseconds are over."""
    now = clock.get_frame_time() / 1e6
    if 0 < (left := last + 0.0035 - now) <= 0.0035:
        time.sleep(left)
    return now


class Glide:
    """Moves one number to a target and hands every step to `apply`. A new target takes over smoothly from where it is."""
    LONGEST = 0.034                  # seconds a single frame counts for: after one that came late the movement goes on where it was, and does not jump

    def __init__(self, widget, apply, at: float = 0.0):
        self.widget, self.apply, self.at, self.goal = widget, apply, at, at
        self.tick = 0
        self.begun = self.gone = self.last = 0.0
        self.length, self.ease = 1.0, ease_out

    def to(self, goal: float, length_ms: float, ease=ease_out) -> None:
        self.stop()
        self.goal, self.ease = goal, ease
        if length_ms <= 1 or not self.widget.get_mapped() or goal == self.at:
            self.at = goal
            self.apply(goal)
            return
        self.begun, self.gone, self.last, self.length = self.at, 0.0, 0.0, length_ms / 1000
        self.tick = self.widget.add_tick_callback(self._step)

    def stop(self) -> None:
        if self.tick:
            self.widget.remove_tick_callback(self.tick)
            self.tick = 0

    def _step(self, _w, clock) -> bool:
        now = pace(clock, self.last)
        self.gone += min(self.LONGEST, now - (self.last or now))
        self.last = now
        t = min(1.0, self.gone / self.length)
        self.at = self.goal if t >= 1 else self.begun + (self.goal - self.begun) * self.ease(t)
        if t >= 1:
            self.tick = 0
        self.apply(self.at)
        return t < 1
