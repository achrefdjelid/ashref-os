"""Trial Run: a program works on a copy of the personal folder, and afterwards one sees what it did there: keep it, or throw it away.

The copy costs no room and no time: the folder lies under a second, empty layer (an overlay of the kernel, laid by bubblewrap inside a container of the
program's own). The program reads the real files through it; whatever it writes, changes or deletes happens in the layer. The rest of the system is there
to read only. It gets a message bus of its own, so it can neither hand its work to a program outside nor change the desktop's settings; keys, passwords and
this desktop's own notes are not in there. Camera and microphone are off, the internet when one wants that.

What it is not: a cage for software that was written to break out of cages, or a way to try something that needs the administrator."""
from __future__ import annotations

import errno
import filecmp
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import fence, guard, paths

NEW, CHANGED, DELETED = "new", "changed", "deleted"
OPAQUE = ("user.overlay.opaque", "trusted.overlay.opaque")
# Programs a bus starts by itself: the keyring would ask for its password in there, and the doors to the outside lead nowhere.
SILENT = ("org.freedesktop.secrets", "org.gnome.keyring", "org.gnome.keyring.SystemPrompter", "org.freedesktop.impl.portal.Secret", "org.freedesktop.portal.Desktop", "org.freedesktop.portal.Documents",
          "org.freedesktop.impl.portal.PermissionStore", "org.freedesktop.impl.portal.desktop.wlr", "org.freedesktop.impl.portal.desktop.gtk", "org.freedesktop.FileManager1", "org.gtk.vfs.Daemon")
SESSION = Path("/usr/share/dbus-1/services")


def place() -> Path:
    """Not inside the personal folder: a layer may not lie in what it covers. On the drive, because it can get large."""
    return Path(f"/var/tmp/ashref-trial-{os.getuid()}")


@dataclass
class Change:
    kind: str
    path: Path                               # in the personal folder
    layer: Path | None                       # where the new state lies
    size: int = 0
    own: bool = False                        # in a hidden folder: settings and caches of the program
    clash: bool = False                      # the real file was changed too since the trial began


@dataclass
class Trial:
    folder: Path
    name: str
    argv: list[str]
    begun: float
    internet: bool = False
    home: Path = field(default_factory=lambda: paths.HOME)

    @property
    def layer(self) -> Path:
        return self.folder / "layer"

    def note(self) -> None:
        paths.atomic_write(self.folder / "trial.json", json.dumps({"name": self.name, "argv": self.argv, "begun": self.begun, "internet": self.internet, "home": str(self.home)}, ensure_ascii=False))


def create(name: str, argv: list[str], internet: bool = False, home: Path | None = None, root: Path | None = None) -> Trial:
    top = root or place()
    top.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = os.lstat(top)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:      # /var/tmp is open to everybody
        raise PermissionError(f"{top} doesn't belong to you alone")
    t = Trial(top / f"{time.time_ns()}", name, list(argv), time.time(), internet, home or paths.HOME)
    for p in (t.folder, t.layer, t.folder / "work", t.folder / "tmp"):
        p.mkdir(mode=0o700)
    t.note()
    return t


def left_over(root: Path | None = None) -> list[Trial]:
    """Trials nobody has decided about, for example after the power went; the newest first. Not those that are running."""
    out = []
    for f in sorted((root or place()).glob("*/trial.json"), reverse=True):
        try:
            raw = json.loads(f.read_text("utf-8"))
            t = Trial(f.parent, str(raw["name"]), [str(a) for a in raw["argv"]], float(raw["begun"]), bool(raw["internet"]), Path(raw["home"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if not runs(t):
            out.append(t)
    return out


def runs(t: Trial) -> bool:
    try:
        pid, start = (int(x) for x in (t.folder / "pid").read_text().split())
        return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]) == start
    except (OSError, ValueError, IndexError):
        return False


def container(t: Trial, env: dict, run: Path, root: Path = Path("/"), screen: Path | None = None, door: bool = False) -> list[str]:
    home = str(t.home)
    a = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-pid", "--unshare-ipc", "--die-with-parent", "--new-session", "--tmpfs", "/run", "--bind", str(t.folder / "tmp"), "/tmp", "--tmpfs", "/var/tmp"]
    for p in ("/run/systemd/resolve", "/run/NetworkManager"):
        if t.internet and (root / p[1:]).exists():
            a += ["--ro-bind", p, p]
    if (root / "dev/dri").exists():
        a += ["--dev-bind", "/dev/dri", "/dev/dri"]
    for p in ("/media", "/mnt"):                         # other drives are not covered, so they are not there
        if (root / p[1:]).is_dir():
            a += ["--tmpfs", p]
    a += ["--perms", "0700", "--dir", str(run)]
    display = env.get("WAYLAND_DISPLAY", "")
    if display and (run / display).exists():
        a += ["--ro-bind", str(screen or run / display), str(run / display)]
    if door and (run / "pulse" / guard.PLAY_ONLY).exists():
        a += ["--ro-bind", str(run / "pulse" / guard.PLAY_ONLY), str(run / "pulse/native"), "--setenv", "PULSE_SERVER", f"unix:{run}/pulse/native"]
    for s in SILENT:
        for f in (SESSION / f"{s}.service",):
            if f.exists():
                a += ["--ro-bind", "/dev/null", str(f)]
    a += ["--overlay-src", home, "--overlay", str(t.layer), str(t.folder / "work"), home]
    for name in guard.SECRET:
        p = t.home / name
        if p.exists() and not p.is_symlink():
            a += ["--tmpfs", str(p)] if p.is_dir() else ["--ro-bind", "/dev/null", str(p)]
    for name in ("DBUS_SESSION_BUS_ADDRESS", "DBUS_SYSTEM_BUS_ADDRESS", "WAYFIRE_SOCKET", "SSH_AUTH_SOCK", "GPG_AGENT_INFO", "DISPLAY", "XAUTHORITY"):
        a += ["--unsetenv", name]
    for name, value in (("GTK_USE_PORTAL", "0"), ("NO_AT_BRIDGE", "1"), ("GTK_A11Y", "none"), ("APPIMAGE_EXTRACT_AND_RUN", "1"), ("GSETTINGS_BACKEND", "keyfile")):
        a += ["--setenv", name, value]
    if not t.internet:
        a += ["--unshare-net"]
    a += ["--chdir", home, "--", "dbus-run-session", "--", *t.argv]
    return fence.scoped(a) if t.internet else a


class Run:
    """The program at work. `start` it, ask `over` from time to time, `end` it when the person wants that."""

    def __init__(self, t: Trial):
        self.trial, self.process, self.code = t, None, None

    def start(self, env: dict | None = None) -> None:
        t, env = self.trial, dict(os.environ if env is None else env)
        for tool in ("bwrap", "dbus-run-session"):
            if not shutil.which(tool):
                raise FileNotFoundError(f"{tool} is missing")
        if t.internet and not fence.scopes():
            raise OSError(f"{fence.OPEN_X11[0].upper()}{fence.OPEN_X11[1:]}. Try it without the internet.")
        run = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
        screen, self.hold = None, None
        if env.get("WAYLAND_DISPLAY"):
            self.hold, theirs = os.pipe()                    # the pipe tells the display when all is over
            try:
                screen = t.folder / "screen"
                fence.door(run / env["WAYLAND_DISPLAY"], screen, "org.ashrefos.Trial.App", theirs)
            except OSError as e:
                print(f"ashref-trial: not fenced off from the screen: {e}", file=sys.stderr)
                screen = None
            os.close(theirs)
        args = container(t, env, run, screen=screen, door=guard.door_is_shut(run))
        self.log = open(t.folder / "words", "wb")                                      # noqa: SIM115
        os.chmod(self.log.name, 0o600)
        self.process = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True)
        start = Path(f"/proc/{self.process.pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
        (t.folder / "pid").write_text(f"{self.process.pid} {start}")

    def over(self) -> bool:
        if self.process is None or self.process.poll() is None:
            return False
        if self.code is None:
            self.code = self.process.returncode
            self.log.close()
            if self.hold is not None:
                os.close(self.hold)
                self.hold = None
        return True

    def end(self, patience: float = 3) -> None:
        """Everything in the container ends with its first process."""
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(patience)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(5)
        self.over()

    def words(self) -> str:
        try:
            return (self.trial.folder / "words").read_text("utf-8", "replace")[-2000:].strip()
        except OSError:
            return ""


# -- what it did
def gone(st: os.stat_result) -> bool:
    return stat.S_ISCHR(st.st_mode) and st.st_rdev == 0


def opaque(folder: Path) -> bool:
    """A folder that was deleted and made again: nothing of the old one shows through."""
    for name in OPAQUE:
        try:
            if os.getxattr(folder, name, follow_symlinks=False) == b"y":
                return True
        except OSError:
            continue
    return False


def same(a: Path, b: Path) -> bool:
    try:
        x, y = os.lstat(a), os.lstat(b)
        if stat.S_ISLNK(x.st_mode) or stat.S_ISLNK(y.st_mode):
            return stat.S_ISLNK(x.st_mode) and stat.S_ISLNK(y.st_mode) and os.readlink(a) == os.readlink(b)
        return stat.S_ISREG(x.st_mode) and stat.S_ISREG(y.st_mode) and x.st_size == y.st_size and x.st_mode & 0o111 == y.st_mode & 0o111 and filecmp.cmp(a, b, shallow=False)
    except OSError:
        return False


def changes(t: Trial) -> list[Change]:
    """Every file that is new, different or gone. What was only looked at, or written with the same content, isn't one."""
    out: list[Change] = []
    masked = [t.home / n for n in guard.SECRET]

    def add(kind: str, real: Path, layer: Path | None, size: int = 0) -> None:
        rel = real.relative_to(t.home)
        if any(real == m or m in real.parents for m in masked):
            return
        clash = False
        if kind != NEW and os.path.lexists(real):
            clash = os.lstat(real).st_mtime > t.begun
        out.append(Change(kind, real, layer, size, any(p.startswith(".") for p in rel.parts), clash))

    def walk(layer: Path, real: Path, over: bool) -> None:
        """`over`: the real folder doesn't show through, so all of it that isn't in the layer is gone."""
        names = set()
        for e in sorted(os.scandir(layer), key=lambda e: e.name):
            names.add(e.name)
            st, there = e.stat(follow_symlinks=False), real / e.name
            exists = os.path.lexists(there)
            if gone(st):
                if exists:
                    add(DELETED, there, None)
            elif stat.S_ISDIR(st.st_mode):
                is_dir = exists and there.is_dir() and not there.is_symlink()
                if exists and not is_dir:
                    add(DELETED, there, None)
                if not is_dir and not os.listdir(e.path):
                    add(NEW, there, Path(e.path))
                walk(Path(e.path), there, is_dir and (over or opaque(Path(e.path))))
            elif stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
                if not exists:
                    add(NEW, there, Path(e.path), st.st_size)
                elif not same(Path(e.path), there):
                    add(CHANGED, there, Path(e.path), st.st_size)
        if over and real.is_dir():
            for e in os.scandir(real):
                if e.name not in names:
                    add(DELETED, Path(e.path), None)
    walk(t.layer, t.home, False)
    return out


def _trash(path: Path) -> None:
    from gi.repository import Gio
    Gio.File.new_for_path(str(path)).trash(None)


def beside(path: Path) -> Path:
    """A free name for a second version."""
    n = 1
    while True:
        p = path.with_name(f"{path.stem} (from the trial{f' {n}' if n > 1 else ''}){path.suffix}")
        if not os.path.lexists(p):
            return p
        n += 1


def keep(t: Trial, chosen: list[Change], trash=_trash) -> list[str]:
    """Carry these out on the real files. What is replaced or deleted goes to the trash. Where the real file was changed meanwhile, both stay.
    Returns what didn't work, in words."""
    bad = []
    for c in sorted(chosen, key=lambda c: (c.kind != DELETED, str(c.path))):
        try:
            c.path.relative_to(t.home)
            folder = c.path.parent
            if folder.resolve() != t.home.resolve() / folder.relative_to(t.home):               # a link would lead somewhere else
                raise OSError(errno.ELOOP, "a link is in the way")
            exists = os.path.lexists(c.path)
            if c.kind == DELETED:
                if c.clash:
                    raise OSError(errno.EBUSY, "it was changed meanwhile, so it stays")
                if exists:
                    trash(c.path)
                continue
            folder.mkdir(parents=True, exist_ok=True)
            target = c.path
            if exists and (c.clash or c.kind == NEW) and not (c.path.is_dir() and c.layer.is_dir()):
                target = beside(c.path)
            elif exists and not c.path.is_dir():
                trash(c.path)
            if c.layer.is_dir() and not c.layer.is_symlink():
                target.mkdir(exist_ok=True)
                continue
            part = target.with_name(f".{target.name[:80]}.{os.getpid()}.part")
            shutil.copy2(c.layer, part, follow_symlinks=False)
            os.rename(part, target)
        except Exception as e:                               # one that doesn't work must not stop the others
            bad.append(f"{c.path.name}: {getattr(e, 'strerror', None) or getattr(e, 'message', None) or e}")
    return bad


def throw(t: Trial) -> None:
    """The layer goes, and with it all that the program did."""
    if runs(t):
        raise RuntimeError("It is still running.")
    if not re.fullmatch(r"\d+", t.folder.name) or not (t.folder / "trial.json").is_file():
        raise ValueError("That is no trial.")

    def again(func, path, _e):                               # the kernel leaves a folder nobody may read
        os.chmod(path, 0o700)
        func(path)
    os.chmod(t.folder / "work", 0o700)
    for e in os.scandir(t.folder / "work"):
        if e.is_dir(follow_symlinks=False):
            os.chmod(e.path, 0o700)
    shutil.rmtree(t.folder, onexc=again)
