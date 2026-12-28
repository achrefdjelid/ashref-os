"""Covers and words for what other players play. Spotify and web players name the picture of a song by an address on the internet and tell no
words; this fetches both, so that the card on the desktop, the Control Center and the lock screen show them as they do for our own Music.

A cover comes from the address the player itself gives, which it has shown already. Words are looked up at lrclib.net, a free collection
without an account, only once somebody opens them: title, artist, album and length are sent, nothing else. Both can be switched off
("music.online"), and what was found is kept, so that it is asked for once."""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import paths, tunes

COVERS, WORDS = paths.CACHE / "covers-net", paths.CACHE / "words"
SERVICE = "https://lrclib.net/api/"
AGENT = {"User-Agent": "AshrefOS"}
MOST_COVER, MOST_WORDS, KEPT = 8_000_000, 1_000_000, 400
KINDS = ((b"\xff\xd8\xff", ".jpg"), (b"\x89PNG\r\n\x1a\n", ".png"), (b"RIFF", ".webp"))


def fit(url: str) -> bool:
    """An ordinary address on the internet; none in the house, whatever a player says."""
    try:
        p = urllib.parse.urlsplit(url)
        host, port = p.hostname or "", p.port
    except ValueError:
        return False
    if p.scheme != "https" or p.username or port not in (None, 443) or "." not in host or host.endswith((".local", ".lan", ".internal", ".home.arpa", ".localhost")):
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return True
    return False


class _Same(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, newurl) if fit(newurl) else None


def _read(url: str, most: int) -> bytes:
    with urllib.request.build_opener(_Same).open(urllib.request.Request(url, headers=AGENT), timeout=12) as r:
        found = r.read(most + 1)
    return found if len(found) <= most else b""


def _name(*parts) -> str:
    return hashlib.sha256("\n".join(str(p) for p in parts).encode()).hexdigest()[:40]


def _keep(folder: Path, name: str, what: bytes) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f".{name}.{os.getpid()}"
    part.write_bytes(what)
    part.replace(folder / name)
    there = sorted((f for f in folder.iterdir() if not f.name.startswith(".")), key=lambda f: f.stat().st_mtime)
    for old in there[:-KEPT]:
        old.unlink(missing_ok=True)
    return str(folder / name)


def kept_cover(url: str) -> str:
    """The path of a cover that was fetched before, or nothing."""
    if not url.startswith("https://"):
        return ""
    base = COVERS / _name(url)
    return next((str(p) for _m, end in KINDS if (p := base.with_suffix(end)).exists()), "")


def cover(url: str) -> str:
    """Fetches it, for a thread. Nothing when it can't be had or is no picture."""
    if there := kept_cover(url):
        return there
    if not fit(url):
        return ""
    try:
        found = _read(url, MOST_COVER)
        end = next((e for m, e in KINDS if found.startswith(m)), "")
        return _keep(COVERS, _name(url) + end, found) if end else ""
    except (OSError, ValueError, http.client.HTTPException):
        return ""


def _ask(what: str, asked: dict):
    try:
        return json.loads(_read(f"{SERVICE}{what}?{urllib.parse.urlencode(asked)}", MOST_WORDS) or b"null")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def words(title: str, by: str, album: str = "", length: float = 0) -> str:
    """The words of a song as LRC, or plain, or nothing; for a thread."""
    if not (title and by):
        return ""
    name = _name(title.lower(), by.lower(), round(length)) + ".lrc"
    there = WORDS / name
    try:
        if there.exists():
            return there.read_text()
        first = by.split(",")[0].strip()
        found = _ask("get", {"track_name": title, "artist_name": first, **({"album_name": album} if album else {}), **({"duration": round(length)} if length else {})})
        if not _text(found):                                       # another edition of it: as long as this one, or its times would not fit
            more = _ask("search", {"track_name": title, "artist_name": first})
            fitting = [m for m in more if isinstance(m, dict) and _text(m) and (not length or abs(float(m.get("duration") or 0) - length) <= 3)] if isinstance(more, list) else []
            found = min(fitting, key=lambda m: (not m.get("syncedLyrics"), abs(float(m.get("duration") or 0) - length)), default=None)
        text = tunes.lrc(tunes.parse_lrc(_text(found)))
        if text:
            _keep(WORDS, name, text.encode())
        return text
    except (OSError, ValueError, TypeError, http.client.HTTPException):
        return ""


def _text(found) -> str:
    return str(found.get("syncedLyrics") or found.get("plainLyrics") or "").strip() if isinstance(found, dict) else ""
