"""What was open, where it lay and what it held: Flow (ashref.shell.flow, ashref.apps.workspace).

A moment is a list of windows with the time it was seen. The shell writes one down when something was opened or closed, and can bring it back:
windows that are still there go to their old place, the others are started again with the files they had. Nothing is ever closed for it.
All of it stays in one file that only this account can read. A private window of the browser is never in it."""
from __future__ import annotations

import json
import os
import time
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import paths, spaces

DAYS, MOST = 3, 150        # how long moments are kept, and how many
SHORT = 180                # a state that lasted less, in seconds, and that the one before or after contains, is left out
TILES = {15: "c", 7: "l", 11: "r", 5: "tl", 9: "tr", 6: "bl", 10: "br"}
SEVERAL = {"org.ashrefos.files"}                     # a window for each folder; the others open more in the window they have
SKIP = {"org.ashrefos.workspace", "org.ashrefos.welcome", "org.ashrefos.picker", "org.ashrefos.openwith", "org.ashrefos.screenshot", "org.ashrefos.recorder", "org.ashrefos.vault", "gcr-prompter"}
INCOGNITO = {"--incognito", "--private-window", "--private", "-private-window", "-private", "--inprivate"}


def moments_file() -> Path:
    return paths.DATA / "moments.json"


def windows_file() -> Path:
    return paths.DATA / "spaces-windows.json"


# -- one window
def window(raw) -> dict | None:
    """A window from the file, or None when it is damaged."""
    if not isinstance(raw, dict) or not isinstance(raw.get("app"), str) or not raw["app"]:
        return None
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)               # noqa: E731
    box, room = raw.get("box"), raw.get("room")
    if not all(isinstance(v, list) and len(v) == n and all(map(number, v)) for v, n in ((box, 4), (room, 2))) or min(room) < 1 or min(box[2:]) < 1:
        return None
    desk = raw.get("desk")
    return {"app": raw["app"], "title": raw["title"] if isinstance(raw.get("title"), str) else "", "holds": [h for h in raw.get("holds") or [] if isinstance(h, str)] if isinstance(raw.get("holds"), list) else [],
            "desk": min(9, max(1, desk)) if isinstance(desk, int) else 1, "output": str(raw.get("output") or ""), "box": [round(v) for v in box], "room": [round(v) for v in room],
            "tiled": raw["tiled"] if raw.get("tiled") in TILES else 0, "hidden": raw.get("hidden") is True}


def of_command(argv: list[str], home: Path) -> list[str]:
    """The files of the person that a program was started with. Its own settings, which lie in hidden folders, are none."""
    if INCOGNITO & set(argv):
        return []
    out = []
    for a in argv[1:]:
        a = unquote(urlsplit(a).path) if a.startswith("file://") else a
        p = Path(a)
        try:
            if a.startswith("/") and p.is_relative_to(home) and not any(part.startswith(".") for part in p.relative_to(home).parts) and p.is_file():
                out.append(p.as_uri())
        except (OSError, ValueError):
            continue
    return out


def capture(views, outputs, held: dict[str, list], commands=lambda pid: []) -> list[dict]:
    """The windows as they are, each with its number as "id". `held`: what our own applications say they have open, [(title of the window, [addresses])] for each;
    `commands` gives the files another program was started with."""
    screens, held, out = {o["id"]: o for o in outputs}, {k.lower(): [(t, list(u)) for t, u in v] for k, v in held.items()}, []
    views = [v for v in views if v.get("output-id") in screens and v["app-id"].lower() not in SKIP]
    told = {}
    for v in views:                                      # by the title first; what is left over goes to the windows that are left over
        own = held.get(v["app-id"].lower(), [])
        if (n := next((n for n, (t, _u) in enumerate(own) if t == v["title"]), None)) is not None:
            told[v["id"]] = own.pop(n)
    for v in views:
        app, screen = v["app-id"], screens[v["output-id"]]
        if (own := held.get(app.lower())) is None:
            title, holds = "", commands(v.get("pid", 0))
        elif v["id"] in told or own:
            title, holds = told.get(v["id"]) or own.pop(0)
        else:                                            # the application says nothing of this window: it is private
            continue
        g, room, now = v["geometry"], screen["geometry"], screen["workspace"]["x"]
        desk = spaces.desk_of(g, now, room["width"])
        tiled = v.get("tiled-edges", 0)
        out.append({"id": v["id"], "app": app, "title": title, "holds": holds, "desk": max(1, desk), "output": screen["name"], "box": [g["x"] - (desk - 1 - now) * room["width"], g["y"], g["width"], g["height"]],
                    "room": [room["width"], room["height"]], "tiled": tiled if tiled in TILES else 15 if v.get("fullscreen") else 0, "hidden": bool(v.get("minimized"))})
    return out


def keys(windows: list[dict]) -> Counter:
    """What a moment is about: which programs, with what, on which desktop. Where exactly they lie doesn't count."""
    return Counter((w["app"].lower(), w["desk"], tuple(sorted(w["holds"]))) for w in windows)


# -- the moments
class Moments:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else moments_file()

    def load(self) -> list[dict]:
        """Oldest first: {"at", "until", "session", "windows"}."""
        try:
            raw = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return []
        out = []
        for m in raw if isinstance(raw, list) else []:
            if isinstance(m, dict) and all(isinstance(m.get(k), (int, float)) and not isinstance(m.get(k), bool) for k in ("at", "until")) and isinstance(m.get("windows"), list):
                out.append({"at": int(m["at"]), "until": int(m["until"]), "session": str(m.get("session") or ""), "windows": [w for w in map(window, m["windows"]) if w]})
        return sorted(out, key=lambda m: m["at"])

    def write(self, items: list[dict]) -> None:
        paths.ensure(self.path.parent)
        paths.atomic_write(self.path, json.dumps(items, ensure_ascii=False))
        os.chmod(self.path, 0o600)

    def add(self, windows: list[dict], session: str, now: float | None = None) -> None:
        now, items = int(time.time() if now is None else now), self.load()
        windows = [{k: v for k, v in w.items() if k != "id"} for w in windows]
        new, last = {"at": now, "until": now, "session": session, "windows": windows}, items[-1] if items and items[-1]["session"] == session else None
        if last:
            last["until"] = max(now, last["until"])
            what, had = keys(windows), keys(last["windows"])
            if had == what:
                last["windows"], new = windows, None
            elif now - last["at"] < SHORT:
                before = items[-2] if len(items) > 1 and items[-2]["session"] == session else None
                if had <= what or before and had <= keys(before["windows"]):         # on the way to something else, or a short gap
                    items.pop()
                    if before and keys(before["windows"]) == what:
                        before["windows"], before["until"], new = windows, now, None
                    elif had <= what:
                        new["at"] = last["at"]
        if new:
            new["at"] = max(new["at"], items[-1]["at"] + 1) if items else new["at"]                # the time is its name, too
            items.append(new)
        oldest = items[-1]["until"] - DAYS * 86400
        self.write([m for m in items[-MOST:-1] if m["until"] > oldest] + items[-1:])

    def get(self, at: int) -> dict | None:
        return next((m for m in self.load() if m["at"] == at), None)

    def before(self, session: str) -> dict | None:
        """What was open when the last session ended, unless the person had closed everything."""
        items = self.load()
        return items[-1] if items and items[-1]["session"] != session and items[-1]["windows"] else None

    def forget(self, at: int | None = None) -> None:
        if at is not None:
            self.write([m for m in self.load() if m["at"] != at])
        else:
            self.path.unlink(missing_ok=True)


# -- the windows of a space, as they lay when it was closed
def read_windows(path: Path | None = None) -> dict[str, list[dict]]:
    try:
        raw = json.loads((path or windows_file()).read_text("utf-8"))
        return {str(i): [w for w in map(window, v) if w] for i, v in raw.items() if isinstance(v, list)}
    except (OSError, ValueError, AttributeError):
        return {}


def keep_windows(ident: str, windows: list[dict], path: Path | None = None) -> None:
    all_, target = read_windows(path), path or windows_file()
    all_.pop(ident, None)
    paths.ensure(target.parent)
    paths.atomic_write(target, json.dumps(all_ | ({ident: windows} if windows else {}), ensure_ascii=False))
    os.chmod(target, 0o600)


# -- bringing it back
def exists(uri: str) -> bool:
    """A file or a folder must still be there; an address of the web always is."""
    parts = urlsplit(uri)
    return parts.scheme in ("http", "https") or parts.scheme == "file" and os.path.exists(unquote(parts.path))


def plan(windows: list[dict], now: list[dict]) -> list[dict]:
    """For each window of a moment: {"window", "view": the id of the one that is there, or None, "open": what it lacks}.
    `now` are the windows as `capture` gives them."""
    free = list(range(len(now)))
    found: dict[int, int] = {}

    def take(good):
        for n, w in enumerate(windows):
            if n not in found:
                i = next((i for i in free if now[i]["app"].lower() == w["app"].lower() and good(w, now[i])), None)
                if i is not None:
                    found[n] = i
                    free.remove(i)
    take(lambda w, there: sorted(w["holds"]) == sorted(there["holds"]) and w["desk"] == there["desk"])
    take(lambda w, there: sorted(w["holds"]) == sorted(there["holds"]))
    take(lambda w, there: set(w["holds"]) & set(there["holds"]))
    take(lambda w, there: w["app"].lower() not in SEVERAL)
    return [{"window": w, "view": now[found[n]]["id"] if n in found else None, "open": [h for h in w["holds"] if n not in found or h not in now[found[n]]["holds"]]} for n, w in enumerate(windows)]


def place(w: dict, screen: dict) -> tuple[int, int, int, int]:
    """Where it goes on a display, measured from the desktop in front. A display of another size gets it in proportion, and whole."""
    room, area, now = screen["geometry"], screen["workarea"], screen["workspace"]
    across, down = room["width"] / w["room"][0], room["height"] / w["room"][1]
    x, y, wide, high = w["box"][0] * across, w["box"][1] * down, w["box"][2], w["box"][3]
    if w["tiled"]:
        wide, high = wide * across, high * down
    wide, high = min(round(wide), area["width"]), min(round(high), area["height"])
    x = min(max(round(x), area["x"]), area["x"] + area["width"] - wide)
    y = min(max(round(y), area["y"]), area["y"] + area["height"] - high)
    return x + (min(w["desk"], now["grid_width"]) - 1 - now["x"]) * room["width"], y, wide, high
