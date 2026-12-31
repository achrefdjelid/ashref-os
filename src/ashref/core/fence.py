"""A door to the display for a program in a sandbox: it can show windows, but not see the screen, follow the clipboard or type.

The compositor hides everything powerful from connections that come from a sandbox (src/wayfire/fence.cpp). Which ones those are it
is told with the Wayland protocol "security-context-v1": we make a socket of our own, hand it over, and give the program that socket
in place of the real one. It counts as long as the other end of `closing` is held by somebody, so it ends with the sandbox.
What was copied the program still gets while its own window is the active one, or nothing could be pasted into it.

Spoken directly, a few messages long: a library for it would take longer to load than all of this to run.

The old X11 display knows no such difference, and it also listens on a socket without a file, which everybody in the same network can
reach. A sandbox with the internet has the network of the desktop, so the kernel has to shut that way: scope().

    ashref-fence NAME bwrap OPTIONS -- PROGRAM ARGUMENTS        starts the sandbox with such a door
"""
from __future__ import annotations

import array
import ctypes
import os
import socket
import struct
import sys
from pathlib import Path

ENGINE = "org.ashrefos"
DISPLAY, REGISTRY, SYNC, MANAGER, CONTEXT, LAST = 1, 2, 3, 4, 5, 6
RULESET, RESTRICT = 444, 446                            # landlock_create_ruleset, landlock_restrict_self: the same numbers on every processor
NO_NEW_PRIVS = 38
OPEN_X11 = "this kernel can't keep a program with the internet away from the old X11 display (Linux 6.12 or newer can)"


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


def _kernel():
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    return libc


def scopes() -> bool:
    """Whether the kernel can shut off sockets without a file (Landlock, version 6)."""
    return _kernel().syscall(ctypes.c_long(RULESET), None, ctypes.c_size_t(0), ctypes.c_uint(1)) >= 6


def scope() -> bool:
    """From now on this process and all it starts reach only those sockets without a file that they made themselves. False when that failed."""
    libc = _kernel()
    rules = struct.pack("=QQQ", 0, 0, 1)                 # no files, no ports, only the scope: containers can still be made
    fd = libc.syscall(ctypes.c_long(RULESET), rules, ctypes.c_size_t(len(rules)), ctypes.c_uint(0))
    if fd < 0:
        return False
    try:
        return libc.prctl(NO_NEW_PRIVS, *map(ctypes.c_ulong, (1, 0, 0, 0))) == 0 and libc.syscall(ctypes.c_long(RESTRICT), ctypes.c_int(fd), ctypes.c_uint(0)) == 0
    finally:
        os.close(fd)


def scoped(command: list[str]) -> list[str]:
    """The same command, started behind scope(). A step of its own: between fork and exec there is no safe place for it in a program with threads."""
    return ["/usr/bin/python3", "-I", os.path.abspath(__file__), "--scope", *command]


def tidy(place: Path) -> None:
    """Take away the doors of programs that have ended."""
    for old in place.glob("wayland-*"):
        if not Path("/proc", old.name[8:]).exists():
            old.unlink(missing_ok=True)


def main(argv: list[str]) -> int:
    if argv[:1] == ["--scope"] and argv[1:]:
        if not scope():
            print(f"ashref-fence: {OPEN_X11}, so it was not started.", file=sys.stderr)
            return 1
        os.execvp(argv[1], argv[1:])
    if len(argv) < 4 or "--" not in argv[2:]:
        print(__doc__.rsplit("\n\n", 1)[1].strip(), file=sys.stderr)
        return 2
    name, command = argv[0], argv[1:]
    if "--share-net" in command[:command.index("--")] and not scope():
        print(f"ashref-sandbox: {OPEN_X11}, so it was not started. Without --network it can be.", file=sys.stderr)
        return 1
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
