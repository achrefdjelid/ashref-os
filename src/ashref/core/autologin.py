"""Automatic sign-in: the [initial_session] block of the login manager's configuration.

greetd starts such a session once, when the computer starts, without asking for a password. Ashref OS doesn't offer that: whoever
opens the computer would have everything in it, and the saved passwords, which open with the one typed at the sign-in screen, would
ask for it in a window of their own. Only the live system, whose password is public, signs in by itself; it brings its own file.
"""
from __future__ import annotations

import re
import tomllib

CONFIG = "/etc/greetd/config.toml"
USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}")


def current(path: str = CONFIG) -> str:
    """The account that is logged in automatically, or "" when the login screen is always shown."""
    try:
        with open(path, "rb") as f:
            block = tomllib.load(f).get("initial_session")
    except (OSError, tomllib.TOMLDecodeError):
        return ""
    user = block.get("user") if isinstance(block, dict) else None
    return user if isinstance(user, str) and USER.fullmatch(user) else ""
