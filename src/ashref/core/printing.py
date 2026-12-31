"""Printers. A printer that knows IPP Everywhere or AirPrint, as nearly all since 2012 do, needs no driver and no setting up: CUPS finds it on the
network or on the cable and makes its queue when something is printed. So there is nothing to add here, only to see, to choose and to try.

Neither CUPS nor the search for printers runs all day: the first is started by its socket, the second (Avahi) by whoever asks for printers."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Printer:
    name: str
    where: str = ""                      # "network", "cable" or "here" (set up by hand)

    @property
    def title(self) -> str:
        return re.sub(r"[_\s]+", " ", self.name).strip()


@dataclass(frozen=True)
class Job:
    ident: str
    printer: str
    size: int


def _run(*argv: str, timeout: float = 15) -> str:
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env={**os.environ, "LC_ALL": "C"})
    if done.returncode:
        raise RuntimeError(re.sub(r"^\w+: ", "", (done.stderr or done.stdout).strip().split("\n")[0]) or f"{argv[0]} failed")
    return done.stdout


def there() -> bool:
    return Path("/usr/sbin/cupsd").exists()


def wake() -> None:
    """The search for printers, for as long as the computer runs now."""
    from .system import call
    call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "StartServiceByName", "su", "org.freedesktop.Avahi", 0, timeout=8000)


def read(text: str) -> list[Printer]:
    """The lines of lpstat -l -e: name, "network" or "permanent", what it is called here, and where it really is."""
    out = []
    for line in text.splitlines():
        name, kind, *more = [*line.split(), ""]
        if not name or name.startswith(("lpstat:", "Error")):
            continue
        uri = " ".join(more).lower()
        out.append(Printer(name, "cable" if "usb" in uri or "localhost:6" in uri and kind == "network" else "network" if kind == "network" or "dnssd:" in uri or "ipp" in uri and "localhost" not in uri else "here"))
    return sorted(dict.fromkeys(out), key=lambda p: p.title.casefold())


def found() -> list[Printer]:
    return read(_run("lpstat", "-l", "-e"))


def usual() -> str:
    """The one that is taken when nobody chooses."""
    said = _run("lpstat", "-d")
    return said.split(": ", 1)[1].strip() if ": " in said else ""


def choose(name: str) -> None:
    _run("lpoptions", "-d", name)


def read_jobs(text: str) -> list[Job]:
    out = []
    for line in text.splitlines():
        m = re.match(r"(\S+)-(\d+)\s+\S+\s+(\d+)\s", line)
        if m:
            out.append(Job(f"{m[1]}-{m[2]}", m[1], int(m[3])))
    return out


def jobs() -> list[Job]:
    return read_jobs(_run("lpstat", "-o"))


def cancel(ident: str) -> None:
    _run("cancel", ident)


def send(path: Path, name: str = "") -> None:
    try:
        _run("lp", *(["-d", name] if name else []), "--", str(path), timeout=60)
    except RuntimeError as e:
        if "No such file" in str(e) and path.exists():           # what CUPS says of a printer that it knew a moment ago
            raise RuntimeError("The printer doesn't answer. Is it switched on, and in the same network?") from e
        raise


def page(path: Path, name: str) -> None:
    """A page that shows whether everything arrives: the edges, the colours, thin lines, and letters in three sizes."""
    import cairo
    w, h = 595.28, 841.89
    s = cairo.PDFSurface(str(path), w, h)
    cr = cairo.Context(s)

    def words(x, y, size, text, bold=False):
        cr.select_font_face("Inter", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(size)
        cr.move_to(x, y)
        cr.show_text(text)
    cr.set_source_rgb(0.1, 0.1, 0.12)
    cr.set_line_width(0.75)
    cr.rectangle(28, 28, w - 56, h - 56)
    cr.stroke()
    words(64, 110, 30, "Ashref OS", True)
    words(64, 134, 13, "This page came from your computer. Your printer works.")
    words(64, 156, 10, Printer(name).title)
    for i, (r, g, b) in enumerate(((0, .62, .88), (.89, 0, .49), (1, .86, 0), (0, 0, 0), (.85, .12, .12), (.1, .6, .25), (.12, .25, .7))):
        cr.set_source_rgb(r, g, b)
        cr.rectangle(64 + i * 67, 190, 58, 58)
        cr.fill()
    for i in range(24):
        cr.set_source_rgb(i / 23, i / 23, i / 23)
        cr.rectangle(64 + i * 19.2, 268, 19.4, 28)
        cr.fill()
    cr.set_source_rgb(0.1, 0.1, 0.12)
    for i in range(30):
        cr.set_line_width(0.2 + i * 0.05)
        cr.move_to(64 + i * 15.6, 320)
        cr.line_to(64 + i * 15.6, 370)
        cr.stroke()
    for i, size in enumerate((7, 10, 14)):
        words(64, 402 + i * 22, size, "The quick brown fox jumps over the lazy dog. 0123456789")
    words(64, h - 60, 9, "If a colour or an edge is missing: look at the ink, and at the size of the paper in the printer.")
    s.finish()
