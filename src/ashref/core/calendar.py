"""Calendar storage. Events live in a standard iCalendar file, so other programs can read them."""
from __future__ import annotations

import contextlib
import copy
import datetime as dt
import fcntl
import logging
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import icalendar
from dateutil.rrule import rrulestr

from . import paths

log = logging.getLogger("ashref.calendar")
REPEATS = {"": "Never", "DAILY": "Every day", "WEEKLY": "Every week", "MONTHLY": "Every month", "YEARLY": "Every year"}


@dataclass
class Event:
    uid: str
    title: str
    start: dt.datetime
    end: dt.datetime
    all_day: bool = False
    notes: str = ""
    repeat: str = ""
    rid: str = ""                        # the appointment of a series that this one stands for (its time there)
    excluded: frozenset = frozenset()    # times of a series on which there is nothing
    cancelled: bool = False
    raw: icalendar.Event | None = field(default=None, compare=False, repr=False)     # as it was read, with all we don't show

    @property
    def key(self) -> str:
        return f"{self.uid}\n{self.rid}" if self.rid else self.uid


def _local(value) -> dt.datetime:
    if isinstance(value, dt.datetime):
        return value.astimezone().replace(tzinfo=None) if value.tzinfo else value
    return dt.datetime.combine(value, dt.time())


def _value(e: Event, when: dt.datetime):
    return when.date() if e.all_day else when


def _event(c) -> Event:
    raw = c["DTSTART"].dt
    all_day = not isinstance(raw, dt.datetime)
    start = _local(raw)
    if "DTEND" in c:
        end = _local(c["DTEND"].dt)
    elif "DURATION" in c:
        end = start + c["DURATION"].dt
    else:
        end = start + (dt.timedelta(days=1) if all_day else dt.timedelta(hours=1))
    rule = c.get("RRULE")
    rule = rule[0] if isinstance(rule, list) else rule
    repeat = rule.to_ical().decode() if rule is not None else ""
    out = c.get("EXDATE", [])
    excluded = frozenset(_local(d.dt) for part in (out if isinstance(out, list) else [out]) for d in part.dts)
    rid = _local(c["RECURRENCE-ID"].dt).isoformat() if "RECURRENCE-ID" in c else ""
    # one without a name gets the same one at every reading, or it could not be found again after the next
    return Event(str(c.get("UID") or uuid.uuid5(uuid.NAMESPACE_URL, c.to_ical().decode("utf-8", "replace"))), str(c.get("SUMMARY", "Untitled")), start, end, all_day,
                 str(c.get("DESCRIPTION", "")), repeat.removeprefix("FREQ=") if repeat.count("=") == 1 else repeat,
                 rid, excluded, str(c.get("STATUS", "")).upper() == "CANCELLED", c)


class Calendar:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else paths.DATA / "calendar.ics"
        self.events: dict[str, Event] = {}          # by Event.key: the uid, for a changed appointment of a series also its time
        self.error = ""
        self._others: list = []                     # time zones, tasks and the like: written back as they were
        self._head: dict = {}
        self._load()
        if self._notice.exists():                   # whoever found the damage may have had no window to say it in
            with contextlib.suppress(OSError, UnicodeDecodeError):
                self.error = self._notice.read_text("utf-8")

    @property
    def _notice(self) -> Path:
        return self.path.with_name(f".{self.path.name}.damaged")

    def seen_error(self) -> None:
        """The person has been told."""
        self._notice.unlink(missing_ok=True)

    def _load(self) -> None:
        self.events, self._others, self._head = {}, [], {}
        if not self.path.exists():
            return
        try:
            cal = icalendar.Calendar.from_ical(self.path.read_bytes())
            self.events = {e.key: e for e in self._events(cal)}
        except (ValueError, OSError) as e:
            keep = self.path.with_suffix(f".damaged-{dt.datetime.now():%Y%m%d%H%M%S}.ics")
            self.path.rename(keep)
            self.error = f"The calendar file was damaged. It was kept as {keep.name}."
            with contextlib.suppress(OSError):          # a full drive: then it is only said here
                paths.atomic_write(self._notice, self.error)
            log.error("%s (%s)", self.error, e)
            return
        self._others = [c for c in cal.subcomponents if c.name != "VEVENT" or "DTSTART" not in c]
        self._head = {k: v for k, v in cal.items() if k not in ("PRODID", "VERSION")}

    @staticmethod
    def _events(cal) -> list[Event]:
        return [_event(c) for c in cal.walk("VEVENT") if "DTSTART" in c]

    @staticmethod
    def parse(data: bytes) -> list[Event]:
        return Calendar._events(icalendar.Calendar.from_ical(data))

    @contextlib.contextmanager
    def _writing(self):
        """One program at a time, and each on top of what is in the file now: the app, the assistant and others write."""
        paths.ensure(self.path.parent)
        with open(self.path.with_name(f".{self.path.name}.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self._load()
            yield
            self.save()

    @staticmethod
    def entry(e: Event) -> icalendar.Event:
        if e.raw is None:
            c, was = icalendar.Event(), None
            c.add("uid", e.uid)
        else:
            c, was = copy.deepcopy(e.raw), _event(e.raw)     # only what was changed is written anew
            if "UID" not in c:
                c.add("uid", e.uid)

        def new(name, value):
            c.pop(name, None)
            if value:
                c.add(name, value)
        if was is None or "DTSTAMP" not in c or e != was:
            new("dtstamp", dt.datetime.now(dt.timezone.utc))
        if was is None or e.title != was.title:
            new("summary", e.title)
        if was is None or (e.start, e.end, e.all_day) != (was.start, was.end, was.all_day):
            c.pop("duration", None)
            new("dtstart", _value(e, e.start))
            new("dtend", _value(e, e.end))
        if was is None or e.notes != was.notes:
            new("description", e.notes)
        if was is None or e.repeat != was.repeat:
            rule = e.repeat if "=" in e.repeat else f"FREQ={e.repeat}"
            new("rrule", icalendar.vRecur.from_ical(rule) if e.repeat else None)
        if was is None or e.excluded != was.excluded:
            new("exdate", [_value(e, d) for d in sorted(e.excluded)])
        if e.rid and (was is None or e.rid != was.rid):
            new("recurrence-id", _value(e, dt.datetime.fromisoformat(e.rid)))
        return c

    def one(self, e: Event, when: dt.datetime) -> str:
        """This appointment alone, for a phone: at the time of this occurrence, without what a small code has no room for."""
        once = Event(e.uid, e.title, when, when + (e.end - e.start), e.all_day, e.notes[:300], "")
        entry = self.entry(once)
        for name in ("uid", "dtstamp"):                  # a phone gives it its own; without them the squares of the code are half as many
            entry.pop(name, None)
        return entry.to_ical().decode().strip()

    def dump(self) -> bytes:
        cal = icalendar.Calendar()
        cal.add("prodid", "-//Ashref OS//Calendar//EN")
        cal.add("version", "2.0")
        for name, value in self._head.items():
            cal[name] = value
        for c in self._others:
            cal.add_component(c)
        for e in self.events.values():
            cal.add_component(self.entry(e))
        return cal.to_ical()

    def save(self) -> None:
        paths.atomic_write(self.path, self.dump())

    def put(self, title, start, end, all_day=False, notes="", repeat="", uid=None, rid="") -> Event:
        if not title.strip():
            raise ValueError("Give the event a title.")
        if all_day:
            start = dt.datetime.combine(start.date(), dt.time())
            end = max(dt.datetime.combine(end.date(), dt.time()), start + dt.timedelta(days=1))
        elif end <= start:
            raise ValueError("The event must end after it starts.")
        e = Event(uid or f"{uuid.uuid4()}@ashref", title.strip(), start, end, all_day, notes, repeat, rid)
        with self._writing():
            if old := self.events.get(e.key):
                e.raw, e.excluded, e.cancelled = old.raw, old.excluded, old.cancelled
                if not rid and old.repeat:
                    self._follow(old, e)
            self.events[e.key] = e
        return e

    def _follow(self, old: Event, new: Event) -> None:
        """A series was moved or ended: its exceptions go with it."""
        changed = [x for x in self.events.values() if x.uid == new.uid and x.rid]
        for x in changed:
            del self.events[x.key]
        if not new.repeat:
            new.excluded = frozenset()
            return
        by = new.start - old.start
        new.excluded = frozenset(d + by for d in old.excluded)
        for x in changed:
            x.rid = (dt.datetime.fromisoformat(x.rid) + by).isoformat()
            self.events[x.key] = x

    def remove(self, uid: str, rid: str = "") -> None:
        """The whole event; with `rid` only that changed appointment of a series."""
        with self._writing():
            if not rid:
                self.events = {k: e for k, e in self.events.items() if e.uid != uid}
            elif self.events.pop(f"{uid}\n{rid}", None) and (series := self.events.get(uid)):
                series.excluded |= {dt.datetime.fromisoformat(rid)}          # or the old one would come back

    def merge(self, data: bytes) -> int:
        try:
            cal = icalendar.Calendar.from_ical(data)
            new = self._events(cal)
        except ValueError as e:
            raise ValueError("This isn't a valid iCalendar file.") from e
        with self._writing():
            series = {e.uid for e in new if not e.rid}           # these come whole and replace what was there
            self.events = {k: e for k, e in self.events.items() if e.uid not in series} | {e.key: e for e in new}
            zones = {str(c.get("TZID")) for c in self._others if c.name == "VTIMEZONE"}
            self._others += [c for c in cal.walk("VTIMEZONE") if str(c.get("TZID")) not in zones]
        return len({e.uid for e in new})

    def between(self, first: dt.datetime, last: dt.datetime) -> list[tuple[dt.datetime, Event]]:
        """Occurrences that overlap [first, last), repeats expanded, in order."""
        out = []
        moved: dict[str, set] = {}
        for e in self.events.values():
            if e.rid:
                moved.setdefault(e.uid, set()).add(dt.datetime.fromisoformat(e.rid))
        for e in self.events.values():
            if e.rid and e.cancelled:
                continue
            length = e.end - e.start
            skip = e.excluded | moved.get(e.uid, set()) if e.repeat else set()
            if not e.repeat:
                if e.start < last and e.end > first:
                    out.append((e.start, e))
                continue
            rule = e.repeat if "=" in e.repeat else f"FREQ={e.repeat}"
            try:
                naive = ";".join(p.rstrip("Z") if p.startswith("UNTIL=") else p for p in rule.split(";"))
                out += [(s, e) for s in rrulestr(naive, dtstart=e.start).between(first - length, last, inc=True)
                        if s < last and s + length > first and s not in skip]
            except (ValueError, TypeError):
                log.warning("cannot expand repeat rule %r", rule)
                if e.start < last and e.end > first and e.start not in skip:
                    out.append((e.start, e))
        return sorted(out, key=lambda x: (x[0], x[1].title))
