"""What the desktop's shield keeps and knows: the list of what the watcher (core/watcher.py) has reported, permissions that were given for a
while only, who talks to the network now, and programs that run from places where programs don't usually lie.

Nothing here needs an administrator, and nothing here is a virus scanner: it says what was seen."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

from . import guard, paths, watcher

KEEP, MOST = 30 * 86400, 200
WHILES = ((15, "15 minutes"), (60, "One hour"), (240, "Four hours"))


# -- what was reported
class Log:
    def __init__(self, file: Path | None = None):
        self.file = Path(file or paths.STATE / "shield.json")

    def load(self) -> list[dict]:
        try:
            raw = json.loads(self.file.read_text("utf-8"))
        except (OSError, ValueError):
            return []
        out = []
        for e in raw if isinstance(raw, list) else ():
            if isinstance(e, dict) and isinstance(e.get("at"), (int, float)) and isinstance(e.get("title"), str) and isinstance(e.get("id"), int):
                marks = [m for m in e.get("marks") or [] if isinstance(m, list) and len(m) == 2 and isinstance(m[0], int) and m[0] > 1 and isinstance(m[1], str) and m[1]]
                out.append({"id": e["id"], "at": e["at"], "kind": str(e.get("kind", "")), "title": e["title"], "text": str(e.get("text", "")), "marks": marks, "files": [str(f) for f in e.get("files") or []], "state": str(e.get("state", ""))})
        return out

    def save(self, items: list[dict], now: float | None = None):
        now = now or time.time()
        paths.atomic_write(self.file, json.dumps([e for e in items if e["at"] > now - KEEP][-MOST:], ensure_ascii=False), 0o600)

    def add(self, kind: str, title: str, text: str = "", marks=(), files=(), state: str = "", now: float | None = None) -> dict:
        items, now = self.load(), now or time.time()
        e = {"id": max([int(now * 1000), *(x["id"] + 1 for x in items)]), "at": now, "kind": kind, "title": title, "text": text, "marks": list(marks), "files": list(files), "state": state}
        self.save([*items, e], now)
        return e

    def settle(self, ident: int, state: str) -> dict | None:
        """The person decided about a halted program: "ended" or "allowed"."""
        items = self.load()
        e = next((x for x in items if x["id"] == ident and x["state"] == "halted"), None)
        if e:
            send_all = [signal.SIGKILL] if state == "ended" else [signal.SIGCONT]
            for sig in send_all:
                watcher.send(e["marks"], sig)
            e["state"] = state
            self.save(items)
        return e

    def forget(self):
        """The list, but not a program that is still halted: it would stay so with nobody knowing."""
        self.save([e for e in self.load() if e["state"] == "halted" and still(e)])


def still(e: dict) -> bool:
    """Whether a halted program is there yet."""
    return any(watcher.begun(pid) == start for pid, start in e["marks"])


def told(event: dict) -> tuple[str, str, str]:
    """(kind, title, text) in words, for an event of the watcher."""
    kind = event["kind"]
    if kind == "spoil":
        n, name = event["count"], event.get("name", "")
        where = os.path.basename(os.path.dirname(event["files"][-1])) if event.get("files") else ""
        first = f"At least {n} documents{f' in “{where}”' if where else ''} were turned into something no program can read."
        if event.get("marks"):
            return kind, f"“{name}” was halted", first + " It does nothing until you decide. If you encrypt your files with it yourself, let it go on."
        return kind, "Documents are being spoiled", first + " Which program did it couldn't be told for certain, so none was halted. Unplug backup drives, and look at what you started last."
    if kind == "keyboard":
        return kind, f"A new keyboard: {event['name']}", "If you did not just plug in a keyboard, pull it out: a stick can pretend to be one and type commands."
    name = os.path.basename(event["path"])
    if event["path"].endswith(".desktop"):
        return kind, f"“{entry_name(event['path'])}” starts by itself from now on", "It is now among what starts when you sign in."
    return kind, f"{name} was changed", "What stands in it runs every time you sign in or open a terminal."


def entry_name(path: str) -> str:
    try:
        return next(line[5:].strip() for line in Path(path).read_text("utf-8", "replace").splitlines() if line.startswith("Name=")) or Path(path).stem
    except (OSError, StopIteration):
        return Path(path).stem


def says(path: str) -> str:
    """What a file that starts by itself comes down to, to tell a real change from the same thing written again. "" when it starts nothing."""
    try:
        text = Path(path).read_text("utf-8", "replace")
    except OSError:
        return ""
    if path.endswith(".desktop"):
        if re.search(r"(?m)^(Hidden=true|X-GNOME-Autostart-enabled=false)\s*$", text):
            return ""
        return "\n".join(line for line in text.splitlines() if line.startswith("Exec="))
    if text == guard.HELD.get(os.path.basename(path)):       # our own stand-in while an application with limits runs
        return ""
    return text


# -- permissions for a while
def lease(settings, ident: str, what: str, minutes: int, now: float | None = None) -> None:
    """Give an application what is switched off for it, until then."""
    if what not in guard.WHAT:
        raise ValueError("There is no such permission.")
    before = guard.rules_of(settings, ident)[what]
    if before == guard.ALL[what]:
        raise ValueError("It may do that already.")
    kept = leases(settings)
    kept.append({"app": ident, "what": what, "back": before, "until": (now or time.time()) + minutes * 60})
    apps = settings.get("privacy.apps")
    apps[ident] = {k: v for k, v in (apps.get(ident) or {}).items() if k != what}
    if not apps[ident]:
        apps.pop(ident)
    settings.update({"privacy.apps": apps, "privacy.leases": kept})
    guard.apply(settings, ident)


def leases(settings) -> list[dict]:
    return [x for x in settings.get("privacy.leases") if isinstance(x, dict) and isinstance(x.get("app"), str) and x.get("what") in guard.WHAT and isinstance(x.get("until"), (int, float))
            and (x.get("back") in guard.FILES if x["what"] == "files" else x.get("back") is False)]


def due(settings, now: float | None = None) -> list[dict]:
    """Take back what is over; the leases that ended. A lease whose permission was switched by hand since is dropped without a word."""
    now, out, left, failed = now or time.time(), [], [], []
    for x in leases(settings):
        if guard.rules_of(settings, x["app"])[x["what"]] != guard.ALL[x["what"]]:
            continue
        (out if x["until"] <= now else left).append(x)
    if len(left) != len(settings.get("privacy.leases")):
        apps = settings.get("privacy.apps")
        for x in out:
            apps[x["app"]] = {**(apps.get(x["app"]) or {}), x["what"]: x["back"]}
        settings.update({"privacy.apps": apps, "privacy.leases": left})
        for x in out:
            try:
                guard.apply(settings, x["app"])
            except (OSError, ValueError, subprocess.SubprocessError):
                failed.append(x)
        if failed:                                               # still open: said as it is, and tried again at the next look
            apps, kept = settings.get("privacy.apps"), leases(settings)
            for x in failed:
                rules = {k: v for k, v in (apps.get(x["app"]) or {}).items() if k != x["what"]}
                apps[x["app"]] = rules
                if not rules:
                    del apps[x["app"]]
            settings.update({"privacy.apps": apps, "privacy.leases": [*kept, *failed]})
    return [x for x in out if x not in failed]


# -- who talks to the network
LINE = re.compile(r'\(\("([^"]+)",pid=(\d+)')


def parse_network(text: str) -> dict[int, dict]:
    """{pid: {"name", "to": {address: count}, "waits": [ports]}} from `ss -tunapH`."""
    out: dict[int, dict] = {}
    for line in text.splitlines():
        m, parts = LINE.search(line), line.split()
        if not m or len(parts) < 6:
            continue
        e = out.setdefault(int(m[2]), {"name": m[1], "to": {}, "waits": []})
        peer, port = parts[5].rpartition(":")[0].strip("[]").removeprefix("::ffff:"), parts[4].rpartition(":")[2]
        if parts[1] in ("LISTEN", "UNCONN"):
            e["waits"].append(port)
        elif not peer.startswith("127.") and peer != "::1":
            e["to"][peer] = e["to"].get(peer, 0) + 1
    return out


def unit_app(pid: int) -> str:
    """The desktop's name for the application a program belongs to, from its scope: app-ashref-brave-485932.scope -> brave"""
    try:
        last = Path(f"/proc/{pid}/cgroup").read_text().strip().rsplit("/", 1)[-1]
    except OSError:
        return ""
    m = re.match(r"app-(?:ashref-|flatpak-|gnome-)?(.+?)(?:@[^.]*)?(?:-\d+)?\.(?:scope|service)$", last)
    return m[1].replace("\\x2d", "-") if m else ""


def network() -> list[dict]:
    """[{"app", "name", "to", "waits"}], the ones with most connections first; programs of other accounts can't be seen."""
    try:
        text = subprocess.run(["ss", "-tunapH"], capture_output=True, text=True, timeout=10, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    by: dict[str, dict] = {}
    for pid, e in parse_network(text).items():
        app = unit_app(pid)
        x = by.setdefault(app or e["name"], {"app": app, "name": e["name"], "to": {}, "waits": []})
        for a, n in e["to"].items():
            x["to"][a] = x["to"].get(a, 0) + n
        x["waits"] += [p for p in e["waits"] if p not in x["waits"]]
    return sorted((x for x in by.values() if x["to"] or x["waits"]), key=lambda x: (-sum(x["to"].values()), x["name"]))


# -- programs in unusual places
def unusual(home: Path | None = None) -> list[dict]:
    """Programs of this account whose file lies where programs are rarely put by an installation, with the reason."""
    home, out = str(home or Path.home()), {}
    for pid in watcher.mine():
        try:
            exe = os.readlink(f"/proc/{pid}/exe")
        except OSError:
            continue
        why = place(exe, home)
        if why and exe not in out:
            out[exe] = {"pid": pid, "path": exe, "why": why}
    return list(out.values())


def place(exe: str, home: str) -> str:
    if exe.startswith("/memfd:"):
        return "It lies only in memory, not in any file"
    gone, exe = exe.endswith(" (deleted)"), exe.removesuffix(" (deleted)")
    if exe.startswith(("/tmp/", "/var/tmp/", "/dev/shm/")):
        return "It runs from a folder for temporary files" + (", and its file has been deleted" if gone else "")
    if exe.startswith(home + "/"):
        rest = exe[len(home) + 1:]
        if gone:
            return "Its file has been deleted or replaced since it started"
        if rest.startswith((".cache/", ".config/", ".local/share/Trash/")) or os.path.basename(exe).startswith("."):
            return "It runs from a hidden folder that isn't meant for programs"
    return ""
