"""Where a file came from: written into the file's own attributes, so that it stays with it when it is moved or renamed on this computer.

The names user.xdg.origin.url and user.xdg.referrer.url are those that other programs use too; user.ashref.came holds when, with which program, and in
which space. Of an address only the site and the path are kept: what stands behind a question mark can be a key to somebody's account. Nothing is written for
a private window. A copy on a USB stick, in an archive or on the phone doesn't have it."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

URL, FROM, CAME = "user.xdg.origin.url", "user.xdg.referrer.url", "user.ashref.came"
PART = (".part", ".crdownload", ".tmp", ".partial", ".download", ".opdownload")          # not finished yet


def clean(url: str) -> str:
    """An address without name, password, question and mark; "" for what isn't one of the web."""
    try:
        u = urlsplit(url or "")
        if u.scheme not in ("http", "https", "ftp") or not u.hostname:
            return ""
        host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
        return urlunsplit((u.scheme, f"{host}:{u.port}" if u.port else host, u.path, "", ""))[:1000]
    except ValueError:
        return ""


def write(path: Path | str, url: str = "", page: str = "", app: str = "", space: str = "", now: float | None = None) -> bool:
    """Whether it could be written: not every drive keeps such attributes."""
    came = {"at": int(time.time() if now is None else now), "app": app[:80], "space": space[:80]}
    try:
        for name, value in ((URL, clean(url)), (FROM, clean(page)), (CAME, json.dumps(came, ensure_ascii=False))):
            if value:
                os.setxattr(path, name, value.encode())
        return True
    except OSError:
        return False


def read(path: Path | str) -> dict | None:
    """{"url", "page", "at", "app", "space"}, or None when nothing is known."""
    def one(name: str) -> str:
        try:
            return os.getxattr(path, name).decode("utf-8", "replace")
        except OSError:
            return ""
    out = {"url": clean(one(URL)), "page": clean(one(FROM)), "at": 0, "app": "", "space": ""}
    try:
        came = json.loads(one(CAME) or "{}")
        out |= {"at": int(came.get("at") or 0), "app": str(came.get("app") or ""), "space": str(came.get("space") or "")}
    except (ValueError, TypeError, AttributeError):
        pass
    return out if any(out.values()) else None


def forget(path: Path | str) -> None:
    for name in (URL, FROM, CAME):
        try:
            os.removexattr(path, name)
        except OSError:
            continue


def words(o: dict) -> str:
    """ "example.org, 3 December 2026 at 14:05, with Browser, in the space Thesis" """
    site = urlsplit(o["page"] or o["url"]).hostname or ""
    when = time.strftime("%-d %B %Y at %H:%M", time.localtime(o["at"])) if o["at"] else ""
    text = ", ".join(x for x in (site, when, f"with {o['app']}" if o["app"] else "", f"in the space {o['space']}" if o["space"] else "") if x)
    return text[:1].upper() + text[1:] if not site else text


def new_file(path: Path) -> bool:
    """Whether something in Downloads is a finished file that says nothing of itself yet."""
    return not path.name.startswith(".") and not path.name.lower().endswith(PART) and path.is_file() and not path.is_symlink() and path.stat().st_size > 0 and read(path) is None
