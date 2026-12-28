"""Covers of music, wherever they are shown: loaded by a thread, laid out as a row of cards to leaf through, turned as a record, and their
colours as a light behind everything."""
from __future__ import annotations

import colorsys
import math
import time
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from . import motion, tunes
from .ui import Gdk, GLib, Gtk

from gi.repository import GdkPixbuf, Graphene, Gsk  # noqa: E402

MOST = 60                                                  # covers held in memory, 512 x 512 each: 1 MB
_held: OrderedDict[tuple, tuple] = OrderedDict()
_asked: dict[tuple, list] = {}
_hands: ThreadPoolExecutor | None = None


def rgba(c, alpha: float = 1.0) -> Gdk.RGBA:
    out = Gdk.RGBA()
    out.red, out.green, out.blue, out.alpha = c[0] / 255, c[1] / 255, c[2] / 255, alpha
    return out


def own_colours(name: str) -> list[tuple[int, int, int]]:
    """For what has no cover: always the same ones for the same name."""
    hue = zlib.crc32(name.encode()) % 360 / 360
    return [tuple(int(v * 255) for v in colorsys.hls_to_rgb((hue + d) % 1, light, 0.46)) for d, light in ((0, 0.46), (0.09, 0.34), (0.55, 0.40), (0.92, 0.24))]


def get(path: str, dots: int, ready=None):
    """(texture, colours) of a cover, or None; then `ready(texture, colours)` is called once it is there, and not at all when it can't be read."""
    global _hands
    key = path, dots
    if not path:
        return None
    if key in _held:
        _held.move_to_end(key)
        return _held[key]
    if ready:
        waiting = _asked.setdefault(key, [])
        waiting.append(ready)
        if len(waiting) == 1:
            _hands = _hands or ThreadPoolExecutor(max_workers=2)
            _hands.submit(_load, key)
    return None


def _load(key):
    path, dots = key
    try:
        p = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, dots, dots, False if _square(path) else True)
        small = p.scale_simple(28, 28, GdkPixbuf.InterpType.BILINEAR)
        found = Gdk.Texture.new_for_pixbuf(p), tunes.colours(small.get_pixels(), small.get_rowstride(), 28, 28, small.get_n_channels())
    except (GLib.Error, TypeError, ValueError):
        found = None

    def there():
        waiting = _asked.pop(key, [])
        if found:
            _held[key] = found
            while len(_held) > MOST:
                _held.popitem(last=False)
            for ready in waiting:
                ready(*found)
        return False
    GLib.idle_add(there)


def _square(path: str) -> bool:
    _f, w, h = GdkPixbuf.Pixbuf.get_file_info(path)
    return bool(w and h) and abs(w - h) <= 0.04 * max(w, h)


def rect(x, y, w, h) -> Graphene.Rect:
    return Graphene.Rect().init(x, y, w, h)


def rounded(r: Graphene.Rect, corner: float) -> Gsk.RoundedRect:
    out = Gsk.RoundedRect()
    out.init_from_rect(r, corner)
    return out


def stop(offset: float, color: Gdk.RGBA) -> Gsk.ColorStop:
    s = Gsk.ColorStop()
    s.offset, s.color = offset, color
    return s


def fitted(texture, w: float, h: float) -> Graphene.Rect:
    """The picture so large that it fills the place; what is too much is cut off at both sides alike."""
    tw, th = texture.get_width(), texture.get_height()
    k = max(w / tw, h / th)
    return rect((w - tw * k) / 2, (h - th * k) / 2, tw * k, th * k)


class Aura(Gtk.Widget):
    """The colours of a cover as a soft light that fills the place. One passes into the next."""
    def __init__(self, deep: float = 0.62, corner: float = 0, **props):
        super().__init__(hexpand=True, vexpand=True, can_target=False, **props)
        self.deep, self.corner, self.now, self.old, self.mix = deep, corner, own_colours("Ashref"), None, 1.0
        self.glide = motion.Glide(self, self._mixed, 1.0)

    def _mixed(self, v: float):
        self.mix = v
        self.queue_draw()

    def show(self, colours, length: float = 700):
        if colours and list(colours) != self.now:
            self.old, self.now = self._between(), list(colours)
            self.glide.stop()
            self.glide.at = self.mix = 0.0
            self.glide.to(1.0, length, motion.ease_in_out)

    def _between(self):
        if self.old is None or self.mix >= 1:
            return self.now
        return [tuple(a + (b - a) * self.mix for a, b in zip(o, n)) for o, n in zip(self.old, self.now)]

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        if w <= 0 or h <= 0:
            return
        c, d = self._between(), 1 - self.deep
        dark = lambda v, k=1.0: tuple(x * d * k for x in v)                                   # noqa: E731
        whole = rect(0, 0, w, h)
        snapshot.push_rounded_clip(rounded(whole, self.corner))
        snapshot.append_color(rgba(dark(c[-1], 0.55)), whole)
        for (x, y, r), color, k in zip(((0.12, 0.10, 0.95), (0.92, 0.22, 0.85), (0.70, 1.05, 0.95)), c, (1.35, 1.1, 1.0)):
            center = Graphene.Point().init(w * x, h * y)
            snapshot.append_radial_gradient(whole, center, w * r, h * r * 1.15, 0.0, 1.0,
                                            [stop(0, rgba(tuple(min(255, v) for v in dark(color, k)), 0.92)), stop(1, rgba(dark(color, k), 0.0))])
        snapshot.pop()


class Flow(Gtk.Widget):
    """Cards one behind the other, the chosen one in front. `picked(n)` when another one has come to the front, `pressed(n)` when that one is pressed."""
    __gtype_name__ = "AshrefFlow"
    SEEN = 4                                               # cards at each side

    def __init__(self, picked, pressed, settings=None):
        super().__init__(hexpand=True, vexpand=True, focusable=True, css_classes=["flow", "own-wheel"], overflow=Gtk.Overflow.HIDDEN)
        self.items: list[tuple[str, str]] = []             # (cover, name)
        self.picked, self.pressed, self.settings = picked, pressed, settings
        self.at, self.goal, self.turned, self.from_ = 0.0, 0, 0.0, 0.0
        self.glide = motion.Glide(self, self._moved)
        click = Gtk.GestureClick()
        click.connect("released", self._click)
        self.add_controller(click)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda *_: (self.glide.stop(), setattr(self, "from_", self.at)))
        drag.connect("drag-update", self._drag)
        drag.connect("drag-end", self._let_go)
        self.add_controller(drag)
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        wheel.connect("scroll", self._wheel)
        self.add_controller(wheel)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", lambda _c, key, *_: self.turn(key))
        self.add_controller(keys)
        self.speed, self.then = 0.0, (0.0, 0.0)

    def fill(self, items: list[tuple[str, str]], at: int = 0):
        self.items = items
        self.glide.stop()
        self.goal = max(0, min(at, len(items) - 1))
        self.at = self.glide.at = float(self.goal)
        self.queue_draw()

    def go(self, n: int, tell: bool = True):
        n = max(0, min(n, len(self.items) - 1))
        if not self.items:
            return
        far = abs(n - self.at)
        changed, self.goal = n != self.goal, n
        self.glide.at = self.at
        self.glide.to(float(n), motion.ms(self.settings, min(720, 420 + 60 * far)) if self.settings and motion.on(self.settings, "pages") else 1)
        if changed and tell:
            self.picked(n)

    def _moved(self, v: float):
        self.at = v
        self.queue_draw()

    # -- sizes
    def do_measure(self, orientation, _for):
        return (260, 720, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (200, 380, -1, -1)

    def side(self) -> float:
        return max(120.0, min(self.get_height() * 0.80, self.get_width() * 0.40, 460.0))

    def place(self, d: float) -> tuple[float, float, float]:
        """Middle, scale and angle of a card that is `d` cards away from the front."""
        s, near, far = self.side(), max(-1.0, min(1.0, d)), max(0.0, abs(d) - 1)
        x = self.get_width() / 2 + s * (near * 0.80 + math.copysign(1 - 0.86 ** (far * 1.25), d) * 2.35)
        return x, 1 - 0.24 * abs(near) - 0.05 * far, -34 * near

    def under(self, x: float) -> int | None:
        found = None
        for i in sorted(self._seen(), key=lambda i: abs(i - self.at)):
            cx, k, a = self.place(i - self.at)
            if abs(x - cx) <= self.side() * k * (0.5 if abs(i - self.at) < 0.5 else 0.42):
                found = i
                break
        return found

    def _seen(self):
        return range(max(0, math.floor(self.at) - self.SEEN), min(len(self.items), math.ceil(self.at) + self.SEEN + 1))

    # -- hands
    def _click(self, g, _n, x, _y):
        self.grab_focus()
        if abs(self.turned) > 6 or (n := self.under(x)) is None:
            self.turned = 0.0
            return
        self.pressed(n) if n == self.goal and abs(self.at - n) < 0.3 else self.go(n)

    def _drag(self, _g, dx, _dy):
        now = time.monotonic()
        t, last = self.then
        if now - t > 0.008:
            self.speed = 0.6 * self.speed + 0.4 * (dx - last) / (now - t) if now - t < 0.1 else 0.0
            self.then = now, dx
        self.turned = dx
        at = self.from_ - dx / (self.side() * 0.62)
        top = len(self.items) - 1
        self.at = at / 3 if at < 0 else top + (at - top) / 3 if at > top else at        # a little beyond the end, and back
        self.queue_draw()

    def _let_go(self, *_):
        if abs(self.turned) > 6:
            self.go(round(self.at - self.speed * 0.16 / (self.side() * 0.62)))
        self.speed, self.then = 0.0, (0.0, 0.0)
        GLib.idle_add(lambda: setattr(self, "turned", 0.0))

    def _wheel(self, c, dx, dy):
        by = dx or dy
        if c.get_unit() == Gdk.ScrollUnit.SURFACE:         # a touchpad: in small steps
            by /= 60
        self.from_ = getattr(self, "rest", 0.0) + by
        steps = int(self.from_)
        self.rest = self.from_ - steps
        if steps:
            self.go(self.goal + steps)
        return True

    def turn(self, key) -> bool:
        """What the keys do with the covers."""
        if key in (Gdk.KEY_Left, Gdk.KEY_Right):
            self.go(self.goal + (1 if key == Gdk.KEY_Right else -1))
        elif key in (Gdk.KEY_Home, Gdk.KEY_End):
            self.go(0 if key == Gdk.KEY_Home else len(self.items) - 1)
        elif key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.pressed(self.goal)
        else:
            return False
        return True

    # -- pictures
    def do_snapshot(self, snapshot):
        s, h = self.side(), self.get_height()
        for i in sorted(self._seen(), key=lambda i: -abs(i - self.at)):
            d = i - self.at
            x, k, angle = self.place(d)
            seen = max(0.0, min(1.0, self.SEEN + 0.6 - abs(d)))
            if seen <= 0 or x + s < 0 or x - s > self.get_width():
                continue
            snapshot.save()
            snapshot.translate(Graphene.Point().init(x, h / 2))
            snapshot.perspective(s * 3.4)
            snapshot.rotate_3d(angle, Graphene.Vec3().init(0, 1, 0))
            snapshot.scale(k, k)
            snapshot.translate(Graphene.Point().init(-s / 2, -s / 2))
            if seen < 1:
                snapshot.push_opacity(seen)
            self.card(snapshot, i, s, min(1.0, abs(d)))
            if seen < 1:
                snapshot.pop()
            snapshot.restore()

    def card(self, snapshot, i: int, s: float, away: float):
        """A pane of glass with the cover let into it."""
        cover, name = self.items[i]
        pane, rim, corner = rect(0, 0, s, s), max(7.0, s * 0.030), s * 0.085
        outer = rounded(pane, corner)
        snapshot.append_outset_shadow(outer, rgba((0, 0, 0), 0.34), 0, s * 0.045, 0, s * 0.10)
        snapshot.push_rounded_clip(outer)
        snapshot.append_linear_gradient(pane, Graphene.Point().init(0, 0), Graphene.Point().init(s, s),
                                        [stop(0, rgba((255, 255, 255), 0.42)), stop(0.45, rgba((255, 255, 255), 0.14)), stop(1, rgba((255, 255, 255), 0.30))])
        snapshot.pop()
        r = rect(rim, rim, s - 2 * rim, s - 2 * rim)
        inner = rounded(r, corner - rim * 0.8)
        snapshot.push_rounded_clip(inner)
        draw_cover(self, snapshot, cover, name, rim, rim, s - 2 * rim, 512)
        if away:
            snapshot.append_color(rgba((0, 0, 0), 0.30 * away), r)
        snapshot.pop()
        white = rgba((255, 255, 255), 0.55)
        snapshot.append_border(outer, [1.2] * 4, [white, rgba((255, 255, 255), 0.22), rgba((255, 255, 255), 0.30), rgba((255, 255, 255), 0.22)])


def draw_cover(widget, snapshot, cover: str, name: str, x: float, y: float, size: float, dots: int, high: float | None = None):
    """A cover in its place, or a sheet in the colours of its name with a note on it."""
    high = high or size
    snapshot.save()
    snapshot.translate(Graphene.Point().init(x, y))
    if found := get(cover, dots, lambda *_: widget.queue_draw()):
        snapshot.append_scaled_texture(found[0], Gsk.ScalingFilter.TRILINEAR, fitted(found[0], size, high))
    else:
        c = own_colours(name)
        snapshot.append_linear_gradient(rect(0, 0, size, high), Graphene.Point().init(0, 0), Graphene.Point().init(size, high), [stop(0, rgba(c[0])), stop(1, rgba(c[3]))])
        note, k = _note(widget), min(size, high) * 0.34
        snapshot.translate(Graphene.Point().init((size - k) / 2, (high - k) / 2))
        note.snapshot_symbolic(snapshot, k, k, [rgba((255, 255, 255), 0.80)])
    snapshot.restore()


def _note(widget):
    theme = Gtk.IconTheme.get_for_display(widget.get_display())
    return theme.lookup_icon("audio-x-generic-symbolic", None, 64, 1, Gtk.TextDirection.NONE, Gtk.IconLookupFlags.FORCE_SYMBOLIC)


class Cover(Gtk.Widget):
    """One cover with round corners, or as a record that turns while it plays. A new one passes over the old."""
    def __init__(self, corner: float = 12, disc: bool = False, dots: int = 512, **props):
        super().__init__(overflow=Gtk.Overflow.VISIBLE, **props)
        self.corner, self.disc, self.dots = corner, disc, dots
        self.what, self.old, self.mix, self.turn, self.runs, self.tick, self.last = ("", "Ashref"), None, 1.0, 0.0, False, 0, 0.0
        self.glide = motion.Glide(self, self._mixed, 1.0)
        self.connect("map", lambda *_: self.spin(self.runs))
        self.connect("unmap", lambda *_: self._rest())

    def _mixed(self, v):
        self.mix = v
        self.queue_draw()

    def show(self, cover: str, name: str):
        if (cover, name) == self.what:
            return
        self.old, self.what = self.what, (cover, name)
        self.glide.stop()
        self.glide.at = self.mix = 0.0
        self.glide.to(1.0, 420)

    def spin(self, on: bool):
        """A record turns round once in eight seconds; thirty pictures a second are plenty for it."""
        self.runs = on
        if on and self.disc and self.get_mapped() and not self.tick:
            self.last = time.monotonic()
            self.tick = GLib.timeout_add(33, self._turn)
        elif not on:
            self._rest()

    def _rest(self):
        if self.tick:
            GLib.source_remove(self.tick)
            self.tick = 0

    def _turn(self):
        now = time.monotonic()
        self.turn = (self.turn + (now - self.last) * 45) % 360
        self.last = now
        self.queue_draw()
        return True

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        if self.disc:
            return self._record(snapshot, w, h)
        snapshot.push_rounded_clip(rounded(rect(0, 0, w, h), self.corner))
        for what, seen in ((self.old, 1.0), (self.what, self.mix)):
            if what is None or (what is self.old and self.mix >= 1):
                continue
            if seen < 1:
                snapshot.push_opacity(seen)
            draw_cover(self, snapshot, *what, 0, 0, w, self.dots, h)
            if seen < 1:
                snapshot.pop()
        snapshot.pop()

    def _record(self, snapshot, w, h):
        d = min(w, h)
        snapshot.translate(Graphene.Point().init(w / 2, h / 2))
        whole = rounded(rect(-d / 2, -d / 2, d, d), d / 2)
        snapshot.append_outset_shadow(whole, rgba((0, 0, 0), 0.40), 0, d * 0.03, 0, d * 0.07)
        snapshot.push_rounded_clip(whole)
        snapshot.append_color(rgba((14, 14, 17)), rect(-d / 2, -d / 2, d, d))
        for n in range(5):                                 # the grooves
            r = d * (0.47 - 0.045 * n)
            snapshot.append_border(rounded(rect(-r, -r, 2 * r, 2 * r), r), [0.8] * 4, [rgba((255, 255, 255), 0.07)] * 4)
        shine = [stop(0, rgba((255, 255, 255), 0.0)), stop(0.10, rgba((255, 255, 255), 0.13)), stop(0.20, rgba((255, 255, 255), 0.0)), stop(0.5, rgba((255, 255, 255), 0.0)),
                 stop(0.60, rgba((255, 255, 255), 0.10)), stop(0.70, rgba((255, 255, 255), 0.0)), stop(1, rgba((255, 255, 255), 0.0))]
        snapshot.append_conic_gradient(rect(-d / 2, -d / 2, d, d), Graphene.Point().init(0, 0), 20, shine)
        snapshot.pop()
        snapshot.save()
        snapshot.rotate(self.turn)
        i = d * 0.56
        snapshot.push_rounded_clip(rounded(rect(-i / 2, -i / 2, i, i), i / 2))
        draw_cover(self, snapshot, *self.what, -i / 2, -i / 2, i, self.dots)
        snapshot.pop()
        snapshot.restore()
        hole = d * 0.055
        snapshot.push_rounded_clip(rounded(rect(-hole / 2, -hole / 2, hole, hole), hole / 2))
        snapshot.append_color(rgba((10, 10, 12)), rect(-hole / 2, -hole / 2, hole, hole))
        snapshot.pop()


class Wave(Gtk.Widget):
    """Four small bars that move while something plays, twelve times a second."""
    def __init__(self, **props):
        super().__init__(css_classes=["wave"], valign=Gtk.Align.CENTER, can_target=False, **props)
        self.runs, self.tick = False, 0
        self.connect("map", lambda *_: self.run(self.runs))
        self.connect("unmap", lambda *_: self._stop())

    def do_measure(self, orientation, _for):
        return (18, 18, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (16, 16, -1, -1)

    def run(self, on: bool):
        self.runs = on
        if on and self.get_mapped() and not self.tick:
            self.tick = GLib.timeout_add(80, lambda: self.queue_draw() or True)
        elif not on:
            self._stop()
        self.queue_draw()

    def _stop(self):
        if self.tick:
            GLib.source_remove(self.tick)
            self.tick = 0

    def do_snapshot(self, snapshot):
        w, h, t, color = self.get_width(), self.get_height(), time.monotonic(), self.get_color()
        for n in range(4):
            high = h * (0.30 + 0.62 * abs(math.sin(t * (4.1 + n * 1.3) + n * 1.7))) if self.runs else 3.0
            r = rect(n * w / 4 + 0.6, (h - high) / 2, w / 4 - 1.6, high)
            snapshot.push_rounded_clip(rounded(r, 1.5))
            snapshot.append_color(color, r)
            snapshot.pop()
