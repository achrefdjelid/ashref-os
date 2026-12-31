"""The heartbeat of the desktop's service."""
from __future__ import annotations

import os
import socket


def alive() -> bool:
    """Tells the service manager that the desktop still answers. When it hasn't for two minutes, it is started again (ashref-shell.service); the windows stay."""
    where = os.environ.get("NOTIFY_SOCKET", "")
    if where:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
                s.sendto(b"WATCHDOG=1", "\0" + where[1:] if where.startswith("@") else where)
        except OSError:
            pass
    return bool(where)
