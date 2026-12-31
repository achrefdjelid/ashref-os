"""The island: one black drop at the top of the main display that tells everything there is to tell.

A message, a new song, the volume, a recording, a timer, an update on its way: each used to have a place of its own. Here a drop of water comes out
of the edge, falls, and opens as wide as what it has to say. While something goes on, such as music, a small pill of it stays; a second thing that goes
on parts from it as a smaller drop. Over a window that needs the place it draws itself together to a bead, and in full screen it is gone.

How it moves is in core/drop.py. `Blob` draws it, the views say what stands in it, `Island` decides what that is."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

import cairo

from ..core import covers, drop, motion, spaces, system, ui
from ..core.covers import rect, rgba, rounded
from ..core.picture import Picture
from ..core.ui import Gdk, Gio, GLib, Gtk, Pango, box, button, label
from . import glass
from .layer import EDGES, Layer, attach
from .nowplaying import Keys, Line

import gi  # noqa: E402

gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Graphene, Gsk  # noqa: E402

WIDE, HIGH = 640, 380             # the surface; the drop never gets this large
REST = 8                          # between the edge and the drop
PILL, NOTE = 36, 404              # how high the small form is, how wide a message
GAP = 7                           # between the drop and the one that has parted from it
BLACK = rgba((0, 0, 0))
RED, GREEN, AMBER = (255, 82, 70), (74, 222, 128), (255, 176, 46)
point = lambda x, y: Graphene.Point().init(x, y)                                                  # noqa: E731


class Blob(Gtk.Widget):
    """Draws the drop, and in it what is shown now, what was shown before as it fades, and beside it the small one.

    What stands in it is laid out once, at the size the drop will have. Only the outline moves, so no letter is drawn anew on the way."""
    __gtype_name__ = "AshrefIslandBlob"

    def __init__(self, ended: Callable[[], None]):
        super().__init__(css_classes=["isl"])
        self.drop, self.ended = drop.Drop(), ended
        self.now: Gtk.Widget | None = None
        self.was: Gtk.Widget | None = None
        self.bubble: Gtk.Widget | None = None
        self.fade, self.lean = drop.Spring(0.0, 0.13, 1.0), drop.Spring(0.0, 0.26, 0.8)     # the old words; a little larger under the pointer
        self.pull, self.round, self.size = drop.Spring(0.0, 0.30, 0.8), 24.0, {}
        self.tick, self.last, self.still = 0, 0.0, False

    # -- what stands in it
    def put(self, widget: Gtk.Widget, corner: float) -> None:
        shown = self.now is not None and self.drop.state != "away"
        self._drop_was()
        if self.now is not None:
            if shown:
                self.was = self.now
                self.fade.put(self.drop.seen.at)
                self.fade.goal = 0.0
                self.was.set_can_target(False)
            else:
                self._end(self.now)
        self.now, self.round = widget, corner
        widget.set_parent(self)
        w, h = self._measured(widget)
        self.drop.seen.put(0.0)
        self.drop.show(w, h, self.level_of(h))
        self.go()
        self.queue_allocate()

    @staticmethod
    def level_of(h: float) -> int:
        return REST if h >= 12 else 3                   # a bead stays close to the edge

    def again(self) -> None:
        """What stands in it has another size now."""
        if self.now is not None and self.drop.state != "leaving":
            w, h = self._measured(self.now)
            if (w, h, self.level_of(h)) != self.drop.rest:
                self.drop.show(w, h, self.level_of(h))
                self.go()
                self.queue_allocate()

    def beside(self, widget: Gtk.Widget | None) -> None:
        if widget is not None:
            if self.bubble is not None:
                self._end(self.bubble)
            self.bubble = widget
            widget.set_parent(self)
        self.drop.side.goal = 1.0 if widget is not None else 0.0
        self.go()
        self.queue_allocate()

    def leave(self) -> None:
        self.drop.leave()
        self.go()

    def _measured(self, widget) -> tuple[int, int]:
        least, likes, *_ = widget.measure(Gtk.Orientation.HORIZONTAL, -1)
        w = min(WIDE - 90, max(least, getattr(widget, "exact", likes)))
        h = min(HIGH - 60, max(widget.measure(Gtk.Orientation.VERTICAL, w)[1], widget.measure(Gtk.Orientation.VERTICAL, w)[0]))
        self.size[widget] = w, h
        return w, h

    def _end(self, widget) -> None:
        self.size.pop(widget, None)
        ui.scrap(widget)
        widget.unparent()

    def _drop_was(self) -> None:
        if self.was is not None:
            self._end(self.was)
            self.was = None

    def empty(self) -> None:
        self._drop_was()
        for name in ("now", "bubble"):
            if (w := getattr(self, name)) is not None:
                self._end(w)
                setattr(self, name, None)

    # -- movement
    def go(self) -> None:
        if self.still or not self.get_mapped():
            self.drop.jump()
            for s in (self.fade, self.lean, self.pull):
                s.put(s.goal)
            self.settled()
        elif not self.tick:
            self.last = 0.0
            self.tick = self.add_tick_callback(self.step)

    def step(self, _w, clock) -> bool:
        now = motion.pace(clock, self.last)
        dt, self.last = min(motion.Glide.LONGEST, now - (self.last or now)), now
        moves = self.drop.step(dt)
        for s in (self.fade, self.lean, self.pull):
            s.step(dt)
            moves = moves or not s.rests(0.004)
        if self.was is not None and self.fade.at < 0.02:
            self._drop_was()
        self.queue_draw()
        if moves and self.drop.state != "away":
            return True
        self.tick = 0
        self.settled()
        return False

    def settled(self) -> None:
        self._drop_was()
        if self.bubble is not None and not self.drop.side.goal:
            self._end(self.bubble)
            self.bubble = None
        if self.drop.state == "away":
            self.empty()
            self.ended()
        self.queue_draw()

    # -- place
    def do_measure(self, orientation, _for):
        n = WIDE if orientation == Gtk.Orientation.HORIZONTAL else HIGH
        return n, n, -1, -1

    def do_size_allocate(self, w, _h, _base):
        for child in (self.was, self.now):
            if child is not None:
                cw, ch = self.size.get(child) or self._measured(child)
                child.allocate(cw, ch, -1, Gsk.Transform().translate(point((w - cw) / 2, REST)))
        if self.bubble is not None:
            self.bubble.allocate(PILL, PILL, -1, Gsk.Transform().translate(point((w + self.drop.rest[0]) / 2 + GAP, REST)))

    def ground(self) -> list[tuple[int, int, int, int]]:
        """Where the pointer meets it: x, y, width, height of each part, at rest."""
        w, h, y = self.drop.rest
        if self.drop.state in ("away", "leaving"):
            return []
        slack = 5 if h < 12 else 0                      # a bead is hard to hit
        parts = [(int((WIDE - w) / 2) - 2 * slack, 0, int(w) + 4 * slack, int(y + h) + slack)]
        if self.drop.side.goal:
            parts.append((int((WIDE + w) / 2) + GAP, int(y), PILL, PILL))
        return parts

    # -- the picture
    def do_snapshot(self, snapshot):
        d = self.drop
        if d.state == "away":
            return
        cx, fall = self.get_width() / 2, max(-7.0, min(7.0, d.y.speed * 0.012)) if d.state != "open" else 0.0
        grown = 1 + 0.035 * self.lean.at
        w, h = max(1.0, (d.w.at - abs(fall) * 0.5) * grown), max(1.0, (d.h.at + abs(fall)) * grown)
        y = d.y.at + self.pull.at - (h - d.h.at) / 2 * (0 if d.state == "open" else 1)
        r = max(0.0, min(self.round if d.state != "falling" else 99, h / 2, w / 2))
        outline = rounded(rect(cx - w / 2, y, w, h), r)
        thread = d.thread()
        if thread > 0.3:
            self.water(snapshot, cx, thread, y, h, w)
        deep = min(1.0, h / 60)
        snapshot.append_outset_shadow(outline, rgba((0, 0, 0), 0.20 + 0.14 * deep), 0, 2 + 5 * deep, 0, 7 + 13 * deep)
        if d.side.at > 0.01 and self.bubble is not None:
            self.second(snapshot, cx, w, h, y, r)
        p = Gsk.PathBuilder.new()
        p.add_rounded_rect(outline)
        snapshot.append_fill(p.to_path(), Gsk.FillRule.WINDING, BLACK)
        # A round clip that reaches over the edge of the screen makes GTK reckon with a width below nothing. There a plain one does: no words stand in the corners.
        shown = [(c, min(1.0, seen)) for c, seen in ((self.was, self.fade.at), (self.now, d.seen.at)) if c is not None and seen > 0.01]
        if shown:
            if y >= 0:
                snapshot.push_rounded_clip(outline)
            else:
                snapshot.push_clip(rect(cx - w / 2, y, w, h))
            for child, seen in shown:
                self.words(snapshot, child, seen, cx, y + h / 2 - d.rest[1] / 2 - REST if child is self.now else y - REST, child is self.now)
            snapshot.pop()
        parted = 1 - 4 * d.side.at * (1 - d.side.at) if 0 < d.side.at < 1 else 1.0        # no line where water still joins the parts
        if (edge := 0.10 * max(0.0, parted) * max(0.0, 1 - thread / 1.5)) > 0.004:
            snapshot.append_border(outline, [1.0] * 4, [rgba((255, 255, 255), edge)] * 4)

    def words(self, snapshot, child, seen: float, cx: float, dy: float, coming: bool) -> None:
        w, h = self.size.get(child, (1, 1))
        part = seen < 0.995
        snapshot.save()
        size = (0.93 if coming else 1.03) + (0.07 if coming else -0.03) * seen
        snapshot.translate(point(cx, REST + h / 2 + dy))
        snapshot.scale(size, size)
        snapshot.translate(point(-cx, -(REST + h / 2)))
        if part:
            snapshot.push_opacity(seen)
        self.snapshot_child(child, snapshot)
        if part:
            snapshot.pop()
        snapshot.restore()

    def water(self, snapshot, cx: float, n: float, y: float, h: float, w: float) -> None:
        """The thread between the edge and the drop: wide where it leaves the edge, thin in the middle, and round into the drop."""
        foot, wide = max(2.0, y + h * 0.42), n + 13 * min(1.0, n / 6)
        waist, low = max(1.0, foot * 0.45), min(w * 0.42, n + 5)
        p = Gsk.PathBuilder.new()
        p.move_to(cx - wide, -1)
        p.line_to(cx + wide, -1)
        p.line_to(cx + wide, 0)
        p.cubic_to(cx + n + 2, 0.5, cx + n, waist * 0.5, cx + n, waist)
        p.cubic_to(cx + n, waist + (foot - waist) * 0.5, cx + low, foot - 1, cx + low, foot)
        p.line_to(cx - low, foot)
        p.cubic_to(cx - low, foot - 1, cx - n, waist + (foot - waist) * 0.5, cx - n, waist)
        p.cubic_to(cx - n, waist * 0.5, cx - n - 2, 0.5, cx - wide, 0)
        p.close()
        snapshot.append_fill(p.to_path(), Gsk.FillRule.WINDING, BLACK)

    def second(self, snapshot, cx: float, w: float, h: float, y: float, r: float) -> None:
        """The small drop leaves the large one at its end, holds on to it for a moment, and lets go."""
        s, k = self.drop.side.at, PILL / 2
        size = k * min(1.0, 0.45 + 0.55 * s)
        x, cy = cx + w / 2 - k + (GAP + 2 * k) * s, y + min(h, PILL) / 2
        far = x - size - (cx + w / 2)
        if -size < far < GAP * 0.8 and s < 0.98:
            n = size * 0.62 * (1 - max(0.0, far) / (GAP * 0.8))
            a, b = cx + w / 2 - min(r, k) * 0.45, x - size * 0.35
            p, m = Gsk.PathBuilder.new(), (cx + w / 2 + x - size) / 2
            p.move_to(a, cy - k * 0.86)
            p.quad_to(m, cy - n * 0.6, b, cy - size * 0.86)
            p.line_to(b, cy + size * 0.86)
            p.quad_to(m, cy + n * 0.6, a, cy + k * 0.86)
            p.close()
            snapshot.append_fill(p.to_path(), Gsk.FillRule.WINDING, BLACK)
        ball = rounded(rect(x - size, cy - size, 2 * size, 2 * size), size)
        snapshot.append_outset_shadow(ball, rgba((0, 0, 0), 0.24), 0, 3, 0, 9)
        snapshot.push_rounded_clip(ball)
        snapshot.append_color(BLACK, rect(x - size - 1, cy - size - 1, 2 * size + 2, 2 * size + 2))
        seen = max(0.0, min(1.0, s * 1.6 - 0.6))
        if seen > 0.01:
            snapshot.push_opacity(seen)
            snapshot.save()
            snapshot.translate(point(x - ((self.get_width() + self.drop.rest[0]) / 2 + GAP + k), cy - (REST + k)))
            self.snapshot_child(self.bubble, snapshot)
            snapshot.restore()
            snapshot.pop()
        snapshot.pop()
        if s > 0.7:
            snapshot.append_border(ball, [1.0] * 4, [rgba((255, 255, 255), 0.10 * min(1.0, (s - 0.7) / 0.3))] * 4)


class Ring(Gtk.Widget):
    """How far something is, as a ring; without a number a part of it goes round."""
    def __init__(self, color=GREEN, size: int = 20, thick: float = 2.6):
        super().__init__(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.color, self.side, self.thick, self.part, self.tick = color, size, thick, 0.0, 0
        self.glide = motion.Glide(self, lambda _v: self.queue_draw())
        self.connect("unmap", lambda *_: self._rest())
        self.connect("map", lambda *_: self.show(self.part))

    def do_measure(self, _o, _for):
        return self.side, self.side, -1, -1

    def show(self, part: float) -> None:
        self.part = part
        if part < 0:
            if self.get_mapped() and not self.tick:
                self.tick = GLib.timeout_add(33, lambda: self.queue_draw() or True)
        else:
            self._rest()
            self.glide.to(min(1.0, part), 500)

    def _rest(self) -> None:
        if self.tick:
            GLib.source_remove(self.tick)
            self.tick = 0

    def do_snapshot(self, snapshot):
        import math
        s, t = self.side, self.thick
        r, ring = s / 2 - t / 2, Gsk.Stroke.new(t)
        ring.set_line_cap(Gsk.LineCap.ROUND)
        p = Gsk.PathBuilder.new()
        p.add_circle(point(s / 2, s / 2), r)
        snapshot.append_stroke(p.to_path(), ring, rgba(self.color, 0.24))
        begin, part = (time.monotonic() * 1.1 % 1.0, 0.28) if self.part < 0 else (0.0, self.glide.at)
        if part >= 0.999:
            return snapshot.append_stroke(p.to_path(), ring, rgba(self.color))
        if part <= 0.004:
            return None
        at = lambda v: (s / 2 + r * math.sin(2 * math.pi * v), s / 2 - r * math.cos(2 * math.pi * v))      # noqa: E731
        p = Gsk.PathBuilder.new()
        p.move_to(*at(begin))
        steps = max(2, round(part * 40))
        for i in range(1, steps + 1):
            p.line_to(*at(begin + part * i / steps))
        snapshot.append_stroke(p.to_path(), ring, rgba(self.color))
        return None


class Level(Gtk.Widget):
    """The bar of the volume and the brightness. It follows the keys smoothly, however fast they come."""
    def __init__(self):
        super().__init__(valign=Gtk.Align.CENTER, hexpand=True)
        self.glide = motion.Glide(self, lambda _v: self.queue_draw())

    def do_measure(self, orientation, _for):
        return (168, 168, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (7, 7, -1, -1)

    def show(self, part: float) -> None:
        self.glide.to(max(0.0, min(1.0, part)), 160)

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        snapshot.push_rounded_clip(rounded(rect(0, 0, w, h), h / 2))
        snapshot.append_color(rgba((255, 255, 255), 0.20), rect(0, 0, w, h))
        if (on := w * self.glide.at) > 0.5:
            snapshot.push_rounded_clip(rounded(rect(0, 0, max(h, on), h), h / 2))
            snapshot.append_color(rgba((255, 255, 255)), rect(0, 0, max(h, on), h))
            snapshot.pop()
        snapshot.pop()


class Dot(Gtk.Widget):
    """A small light. `beats`: it breathes, as the one of a recording."""
    def __init__(self, color, beats: bool = False, size: int = 10):
        super().__init__(valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.color, self.beats, self.side, self.tick = color, beats, size, 0
        self.connect("map", lambda *_: self._run())
        self.connect("unmap", lambda *_: self._rest())

    def do_measure(self, _o, _for):
        return self.side, self.side, -1, -1

    def _run(self):
        if self.beats and not self.tick:
            self.tick = GLib.timeout_add(100, lambda: self.queue_draw() or True)

    def _rest(self):
        if self.tick:
            GLib.source_remove(self.tick)
            self.tick = 0

    def do_snapshot(self, snapshot):
        import math
        r = rect(0, 0, self.side, self.side)
        snapshot.push_rounded_clip(rounded(r, self.side / 2))
        snapshot.append_color(rgba(self.color, 0.62 + 0.38 * math.cos(time.monotonic() * 3.4) if self.beats else 1.0), r)
        snapshot.pop()


@dataclass
class Act:
    """Something that goes on. `small` makes what stands in the pill (front, back), `sign` the one of the small drop, `large` the open form."""
    ident: str
    rank: int
    small: Callable[[], tuple[Gtk.Widget, Gtk.Widget]]
    sign: Callable[[], Gtk.Widget]
    large: Callable[[], Gtk.Widget]
    begun: float = field(default_factory=time.monotonic)


def words(text: str, css="", wide: int = 24, **more) -> Gtk.Label:
    return label(text, css, ellipsize=Pango.EllipsizeMode.END, max_width_chars=wide, **more)


def key(icon: str, tip: str, click, *css) -> Gtk.Button:
    b = button(icon, tip=tip, click=click, css=("flat", "circular", "isl-key", *css))
    b.set_focus_on_click(False)
    b.set_valign(Gtk.Align.CENTER)
    return b


class Island:
    """Decides what the drop shows. From the most urgent to the least: what a key has just changed, a message, a short piece of news, what goes on."""
    KNOWN = ("island.", "bar.", "top.", "motion.", "display.primary", "notifications.dnd")

    def __init__(self, shell):
        self.shell, self.settings = shell, shell.settings
        self.acts: dict[str, Act] = {}
        self.cards: dict = {}                    # the messages that wait to be seen, the newest last: id -> note. Notifications asks for this
        self.timers: dict[int, int] = {}
        self.key, self.second, self.window, self.blob = None, None, None, None
        self.opened, self.over, self.closing = "", False, 0
        self.level, self.level_timer, self.level_parts = None, 0, None
        self.brief, self.brief_timer = None, 0       # (icon or widget maker, title, text, colour)
        self.mains: list[Callable[[], None]] = []      # what brings the views up to date: those of the drop, and those of the small one
        self.sides: list[Callable[[], None]] = []
        self.refreshers = self.mains
        self.song, self.quiet_song, self.charging = None, 0, None
        self.seen_use: set = set()
        self.others: dict[str, tuple[int, dict]] = {}
        self.due, self.timer_of = 0, 0.0
        self.settings.on_change(lambda k, _v: k.startswith(self.KNOWN) and self.moved())
        shell.radio.listen(self.music)
        shell.status.connect("changed", lambda *_: self.power())
        shell.windows.connect("moved", lambda *_: self.soon())
        shell.recorder.connect("changed", lambda *_: self.recording())
        shell.updates.connect("changed", lambda *_: self.updating())

    def later(self) -> None:
        """Once the rest of the desktop is there."""
        self.shell.privacy.connect("changed", lambda *_: self.watched())
        self.watched(tell=False)
        self.recording()
        self.updating()
        self.timer()
        self.music()

    @property
    def on(self) -> bool:
        return bool(self.settings.get("island.on"))

    # -- the surface
    def build(self) -> None:
        self.window = Gtk.Window(application=self.shell, css_classes=["nx-island"], resizable=False, focusable=False)
        attach(self.window, "overlay", "top", "island", exclusive=-1)
        self.window.connect("close-request", self.taken)
        self.blob = Blob(self.ended)
        self.window.set_child(self.blob)
        m = Gtk.EventControllerMotion()
        m.connect("enter", lambda *_: self.hover(True))
        m.connect("leave", lambda *_: self.hover(False))
        self.blob.add_controller(m)
        g = Gtk.GestureClick()
        g.connect("released", self.clicked)
        self.blob.add_controller(g)
        side = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        side.connect("released", lambda *_: self.push_away())
        self.blob.add_controller(side)
        d = Gtk.GestureDrag()
        d.connect("drag-update", self.dragged)
        d.connect("drag-end", self.let_go)
        self.blob.add_controller(d)
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect("scroll", self.wheel)
        self.blob.add_controller(wheel)

    def ended(self) -> None:
        self.key = self.second = None
        self.mains, self.sides = [], []
        if self.window is not None:
            self.window.set_visible(False)

    def taken(self, *_) -> bool:
        """The compositor takes the surface away, as when its display is pulled out. The window is kept and shown again where the
        desktop then is, once the displays have been looked at."""
        self.ended()
        GLib.timeout_add(300, lambda: self.soon())
        return True

    def place(self) -> None:
        """On the main display, below the bar where that is at the top: the water comes out of the bar's edge then."""
        m, s = self.shell.main_monitor(), self.settings
        room = self.shell.insets(m)["top"]
        floats = s.get("bar.layout") == "studio" or s.get("bar.style") != "full"
        if m is not None:
            Layer.set_monitor(self.window, m)
        edge = max(0, room - (REST if floats else 0))
        if room:                                        # some templates make their bar larger than the room it was given
            edge = max([edge, *(b.depth() for b in self.shell.bars.get(m, ()) if b.position == "top" and b.get_mapped())])
        Layer.set_margin(self.window, EDGES["top"], edge)
        self.blob.still = not motion.on(s, "notifications")
        self.blob.drop.speed = 1 / max(0.3, s.get("motion.speed"))

    def moved(self) -> None:
        if self.window is not None and self.window.get_visible():
            self.place()
        if not self.on:
            for ident in list(self.cards):
                self.drop(ident)
            self.level = self.brief = None
        self.soon()

    def region(self) -> None:
        if self.window is not None and (surface := self.window.get_surface()):
            surface.set_input_region(cairo.Region([cairo.RectangleInt(*r) for r in self.blob.ground()]))

    # -- what is shown
    def soon(self) -> None:
        """Several things change at once: look at them once."""
        self.due = self.due or GLib.idle_add(self.look)

    def look(self) -> bool:
        self.due = 0
        self.render()
        return False

    def covered(self) -> str:
        """Whether a window has the place of the pill: "", "window" or "full"."""
        m = self.shell.main_monitor()
        w = self.shell.windows
        out = next((o["id"] for o in w.outputs if m is not None and o["name"] == m.get_connector()), None)
        if m is None or out is None:
            return ""
        top, wide, found = self.shell.insets(m)["top"], m.get_geometry().width, ""
        for v in w.views.values():
            g = v.get("geometry") or {}
            if v.get("minimized") or v.get("output-id") != out or not g or not (g["x"] < wide / 2 + 130 and g["x"] + g["width"] > wide / 2 - 130 and g["y"] < top + REST + PILL and g["y"] + g["height"] > top):
                continue
            if v.get("fullscreen"):
                return "full"
            found = "window"
        return found

    def ranked(self) -> list[Act]:
        return sorted(self.acts.values(), key=lambda a: (-a.rank, a.begun)) if self.on and self.settings.get("island.live") else []

    def choose(self):
        """(what the drop shows, what the small one beside it shows)"""
        if not self.on:
            return None, None
        if self.level:                                   # first of all: a hand waits for it
            return ("level", self.level[1] is None), None
        if self.cards:
            note = self.cards[next(reversed(self.cards))]
            return ("note", note.id, note.count, len(self.cards)), None
        if self.brief:
            return ("brief", *self.brief[1:3]), None
        acts = self.ranked()
        if not acts:
            return None, None
        if self.opened in self.acts:
            return ("large", self.opened), None
        under = self.covered()
        if under == "full":
            return None, None
        if under and not self.over:
            return ("bead", acts[0].ident), None
        return ("small", acts[0].ident), (acts[1].ident if len(acts) > 1 else None)

    def render(self) -> None:
        main, second = self.choose()
        if main == self.key and second == self.second:
            for fresh in [*self.mains, *self.sides]:
                fresh()
            if main is not None:
                self.blob.again()
            return
        if main is None:
            if self.key is not None:
                self.key = self.second = None
                self.mains, self.sides = [], []
                self.blob.drop.side.goal = 0.0
                self.blob.leave()
                self.region()
            return
        if self.window is None:
            self.build()
        if not self.window.get_visible():
            self.place()
            self.window.set_visible(True)
        if main != self.key:
            self.mains = self.refreshers = []
            widget, corner = getattr(self, "show_" + main[0])(*main[1:])
            self.key = main
            self.blob.put(widget, corner)
            self.blob.lean.goal = 0.0
            self.second, self.sides = None, []          # the small one is made anew, or goes: nobody may bring it up to date any more
            if second is None:
                self.blob.drop.side.goal = 0.0
        if second != self.second:
            self.second = second
            self.sides = self.refreshers = []
            self.blob.beside(box(self.centred(self.acts[second].sign()), halign=Gtk.Align.FILL, css=("isl-sign",)) if second else None)
        self.region()

    @staticmethod
    def centred(w: Gtk.Widget) -> Gtk.Widget:
        w.set_halign(Gtk.Align.CENTER)
        w.set_valign(Gtk.Align.CENTER)
        w.set_hexpand(True)
        w.set_vexpand(True)
        return w

    # -- the views
    def show_bead(self, ident: str):
        w = box(css=("isl-bead",))
        w.set_size_request(46, 6)
        return w, 3

    def show_small(self, ident: str):
        front, back = self.acts[ident].small()
        w = box(front, box(hexpand=True), back, spacing=10, css=("isl-small",))
        w.set_size_request(150, PILL)
        return w, PILL / 2

    def show_large(self, ident: str):
        inner = self.acts[ident].large()
        w = box(inner, css=("isl-large",))
        if wide := getattr(inner, "exact", 0):
            inner.set_hexpand(True)
            w.exact = wide
        return w, 30

    def show_level(self, _wordy: bool):
        icon, text, bar = Gtk.Image(pixel_size=18), label("", ("tnum", "isl-strong"), width_chars=4, xalign=1), Level()

        def fresh():
            if self.level:
                name, value, said = self.level
                icon.set_from_icon_name(name)
                bar.set_visible(value is not None)
                bar.show((value or 0) / 100)
                text.set_label(said or f"{value} %")
        fresh()
        self.refreshers.append(fresh)
        return box(icon, bar, text, spacing=12, css=("isl-level",)), 20

    def show_brief(self, title: str, text: str):
        make, _t, _x, color = self.brief
        lead = make() if callable(make) else Gtk.Image(icon_name=make, pixel_size=20)
        rows = box(words(title, "isl-strong", 30), vertical=True, valign=Gtk.Align.CENTER)
        if text:
            rows.append(words(text, "isl-faint", 34))
        if color:
            lead.add_css_class(f"isl-{color}")
        return box(lead, rows, spacing=12, css=("isl-brief",)), 24

    def show_note(self, ident: int, _count: int, waiting: int):
        note = self.cards[ident]
        row = self.shell.notifications.row(note, True, waiting - 1, "isl-note")
        row.exact = NOTE
        self.time(note)
        return row, 26

    # -- messages. Notifications uses these three as it used the cards on the right.
    def add(self, note) -> None:
        if self.cards.pop(note.id, note) is not note and self.key and self.key[:2] == ("note", note.id):
            self.key = ("note", None)                    # other words under the same number: they are made anew
        self.cards[note.id] = note
        for ident in list(self.timers):                  # one behind it must not run out unseen: it gets its whole time when it shows
            if ident != note.id:
                self.stop(ident)
        calm = [i for i, n in self.cards.items() if n.urgency < 2]
        for ident in calm[:-3]:                          # they are all in the list
            self.stop(ident)
            self.cards.pop(ident)
        self.opened = ""
        self.render()

    def drop(self, ident: int) -> None:
        self.stop(ident)
        if self.cards.pop(ident, None) is not None:
            self.soon()

    def clear(self) -> None:
        for ident in list(self.cards):
            self.drop(ident)

    def time(self, note) -> None:
        """A message goes by itself, but not while the pointer is on it. One that waited behind another gets its whole time."""
        self.stop(note.id)
        if note.urgency < 2 and note.timeout != 0 and not self.over:
            ms = max(2000, min(note.timeout, 20000)) if note.timeout > 0 else 6000
            self.timers[note.id] = GLib.timeout_add(ms, self.expired, note)

    def stop(self, ident: int) -> None:
        if t := self.timers.pop(ident, None):
            GLib.source_remove(t)

    def expired(self, note) -> bool:
        self.timers.pop(note.id, None)
        self.shell.notifications.expire(note)
        return False

    # -- what a key has changed
    def flash(self, icon: str, value: int | None, text: str | None = None) -> None:
        self.level = icon, value, text
        for ident in list(self.timers):                  # a message behind it gets its time again
            self.stop(ident)
        if self.level_timer:
            GLib.source_remove(self.level_timer)
        self.level_timer = GLib.timeout_add(1500, self.level_over)
        self.render()

    def level_over(self) -> bool:
        self.level_timer, self.level = 0, None
        self.render()
        return False

    def tell(self, lead, title: str, text: str = "", color: str = "", seconds: float = 2.8) -> None:
        """A short piece of news that nobody has to answer, and that isn't kept."""
        if not self.on or self.covered() == "full" or self.settings.get("notifications.dnd"):
            return
        self.brief = lead, title, text, color
        if self.brief_timer:
            GLib.source_remove(self.brief_timer)
        self.brief_timer = GLib.timeout_add(round(seconds * 1000), self.brief_over)
        self.soon()

    def brief_over(self) -> bool:
        self.brief_timer, self.brief = 0, None
        self.render()
        return False

    # -- what goes on
    def begin(self, act: Act) -> None:
        if act.ident not in self.acts:
            self.acts[act.ident] = act
            self.soon()

    def end(self, ident: str) -> None:
        if self.acts.pop(ident, None):
            if self.opened == ident:
                self.opened = ""
            self.soon()

    def music(self) -> None:
        now = self.shell.radio.now
        if self.quiet_song and (not now or now["state"] == "Playing"):
            GLib.source_remove(self.quiet_song)
            self.quiet_song = 0
        if not now or not self.settings.get("island.music"):
            self.song = None
            return self.end("music")
        plays, song = now["state"] == "Playing", (now["title"], now["by"])
        if plays:
            self.begin(Act("music", 10, self.music_small, self.music_sign, self.music_large))
            if self.song is not None and song != self.song and now["title"] and self.opened != "music":
                self.tell(lambda: self.cover(26, 7), now["title"], now["by"], seconds=3.2)
            self.song = song
        elif "music" in self.acts and not self.quiet_song:
            self.quiet_song = GLib.timeout_add_seconds(25, self.hushed)      # paused: it stays for a while, to go on with
        self.soon()
        return None

    def hushed(self) -> bool:
        self.quiet_song = 0
        self.end("music")
        return False

    def cover(self, size: int, corner: float) -> covers.Cover:
        c = covers.Cover(corner=corner, dots=256 if size > 40 else 64, width_request=size, height_request=size, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)

        def fresh():
            if now := self.shell.radio.now:
                c.show(now["cover"], now["title"] or "Playing")
        fresh()
        self.refreshers.append(fresh)
        return c

    def wave(self) -> covers.Wave:
        w = covers.Wave(halign=Gtk.Align.CENTER)

        def fresh():
            now = self.shell.radio.now
            runs = bool(now and now["state"] == "Playing")
            if runs != w.runs:
                w.run(runs)
            w.set_opacity(1.0 if runs else 0.5)
        fresh()
        self.refreshers.append(fresh)
        return w

    def music_small(self):
        return self.cover(24, 7), self.wave()

    def music_sign(self):
        return self.cover(22, 11)

    def music_large(self):
        radio = self.shell.radio
        title, by = words("", "isl-title", 22, hexpand=True), words("", "isl-faint", 26, hexpand=True)
        keys, line = Keys(radio, "isl-np"), Line(radio)

        def fresh():
            now = radio.now
            if now:
                title.set_label(now["title"] or "Playing")
                by.set_label(now["by"])
                by.set_visible(bool(now["by"]))
            keys.show(now)
            line.follow()
        fresh()
        self.refreshers.append(fresh)
        cover = self.cover(62, 14)
        show = Gtk.GestureClick()
        show.connect("released", lambda g, *_: (g.set_state(Gtk.EventSequenceState.CLAIMED), radio.show(), self.fold()))
        cover.add_controller(show)
        head = box(cover, box(title, by, vertical=True, spacing=2, hexpand=True, valign=Gtk.Align.CENTER), self.wave(), spacing=14)
        w = box(head, line, keys, vertical=True, spacing=6, css=("nowplaying", "isl-music"))
        w.exact = 372
        return w

    def recording(self) -> None:
        r = self.shell.recorder
        if not r.now:
            return self.end("record")

        def clock(css="tnum"):
            t = label(r.time, ("tnum", css))
            self.refreshers.append(lambda: t.set_label(r.time))
            return t

        def large():
            from ..core import recording
            return box(Dot(RED, True, 14), box(words("Recording the screen", "isl-strong"), clock("isl-faint"), vertical=True, hexpand=True, valign=Gtk.Align.CENTER),
                       button(label="Stop", click=lambda: (recording.stop(), self.fold()), css=("small", "isl-stop")), spacing=14, css=("isl-line",))
        self.begin(Act("record", 40, lambda: (Dot(RED, True), clock("isl-red")), lambda: Dot(RED, True, 11), large))
        self.soon()
        return None

    def timer(self) -> None:
        """The focus timer of a workspace."""
        t = self.shell.spaces.now["timer"] if self.shell.spaces else None
        if not t:
            return self.end("timer")
        keeper = self.shell.spaces
        if t["until"] != self.timer_of:
            self.acts.pop("timer", None)
            self.timer_of = t["until"]

        def ring(size=20):
            w = Ring(AMBER if t["kind"] == "focus" else GREEN, size, 2.6 if size < 30 else 4)

            def fresh():
                if now := keeper.now["timer"]:
                    w.show(max(0.0, min(1.0, (now["until"] - time.time()) / (now["minutes"] * 60))))
            fresh()
            self.refreshers.append(fresh)
            return w

        def left(css):
            w = label("", ("tnum", css))

            def fresh():
                w.set_label(f"{keeper.left()} min")
            fresh()
            self.refreshers.append(fresh)
            return w

        def large():
            space = keeper.store.get(t["space"])
            return box(ring(38), box(words("Focus" if t["kind"] == "focus" else "Break", "isl-strong"), words(space.name if space else "", "isl-faint"), vertical=True, hexpand=True, valign=Gtk.Align.CENTER),
                       left("isl-title"), button(label="End", click=lambda: (keeper.do("space-stop"), self.fold()), css=("small",)), spacing=14, css=("isl-line",))
        self.begin(Act("timer", 30, lambda: (ring(), left("isl-strong")), lambda: ring(20), large))
        self.soon()
        return None

    def updating(self) -> None:
        u = self.shell.updates
        if not u.now["installing"]:
            return self.end("update")

        def ring(size=20):
            w = Ring(GREEN, size, 2.6 if size < 30 else 4)
            fresh = lambda: w.show(-1 if u.percent is None else u.percent / 100)       # noqa: E731
            fresh()
            self.refreshers.append(fresh)
            return w

        def far(css):
            w = label("", ("tnum", css))
            fresh = lambda: w.set_label("" if u.percent is None else f"{u.percent} %")         # noqa: E731
            fresh()
            self.refreshers.append(fresh)
            return w
        self.begin(Act("update", 20, lambda: (ring(), far("isl-strong")), ring, lambda: box(ring(38), box(words("Installing the update", "isl-strong"), words(f"Ashref OS {u.now['available']}", "isl-faint"),
                   vertical=True, hexpand=True, valign=Gtk.Align.CENTER), far("isl-title"), spacing=14, css=("isl-line",))))
        self.soon()
        return None

    # -- short news
    def power(self) -> None:
        b = self.shell.status.battery
        now = b["charging"] if b else None
        if self.charging is not None and now is not None and now != self.charging:
            hours, minutes = divmod((b["to_full"] or 0) // 60, 60)
            when = f"Full in {hours} h {minutes:02d} min" if hours else f"Full in {minutes} min" if minutes > 1 else "Connected to power"
            self.tell(b["icon"], f"{b['percent']} %", when if now else "On battery", "green" if now else "")
        self.charging = now

    def watched(self, tell: bool = True) -> None:
        """Somebody begins to use the camera or the microphone. The bar shows it for as long as it lasts."""
        now = {(what, name) for what, apps in self.shell.privacy.now.items() for name in apps.values()}
        for what, name in sorted(now - self.seen_use) if tell else ():
            self.tell("camera-web-symbolic" if what == "camera" else "audio-input-microphone-symbolic", name, f"uses the {what}", "green" if what == "camera" else "amber")
        self.seen_use = now

    # -- what programs say goes on (org.ashrefos.Shell, Activity)
    def activity(self, sender: str, ident: str, app: str, title: str, text: str, part: float) -> bool:
        """A program tells how far something is; `part` from 0 to 1, or below 0 when nobody knows. False when there are too many."""
        name = f"{sender}/{ident[:60]}"
        if name not in self.acts and sum(k.startswith("/") or "/" in k for k in self.acts) >= 6:
            return False
        said = self.others[name][1] if name in self.others else {}
        said.update(app=app[:120], title=title[:80], text=text[:120], part=part if part == part else -1)
        if name not in self.others:
            watch = Gio.bus_watch_name(Gio.BusType.SESSION, sender, Gio.BusNameWatcherFlags.NONE, None, lambda *_: self.activity_over(sender, ident)) if sender else 0
            self.others[name] = watch, said

            def icon(size):
                return Picture(gicon=ui.icon_for(said["app"]), pixel_size=size)

            def ring(size=20):
                w = Ring(GREEN, size, 2.6 if size < 30 else 4)
                fresh = lambda: w.show(said["part"])                          # noqa: E731
                fresh()
                self.refreshers.append(fresh)
                return w

            def line(what, css, wide=26):
                w = words("", css, wide)
                fresh = lambda: (w.set_label(said[what]), w.set_visible(bool(said[what])))    # noqa: E731
                fresh()
                self.refreshers.append(fresh)
                return w
            self.begin(Act(name, 15, lambda: (icon(22), ring()), ring, lambda: box(icon(38), box(line("title", "isl-strong"), line("text", "isl-faint", 30), vertical=True, hexpand=True,
                       valign=Gtk.Align.CENTER), ring(34), spacing=14, css=("isl-line",))))
        self.soon()
        return True

    def activity_over(self, sender: str, ident: str) -> None:
        name = f"{sender}/{ident[:60]}"
        if entry := self.others.pop(name, None):
            if entry[0]:
                Gio.bus_unwatch_name(entry[0])
            self.end(name)

    # -- the hand
    def hover(self, on: bool) -> None:
        self.over = on
        if self.closing:
            GLib.source_remove(self.closing)
            self.closing = 0
        if self.key is None:
            return
        if self.key[0] == "note":
            note = self.cards.get(self.key[1])
            if note:
                self.stop(note.id) if on else self.time(note)
        elif self.key[0] in ("small", "bead"):
            self.blob.lean.goal = float(on and self.key[0] == "small")
            self.blob.go()
        if on:
            self.soon()
        else:
            self.closing = GLib.timeout_add(550, self.left)

    def left(self) -> bool:
        self.closing, self.opened = 0, ""
        self.render()
        return False

    def fold(self) -> None:
        self.opened = ""
        self.soon()

    def clicked(self, g, _n, x, _y) -> None:
        if self.key is None or abs(self.blob.pull.goal) > 4:
            return
        if self.key[0] in ("small", "bead"):             # a message has a gesture of its own
            right = (WIDE + self.blob.drop.rest[0]) / 2
            self.opened = self.second if self.second and x > right else self.key[1]
            self.render()
        elif self.key[0] == "brief" and self.song and self.key[1] == self.song[0]:
            self.opened = "music"
            self.brief_over()

    def dragged(self, g, _dx, dy) -> None:
        if abs(dy) > 9:
            g.set_state(Gtk.EventSequenceState.CLAIMED)          # what is under the finger isn't pressed then
        self.blob.pull.goal = max(-60.0, min(10.0, dy * (0.8 if dy < 0 else 0.25)))
        self.blob.go()

    def let_go(self, _g, _dx, dy) -> None:
        if dy < -22:
            self.push_away()
        GLib.idle_add(self.back)

    def back(self) -> bool:
        self.blob.pull.goal = 0.0
        self.blob.go()
        return False

    def wheel(self, _c, _dx, dy) -> bool:
        if dy < 0 and self.key and self.key[0] in ("note", "large", "brief"):
            self.push_away()
            return True
        return False

    def push_away(self) -> None:
        """Up with it: a message is put into the list, an open one folds."""
        if self.key is None:
            return
        if self.key[0] == "note" and (note := self.cards.get(self.key[1])):
            self.shell.notifications.expire(note)
        elif self.key[0] == "brief":
            self.brief_over()
        elif self.key[0] == "large":
            self.fold()
