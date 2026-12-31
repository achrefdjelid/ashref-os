"""What is always opened together: files, and applications. When one is opened, the shell offers the others (ashref.shell.flow).

For each it keeps what was there at its last openings. Files count as together when they are open at the same time; applications only when they were
opened within a few minutes of each other, or one that runs all day would belong to everything. Flow tells it what is open, so private windows are
not in it. Everything is in one file that only this account can read, and one press empties it."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import paths

TIMES, LAST = 3, 5             # with it at so many of the last openings
MOST, PARTNERS, DAYS = 300, 12, 90
NEAR = 300                     # seconds between the openings of two applications
TIRED = 2                      # offered so often without an answer: not again
APP = "app:"


def file() -> Path:
    return paths.DATA / "together.json"


def names(windows: list[dict], belongs=lambda app: True) -> dict[str, str]:
    """What is open: {name: the windows it is in}. A window with files counts as those files, any other as its application, if that `belongs`."""
    out: dict[str, list[int]] = {}
    for w in windows:
        files = [u for u in w["holds"] if u.startswith("file://") and not os.path.isdir(unquote(urlsplit(u).path))]
        for name in files or ([APP + w["app"]] if belongs(w["app"]) else []):
            out.setdefault(name, []).append(w["id"])
    return {n: " ".join(map(str, sorted(ids))) for n, ids in out.items()}


def there(name: str) -> bool:
    return name.startswith(APP) or os.path.isfile(unquote(urlsplit(name).path))


class Together:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else file()

    def load(self) -> dict:
        """{"known": {name: {"last", "runs": [[what was there at one opening], …], "no": {name: times}}}, "open": {name: {"at", "in"}}, "session"}"""
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            known = {u: {"last": float(f["last"]), "runs": [[str(x) for x in r] for r in f["runs"]], "no": {str(k): int(v) for k, v in f["no"].items()}} for u, f in raw["known"].items()}
            return {"known": known, "open": {u: {"at": float(o["at"]), "in": str(o["in"])} for u, o in raw["open"].items()}, "session": str(raw["session"])}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {"known": {}, "open": {}, "session": ""}

    def save(self, data: dict) -> None:
        paths.ensure(self.path.parent)
        paths.atomic_write(self.path, json.dumps(data, ensure_ascii=False))
        os.chmod(self.path, 0o600)

    def see(self, now_open: dict[str, str], session: str, now: float | None = None) -> dict[str, list[str]]:
        """What is open now (see `names`). Returns, for each that was just opened, those that usually are opened with it and aren't there."""
        now, data = time.time() if now is None else now, self.load()
        known, before = data["known"], data["open"] if data["session"] == session else {}
        if data["session"] == session and {n: o["in"] for n, o in before.items()} == now_open:
            return {}

        def anew(name: str) -> bool:                     # closed and opened again between two looks: none of its windows is one of before
            return name not in before or not set(now_open[name].split()) & set(before[name]["in"].split())
        fresh = [n for n in sorted(now_open) if anew(n)]
        offers = {n: self.partners(known[n], now_open) for n in fresh if n in known}
        open_ = {n: {"at": now if n in fresh else before[n]["at"], "in": now_open[n]} for n in sorted(now_open)}
        for n in fresh:
            k = known.setdefault(n, {"last": now, "runs": [], "no": {}})
            k["runs"] = [*k["runs"], []][-LAST:]
        for n in open_:
            k = known.setdefault(n, {"last": now, "runs": [[]], "no": {}})
            k["last"] = now
            for other in open_:
                near = not (n.startswith(APP) or other.startswith(APP)) or abs(open_[n]["at"] - open_[other]["at"]) <= NEAR
                if other != n and near and other not in k["runs"][-1] and len(k["runs"][-1]) < PARTNERS:
                    k["runs"][-1].append(other)
                    k["no"].pop(other, None)             # opened with it again: an offer is welcome again
        kept = sorted((n for n in known if known[n]["last"] > now - DAYS * 86400), key=lambda n: -known[n]["last"])[:MOST]
        self.save({"known": {n: known[n] for n in kept}, "open": open_, "session": session})
        return {n: o for n, o in offers.items() if o}

    def expect(self, app: str, window: int, apps: dict[int, str], session: str) -> list[str]:
        """What usually is opened with this application, asked in the moment its window appears; `see` learns of the opening a little later, when the
        window has told what is in it. `apps`: {window: application} of everything open. Nothing for a second window, or one that was there before."""
        data = self.load()
        before = data["open"] if data["session"] == session else {}
        at = {n: {int(i) for i in o["in"].split() if i.isdigit()} for n, o in before.items()}
        if any(a == app and i != window for i, a in apps.items()) or any(window in ids for ids in at.values()):
            return []
        there_ = {APP + a for a in apps.values()} | {n for n, ids in at.items() if ids & set(apps)}
        return self.partners(data["known"][APP + app], there_) if APP + app in data["known"] else []

    @staticmethod
    def partners(k: dict, now_open) -> list[str]:
        count: dict[str, int] = {}
        for run in k["runs"]:
            for n in run:
                count[n] = count.get(n, 0) + 1
        good = [(c, n) for n, c in count.items() if c >= TIMES and n not in now_open and k["no"].get(n, 0) < TIRED and there(n)]
        return [n for _c, n in sorted(good, key=lambda x: (-x[0], x[1]))[:4]]

    def offered(self, name: str, others: list[str]) -> None:
        """Counted as unanswered; `see` takes it back when they are opened."""
        data = self.load()
        if k := data["known"].get(name):
            for o in others:
                k["no"][o] = k["no"].get(o, 0) + 1
            self.save(data)

    def forget(self) -> None:
        self.path.unlink(missing_ok=True)
