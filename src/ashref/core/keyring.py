"""The store in which applications keep their passwords (the login keyring), and whether it opens by itself.

It is locked with the account's password and opens when that is typed at the login screen. With automatic sign-in nobody types it,
so the first application that needs the store brings up a grey window that asks for it, after every start. A store without a
password opens by itself; its file is then readable for whoever can read the home folder. Nothing here is done without being asked for.
"""
from __future__ import annotations

import os
from pathlib import Path

NAME, ROOT, SERVICE = "org.freedesktop.secrets", "/org/freedesktop/secrets", "org.freedesktop.Secret.Service"
MASTER = "org.gnome.keyring.InternalUnsupportedGuiltRiddenInterface"      # the daemon's own name for it; Seahorse and PAM have no other way either
LOCKED, PLAIN = b"GnomeKeyring\n", b"[keyring]"


class Wrong(ValueError):
    """The password is not that of the store."""


def folder() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "keyrings"


def state(where: Path | None = None) -> str:
    """'locked': has a password; 'open': has none; '' if there is no store yet."""
    where = where or folder()
    try:
        name = (where / "default").read_text().strip() or "login"
    except OSError:
        name = "login"
    try:
        with open(where / f"{Path(name).name}.keyring", "rb") as f:
            head = f.read(16)
    except OSError:
        return ""
    return "locked" if head.startswith(LOCKED) else "open" if head.startswith(PLAIN) else ""


def change(old: str, new: str, bus=None) -> None:
    """Give the store another password; "" is none. What is in it stays."""
    from gi.repository import Gio, GLib
    bus = bus or Gio.bus_get_sync(Gio.BusType.SESSION)

    def call(iface, method, kind, *values):
        return bus.call_sync(NAME, ROOT, iface, method, GLib.Variant(kind, values), None, Gio.DBusCallFlags.NONE, 10000, None).unpack()
    session = call(SERVICE, "OpenSession", "(sv)", "plain", GLib.Variant("s", ""))[1]
    store = call(SERVICE, "ReadAlias", "(s)", "default")[0]
    if store == "/":
        raise RuntimeError("There is no store of passwords yet.")
    word = lambda w: (session, b"", w.encode(), "text/plain")  # noqa: E731
    try:
        call(MASTER, "ChangeWithMasterPassword", "(o(oayays)(oayays))", store, word(old), word(new))
    except GLib.Error as e:
        if "password was invalid" in e.message.lower() or "denied" in e.message.lower():
            raise Wrong("That is not the password of the store. It is the one the grey window asks for.") from None
        raise
