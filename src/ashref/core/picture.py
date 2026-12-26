"""Pictures of applications, drawn dot for dot.

The icon themes hold finished pictures in a few sizes (tools/icon_sizes.py). A display at 150 % asks for others: the graphics card then made a
larger one smaller, or GTK drew for 200 % and had that reduced, and every icon was a little soft beside the same one on a web page. Here the
picture is made from the drawing itself for the very number of dots it covers, once, by a thread, and kept on the disk. Until it is there the
one of the theme is shown."""
from __future__ import annotations

import hashlib
import os
import time
import weakref
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import paths, ui
from .ui import Gdk, Gio, GLib, Gtk

from gi.repository import GdkPixbuf, Graphene  # noqa: E402

FOLDER = paths.CACHE / "pictures"
MOST = 400                                                 # held in memory; a picture of 88 dots takes 30 KB
_held: OrderedDict[str, Gdk.Texture] = OrderedDict()
_asked: dict[str, list] = {}
_known: dict[tuple, str] = {}                              # (icon, dots) -> key: to look in a theme takes 4 ms, and a page has thirty icons
_themes: set = set()
_pictures: weakref.WeakSet = weakref.WeakSet()            # every Picture there is
_watched: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()     # window -> whether a look at its pictures is due
REST = 150                                                 # milliseconds
_hands: ThreadPoolExecutor | None = None                   # two: a page has thirty icons, and the desktop goes on meanwhile


def original(file: str) -> Path:
    """The drawing a finished picture of our themes was made from."""
    p = Path(file)
    if p.suffix == ".png" and len(p.parts) > 3:
        size, _, rest = p.parent.parent.name.partition("x")
        drawing = p.parent.parent.parent / "scalable" / p.parent.name / f"{p.stem}.svg"
        if size.isdigit() and size == rest and drawing.is_file():
            return drawing
    return p


def make(source: Path, dots: int, to: Path) -> None:
    drawn = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(source), dots, dots, True)
    paths.ensure(to.parent)
    part = to.with_name(f".{to.name}.{os.getpid()}")
    drawn.savev(str(part), "png", ["compression"], ["3"])
    os.replace(part, to)


def get(icon: Gio.Icon | None, name: str | None, dots: int, ready=None) -> Gdk.Paintable:
    """The picture in `dots` x `dots`. `ready()` is called when a better one than this can be had by asking again."""
    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    if theme not in _themes:
        _themes.add(theme)
        theme.connect("changed", lambda *_: _known.clear())
    asked = name or (icon.to_string() if icon else None), dots
    if asked[0] and (key := _known.get(asked)) in _held:
        _held.move_to_end(key)
        return _held[key]

    def find(size):
        return theme.lookup_icon(name, None, size, 1, Gtk.TextDirection.NONE, 0) if name else theme.lookup_by_gicon(icon, size, 1, Gtk.TextDirection.NONE, 0)
    usual, large = find(dots), find(512)
    file = large.get_file().get_path() if large.get_file() else None
    if not file or large.is_symbolic():
        return usual
    source = original(file)
    try:
        at = source.stat()
    except OSError:
        return usual
    key = hashlib.sha256(f"{source}|{at.st_mtime_ns}|{at.st_size}|{dots}".encode()).hexdigest()[:24]
    if asked[0]:
        _known[asked] = key
    if key in _held:
        _held.move_to_end(key)
        return _held[key]
    if key in _asked:
        _asked[key].append(ready)
        return usual
    _asked[key] = [ready]
    to = FOLDER / f"{key}.png"

    def work():
        """Read on a thread too: a page full of icons that were read as they were drawn held the desktop for 160 ms."""
        if to.is_file():
            try:
                os.utime(to)                               # in use, see tidy()
                return Gdk.Texture.new_from_filename(str(to))
            except (GLib.Error, OSError):                             # half a picture, after the power went
                to.unlink(missing_ok=True)
        make(source, dots, to)
        return Gdk.Texture.new_from_filename(str(to))

    def done(texture):
        _held[key] = texture
        while len(_held) > MOST:
            _held.popitem(last=False)
        for f in _asked.pop(key, ()):
            if f:
                f()

    def job():
        try:
            texture = work()
        except Exception as e:                             # a drawing nobody can read, a full disk: the theme's picture stays
            ui.log.info("picture of %s: %s", source, e)
            GLib.idle_add(lambda: _asked.pop(key, None) and False)
            return
        GLib.idle_add(lambda: done(texture) and False)
    global _hands
    if _hands is None:
        _hands = ThreadPoolExecutor(2, "pictures")
        _hands.submit(tidy)
    _hands.submit(job)
    return usual


def off(at: float, k: float) -> float:
    """How far something at `at` has to move to begin on a whole dot at the scale `k`."""
    return round(at * k) / k - at


def watch(native) -> None:
    """Look after the pictures of a window. Each is moved a part of a dot, so that it lies on whole ones; but when what holds it moves (a page
    that is scrolled, a desktop that makes room for the dock), GTK shows again what was drawn before, now between two dots, and it stays soft.
    So a moment after the window was drawn those that have come to lie elsewhere are drawn once more."""
    clock = native.get_frame_clock()
    if native in _watched or clock is None:
        return
    _watched[native] = False
    here = weakref.ref(native)

    def look():
        if (window := here()) is not None:
            _watched[window] = False
            for p in list(_pictures):
                if p.get_mapped() and p.get_native() is window and p.moved():
                    p.queue_draw()
        return False

    def painted(_clock):
        window = here()
        if window is not None and not _watched.get(window, True):
            _watched[window] = True
            GLib.timeout_add(REST, look)

    def gone(window):
        clock.disconnect(painting)
        window.disconnect(leaving)
        _watched.pop(window, None)
    painting = clock.connect("after-paint", painted)
    leaving = native.connect("unrealize", gone)


def tidy(days: int = 60) -> None:
    """Pictures nobody has needed for a while: of an icon theme or a scale that was tried once."""
    for p in FOLDER.glob("*.png"):
        try:
            if time.time() - p.stat().st_mtime > days * 86400:
                p.unlink()
        except OSError:
            pass


class Picture(Gtk.Widget):
    """What Gtk.Image is for the icon of an application or a file, but laid onto whole dots and made for as many as it covers."""
    __gtype_name__ = "AshrefPicture"

    def __init__(self, gicon: Gio.Icon | None = None, icon_name: str | None = None, pixel_size: int = 32, **props):
        super().__init__(css_name="image", **props)
        self.icon, self.called, self.size = gicon, icon_name, pixel_size
        self.own, self.shown, self.sharp = None, None, 0.0
        self.laid = None                                   # by how much it was moved onto whole dots when it was drawn
        _pictures.add(self)

    def set_from_gicon(self, gicon) -> None:
        self.icon, self.called, self.own = gicon, None, None
        self.anew()

    def set_from_icon_name(self, name) -> None:
        self.icon, self.called, self.own = None, name, None
        self.anew()

    def set_from_paintable(self, paintable) -> None:
        self.own = paintable
        self.queue_draw()

    def set_pixel_size(self, size: int) -> None:
        self.size = size
        self.anew()
        self.queue_resize()

    def anew(self, *_a) -> None:
        self.shown = None
        self.queue_draw()

    def do_css_changed(self, change) -> None:              # another icon theme arrives this way too
        Gtk.Widget.do_css_changed(self, change)
        self.shown = None

    def do_measure(self, _orientation, _for_size):
        return self.size, self.size, -1, -1

    def lay(self, native, k: float) -> tuple[float, float]:
        """How far the picture has to move from the middle of its place to lie on whole dots."""
        side = max(1, round(self.size * k)) / k
        ok, at = self.compute_point(native, Graphene.Point().init((self.get_width() - side) / 2, (self.get_height() - side) / 2)) if native else (False, None)
        return (off(at.x, k), off(at.y, k)) if ok else (0.0, 0.0)

    def moved(self) -> bool:
        if self.laid is None or not self.sharp:
            return False
        return any(abs(a - b) * self.sharp > 0.02 for a, b in zip(self.laid, self.lay(self.get_native(), self.sharp)))

    def do_snapshot(self, snapshot) -> None:
        w, h, native = self.get_width(), self.get_height(), self.get_native()
        surface = native.get_surface() if native else None
        # The panels know their display. A surface that is shown again says 1 or 2 for its first picture, whatever the display has.
        display = getattr(native, "monitor", None)
        k = display.get_scale() if display is not None else surface.get_scale() if surface else 1.0
        if self.own is not None:
            ratio = self.own.get_intrinsic_aspect_ratio() or 1.0
            side = self.size
            a, b = (side, side / ratio) if ratio >= 1 else (side * ratio, side)
            snapshot.save()
            snapshot.translate(Graphene.Point().init((w - a) / 2, (h - b) / 2))
            self.own.snapshot(snapshot, a, b)
            snapshot.restore()
            return
        if not self.icon and not self.called:
            return
        dots = max(1, round(self.size * k))
        if self.shown is None or k != self.sharp:
            found = get(self.icon, self.called, dots, self.anew)
            if self.shown is None or not isinstance(found, Gtk.IconPaintable):
                self.shown = found                         # else the one for the scale before does until the new one is made
            self.sharp = k
        side = dots / k
        x, y = (w - side) / 2, (h - side) / 2
        self.laid = self.lay(native, k)
        if native:
            watch(native)
        snapshot.save()
        snapshot.translate(Graphene.Point().init(x + self.laid[0], y + self.laid[1]))
        if isinstance(self.shown, Gtk.IconPaintable) and self.shown.is_symbolic():
            self.shown.snapshot_symbolic(snapshot, side, side, [self.get_color()])
        else:
            self.shown.snapshot(snapshot, side, side)
        snapshot.restore()
