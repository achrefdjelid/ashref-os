"""The songs on this computer: what they are called, their covers, and the words that are sung.

Everything is read from the files themselves and from what lies beside them (cover.jpg, NAME.lrc). Nothing is asked for on the internet."""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from . import paths

SUFFIXES = {".mp3", ".flac", ".ogg", ".oga", ".opus", ".wav", ".m4a", ".aac", ".wma", ".aiff", ".aif", ".mka"}
BESIDE = ("cover", "folder", "front", "album", "albumart")
MOST = 20_000                                             # songs; a drive full of samples must not fill the memory
VERSION = 1                                               # of what is kept on the disk
STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")


@dataclass
class Tune:
    path: str
    title: str
    by: str = ""
    album: str = ""
    track: int = 0
    length: float = 0.0                                   # seconds
    cover: str = ""                                       # the path of a picture
    stamp: float = 0.0                                    # when the file was changed last

    @property
    def group(self) -> tuple[str, str]:
        """What belongs together: an album, or one song that belongs to none."""
        return (self.album.casefold(), str(Path(self.path).parent)) if self.album else ("", self.path)


def name_of(path: str) -> tuple[str, str]:
    """Title and artist as far as the name of a file tells them: "03 - Artist - Title.mp3", "Title.mp3"."""
    name = Path(path).stem.encode("utf-8", "surrogateescape").decode("utf-8", "replace")     # a label takes only real text
    stem = re.sub(r"^\d{1,3}\s*[-._)]\s*", "", name.replace("_", " ")).strip() or name
    by, found, title = stem.partition(" - ")
    return (title.strip(), by.strip()) if found and title.strip() else (stem, "")


# -- words
def parse_lrc(text: str) -> list[tuple[float, str]]:
    """The lines of a song with the second each begins at. Lines without a time come back only when none has one, all at -1."""
    lines, shift = [], 0.0
    if m := re.search(r"^\[offset:\s*([+-]?\d+)\s*\]", text, re.M | re.I):
        shift = int(m[1]) / 1000
    for raw in text.splitlines():
        times, rest = [], raw.strip()
        while m := STAMP.match(rest):
            times.append(int(m[1]) * 60 + int(m[2]) + (int(m[3]) / 10 ** len(m[3]) if m[3] else 0))
            rest = rest[m.end():].lstrip()
        rest = re.sub(r"<\d+:\d+(?:\.\d+)?>\s?", "", rest).strip()             # times of single words
        lines += [(max(0.0, t - shift), rest) for t in times]
    if lines:
        return sorted(lines, key=lambda line: line[0])
    return [(-1.0, line.strip()) for line in text.splitlines() if not re.match(r"^\[\w+:.*\]$", line.strip())]


def lrc(lines: list[tuple[float, str]]) -> str:
    """The same as text again, one time to a line, as the lock screen reads it."""
    return "\n".join(f"[{int(t) // 60:02d}:{t % 60:05.2f}]{line}" if t >= 0 else line for t, line in lines)


def line_at(lines: list[tuple[float, str]], seconds: float) -> int:
    """The line that is sung now, or -1 before the first and where there are no times."""
    low, high = 0, len(lines)
    if not lines or lines[0][0] < 0:
        return -1
    while low < high:
        mid = (low + high) // 2
        low, high = (mid + 1, high) if lines[mid][0] <= seconds else (low, mid)
    return low - 1


def words_beside(path: str) -> list[tuple[float, str]]:
    for suffix in (".lrc", ".LRC", ".txt"):
        try:
            f = Path(path).with_suffix(suffix)
            if f.is_file() and f.stat().st_size < 500_000:
                return parse_lrc(f.read_text("utf-8", "replace"))
        except OSError:
            continue
    return []


# -- reading
def _covers() -> Path:
    return paths.ensure(paths.CACHE / "covers")


def cover_beside(folder: Path) -> str:
    try:
        there = {e.name.casefold(): e.path for e in os.scandir(folder) if e.is_file()}
    except OSError:
        return ""
    return next((there[f"{n}{s}"] for n in BESIDE for s in (".jpg", ".jpeg", ".png", ".webp") if f"{n}{s}" in there), "")


def keep_cover(data: bytes) -> str:
    """A cover out of a file, laid where the rest of the desktop can show it."""
    kind = ".png" if data[:4] == b"\x89PNG" else ".jpg" if data[:2] == b"\xff\xd8" else ".webp" if data[8:12] == b"WEBP" else ""
    if not kind or len(data) > 20_000_000:
        return ""
    target = _covers() / f"{hashlib.sha256(data).hexdigest()[:24]}{kind}"
    if not target.exists():
        part = target.with_suffix(".part")
        part.write_bytes(data)
        os.replace(part, target)
    return str(target)


class Reader:
    """Reads what stands in a sound file. One for each thread."""
    def __init__(self):
        import gi
        gi.require_version("Gst", "1.0")
        gi.require_version("GstPbutils", "1.0")
        from gi.repository import Gst, GstPbutils
        Gst.init(None)
        self.gst, self.finder = Gst, GstPbutils.Discoverer.new(4 * Gst.SECOND)
        self.beside: dict[str, str] = {}

    def tags(self, path: str):
        return self.finder.discover_uri(Path(path).as_uri())

    def words(self, path: str) -> list[tuple[float, str]]:
        """The words of a song: beside the file, or in it."""
        if found := words_beside(path):
            return found
        try:
            tags = self.tags(path).get_tags()
        except Exception:                                  # GLib.Error: not a sound file, or damaged
            return []
        ok, text = tags.get_string("lyrics") if tags else (False, "")
        return parse_lrc(text) if ok and text else []

    def read(self, path: str) -> Tune:
        title, by = name_of(path)
        tune = Tune(path, title, by, stamp=os.stat(path).st_mtime)
        try:
            info = self.tags(path)
        except Exception:
            return tune
        tune.length = max(0.0, info.get_duration() / self.gst.SECOND)
        tags = info.get_tags()
        text = lambda name: (tags.get_string(name)[1] or "").strip() if tags and tags.get_string(name)[0] else ""          # noqa: E731
        tune.title, tune.album = text("title") or tune.title, text("album")
        tune.by = text("artist") or text("album-artist") or tune.by
        if tags:
            ok, n = tags.get_uint("track-number")
            tune.track = n if ok else 0
            for name in ("image", "preview-image"):
                ok, sample = tags.get_sample(name)
                if ok and sample and sample.get_buffer():
                    good, held = sample.get_buffer().map(self.gst.MapFlags.READ)
                    if good:
                        tune.cover = keep_cover(bytes(held.data))
                        sample.get_buffer().unmap(held)
                if tune.cover:
                    break
        if not tune.cover:
            folder = str(Path(path).parent)
            if folder not in self.beside:
                self.beside[folder] = cover_beside(Path(folder))
            tune.cover = self.beside[folder]
        return tune


def sound_files(folders) -> list[str]:
    out, seen = [], set()
    for top in folders:
        for folder, dirs, names in os.walk(top):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for n in sorted(names):
                p = os.path.join(folder, n)
                if os.path.splitext(n)[1].lower() in SUFFIXES and not n.startswith(".") and p not in seen:
                    seen.add(p)
                    out.append(p)
                    if len(out) >= MOST:
                        return out
    return out


def _kept() -> Path:
    return paths.CACHE / "songs.json"


def remembered() -> dict[str, Tune]:
    try:
        raw = json.loads(_kept().read_text("utf-8"))
        return {t["path"]: Tune(**t) for t in raw["songs"]} if raw.get("version") == VERSION else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def library(folders, step=None, stop=lambda: False) -> list[Tune]:
    """All songs in these folders. Only files that are new or were changed are opened; `step(done, all)` is told how far it is."""
    known, files, out, reader = remembered(), sound_files(folders), [], None
    for n, path in enumerate(files):
        if stop():
            return out
        try:
            stamp = os.stat(path).st_mtime
        except OSError:
            continue
        old = known.get(path)
        if old is None or old.stamp != stamp or (old.cover and not os.path.exists(old.cover)):
            reader = reader or Reader()
            old = reader.read(path)
            if step:
                step(n + 1, len(files))
        out.append(old)
    paths.atomic_write(_kept(), json.dumps({"version": VERSION, "songs": [asdict(t) for t in out]}))      # escaped: some file names aren't UTF-8
    return ordered(out)


def ordered(songs: list[Tune]) -> list[Tune]:
    return sorted(songs, key=lambda t: (not t.album, (t.by if not t.album else "").casefold(), t.album.casefold(), str(Path(t.path).parent), t.track, t.title.casefold()))


def albums(songs: list[Tune]) -> list[list[Tune]]:
    """The songs, album by album; a song without one stands alone."""
    out: dict[tuple, list[Tune]] = {}
    for t in songs:
        out.setdefault(t.group, []).append(t)
    return list(out.values())


# -- colours
def colours(pixels: bytes, stride: int, width: int, height: int, channels: int) -> list[tuple[int, int, int]]:
    """Four colours a picture is made of, the most lively of its large ones first."""
    bins: dict[tuple, list] = {}
    for y in range(height):
        for x in range(width):
            i = y * stride + x * channels
            r, g, b = pixels[i], pixels[i + 1], pixels[i + 2]
            e = bins.setdefault((r >> 5, g >> 5, b >> 5), [0, 0, 0, 0])
            e[0] += 1; e[1] += r; e[2] += g; e[3] += b
    found = [(n, (r // n, g // n, b // n)) for n, r, g, b in bins.values()]
    lively = lambda c: (max(c) - min(c)) / 255                                             # noqa: E731
    found.sort(key=lambda f: -f[0] ** 0.6 * (0.25 + lively(f[1])))
    out: list[tuple[int, int, int]] = []
    for _n, c in found:
        if all(sum(abs(a - b) for a, b in zip(c, o)) > 60 for o in out):
            out.append(c)
        if len(out) == 4:
            break
    while out and len(out) < 4:
        out.append(tuple(int(v * 0.6) for v in out[len(out) - 1]))
    return out
