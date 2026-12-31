"""Why is it slow, hot, or losing its charge? Looks at the computer for a few seconds and answers with a cause, what shows it, and one thing
that can be done about it.

Every application the desktop starts has a control group of its own, so what all its processes use together can be read there. The kernel says how
long programs had to wait for the processor, for memory and for the drive (/proc/pressure): that is what "slow" means, and a high number of percent
alone isn't. Where nothing stands out the answer is that nothing stands out. Nothing is changed here and nothing leaves the computer."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

LOOK = 4.0                             # seconds between the two looks
SLOW, HOT, BATTERY = "slow", "hot", "battery"
QUESTIONS = {SLOW: "Why is it slow?", HOT: "Why is it hot?", BATTERY: "Why does the battery go down?"}
SCOPE = re.compile(r"app-(?:ashref-|flatpak-|gnome-)?(.+?)(?:-\d+)?\.(?:scope|service)$")


@dataclass
class Cause:
    question: str
    weight: float                      # how sure it is that this is what the person feels: the largest is told first
    title: str
    shows: str                         # what was measured
    advice: str = ""
    action: str = ""                   # processes, storage, power-saver, balanced, brightness: what the key beside it does


@dataclass
class Look:
    at: float
    groups: dict[str, tuple[int, int, int]] = field(default_factory=dict)      # name: processor time in µs, memory in bytes, a process of it
    waits: dict[str, int] = field(default_factory=dict)                        # cpu, memory, io: µs somebody had to wait since the start
    throttled: int = 0


@dataclass
class Facts:
    seconds: float
    threads: int
    use: list[tuple[str, float, int]]                 # name, share of the whole processor in percent, memory
    waits: dict[str, float]                           # percent of the time
    throttled: int = 0
    heat: float | None = None                         # degrees, and from where on the maker calls it too hot
    limit: float = 100.0
    memory_free: float = 1.0                          # share that is still to be had
    swapped: int = 0
    disk_free: int = 1 << 40
    battery: dict | None = None                       # {"watt", "percent", "charging"}
    screen: int | None = None                         # brightness in percent
    profile: str = ""


def _read(p: Path) -> str:
    try:
        return p.read_text()
    except (OSError, ValueError):
        return ""


def _number(text: str, key: str) -> int:
    m = re.search(rf"^{key} (\d+)", text, re.M)
    return int(m[1]) if m else 0


def plain(group: str) -> str:
    """app-ashref-brave-485932.scope -> brave"""
    m = SCOPE.match(group)
    return (m[1] if m else group.rsplit(".", 1)[0]).replace("\\x2d", "-")


def called(name: str, pid: int, proc: Path = Path("/proc")) -> str:
    """A name a person knows. Our own applications all start as `ashref-app`; which one it is stands in its command."""
    argv = [a for a in _read(proc / str(pid) / "cmdline").split("\0") if a] if pid else []
    if "llama-server" in " ".join(argv[:1]):
        return "Assistant (model on this computer)"
    for a in argv:
        if m := re.fullmatch(r"ashref\.(?:apps|shell|settings)\.(\w+)(?:\.main)?", a):
            return {"main": "Desktop", "memos": "Voice memos", "hub": "System Hub", "monitor": "System Monitor"}.get(m[1], m[1].replace("_", " ").capitalize())
    if re.fullmatch(r"session-\d+", name):                # what draws all windows, and what began with the sign-in
        return "Desktop"
    own = {"ashref-shell": "Desktop", "user": "Services of the session"}
    return own.get(name) or re.sub(r"^(?:org|com|io|net)\.[\w-]+\.", "", name).replace("-", " ").strip().capitalize() or name


def groups(root: Path = Path("/sys/fs/cgroup"), uid: int | None = None) -> dict[str, tuple[int, int, int]]:
    uid = os.getuid() if uid is None else uid
    mine = root / f"user.slice/user-{uid}.slice"
    found: dict[str, tuple[int, int, int]] = {}
    places = [*(mine / f"user@{uid}.service/app.slice").glob("*.s[ce][or][pv]*"), *(mine / f"user@{uid}.service/session.slice").glob("*.service"),
              *mine.glob("session-*.scope"), *(root / "system.slice").glob("*.service")]
    for d in places:
        spent = _number(_read(d / "cpu.stat"), "usage_usec")
        stat = _read(d / "memory.stat")
        pids = _read(d / "cgroup.procs").split()
        if not pids:
            continue
        found[d.name] = (spent, sum(_number(stat, k) for k in ("anon", "shmem")), int(pids[0]))
    return found


def waits(root: Path = Path("/proc/pressure")) -> dict[str, int]:
    out = {}
    for what in ("cpu", "memory", "io"):
        if m := re.search(r"^some .*total=(\d+)", _read(root / what), re.M):
            out[what] = int(m[1])
    return out


def look() -> Look:
    cool = "/sys/devices/system/cpu/cpu0/thermal_throttle/package_throttle_count"
    return Look(time.monotonic(), groups(), waits(), int(_read(Path(cool)).strip() or 0))


def drain(root: Path = Path("/sys/class/power_supply")) -> dict | None:
    """What the battery gives at this moment."""
    for b in sorted(root.glob("*")):
        if _read(b / "type").strip() != "Battery" or _read(b / "scope").strip() == "Device":
            continue
        n = lambda k: abs(int(_read(b / k).strip() or 0))                            # noqa: E731, B023
        try:
            watt = n("power_now") / 1e6 or n("current_now") * n("voltage_now") / 1e12
            return {"watt": watt, "percent": n("capacity"), "charging": _read(b / "status").strip() != "Discharging"}
        except ValueError:
            return None
    return None


def compare(a: Look, b: Look, name=called) -> Facts:
    seconds, threads = max(0.1, b.at - a.at), os.cpu_count() or 1
    use: dict[str, list] = {}
    for g, (spent, memory, pid) in b.groups.items():
        part = max(0, spent - a.groups[g][0]) / 1e4 / seconds / threads if g in a.groups else 0.0
        one = use.setdefault(name(plain(g), pid), [0.0, 0])
        one[0] += part
        one[1] += memory
    return Facts(seconds, threads, sorted(((n, p, m) for n, (p, m) in use.items()), key=lambda x: -x[1]),
                 {k: min(100.0, max(0, b.waits[k] - a.waits.get(k, b.waits[k])) / 1e4 / seconds) for k in b.waits}, max(0, b.throttled - a.throttled))


def measure(seconds: float = LOOK, profile: str = "") -> Facts:
    """Takes that long: call it on a thread."""
    import psutil

    from . import system
    a = look()
    time.sleep(seconds)
    f = compare(a, look())
    memory = psutil.virtual_memory()
    f.memory_free, f.swapped = memory.available / memory.total, psutil.swap_memory().used
    f.disk_free = psutil.disk_usage(str(Path.home())).free
    heats = [(t.current, t.high or t.critical or 100.0) for k, v in (psutil.sensors_temperatures() or {}).items() if k in ("coretemp", "k10temp", "zenpower", "cpu_thermal") for t in v]
    if heats:
        f.heat, f.limit = max(heats)
    f.battery, f.screen, f.profile = drain(), system.backlight(), profile
    return f


def size(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def causes(f: Facts) -> list[Cause]:
    """The answers, the most likely first for each question."""
    out: list[Cause] = []
    top = f.use[0] if f.use else ("", 0.0, 0)
    one = 100 / f.threads                              # a program that keeps one thread busy: often all it can use
    big = max(f.use, key=lambda u: u[2], default=("", 0.0, 0))
    say = lambda *a: out.append(Cause(*a))             # noqa: E731
    wait = f.waits.get
    if f.memory_free < 0.12 or wait("memory", 0) > 5:
        say(SLOW, 60 + wait("memory", 0) + (0.12 - min(0.12, f.memory_free)) * 200, "The memory is nearly full",
            f"{f.memory_free * 100:.0f} % is left. {big[0]} holds {size(big[2])}, the most of all." + (f" {size(f.swapped)} had to be put on the drive." if f.swapped > 3e8 else ""),
            f"Close {big[0]}, or some of its tabs or files.", "processes")
    if wait("cpu", 0) > 15 and top[1] > 0.8 * one:
        say(SLOW, 30 + wait("cpu", 0), f"{top[0]} keeps the processor busy",
            f"It uses {top[1]:.0f} % of the whole processor, and other programs had to wait during {wait('cpu', 0):.0f} % of the time.", "Let it finish, or close it.", "processes")
    if wait("io", 0) > 20:
        say(SLOW, 25 + wait("io", 0), "Programs wait for the drive", f"During {wait('io', 0):.0f} % of the time somebody waited for it.", "A copy, an update or a search is at work. It gets better by itself when that has ended.")
    if f.disk_free < 3e9:
        say(SLOW, 50, "The drive is nearly full", f"{size(f.disk_free)} is left. Programs need room for what they put aside.", "Delete what you don't need any more.", "storage")
    if f.throttled:
        say(SLOW, 45, "The processor slows itself down because of the heat", f"It did so {f.throttled} times within {f.seconds:.0f} seconds.", f"It gets better when {top[0]} has less to do." if top[1] > 30 else "Give it air: on a table instead of a blanket.")
    if f.profile == "power-saver" and wait("cpu", 0) > 8:
        say(SLOW, 28, "The power saver is on", f"It holds the processor back, and programs waited during {wait('cpu', 0):.0f} % of the time.", "The balanced mode is faster.", "balanced")
    if f.heat is not None and f.heat >= min(80.0, 0.8 * f.limit):
        busy = top[1] > 5
        say(HOT, f.heat, f"{top[0]} makes it warm" if busy else "It is hot, and no program is the reason",
            f"The processor has {f.heat:.0f} °C." + (f" {top[0]} uses {top[1]:.0f} % of it, the most of all." if busy else " No program uses more than 5 % of it."),
            "Close it if you don't need it." if busy else "Look whether something covers its openings.", "processes" if busy else "")
    if (b := f.battery) and not b["charging"] and b["watt"] > 0:
        rest = f"The computer uses {b['watt']:.1f} W."
        if top[1] > max(4.0, 0.5 * one):
            say(BATTERY, 40 + top[1], f"{top[0]} uses the most", f"{rest} {top[0]} takes {top[1]:.0f} % of the processor.", "Close it if you don't need it.", "processes")
        if (f.screen or 0) >= 75:
            say(BATTERY, 30 + (f.screen - 75) / 2, "The screen is bright", f"{rest} The brightness is at {f.screen} %, and the screen is one of the largest users.", "Half of it is enough in most rooms.", "brightness")
        if f.profile == "performance":
            say(BATTERY, 45, "The performance mode is on", f"{rest} The processor is kept at full speed.", "The balanced mode takes less.", "balanced")
        elif f.profile == "balanced" and b["percent"] <= 30:
            say(BATTERY, 20, f"{b['percent']} % is left", rest, "The power saver makes it last longer.", "power-saver")
    return sorted(out, key=lambda c: -c.weight)


FELL = re.compile(r"^(\S+?)\.(service|scope): Failed with result '(core-dump|oom-kill|watchdog)'")
MEANS = {"core-dump": "crashed", "oom-kill": "was ended because the memory was full", "watchdog": "did not answer any more"}


def fallen(lines) -> list[tuple[float, str, str]]:
    """(when, who, what happened) from the journal's lines in JSON, the latest first."""
    out = []
    for line in lines:
        try:
            x = json.loads(line)
            when, text = int(x["__REALTIME_TIMESTAMP"]) / 1e6, x["MESSAGE"]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(text, str) and (m := FELL.match(text)):
            out.append((when, called(plain(f"{m[1]}.{m[2]}"), 0), MEANS[m[3]]))
    return sorted(out, reverse=True)


def falls(days: int = 7) -> list[tuple[float, str, str]]:
    """What the journal of this person says about services and applications that ended badly. Raises OSError when it can't be read."""
    p = subprocess.run(["journalctl", "--user", "--no-pager", "-o", "json", f"--since=-{days}d", "-g", "Failed with result '(core-dump|oom-kill|watchdog)'"], capture_output=True, text=True, timeout=20)
    if p.returncode and p.stderr.strip():
        raise OSError(p.stderr.strip())
    return fallen(p.stdout.splitlines())


def main() -> int:
    f = measure()
    found = causes(f)
    for q, text in QUESTIONS.items():
        print(text)
        for c in [c for c in found if c.question == q] or [None]:
            print(f"  {c.title}. {c.shows} {c.advice}" if c else "  Nothing stands out.")
    print("Used most:", ", ".join(f"{n} {p:.1f} % / {size(m)}" for n, p, m in f.use[:5]))
    for when, who, what in falls():
        print(time.strftime("%d %b %H:%M", time.localtime(when)), who, what)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
