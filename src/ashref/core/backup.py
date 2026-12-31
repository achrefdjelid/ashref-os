"""Backups: dated snapshots of the home folder made with rsync.

Unchanged files are hard-linked to the previous snapshot, so each snapshot is a complete, browsable folder that only
costs the space of what changed. A snapshot counts only after it is finished and renamed into place.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

FOLDER, META = "AshrefBackups", ".ashref-snapshot.json"
EARLIER, EARLIER_META = "NexusBackups", ".nexus-snapshot.json"        # as versions before 4.4 called them
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}_\d{6}")
EXCLUDES = ["/.cache/", "/.local/share/Trash/", "/.local/state/", "/snap/", "node_modules/", "__pycache__/", ".ashref-part"]


class BackupError(RuntimeError):
    pass


@dataclass(frozen=True)
class Snapshot:
    path: Path
    created: float
    files: int
    bytes: int

    @property
    def name(self) -> str:
        return self.path.name


def _remove(path: Path, ignore_errors: bool = False) -> None:
    """Delete a snapshot. rsync copies the rights of folders too, and nothing can be taken out of a read-only one."""
    if path.is_dir() and not path.is_symlink():
        for folder, dirs, _files in os.walk(path):          # from the top: a folder is opened before the walk goes into it
            for d in (folder, *(os.path.join(folder, n) for n in dirs)):
                try:
                    st = os.lstat(d)
                    if stat.S_ISDIR(st.st_mode) and st.st_mode & stat.S_IRWXU != stat.S_IRWXU:
                        os.chmod(d, stat.S_IMODE(st.st_mode) | stat.S_IRWXU)
                except OSError:
                    pass                                    # rmtree says what can't be deleted
    shutil.rmtree(path, ignore_errors=ignore_errors)


class Backup:
    def __init__(self, target: Path, home: Path | None = None):
        self.target = Path(target)
        self.home = Path(home or os.environ["HOME"]).resolve()
        if (old := self.target / EARLIER).is_dir() and not (self.target / FOLDER).exists():
            try:
                old.rename(self.target / FOLDER)
            except OSError:
                pass                                                       # a drive that can only be read: see below
        base = self.target / (FOLDER if (self.target / FOLDER).exists() or not old.is_dir() else EARLIER)
        self.root = base / f"{os.uname().nodename}-{self.home.name}"
        if not self.root.exists() and os.uname().nodename == "ashref" and (was := base / f"nexus-{self.home.name}").is_dir():
            try:
                was.rename(self.root)                                      # the computer's name changed with the system's
            except OSError:
                self.root = was

    def check(self) -> None:
        if not self.target.is_dir():
            raise BackupError("The backup location isn't available. Is the drive connected?")
        if self.target.resolve() == self.home or self.home in self.target.resolve().parents:
            raise BackupError("Choose a location outside your home folder.")
        if not os.access(self.target, os.W_OK):
            raise BackupError("You don't have permission to write to this location.")

    def snapshots(self) -> list[Snapshot]:
        out = []
        for d in sorted(self.root.glob("*")) if self.root.is_dir() else []:
            if STAMP.fullmatch(d.name):
                try:
                    meta = json.loads(next(f for f in (d / META, d / EARLIER_META) if f.is_file()).read_text())
                    out.append(Snapshot(d, meta["created"], meta["files"], meta["bytes"]))
                except (OSError, ValueError, KeyError, StopIteration):
                    continue
        return out

    def create(self, keep: int = 10, cancelled=lambda: False) -> Snapshot:
        self.check()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(self.root / ".lock", "a") as lock:       # the timer and "Back up now" share "in-progress"
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)    # let go by the kernel however the program ends
            except BlockingIOError:
                raise BackupError("A backup is already running.") from None
            return self._create(keep, cancelled)

    def _create(self, keep: int, cancelled) -> Snapshot:
        previous = self.snapshots()
        now = time.time()
        final = self.root / time.strftime("%Y-%m-%d_%H%M%S", time.localtime(now))
        part = self.root / "in-progress"
        if part.exists():
            _remove(part)
        argv = ["rsync", "-aH", "--stats", "--no-specials", "--no-devices", *(f"--exclude={e}" for e in EXCLUDES)]
        if previous:
            argv.append(f"--link-dest={previous[-1].path}")
        p = subprocess.Popen([*argv, f"{self.home}/", f"{part}/"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, errors="replace", env={**os.environ, "LC_ALL": "C"})
        while True:
            try:
                out, err = p.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if cancelled():
                    p.terminate()
                    p.wait()
                    _remove(part, ignore_errors=True)
                    raise BackupError("The backup was cancelled.")
        if p.returncode not in (0, 24):  # 24: files vanished while copying, which is normal on a live home folder
            _remove(part, ignore_errors=True)
            raise BackupError(err.strip().splitlines()[0] if err.strip() else f"rsync failed ({p.returncode})")

        def stat(label):
            m = re.search(rf"{label}: ([\d,]+)", out)
            return int(m.group(1).replace(",", "")) if m else 0
        meta = {"created": now, "files": stat("Number of files"), "bytes": stat("Total file size")}
        (part / META).write_text(json.dumps(meta))
        os.rename(part, final)
        for old in self.snapshots()[:-max(1, keep)]:
            _remove(old.path)
        return Snapshot(final, now, meta["files"], meta["bytes"])

    def restore(self, snapshot: Snapshot, relative: str = "", into: Path | None = None) -> Path:
        """Copy a snapshot, or one path inside it, back. Restores to a new folder unless `into` is given."""
        source = (snapshot.path / relative).resolve()
        if source != snapshot.path.resolve() and snapshot.path.resolve() not in source.parents:
            raise BackupError("That path is not inside the snapshot.")
        if not source.exists():
            raise BackupError("That item is not in this snapshot.")
        dest = Path(into) if into else self.home / f"Restored {snapshot.name}"
        dest.mkdir(parents=True, exist_ok=True)
        src = f"{source}/" if source.is_dir() else os.fspath(source)
        aside = f".before-restore-{time.strftime('%Y%m%d-%H%M%S')}"       # a second restore keeps what the first set aside
        p = subprocess.run(["rsync", "-aH", "--backup", f"--suffix={aside}", f"--exclude=/{META}", f"--exclude=/{EARLIER_META}",
                            src, f"{dest}/"], capture_output=True, text=True, errors="replace")
        if p.returncode:
            raise BackupError(p.stderr.strip().splitlines()[0] if p.stderr.strip() else "The restore failed.")
        return dest

    def delete(self, snapshot: Snapshot) -> None:
        if snapshot.path.parent.resolve() != self.root.resolve() or not STAMP.fullmatch(snapshot.name):
            raise BackupError("That is not a snapshot of this computer.")
        _remove(snapshot.path)


def main() -> int:
    """Scheduled backup (ashref-backup.timer): back up to the configured location and tell the user how it went."""
    from .config import Settings
    s = Settings()
    target = s.get("backup.target")

    def tell(title: str, body: str, urgent=False):
        subprocess.run(["notify-send", "-a", "Backup", "-i", "org.ashrefos.Backup", *(["-u", "critical"] if urgent else []), title, body], check=False)
    if not target:
        print("no backup location is configured")
        return 0
    try:
        snap = Backup(Path(target)).create(keep=s.get("backup.keep"))
    except (BackupError, OSError) as e:
        tell("The automatic backup didn't run", str(e), urgent=True)
        print(e)
        return 1
    tell("Backup finished", f"{snap.files:,} files are safe in {target}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
