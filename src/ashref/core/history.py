"""What was changed, and the way back: settings, and what the assistant or a routine has done.

Each entry says in words what happened and holds a recipe that undoes it. A recipe only ever undoes its own change: a setting that was
changed again since, or a file that is no longer where it was put, stays as it is. The file can be read by this account only."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import fileops, paths

MOST, DAYS = 200, 30
# Written by the system itself, or with a way back of their own; not something a person has decided in Settings.
QUIET = {"appearance.kept", "finger.told", "desktop.places", "side.places", "music.known", "music.again", "music.volume", "display.offered", "display.refused", "display.fast", "display.calm", "display.dim", "desktop.new_apps", "power.quick", "notifications.known",
         "notifications.dnd", "focus.until", "focus.mode", "clipboard.told", "snapshots.told", "session.welcomed", "session.driver_offered", "updates.announced", "display.outputs", "display.size", "display.primary",
         "privacy.muted", "privacy.leases", "shield.met", "assistant.routines", "weather.places"}
NAMES = {"dnd": "do not disturb", "kb_layout": "layout", "kb_variant": "variant", "clock_24h": "24-hour clock", "bar": "taskbar", "ai": "assistant", "a11y": "accessibility", "side": "side panel", "top": "top bar", "input": "keyboard and mouse",
         "motion": "animations", "panel": "taskbar", "usage": "time at the computer", "flow": "moments"}


def file() -> Path:
    return paths.STATE / "history.json"


def words(key: str) -> str:
    """"display.night_light" as a person reads it: "Display: night light"."""
    group, _, rest = key.partition(".")
    return f"{NAMES.get(group, group).capitalize()}: {NAMES.get(rest, rest.replace('_', ' '))}"


def shown(value) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value) if isinstance(value, (int, float)) or isinstance(value, str) and 0 < len(value) <= 24 and "/" not in value else ""


def differ(old: dict, new: dict) -> dict:
    """{setting: [what it was, what it is]}, each as a list that is empty while nobody has chosen."""
    return {k: [[old[k]] if k in old else [], [new[k]] if k in new else []] for k in sorted(set(old) | set(new)) if (k in old, old.get(k)) != (k in new, new.get(k))}


def decided(changes: dict) -> dict:
    """Without what the system wrote by itself. What was put away with a template belongs to the change of the template."""
    return {k: v for k, v in changes.items() if k not in QUIET or k == "appearance.kept" and "appearance.template" in changes}


def told(changes: dict) -> str:
    """The words for a change of settings; "" when it is nothing to speak of."""
    seen = {k: v for k, v in changes.items() if k not in QUIET}
    if not seen:
        return ""
    if "appearance.template" in seen:
        return f"Template: {(seen['appearance.template'][1] or ['the usual one'])[0]}"
    key, (_old, new) = next(iter(seen.items()))
    what = words(key) + (f", {shown(new[0])}" if new and shown(new[0]) else "")
    return what + (f" and {len(seen) - 1} more" if len(seen) > 1 else "")


class History:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else file()

    def load(self) -> list[dict]:
        """Newest last: {"id", "at", "by": "you" | "assistant" | "routine", "text", "undo": recipe or None, "undone": bool}."""
        try:
            raw = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return []
        good = lambda e: isinstance(e, dict) and isinstance(e.get("id"), int) and isinstance(e.get("text"), str) and isinstance(e.get("at"), (int, float))          # noqa: E731
        return [{"id": e["id"], "at": e["at"], "by": e.get("by") if e.get("by") in ("assistant", "routine") else "you", "text": e["text"], "undo": e["undo"] if isinstance(e.get("undo"), dict) else None, "undone": e.get("undone") is True}
                for e in (raw if isinstance(raw, list) else []) if good(e)]

    def write(self, items: list[dict]) -> None:
        paths.ensure(self.path.parent)
        paths.atomic_write(self.path, json.dumps(items, ensure_ascii=False))
        os.chmod(self.path, 0o600)

    def add(self, text: str, undo: dict | None = None, by: str = "you", now: float | None = None) -> dict:
        now, items = time.time() if now is None else now, self.load()
        entry = {"id": max([int(now * 1000), *(e["id"] + 1 for e in items)]), "at": now, "by": by, "text": text[:300], "undo": undo or None, "undone": False}
        self.write([e for e in items if e["at"] > now - DAYS * 86400][-(MOST - 1):] + [entry])
        return entry

    def settings(self, changes: dict, by: str = "you", text: str = "", now: float | None = None) -> dict | None:
        """A change of settings. The same one turned further within a minute, as with a slider, stays one entry."""
        changes = decided(changes)
        text = text or told(changes)
        if not text:
            return None
        now, items = time.time() if now is None else now, self.load()
        last = items[-1] if items else None
        if last and not last["undone"] and last["by"] == by and now - last["at"] < 60 and (last["undo"] or {}).get("settings") and set(last["undo"]["settings"]) == set(changes):
            joined = {k: [last["undo"]["settings"][k][0], v[1]] for k, v in changes.items()}
            joined = {k: v for k, v in joined.items() if v[0] != v[1]}
            self.write(items[:-1] + ([last | {"at": now, "text": text, "undo": {"settings": joined}}] if joined else []))
            return self.load()[-1] if joined else None
        return self.add(text, {"settings": changes}, by, now)

    def last(self) -> dict | None:
        return next((e for e in reversed(self.load()) if e["undo"] and not e["undone"]), None)

    def undo(self, ident: int, settings, volume=None) -> str:
        """Take one change back. Says what came of it; a ValueError says why nothing could be done."""
        items = self.load()
        entry = next((e for e in items if e["id"] == ident), None)
        if not entry or not entry["undo"] or entry["undone"]:
            raise ValueError("This can't be undone.")
        done, left = take_back(entry["undo"], settings, volume)
        if not done:
            raise ValueError("It has been changed again since, so it stays as it is." if left else "This can't be undone.")
        entry["undone"] = True
        self.write(items)
        return "Undone" if not left else f"Undone, except for {left} that changed since"

    def forget(self) -> None:
        self.path.unlink(missing_ok=True)


def stamp(path: Path) -> list:
    """How a file is recognised as the one that was made: untouched since."""
    s = path.stat()
    return [s.st_size, s.st_mtime_ns]


def take_back(recipe: dict, settings, volume=None) -> tuple[int, int]:
    """(how much was undone, how much was left because it is no longer what it was made)"""
    done = left = 0
    changes = recipe.get("settings") or {}
    if changes:
        now = settings.chosen()
        mine = {k: v for k, v in changes.items() if ([now[k]] if k in now else []) == v[1]}
        settings.put_back({k: v[0] for k, v in mine.items()})
        done, left = done + len(mine), left + len(changes) - len(mine)
    for old, new in reversed(recipe.get("moves") or []):
        a, b = Path(old), Path(new)
        try:
            if b.exists() and not a.exists() and a.parent.is_dir():
                b.rename(a)
                done += 1
                continue
        except OSError:
            pass
        left += 1
    for folder in reversed(recipe.get("folders") or []):              # those made for it, when they are empty again
        try:
            Path(folder).rmdir()
        except OSError:
            pass
    for path, mark in recipe.get("made") or []:
        p = Path(path)
        try:
            if stamp(p) == mark:
                fileops.trash([p])
                done += 1
                continue
        except OSError:
            pass
        left += 1
    if "volume" in recipe and volume:
        volume(recipe["volume"])
        done += 1
    return done, left
