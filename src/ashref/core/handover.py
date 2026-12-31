"""What can be taken along to the phone, and how: a page, a text or an appointment as a code that the phone's camera reads, a file over the phone
link or Quick Share. An application tells what is in front with an address, or with "text:…" or "event:…" (AshrefApp.here)."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from . import paths

BROWSERS = ("brave", "chrom", "google-chrome", "microsoft-edge", "vivaldi", "opera", "firefox", "librewolf", "zen", "epiphany")          # beginnings of their names
LONGEST = 1200                           # bytes; anything longer gives a code too fine for a camera
MOST = 200_000                           # characters of a text


def address(text: str) -> str:
    """The address of a page, when the text is one and nothing else."""
    text = text.strip()
    return text if len(text) < 4000 and re.fullmatch(r"https?://[^\s<>\"]+", text) else ""


def is_browser(app_id: str) -> bool:
    """Of another maker: it says nothing of its page, but its address bar is reached with the same keys in all of them."""
    names = app_id.casefold().split(".")
    return any(n.startswith(BROWSERS) for n in names) and "-app-" not in app_id          # a page that was made an application has no address bar


def wrap(what: str) -> str:
    """As an argument for the window. The words of a text don't stand in the list of processes, where every account could read them: they go
    through a file that only this one can read, and that is deleted as soon as it was read."""
    if not what.startswith(("text:", "event:")):
        return what
    fd, name = tempfile.mkstemp(prefix="ashref-hand-", dir=os.environ.get("XDG_RUNTIME_DIR") or None)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(what[:MOST])
    return f"held:{name}"


def spot(name: str) -> Path:
    """A place for a file that is made only to be handed over. Those of the days before are deleted."""
    root = paths.CACHE / "handover"
    paths.ensure(root)
    for old in root.iterdir():
        if old.is_dir() and not old.is_symlink() and old.stat().st_mtime < time.time() - 86400:
            shutil.rmtree(old, ignore_errors=True)
    return Path(tempfile.mkdtemp(dir=root)) / (re.sub(r"[/\x00-\x1f]", " ", name).strip(" .")[:80] or "Handover")


def packed(folder: Path) -> Path:
    """A folder as one file that a phone can take."""
    to = spot(folder.name)
    return Path(shutil.make_archive(str(to), "zip", folder.parent, folder.name))


def unwrap(arg: str) -> str:
    if not arg.startswith("held:"):
        return arg
    path = Path(arg[5:])
    try:
        if not path.name.startswith("ashref-hand-"):
            return ""
        text = path.read_text("utf-8")
        path.unlink()
        return text
    except (OSError, UnicodeDecodeError):
        return ""


def named(title: str, paths) -> Path | None:
    """The first of these files whose whole name stands in the title of a window: "report.odt — Writer"."""
    title = title.casefold()
    for p in paths:
        name = p.name.casefold()
        if len(name) > 3 and re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-]|\.\w)", title) and p.is_file():
            return p
    return None


def recent(path: Path | None = None) -> list[Path]:
    """The files that programs opened last, the newest first; most of them note it in one common list."""
    path = path or Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "recently-used.xbel"
    try:
        marks = ElementTree.parse(path).getroot().findall("bookmark")
    except (OSError, ElementTree.ParseError):
        return []
    marks.sort(key=lambda b: b.get("visited") or b.get("modified") or "", reverse=True)
    return [Path(unquote(h[7:])) for b in marks[:400] if (h := b.get("href") or "").startswith("file:///")]


def held_open(pid: int, home: Path | None = None) -> list[Path]:
    """The files of the person that a process has open now."""
    home, found = home or Path.home(), []
    try:
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try:
                p = Path(os.readlink(f"/proc/{pid}/fd/{fd}"))
            except OSError:
                continue
            if p.is_relative_to(home) and not any(x.startswith(".") for x in p.relative_to(home).parts):
                found.append(p)
    except OSError:
        pass
    return found


def look(what: str) -> dict:
    """{"kind": "page"|"file"|"folder"|"text"|"event"|"", "name", "where", "path"}"""
    kind, _, body = what.partition(":")
    if kind in ("text", "event") and body.strip():
        body = body.strip()
        if kind == "text" and address(body):
            return look(body)
        first = re.search(r"^SUMMARY[^:]*:(.*)$", body, re.M) if kind == "event" else re.search(r"\S.*", body)
        name = first[1].strip().replace("\\,", ",").replace("\\;", ";") if first and kind == "event" else first[0].strip() if first else ""
        return {"kind": kind, "name": name[:80], "where": "", "text": body, "code": len(body.encode()) <= LONGEST, "path": None}
    if address(what):
        parts = urlsplit(what)
        host = parts.hostname or ""
        return {"kind": "page", "name": host.removeprefix("www."), "where": what, "code": len(what) <= LONGEST, "path": None,
                "home": host in ("localhost", "::1") or host.startswith("127.")}
    path = Path(unquote(what[7:])) if what.startswith("file://") else Path(what) if what.startswith("/") else None
    if path is not None and path.exists():
        return {"kind": "folder" if path.is_dir() else "file", "name": path.name or str(path), "where": str(path.parent), "path": path}
    return {"kind": "", "name": "", "where": "", "path": None}
