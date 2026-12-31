"""The first page of the Security Center in words anybody understands: one sentence on the whole, what there is to do, and a line for each area.

Only turns readings into words (core/security.py, core/guardian.py and others read); it says no more than they do. A protection that is off
is always named: as something to do where a press here changes it, else as something that could be stronger."""
from __future__ import annotations

from dataclasses import dataclass, field

from .security import ATTENTION, GOOD, INFO, Check


@dataclass(frozen=True)
class Todo:
    key: str
    title: str
    text: str
    button: str
    go: str            # a page, or "firewall-on", "updates-on": done here


@dataclass
class Front:
    state: str
    title: str
    text: str
    todos: list[Todo] = field(default_factory=list)
    hints: list[Todo] = field(default_factory=list)
    areas: dict[str, tuple[str, str]] = field(default_factory=dict)       # area -> (words, state)


# What a person at the keyboard can change now.
TODO = {
    "firewall": ("The firewall is off", "Other computers in the same network can reach this one.", "Turn it on", "firewall-on"),
    "updates": ("Updates don't come by themselves", "Repairs for known faults wait until you fetch them.", "Turn it on", "updates-on"),
    "channel": ("Ashref OS can't fetch its new versions", "The place they come from doesn't answer as it should.", "Look", "updates"),
    "account": ("No password at the start", "Whoever switches this computer on is in.", "Change", "users"),
    "lock": ("The screen never locks", "Whoever sits down here has all that is yours.", "Change", "lock"),
    "lockout": ("Passwords can be guessed without pause", "Nothing slows down somebody who tries one after the other.", "Look", "entry"),
    "apparmor": ("Programs aren't held in their limits", "A program that was broken into could reach more than it should.", "Look", "apparmor"),
}
# What is chosen while installing, or in the computer's own menu before the system starts.
HINT = {
    "encryption": ("The drive isn't encrypted", "Whoever takes the drive out can read your files. It can only be chosen while installing.", "Read more", "encryption"),
    "secure-boot": ("Secure Boot is off", "It checks that nobody swapped the system before it starts. It is turned on in the computer's own setup menu.", "Read more", "boot"),
    "kernel": ("A protection deep in the system differs", "Some settings of the kernel are not as Ashref OS sets them.", "Read more", "kernel"),
}


def many(n: int, one: str, more: str = "") -> str:
    return f"{n} {one if n == 1 else more or one + 's'}"


def ago(seconds: float) -> str:
    days = int(seconds // 86400)
    return "today" if days < 1 else "yesterday" if days == 1 else f"{days} days ago"


def front(checks: list[Check], halted: int = 0, reports: int = 0, waiting: list[dict] | None = None, age: float | None = None, off: tuple = (),
          users: tuple = (), kept: int | None = None, backup: float | None = None, lock_after: int = 0) -> Front:
    """`waiting`: updates that wait, None while that is being read; `age`: hours since the lists were fetched; `off`: of camera and microphone,
    those switched off; `users`: programs that use one now; `kept`: snapshots, None when unknown; `backup`: seconds since the last one."""
    by = {c.key: c for c in checks}
    todos = [Todo("halted", many(halted, "program is halted", "programs are halted"), "It changed many of your documents within seconds. It does nothing until you decide.", "Decide", "watch")] if halted else []
    todos += [Todo(k, *TODO[k]) for k in TODO if k in by and by[k].state == ATTENTION]
    urgent = [p for p in waiting or () if p["security"]]
    if urgent:
        todos.append(Todo("holes", f"{many(len(urgent), 'repair')} wait{'s' if len(urgent) == 1 else ''}", "Faults that are known, and that an update closes.", "Install", "store"))
    hints = [Todo(k, *HINT[k]) for k in HINT if k in by and by[k].state == ATTENTION]
    # one that is new and has no words here yet is still said
    hints += [Todo(c.key, c.title, c.text, "Read more", "checks") for c in checks if c.state == ATTENTION and c.key not in TODO and c.key not in HINT]
    good = sum(c.state == GOOD for c in checks)

    areas = {}
    wall = by.get("firewall")
    areas["firewall"] = ("Not known now", INFO) if wall is None or wall.state == INFO else ("Nobody comes in without your OK", GOOD) if wall.state == GOOD else ("The door is open", ATTENTION)
    areas["privacy"] = (f"In use by {', '.join(sorted(set(users))[:2])}", INFO) if users else (
        "Both are switched off" if len(off) == 2 else f"The {off[0]} is switched off" if off else "Neither is in use now", GOOD)
    if urgent:
        areas["updates"] = (f"{many(len(urgent), 'repair')} wait{'s' if len(urgent) == 1 else ''}", ATTENTION)
    elif "updates" in by and by["updates"].state == ATTENTION:
        areas["updates"] = ("They don't come by themselves", ATTENTION)
    elif waiting is None:
        areas["updates"] = ("Looking…", INFO)
    elif age is None or age > 24 * 7:
        areas["updates"] = ("Not checked for a while", INFO)
    else:
        areas["updates"] = ("All repairs are in", GOOD)
    areas["watch"] = (many(halted, "program waits", "programs wait") + " for you", ATTENTION) if halted else (f"{many(reports, 'message')} in 30 days", INFO) if reports else ("Nothing unusual in 30 days", GOOD)
    entry = [by[k] for k in ("account", "lock", "lockout") if k in by]
    minutes = max(1, round(lock_after / 60))
    areas["entry"] = ("Look at this", ATTENTION) if any(c.state == ATTENTION for c in entry) else (f"Locks after {many(minutes, 'minute')}" if lock_after else "Asked at every start", GOOD if entry else INFO)
    areas["recovery"] = (f"Your files: copied {ago(backup)}", GOOD) if backup is not None else ("Your files have no copy yet", INFO)

    if not checks:
        return Front(INFO, "This couldn't be read", "Try again in a moment.", todos, hints, areas)
    on = f"{many(good, 'protection is', 'protections are')} on."
    if todos:
        return Front(ATTENTION, f"{many(len(todos), 'thing needs', 'things need')} you", f"{on} One press {'for each ' if len(todos) > 1 else ''}is enough." if all(t.go.endswith("-on") for t in todos) else on, todos, hints, areas)
    more = f" {many(len(hints), 'thing', 'things')} could be stronger, see below." if hints else " There is nothing you have to do."
    return Front(GOOD, "Looking good", on + more, todos, hints, areas)
