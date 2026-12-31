"""The wallpaper, ready in the size of the screen, for the first moment of a session.

The compositor starts a good second before the desktop has read its wallpaper, and until then the plain colour of the template was on the
screen. Here the picture lies as plain dots that src/wayfire/dawn.cpp puts on the screen with the very first frame. The desktop writes it
whenever it shows another wallpaper; ashref.session.prepare makes it when it is missing or belongs to another picture.

The icons, the widgets and the bars are there from the first frame as well. The desktop leaves pictures of them without the time (`keep_parts`,
from ashref.shell.dusk), and before the next session `compose` writes the time of that moment into them."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from . import paths, theme

MOST = 8192                                    # dots on a side, as in dawn.cpp


def file() -> Path:
    return paths.CACHE / "dawn.ppm"


def icons_file() -> Path:
    return paths.CACHE / "dawn-icons.rgba"


def has_icons() -> bool:
    """Whether the icons were on the screen from the start."""
    try:
        with open(icons_file(), "rb") as f:
            return f.read(5) == b"ICONS"
    except OSError:
        return False


def _write(to: Path, head: str, dots, stride: int, wide: int, rows: int) -> None:
    paths.ensure(to.parent)
    part = to.with_name(f".{to.name}.{os.getpid()}")
    try:
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(head.encode())
            if stride == wide:
                f.write(dots[:wide * rows])
            else:
                for y in range(rows):
                    f.write(dots[y * stride:y * stride + wide])
        os.replace(part, to)
    finally:
        part.unlink(missing_ok=True)


def parts_file() -> Path:
    return paths.CACHE / "dawn-parts"


LOOKS = ("appearance.", "bar.", "top.", "side.", "panel.", "a11y.", "desktop.widgets", "motion.")


def sign(settings) -> str:
    """What the bars and widgets look like depends on this. Pictures made under another one are not shown. (The size of the display is asked by the compositor.)"""
    chosen = {k: v for k, v in settings.chosen().items() if k.startswith(LOOKS) and k != "appearance.kept"}
    try:
        version = (paths.SHARE / "VERSION").read_text().strip()
    except OSError:
        version = ""
    return hashlib.sha256(json.dumps([version, chosen], sort_keys=True, default=str).encode()).hexdigest()[:32]


def keep_parts(parts: list[dict]) -> None:
    """Each with "output", "screen" (its size), "at" (x, y, width, height in points), "dots" (width, height) and "data" (RGBA, premultiplied), and
    "for": the surface it stands for, "" for the desktop's own; "sign": only while that is so; "day": only on it; "instead": of the one with that name,
    on another day; "times": [layout, format, upper case, x, y, xalign, colour, scale, font]."""
    good = [p for p in parts if max(p["dots"]) <= MOST and p["output"].replace("-", "").isalnum() and len(p["data"]) == p["dots"][0] * p["dots"][1] * 4]
    head = json.dumps([{k: v for k, v in p.items() if k != "data"} for p in good]).encode() + b"\n"
    paths.ensure(parts_file().parent)
    part = parts_file().with_name(f".dawn-parts.{os.getpid()}")
    try:
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(head)
            for p in good:
                f.write(p["data"])
        os.replace(part, parts_file())
    finally:
        part.unlink(missing_ok=True)


def load_parts() -> list[dict]:
    try:
        with open(parts_file(), "rb") as f:
            parts = json.loads(f.readline())
            for p in parts:
                p["data"] = f.read(p["dots"][0] * p["dots"][1] * 4)
        return [p for p in parts if len(p["data"]) == p["dots"][0] * p["dots"][1] * 4]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def compose(settings, now: float | None = None) -> int:
    """Before a session: the pictures that are still true, with the time in them. Returns how many."""
    if not parts_file().exists():
        return 0
    there, when, today = sign(settings), time.localtime(now), time.strftime("%Y-%m-%d", time.localtime(now))
    parts = [p for p in load_parts() if p.get("sign") in ("", there) and (not p.get("day") or p["day"] == today)]
    named = {p.get("name") for p in parts if p.get("day")}
    parts = [p for p in parts if p.get("day") or p.get("name") not in named]
    parts.sort(key=lambda p: p.get("name") != "icons")
    if not parts:
        icons_file().unlink(missing_ok=True)
        return 0
    to = icons_file()
    part = to.with_name(f".{to.name}.{os.getpid()}")
    try:
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            for p in parts:
                data = bytearray(p["data"])
                for told in p.get("times", ()):
                    write_time(data, p, told, when)
                mark = f"PIECE\n{p['output']} {p['for']}" if p.get("for") else f"ICONS\n{p['output']}"
                f.write(f"{mark} {' '.join(str(round(v * 1000)) for v in (*p['screen'], *p['at']))}\n{p['dots'][0]} {p['dots'][1]}\n255\n".encode())
                f.write(data)
                f.write(b"\n")
        os.replace(part, to)
    finally:
        part.unlink(missing_ok=True)
    return len(parts)


def write_time(data: bytearray, part: dict, told: list, when) -> None:
    """The words as the label would show them: its own layout with another text, drawn into the dots."""
    import cairo
    import gi
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import GLib, Pango, PangoCairo
    raw, form, upper, x, y, xalign, color, k, font = told
    words = time.strftime(form, when)
    raw = json.loads(raw) | {"text": words.upper() if upper else words}
    (wide, high), (left, top) = part["dots"], part["at"][:2]
    layout = Pango.Layout.deserialize(PangoCairo.create_context(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))), GLib.Bytes.new(json.dumps(raw).encode()), Pango.LayoutDeserializeFlags.DEFAULT)
    layout.set_font_description(Pango.FontDescription.from_string(font))
    layout.set_width(-1)
    w, h = layout.get_pixel_size()
    at = (x - w * xalign - left) * k, (y - top) * k
    x0, y0 = max(0, int(at[0]) - 4), max(0, int(at[1]) - 4)
    x1, y1 = min(wide, int(at[0] + w * k) + 5), min(high, int(at[1] + h * k) + 5)
    if x1 <= x0 or y1 <= y0:
        return
    row = (x1 - x0) * 4
    spot = bytearray().join(data[(y * wide + x0) * 4:(y * wide + x0) * 4 + row] for y in range(y0, y1))
    spot[0::4], spot[2::4] = spot[2::4], spot[0::4]                  # cairo keeps blue first
    surface = cairo.ImageSurface.create_for_data(spot, cairo.FORMAT_ARGB32, x1 - x0, y1 - y0, row)
    cr = cairo.Context(surface)
    cr.translate(at[0] - x0, at[1] - y0)
    cr.scale(k, k)
    cr.set_source_rgba(*color)
    PangoCairo.update_layout(cr, layout)
    PangoCairo.show_layout(cr, layout)
    surface.flush()
    del cr
    surface.finish()
    spot[0::4], spot[2::4] = spot[2::4], spot[0::4]
    for n, y in enumerate(range(y0, y1)):
        data[(y * wide + x0) * 4:(y * wide + x0) * 4 + row] = spot[n * row:(n + 1) * row]


def key(source: Path) -> str:
    at = source.stat()
    return hashlib.sha256(f"1|{source}|{at.st_mtime_ns}|{at.st_size}".encode()).hexdigest()[:32]


def ready(source: Path) -> bool:
    """Whether what lies there was made from this picture as it is now."""
    try:
        with open(file(), "rb") as f:
            return f.readline() == b"P6\n" and f.readline().decode() == f"# {key(source)}\n"
    except (OSError, ValueError):
        return False


def keep(source: Path, picture, back: str) -> None:
    """Write it down. `picture`: a GdkPixbuf that covers the screen; `back`: the colour under one that can be seen through."""
    from gi.repository import GdkPixbuf
    w, h = picture.get_width(), picture.get_height()
    if max(w, h) > MOST:
        return
    if picture.get_has_alpha():
        flat = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, w, h)
        flat.fill(int(back[1:7], 16) << 8 | 0xFF)
        picture.composite(flat, 0, 0, w, h, 0, 0, 1, 1, GdkPixbuf.InterpType.NEAREST, 255)
        picture = flat
    _write(file(), f"P6\n# {key(source)}\n{w} {h}\n255\n", picture.read_pixel_bytes().get_data(), picture.get_rowstride(), w * 3, h)


def make(settings, displays: list[tuple[int, int]]) -> bool:
    """Before a session: make it for the largest display if it isn't there. Returns whether it had to be made."""
    source = theme.picture(settings)
    if not displays or not source.is_file() or ready(source):
        return False
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    _f, w, h = GdkPixbuf.Pixbuf.get_file_info(str(source))
    if not w or not h:
        return False
    k = min(1, max(max(a / w, b / h) for a, b in displays))
    keep(source, GdkPixbuf.Pixbuf.new_from_file_at_scale(str(source), round(w * k), round(h * k), True), theme.of(settings)["view"])
    return True
