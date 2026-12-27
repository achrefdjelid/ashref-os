"""A door to the display for a program in a sandbox: it can show windows, but not see the screen, follow the clipboard or type.

The compositor hides everything powerful from connections that come from a sandbox (src/wayfire/fence.cpp). Which ones those are it
is told with the Wayland protocol "security-context-v1": we make a socket of our own, hand it over, and give the program that socket
in place of the real one. It counts as long as the other end of `closing` is held by somebody, so it ends with the sandbox.
What was copied the program still gets while its own window is the active one, or nothing could be pasted into it.

Spoken directly, a few messages long: a library for it would take longer to load than all of this to run.

    ashref-fence NAME bwrap OPTIONS -- PROGRAM ARGUMENTS        starts the sandbox with such a door
"""
from __future__ import annotations

import array
import os
import socket
import struct
import sys
from pathlib import Path

ENGINE = "org.ashrefos"
DISPLAY, REGISTRY, SYNC, MANAGER, CONTEXT, LAST = 1, 2, 3, 4, 5, 6


class Unfenced(OSError):
    """This desktop can't tell sandboxed programs from others."""


def _message(target: int, code: int, *parts: bytes) -> bytes:
    body = b"".join(parts)
    return struct.pack("=II", target, (8 + len(body)) << 16 | code) + body


def _number(n: int) -> bytes:
    return struct.pack("=I", n)


def _text(t: str) -> bytes:
    raw = t.encode() + b"\0"
    return _number(len(raw)) + raw + b"\0" * (-len(raw) % 4)


def _answers(s: socket.socket, until: int) -> list[tuple[int, int, bytes]]:
    """What the compositor says until it has worked off everything asked before the sync `until`."""
    out, left = [], b""
    while True:
        more = s.recv(65536)
        if not more:
            raise Unfenced("the display hung up")
        left += more
        while len(left) >= 8:
            target, word = struct.unpack("=II", left[:8])
            size = word >> 16
            if size < 8:
                raise Unfenced("the display speaks another language")
            if len(left) < size:
                break
            body, left = left[8:size], left[size:]
            if target == DISPLAY and word & 0xffff == 0:
                raise Unfenced("the display refused")
            if target == until:
                return out
            out.append((target, word & 0xffff, body))


def door(display: Path, path: Path, name: str, closing: int) -> None:
    """Make the socket `path`, whose connections the compositor takes for those of the sandboxed program `name`.
    `closing`: a file descriptor that reports when its other end is gone, which ends the door."""
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    made = False
    try:
        s.settimeout(5)
        s.connect(str(display))
        s.sendall(_message(DISPLAY, 1, _number(REGISTRY)) + _message(DISPLAY, 0, _number(SYNC)))
        found = None
        for target, code, body in _answers(s, SYNC):
            if target == REGISTRY and code == 0:
                ident, size = struct.unpack("=II", body[:8])
                if body[8:8 + size - 1] == b"wp_security_context_manager_v1":
                    found = ident
        if found is None:
            raise Unfenced("this desktop has no fence for sandboxed programs")
        path.unlink(missing_ok=True)
        listener.bind(str(path))
        made = True
        os.chmod(path, 0o600)
        listener.listen(32)
        s.sendall(_message(REGISTRY, 0, _number(found), _text("wp_security_context_manager_v1"), _number(1), _number(MANAGER)))
        s.sendmsg([_message(MANAGER, 1, _number(CONTEXT))], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [listener.fileno(), closing]))])
        s.sendall(_message(CONTEXT, 1, _text(ENGINE)) + _message(CONTEXT, 2, _text(name)) + _message(CONTEXT, 3, _text(str(os.getpid())))
                  + _message(CONTEXT, 4) + _message(DISPLAY, 0, _number(LAST)))
        _answers(s, LAST)
    except OSError as e:
        if made:
            path.unlink(missing_ok=True)
        raise e if isinstance(e, Unfenced) else Unfenced(str(e)) from e
    finally:
        s.close()
        listener.close()


def tidy(place: Path) -> None:
    """Take away the doors of programs that have ended."""
    for old in place.glob("wayland-*"):
        if not Path("/proc", old.name[8:]).exists():
            old.unlink(missing_ok=True)


def main(argv: list[str]) -> int:
    if len(argv) < 4 or "--" not in argv[2:]:
        print(__doc__.rsplit("\n\n", 1)[1].strip(), file=sys.stderr)
        return 2
    name, command = argv[0], argv[1:]
    run, display = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"), os.environ.get("WAYLAND_DISPLAY", "")
    if display:
        place = run / "ashref-fence"
        place.mkdir(mode=0o700, exist_ok=True)
        tidy(place)
        path = place / f"wayland-{os.getpid()}"
        ends, held = os.pipe()                               # the compositor watches one end, the sandbox holds the other
        try:
            door(run / display, path, name, ends)
        except Unfenced as e:                                # rather no window than one that sees everything
            print(f"ashref-sandbox: {e}, so the program gets no display. Sign out and in again after an update.", file=sys.stderr)
        else:
            os.set_inheritable(held, True)
            at = command.index("--")
            command[at:at] = ["--ro-bind", str(path), f"{run}/wayland-0", "--setenv", "WAYLAND_DISPLAY", "wayland-0", "--sync-fd", str(held)]
        os.close(ends)
    os.execvp(command[0], command)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
