"""The wallpaper, ready in the size of the screen, for the first moment of a session.

The compositor starts a good second before the desktop has read its wallpaper, and until then the plain colour of the template was on the
screen. Here the picture lies as plain dots that src/wayfire/dawn.cpp puts on the screen with the very first frame. The desktop writes it
whenever it shows another wallpaper, and beside it a picture of its icons, so that they are there as well; ashref.session.prepare makes it when it is missing or belongs to another picture."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from . import paths, theme

MOST = 8192                                    # dots on a side, as in dawn.cpp


def file() -> Path:
    return paths.CACHE / "dawn.ppm"


def icons_file() -> Path:
    return paths.CACHE / "dawn-icons.rgba"


def has_icons() -> bool:
    return icons_file().is_file()


def forget_icons() -> None:
    icons_file().unlink(missing_ok=True)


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


_kept = 0


def keep_icons(where: tuple, w: int, h: int, dots, stride: int) -> None:
    """The icons of the desktop as they lie there. `where`: the display, its width and height, and the place of the picture on it;
    written in thousandths, because a point is not read as one in every language."""
    global _kept
    name, *at = where
    new = hash((where, w, h, stride, bytes(dots)))
    if max(w, h) <= MOST and name.replace("-", "").isalnum() and (new != _kept or not has_icons()):       # a pointer that passed over them changes nothing
        _kept = new
        _write(icons_file(), f"ICONS\n{name} {' '.join(str(round(v * 1000)) for v in at)}\n{w} {h}\n255\n", dots, stride, w * 4, h)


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
