"""What the battery was used for: minutes of it for each program, per day, in one small file that never leaves this computer.

Once a minute, without the charger, the shell notes how much power the battery gives and how long each program kept the processor busy. No meter tells
what a single program takes. But when the processor has more to do the battery gives more, and from many such minutes one can see how much more: a line
through them (`line`). What the line says for a processor at rest is the screen and the rest; what is above it is shared among the programs by the time they
used. So it is an estimate, and it says nothing until the minutes differ enough to draw a line."""
from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import dataclass
from pathlib import Path

from . import paths

KEEP, SAMPLES, ENOUGH = 14, 600, 12          # days; minutes the line is drawn through; the fewest for one
MOST = 40                                    # programs per day


@dataclass
class Item:
    name: str
    minutes: float                           # of the battery


def file() -> Path:
    return paths.DATA / "receipt.json"


def read(path: Path | None = None) -> dict:
    """{"days": {date: {"minutes", "joule", "apps": {name: seconds of the processor}}}, "points": [[processor seconds per second, watt]]}"""
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0                 # noqa: E731
    try:
        raw = json.loads((path or file()).read_text("utf-8"))
        days = {}
        for k, d in raw["days"].items():
            if number(d["minutes"]) and number(d["joule"]):
                days[str(dt.date.fromisoformat(k))] = {"minutes": d["minutes"], "joule": d["joule"], "apps": {str(n): v for n, v in d["apps"].items() if number(v)}}
        return {"days": days, "points": [[p[0], p[1]] for p in raw["points"] if len(p) == 2 and all(map(number, p))][-SAMPLES:]}
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return {"days": {}, "points": []}


def write(data: dict, path: Path | None = None) -> None:
    target = path or file()
    paths.ensure(target.parent)
    paths.atomic_write(target, json.dumps(data, ensure_ascii=False))
    os.chmod(target, 0o600)


def clear(path: Path | None = None) -> None:
    (path or file()).unlink(missing_ok=True)


def add(seconds: float, watt: float, used: dict[str, float], today: dt.date | None = None, path: Path | None = None) -> None:
    """A stretch without the charger: how long, how much power, and the processor's seconds by program."""
    today, data = today or dt.date.today(), read(path)
    day = data["days"].setdefault(str(today), {"minutes": 0.0, "joule": 0.0, "apps": {}})
    day["minutes"] = round(day["minutes"] + seconds / 60, 2)
    day["joule"] = round(day["joule"] + watt * seconds, 1)
    for name, s in used.items():
        if s > 0.05:
            day["apps"][name] = round(day["apps"].get(name, 0.0) + s, 1)
    day["apps"] = dict(sorted(day["apps"].items(), key=lambda x: -x[1])[:MOST])
    data["points"] = [*data["points"], [round(sum(used.values()) / seconds, 3), round(watt, 2)]][-SAMPLES:]
    oldest = str(today - dt.timedelta(days=KEEP))
    data["days"] = {k: v for k, v in sorted(data["days"].items()) if k > oldest}
    write(data, path)


def line(points: list) -> tuple[float, float] | None:
    """(watt at rest, watt for each second per second of the processor), or None when the minutes don't show it."""
    n = len(points)
    if n < ENOUGH:
        return None
    mx, my = sum(p[0] for p in points) / n, sum(p[1] for p in points) / n
    spread = sum((p[0] - mx) ** 2 for p in points)
    if spread / n < 0.05 ** 2:                          # always the same load: nothing to compare
        return None
    slope = sum((p[0] - mx) * (p[1] - my) for p in points) / spread
    rest = my - slope * mx
    return (rest, slope) if slope > 0 and rest > 0 else None


def bill(day: dict, points: list) -> tuple[list[Item], float] | None:
    """(programs with their minutes, the minutes of the screen and the rest) for a day, or None when it can't be told yet. Together they are all the minutes."""
    found, minutes, joule = line(points), day["minutes"], day["joule"]
    if not found or minutes <= 0 or joule <= 0:
        return None
    cost = {n: s * found[1] for n, s in day["apps"].items()}
    part = min(1.0, 0.95 * joule / max(1e-9, sum(cost.values())))      # the line is of many days; no day gives away more than it had
    items = [Item(n, c * part / joule * minutes) for n, c in cost.items()]
    items.sort(key=lambda i: -i.minutes)
    return items, minutes - sum(i.minutes for i in items)


def used(a: dict, b: dict, name) -> dict[str, float]:
    """The processor's seconds by program between two looks at the groups (core/why.py groups)."""
    out: dict[str, float] = {}
    for g, (spent, _m, pid) in b.items():
        if g in a and spent > a[g][0]:
            n = name(g, pid)
            out[n] = out.get(n, 0.0) + (spent - a[g][0]) / 1e6
    return out


class Meter:
    """The shell's part of it: call `tick` once a minute on a thread."""

    def __init__(self, path: Path | None = None):
        self.path, self.last, self.watts = path, None, []

    def tick(self, now: float, battery: dict | None, groups: dict, name) -> bool:
        """Whether a minute was written down. The charger, a pause (sleep), or a battery that says nothing begin anew."""
        before, self.last = self.last, None
        if not battery or battery["charging"] or battery["watt"] <= 0:
            return False
        self.last = now, battery["watt"], groups
        if not before or not 20 <= now - before[0] <= 150:
            return False
        add(now - before[0], (before[1] + battery["watt"]) / 2, used(before[2], groups, name), path=self.path)
        return True
