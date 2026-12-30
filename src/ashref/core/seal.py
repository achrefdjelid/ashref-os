"""The password of an account, sealed by the security chip of this computer (TPM 2), so that a finger can open the sign-in screen after a start.

A finger only says yes or no, but signing in needs the password itself: it also opens the saved passwords. So it is kept here, sealed with two keys: one
in the chip, one in a file only root can read. The chip gives its key back only while the computer was started exactly as at the time of sealing: same
boot loader, same kernel, same options. Another system started from a stick gets nothing, nor does another computer the drive is put into. After an update
of one of these the password is typed once and sealed anew. Without such a chip, or without a measured start, nothing is kept at all.

Only the service ashref.daemon.fingerd uses this, as root. Settings asks `measured()` to say what holds for this computer."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
from pathlib import Path

log = logging.getLogger("ashref.seal")
STORE = Path("/var/lib/ashref/finger-login")
CHIP = Path("/sys/class/tpm/tpm0/pcr-sha256")
SHADOW = Path("/etc/shadow")
PCRS = (4, 7, 8)                                       # boot loader and kernel, Secure Boot, commands and options of the boot loader


def measured(chip: Path | None = None) -> dict[str, str] | None:
    """How this computer was started, as its chip has measured it. None where there is no chip, or a part of the start isn't measured."""
    found = {}
    for n in PCRS:
        try:
            value = ((chip or CHIP) / str(n)).read_text().strip().lower()
        except OSError:
            return None
        if not value.strip("0") or not value.strip("f"):
            return None
        found[str(n)] = value
    return found


class Seal:
    def __init__(self, store: Path = STORE, chip: Path = CHIP, shadow: Path = SHADOW, run=subprocess.run):
        self.store, self.chip, self.shadow, self.run = store, chip, shadow, run

    def _files(self, uid: int) -> tuple[Path, Path]:
        return self.store / f"{uid}.cred", self.store / f"{uid}.json"

    def _mark(self, user: str) -> str | None:
        """Changes with every change of the password, also one made elsewhere. None for an account without one, or a locked one."""
        try:
            line = next(x for x in self.shadow.read_text().splitlines() if x.startswith(user + ":"))
        except (OSError, StopIteration):
            return None
        entry = line.split(":")[1]
        return hashlib.sha256(f"ashref:{entry}".encode()).hexdigest() if len(entry) > 12 and entry[0] not in "!*" else None

    def ready(self, user: str, uid: int) -> bool:
        """Whether the kept password can be opened now: it is still the right one, and the computer was started as before."""
        cred, about = self._files(uid)
        try:
            was = json.loads(about.read_text())
        except (OSError, ValueError):
            return False
        now, mark = measured(self.chip), self._mark(user)
        if not cred.exists() or not mark or was.get("mark") != mark or was.get("user") != user:
            return False
        if now is None or was.get("start") != now:
            log.info("this start differs from the one before, the password is needed once: %s", [n for n in map(str, PCRS) if (now or {}).get(n) != (was.get("start") or {}).get(n)])
            return False
        return True

    def keep(self, user: str, uid: int, password: str) -> bool:
        """Seal the password, right after it was used to sign in."""
        now, mark = measured(self.chip), self._mark(user)
        if now is None or not mark or not password:
            self.forget(uid)
            return False
        if self.ready(user, uid):
            return True
        self.forget(uid)
        self.store.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.store.chmod(0o700)
        made = self._tool("encrypt", "--with-key=host+tpm2", "--tpm2-pcrs=" + "+".join(map(str, PCRS)), f"--name=finger-{uid}", "-", "-", given=password.encode())
        if not made:
            return False
        cred, about = self._files(uid)
        self._write(cred, made)
        self._write(about, json.dumps({"user": user, "mark": mark, "start": now}).encode())
        return True

    def take(self, user: str, uid: int) -> str | None:
        """The password, for somebody whose finger was just recognised."""
        if not self.ready(user, uid):
            return None
        got = self._tool("decrypt", f"--name=finger-{uid}", str(self._files(uid)[0]), "-")
        if not got:
            self.forget(uid)                           # the chip was cleared, or the file is damaged: sealed anew at the next password
            return None
        return got.decode()

    def forget(self, uid: int) -> None:
        for f in self._files(uid):
            f.unlink(missing_ok=True)

    def _tool(self, *args: str, given: bytes | None = None) -> bytes | None:
        try:
            r = self.run(["systemd-creds", *args], input=given or b"", capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("systemd-creds: %s", type(e).__name__)          # not the error itself: it could hold what was given
            return None
        if r.returncode:
            log.warning("systemd-creds %s: %s", args[0], r.stderr.decode(errors="replace").strip()[-300:])
            return None
        return r.stdout

    def _write(self, path: Path, data: bytes) -> None:
        """In one step, readable by root alone from the first moment."""
        new = path.with_suffix(path.suffix + ".new")
        new.unlink(missing_ok=True)
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        new.replace(path)
