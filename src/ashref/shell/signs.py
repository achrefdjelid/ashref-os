"""The small signs at the right end of the bar: Bluetooth, network, sound and battery.

They are drawn here and not taken from an icon theme. Its battery knows four levels, and "full" began at 60 %; its signs are heavy, and each has
another size. These are one family: thin lines of one width, what is not reached stays faintly there, and the battery is filled as far as it is."""
from __future__ import annotations

from ..core import picture
from ..core.ui import Gdk, Graphene, Gsk, Gtk

GRID = 16.0                                                # the drawings below stand on a field of 16 x 16
LINE = 1.45
FAINT = 0.30
LOW = 20                                                   # percent
BLUETOOTH = "M 4.5 5 L 11.3 10.9 L 8 13.9 L 8 2.1 L 11.3 5.1 L 4.5 11"
DOT = "M 8 11.2 A 1.35 1.35 0 1 1 7.99 11.2 Z"
ARCS = ("M 5.45 9.45 A 4 4 0 0 1 10.55 9.45", "M 3.25 6.95 A 7.3 7.3 0 0 1 12.75 6.95", "M 1.05 4.45 A 10.6 10.6 0 0 1 14.95 4.45")
SPEAKER = "M 1.7 6.3 L 4 6.3 L 7.2 3.5 L 7.2 12.5 L 4 9.7 L 1.7 9.7 Z"
WAVES = ("M 9.9 6 A 3.1 3.1 0 0 1 9.9 10", "M 12.1 3.9 A 6 6 0 0 1 12.1 12.1")
CROSS = "M 10.4 6 L 14.4 10 M 14.4 6 L 10.4 10"
WIRED = "M 2.6 3 L 13.4 3 L 13.4 10 L 2.6 10 Z M 8 10 L 8 13.2 M 4.8 13.2 L 11.2 13.2"
SLASH = "M 2.6 2.2 L 13.4 13.4"
BOLT = "M 4.1 2.2 L 0.8 8.7 L 3.2 8.7 L 2.5 13.8 L 6 7 L 3.6 7 Z"
CELL, KNOB, GAP, BODY = 21.0, 1.7, 1.2, 11.0               # the battery: length of the case, its contact, the way between them, height


def arcs(strength: int) -> int:
    """How many of the three arcs are lit at this strength in percent."""
    return 0 if strength < 20 else 1 if strength < 45 else 2 if strength < 70 else 3


def waves(volume: int) -> int:
    return 0 if volume <= 0 else 1 if volume < 50 else 2


def filled(percent: int, room: float) -> float:
    """How far the battery is filled: exactly as far as it is, and a sliver as long as anything is left."""
    p = max(0, min(100, percent))
    return 0.0 if p == 0 else max(1.5, room * p / 100)


def tint(fg: Gdk.RGBA, percent: int, charging: bool) -> Gdk.RGBA:
    """The colour of what is in the battery: green while it charges, red when little is left, else that of the words."""
    light = fg.red + fg.green + fg.blue > 1.5              # light words, so the ground is dark
    c = Gdk.RGBA()
    if charging:
        c.parse("#4cd58a" if light else "#14854a")
    elif percent <= LOW:
        c.parse("#ff6b62" if light else "#c8281e")
    else:
        return fg
    return c


class Sign(Gtk.Widget):
    """`kind` is bluetooth, wifi, connecting, offline, wired, sound or battery; `level` percent; `more` muted for the sound, charging for the battery."""
    __gtype_name__ = "AshrefSign"

    def __init__(self, kind: str, level: int = 0, more: bool = False, size: int = 15, **props):
        super().__init__(css_name="sign", valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, accessible_role=Gtk.AccessibleRole.IMG, **props)
        self.kind, self.level, self.more, self.size = kind, level, more, size
        self.laid, self.sharp = None, 0.0
        picture._pictures.add(self)                        # drawn again when it came to lie between two dots (see picture.watch)

    def wide(self) -> float:
        if self.kind != "battery":
            return self.size
        return (CELL + GAP + KNOB + (7.6 if self.more else 0)) * self.size / GRID

    def do_measure(self, orientation, _for_size):
        n = round(self.wide() + 0.49) if orientation == Gtk.Orientation.HORIZONTAL else self.size
        return n, n, -1, -1

    def scale(self) -> float:
        native = self.get_native()
        display, surface = getattr(native, "monitor", None), native.get_surface() if native else None
        return display.get_scale() if display is not None else surface.get_scale() if surface else 1.0

    def lay(self) -> tuple[float, float]:
        native = self.get_native()
        ok, at = self.compute_point(native, Graphene.Point().init(0, 0)) if native else (False, None)
        return (picture.off(at.x, self.sharp), picture.off(at.y, self.sharp)) if ok else (0.0, 0.0)

    def moved(self) -> bool:
        return bool(self.laid and self.sharp) and any(abs(a - b) * self.sharp > 0.02 for a, b in zip(self.laid, self.lay()))

    def do_snapshot(self, snapshot) -> None:
        self.sharp = self.scale()
        self.laid = self.lay()
        if native := self.get_native():
            picture.watch(native)
        fg = self.get_color()
        faint = fg.copy()
        faint.alpha = fg.alpha * FAINT
        line = Gsk.Stroke.new(LINE)
        line.set_line_cap(Gsk.LineCap.ROUND)
        line.set_line_join(Gsk.LineJoin.ROUND)

        def stroke(path, color=fg):
            snapshot.append_stroke(Gsk.Path.parse(path), line, color)

        def fill(path, color=fg):
            snapshot.append_fill(Gsk.Path.parse(path), Gsk.FillRule.WINDING, color)
        snapshot.save()
        snapshot.translate(Graphene.Point().init(*self.laid))
        k = self.size / GRID
        if self.kind == "battery":
            self.battery(snapshot, fg, k)
            snapshot.translate(Graphene.Point().init((CELL + GAP + KNOB + 1.6) * k, 0))
        snapshot.scale(k, k)
        if self.kind == "battery":
            if self.more:
                fill(BOLT)
        elif self.kind == "bluetooth":
            stroke(BLUETOOTH)
        elif self.kind in ("wifi", "connecting", "offline"):
            lit = arcs(self.level) if self.kind == "wifi" else 0
            for n, path in enumerate(ARCS):
                stroke(path, fg if n < lit else faint)
            fill(DOT, faint if self.kind == "offline" else fg)
            if self.kind == "offline":
                stroke(SLASH)
        elif self.kind == "wired":
            stroke(WIRED)
        elif self.kind == "sound":
            fill(SPEAKER)
            thin = Gsk.Stroke.new(1.0)
            thin.set_line_join(Gsk.LineJoin.ROUND)
            snapshot.append_stroke(Gsk.Path.parse(SPEAKER), thin, fg)      # soft corners
            if self.more:
                stroke(CROSS)
            else:
                for n, path in enumerate(WAVES):
                    stroke(path, fg if n < waves(self.level) else faint)
        snapshot.restore()

    def battery(self, snapshot, fg, k: float) -> None:
        """The case on whole dots of the display, so that its edges are sharp, and in it as much as there is."""
        def dots(v):
            return max(1, round(v * self.sharp)) / self.sharp

        def rect(x, y, w, h, r):
            s = Gsk.RoundedRect()
            s.init_from_rect(Graphene.Rect().init(x, y, w, h), r)
            return s
        line, long, high = dots(1.25 * k), dots(CELL * k), dots(BODY * k)
        top = dots((self.size - high) / 2)
        case = fg.copy()
        case.alpha = fg.alpha * 0.62
        snapshot.append_border(rect(0, top, long, high, 3.4 * k), [line] * 4, [case] * 4)
        gap = line + dots(1.2 * k)
        room = long - 2 * gap
        part = filled(self.level, room)
        if part:
            inner = rect(gap, top + gap, room, high - 2 * gap, 1.7 * k)
            snapshot.push_rounded_clip(inner)
            snapshot.append_color(tint(fg, self.level, self.more), Graphene.Rect().init(gap, top + gap, part, high - 2 * gap))
            snapshot.pop()
        knob = dots(4.4 * k)
        snapshot.push_rounded_clip(rect(long + dots(GAP * k) - dots(0.4 * k), top + (high - knob) / 2, dots(KNOB * k), knob, 0.9 * k))
        snapshot.append_color(case, Graphene.Rect().init(long, top, 6 * k, high))
        snapshot.pop()
