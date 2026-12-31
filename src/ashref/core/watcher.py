"""Watches for three things that a person would want to hear of at once. The shell starts it as a program of its own (shell/shield.py), and
reads one line of JSON for each event:

* {"kind": "spoil"}: a program turns many documents into something that no program can read any more, one after another. That is what
  blackmail software does. The program is halted at that moment, not ended, and the person decides. Judged by what is in the files
  afterwards, so copying, unpacking, sorting or deleting many files is never taken for it.
* {"kind": "start"}: something added itself to what starts with the computer or with every terminal.
* {"kind": "keyboard"}: a keyboard that this computer has not seen before. A stick can pretend to be one, to type commands.

It is no virus scanner: it knows no malicious program by name. It reads the first kilobytes of files that were just written, keeps none of it and
sends nothing anywhere. It only halts programs of the person themselves, never the desktop."""
from __future__ import annotations

import ctypes
import json
import math
import os
import select
import signal
import socket
import struct
import sys
import time
from collections import Counter, deque
from pathlib import Path

CLOSE_WRITE, MOVED_FROM, MOVED_TO, CREATE, DELETE_SELF, ONLYDIR, NOFOLLOW, ISDIR = 0x8, 0x40, 0x80, 0x100, 0x400, 0x1000000, 0x2000000, 0x40000000
DEEP, MOST = 7, 6000                     # folders below folders, and how many are watched at most
SKIP = {"node_modules", "__pycache__", "venv", "target", "build", "dist"}
MANY, WITHIN = 10, 30.0                  # so many spoiled files within so many seconds
KNOWN = {"pdf": "pdf", "zip": "zip", "docx": "zip", "xlsx": "zip", "pptx": "zip", "odt": "zip", "ods": "zip", "odp": "zip", "epub": "zip", "jpg": "", "jpeg": "", "png": "", "gif": "", "webp": "", "heic": "", "bmp": "", "tif": "", "tiff": "",
         "mp4": "", "mov": "", "mkv": "", "avi": "", "webm": "", "m4a": "", "mp3": "", "flac": "", "ogg": "", "opus": "", "wav": "", "doc": "", "xls": "", "ppt": "", "rar": "", "7z": "", "gz": "", "xz": "", "psd": "",
         "txt": "text", "md": "text", "csv": "text", "json": "text", "xml": "text", "html": "text", "svg": "text", "tex": "text", "py": "text", "js": "text", "css": "text", "c": "text", "cpp": "text", "h": "text", "java": "text", "ino": "text", "rtf": "text", "srt": "text"}
MARKS = (b"%PDF", b"PK\x03\x04", b"PK\x05\x06", b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"BM", b"II*\0", b"MM\0*", b"\x1aE\xdf\xa3", b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa", b"\xff\xf1", b"\xff\xf9", b"fLaC", b"OggS", b"\xd0\xcf\x11\xe0",
         b"Rar!", b"7z\xbc\xaf", b"\x1f\x8b", b"\xfd7zXZ", b"8BPS", b"BZh", b"(\xb5/\xfd", b"\0\0\1\xba", b"\0\0\1\xb3", b"wOFF", b"wOF2")


def scatter(data: bytes) -> float:
    """How evenly the bytes are spread, in bits: about 8 for what is encrypted, 4 to 5 for text."""
    n = len(data)
    return -sum(c / n * math.log2(c / n) for c in Counter(data).values()) if n else 0.0


def readable(head: bytes) -> bool:
    """Whether some program knows this beginning."""
    return head.startswith(MARKS) or head[4:8] == b"ftyp" or head[:4] == b"RIFF" or head[257:262] == b"ustar"


def ending(name: str) -> tuple[str, str]:
    """(what the file was before something was hung on its name, what was hung on it): "a.pdf.locked" was a pdf."""
    parts = name.lower().split(".")
    if len(parts) > 1 and parts[-1] in KNOWN:
        return parts[-1], ""
    return (parts[-2], parts[-1]) if len(parts) > 2 and parts[-2] in KNOWN else ("", "")


def spoiled(path: str) -> bool:
    """A document by its name whose content is noise."""
    was, _more = ending(os.path.basename(path))
    if not was:
        return False
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            head = os.read(fd, 8192)
        finally:
            os.close(fd)
    except OSError:
        return False
    if len(head) < 256 or readable(head):
        return False
    if KNOWN[was] == "text" and b"\0" not in head[:2048]:
        try:
            head[:-4].decode("utf-8")
            return False
        except UnicodeDecodeError:
            pass
    # A short piece can't fill all 256 values: measured against what pure noise of this length reaches.
    n = len(head)
    return scatter(head) > min(7.2, math.log2(n) - 0.9 if n < 1024 else 7.2)


# -- which program it is
def status(pid: int) -> dict[str, str]:
    try:
        return dict(line.split(":\t", 1) for line in Path(f"/proc/{pid}/status").read_text().splitlines() if ":\t" in line)
    except OSError:
        return {}


def mine() -> list[int]:
    uid, out = os.getuid(), []
    for p in os.scandir("/proc"):
        if p.name.isdigit():
            try:
                if p.stat().st_uid == uid:
                    out.append(int(p.name))
            except OSError:
                continue
    return out


def written(pid: int) -> tuple[int, int]:
    """(bytes handed over to be written, bytes that reached files through memory), with those of its finished children."""
    try:
        d = dict(line.split(": ") for line in Path(f"/proc/{pid}/io").read_text().splitlines())
        return int(d["wchar"]), int(d["write_bytes"])
    except (OSError, KeyError, ValueError):
        return 0, 0


def opens(pid: int, tops: list[str]) -> bool:
    """Whether it has a file below the watched folders open to write."""
    try:
        for f in os.scandir(f"/proc/{pid}/fd"):
            link = os.readlink(f.path)
            if any(link.startswith(t + "/") for t in tops):
                flags = next(line for line in open(f"/proc/{pid}/fdinfo/{f.name}") if line.startswith("flags"))
                if int(flags.split()[1], 8) & 3:
                    return True
    except (OSError, StopIteration, ValueError):
        pass
    return False


def command(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").strip()
    except OSError:
        return ""


OURS = ("ashref.shell", "ashref.core.watcher", "wayfire", "dbus-daemon", "dbus-broker", "systemd", "pipewire", "wireplumber", "gtklock", "Xwayland", "xdg-", "gvfs", "at-spi", "gnome-keyring", "greetd")


def spared(pid: int) -> bool:
    """The desktop itself is never halted: then nobody could answer."""
    words = command(pid).split()
    return not words or pid in (1, os.getpid(), os.getppid()) or any(os.path.basename(words[0]).startswith(o) for o in OURS) or any(o in " ".join(words[:4]) for o in OURS[:2])


SAMPLE = 12                              # files looked into when hundreds were written at once
SURE = 6                                 # so many rounds in a row must fit before a program is halted


class Suspects:
    """Who does it. After every spoiled file it is looked at who has written, and how much. The one that wrote each time, and together as much
    as was spoiled, is it; or the one that each time had a file of these folders open to write. A single coincidence is never enough, and
    with two that fit nobody is halted."""

    def __init__(self, tops: list[str]):
        self.tops, self.bytes, self.largest = tops, 0, 0
        self.first = self.last = {p: written(p) for p in mine()}
        self.fit: Counter = Counter()
        self.seen: Counter = Counter()

    def look(self, sizes: list[int]):
        """One round: files of these sizes were spoiled since the last."""
        now = {p: written(p) for p in mine()}
        if sizes:
            self.bytes += sum(sizes)
            self.largest = max(self.largest, *sizes)
            slack = self.bytes * 0.3 + self.largest * 2
            for p, n in now.items():
                old, first = self.last.get(p, (0, 0)), self.first.get(p, (0, 0))
                if n == old or spared(p):
                    self.fit.pop(p, None)
                    continue
                fits = any(n[i] > old[i] and abs(n[i] - first[i] - self.bytes) <= slack for i in (0, 1))
                self.fit[p] = self.fit[p] + 1 if fits else 0
                self.seen[p] += opens(p, self.tops)
        self.last = now

    def worst(self) -> int | None:
        found = [p for p in self.last if self.fit[p] >= SURE or self.seen[p] >= SURE]
        if len(found) > 1:                               # of two that write alike, the one that was seen in these folders
            found = [p for p in found if self.seen[p]]
        return found[0] if len(found) == 1 else None

    def busy(self, pid: int) -> bool:
        """Whether it has written about as much as was spoiled, or more: not enough to halt it, but enough not to ask again about one that may go on."""
        return max(n - o for n, o in zip(written(pid), self.first.get(pid, (0, 0)))) >= self.bytes * 0.5


def family(pid: int) -> list[int]:
    """The program with everything it has started."""
    children: dict[int, list[int]] = {}
    for p in mine():
        children.setdefault(int(status(p).get("PPid", "0")), []).append(p)
    out, queue = [], [pid]
    while queue:
        p = queue.pop()
        if p not in out and not spared(p):
            out.append(p)
            queue += children.get(p, [])
    return out


def begun(pid: int) -> str:
    """When it was started: with this a number that was given to another program is not taken for it."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return ""


def send(marks: list, sig: int) -> int:
    """A signal to the programs of an event, [[number, start]], as far as they are still the same ones."""
    done = 0
    for pid, start in marks:
        if start and begun(pid) == start:
            try:
                os.kill(pid, sig)
                done += 1
            except OSError:
                continue
    return done


# -- watching
class Folders:
    def __init__(self, tops: list[str], quiet: list[str]):
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "inotify")
        self.at: dict[int, str] = {}
        self.tops, self.quiet = tops, quiet
        for t in tops:
            self.add(t, 0)
        above = {os.path.dirname(p) for p in (*tops, *quiet)}       # so that a folder that is made later, or made anew, is seen as well
        for q in dict.fromkeys((*quiet, *sorted(above - set(tops)))):          # only these, not what is below
            self.one(q)

    def one(self, path: str) -> bool:
        wd = self.libc.inotify_add_watch(self.fd, os.fsencode(path), CLOSE_WRITE | MOVED_TO | CREATE | ONLYDIR | NOFOLLOW)
        if wd >= 0:
            self.at[wd] = path
        return wd >= 0

    def add(self, path: str, depth: int):
        if len(self.at) >= MOST or depth > DEEP or not self.one(path):
            return
        try:
            below = [e.path for e in os.scandir(path) if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name not in SKIP]
        except OSError:
            return
        for b in below:
            self.add(b, depth + 1)

    def read(self) -> list[tuple[str, int]]:
        out = []
        while True:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                break
            except OSError:
                break
            i = 0
            while i + 16 <= len(data):
                wd, mask, _cookie, size = struct.unpack_from("iIII", data, i)
                name = data[i + 16:i + 16 + size].rstrip(b"\0")
                i += 16 + size
                folder = self.at.get(wd)
                if mask & 0x8000:                        # the watch is gone with its folder
                    self.at.pop(wd, None)
                elif folder and name:
                    path = os.path.join(folder, os.fsdecode(name))
                    if mask & ISDIR:
                        if path in self.tops:
                            self.add(path, 0)
                        elif path in self.quiet:
                            self.one(path)
                            try:
                                out += [(e.path, CLOSE_WRITE) for e in os.scandir(path) if e.is_file()]
                            except OSError:
                                pass                     # gone again before it could be read
                        elif any(folder == t or folder.startswith(t + "/") for t in self.tops) and mask & (CREATE | MOVED_TO) and not name.startswith(b".") and os.fsdecode(name) not in SKIP:
                            self.add(path, folder.count("/") - min(t.count("/") for t in self.tops) + 1 if self.tops else 0)
                    elif mask & (CLOSE_WRITE | MOVED_TO):
                        out.append((path, mask))
        return out


def keyboards(root: Path = Path("/sys/class/input")) -> dict[str, str]:
    """{maker:product: name} of the keyboards on a USB cable that can type letters."""
    out = {}
    for d in root.glob("input*"):
        try:
            if (d / "id/bustype").read_text().strip() != "0003" or (d / "capabilities/key").read_text().split()[-1] == "0":
                continue
            last = int((d / "capabilities/key").read_text().split()[-1], 16)
            if not all(last >> k & 1 for k in (16, 30, 44, 57)):               # Q, A, Z and the space bar
                continue
            out[f"{(d / 'id/vendor').read_text().strip()}:{(d / 'id/product').read_text().strip()}"] = (d / "name").read_text().strip()
        except (OSError, IndexError, ValueError):
            continue
    return out


def usb_socket():
    try:
        s = socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK, 15)
        s.bind((0, 1))
        return s
    except OSError:
        return None


class Watcher:
    def __init__(self, tops: list[str], starts: list[str], tell, clock=time.monotonic):
        self.folders = Folders(tops, [s for s in starts if not os.path.isfile(s)])
        self.starts, self.tell, self.clock = starts, tell, clock
        self.bad: deque[tuple[float, str]] = deque()
        self.suspects, self.allowed = None, {}

    def files(self):
        if self.gather():
            self.halt()
        if self.suspects and (not self.bad or self.bad[-1][0] < self.clock() - WITHIN):
            self.suspects = None

    def gather(self) -> bool:
        """Read what has happened; true once too many files are spoiled."""
        sizes, files = [], []
        for path, _mask in self.folders.read():
            if any(path == s or os.path.dirname(path) == s for s in self.starts):
                self.tell({"kind": "start", "path": path})
            elif not os.path.basename(path).startswith("."):
                files.append(path)
        if not files:
            return len(self.bad) >= MANY
        files = [p for p in dict.fromkeys(files) if ending(os.path.basename(p))[0]]
        if len(files) > 4 * SAMPLE:                      # a storm: some of them speak for all, or the looking would take longer than the spoiling
            some = files[::len(files) // SAMPLE]
            hit = files if sum(map(spoiled, some)) > len(some) * 0.8 else [p for p in some if spoiled(p)]
        else:
            hit = [p for p in files if spoiled(p)]
        now, known = self.clock(), {p for _t, p in self.bad}
        for path in hit:
            try:
                sizes.append(os.path.getsize(path))
            except OSError:                              # it has been given another name since
                continue
            if path not in known:
                self.bad.append((now, path))
        while self.bad and self.bad[0][0] < now - WITHIN:
            self.bad.popleft()
        if sizes and self.suspects:
            self.suspects.look(sizes)
        elif sizes:
            self.suspects = Suspects(self.folders.tops)
        return len(self.bad) >= MANY

    def halt(self):
        pid = self.suspects.worst()
        end = time.monotonic() + 1.5
        while pid is None and time.monotonic() < end:    # while it goes on
            select.select([self.folders.fd], [], [], 0.05)
            self.gather()
            pid = self.suspects.worst()
        free = [p for p, start in self.allowed.items() if begun(p) == start]
        if pid in free or pid is None and any(map(self.suspects.busy, free)):
            self.bad.clear()
            self.suspects = None
            return
        marks = [[p, begun(p)] for p in family(pid)] if pid else []
        send(marks, signal.SIGSTOP)
        words = command(pid) if pid else ""
        self.tell({"kind": "spoil", "marks": marks, "name": os.path.basename((words.split() or [""])[0]), "command": words[:300], "count": len(self.bad), "files": [p for _t, p in self.bad][:200]})
        self.bad.clear()
        self.suspects = None

    def said(self, line: str):
        """From the shell: "allow PID" for a program that may go on."""
        verb, _, rest = line.partition(" ")
        if verb == "allow" and rest.strip().isdigit():
            self.allowed[int(rest)] = begun(int(rest))


def places() -> tuple[list[str], list[str]]:
    """(the folders of the person, what starts by itself)"""
    home = Path.home()
    names = {"DOCUMENTS": "Documents", "PICTURES": "Pictures", "DESKTOP": "Desktop", "DOWNLOAD": "Downloads", "VIDEOS": "Videos", "MUSIC": "Music"}
    found = {}
    try:
        for line in (Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "user-dirs.dirs").read_text().splitlines():
            key, _, value = line.partition("=")
            if key.startswith("XDG_") and key.endswith("_DIR"):
                found[key[4:-4]] = value.strip().strip('"').replace("$HOME", str(home))
    except OSError:
        pass
    tops = [found.get(k) or str(home / v) for k, v in names.items()] + [str(home / "Projects")]
    starts = [str(home / p) for p in (".config/autostart", ".config/systemd/user", ".bashrc", ".profile", ".bash_profile", ".zshrc", ".config/environment.d")]
    return [t for t in dict.fromkeys(tops) if t != str(home)], starts


def main() -> int:
    ctypes.CDLL(None).prctl(1, signal.SIGTERM)                 # it ends with the shell
    os.nice(5)

    def tell(event: dict):
        try:
            print(json.dumps(event), flush=True)
        except (BrokenPipeError, OSError):
            sys.exit(0)
    w, usb, known = Watcher(*places(), tell), usb_socket(), set(keyboards())
    tell({"kind": "ready", "folders": len(w.folders.at)})
    due, watch = 0.0, [w.folders.fd, sys.stdin.fileno(), *([usb] if usb else [])]
    while True:
        ready, _, _ = select.select(watch, [], [], 0.6 if due else 30 if w.suspects else None)
        if w.folders.fd in ready or w.suspects:
            w.files()
        if sys.stdin.fileno() in ready:
            line = sys.stdin.readline()
            if not line:
                return 0
            w.said(line.strip())
        if usb in ready:
            try:
                if b"SUBSYSTEM=input" in usb.recv(65536):
                    due = time.monotonic() + 0.5
            except OSError:
                pass
        if due and time.monotonic() >= due:
            due, now = 0.0, keyboards()
            for ident in set(now) - known:
                tell({"kind": "keyboard", "id": ident, "name": now[ident]})
            known = set(now)


if __name__ == "__main__":
    sys.exit(main())
