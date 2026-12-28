"""The store in which applications keep their passwords (the login keyring), and whether it opens by itself.

It is locked with the account's password and opens together with the session when that is typed at the sign-in screen. If the two passwords
differ (a new one was set in the recovery system, or by a version before 5.0), the store stays shut, and the first application that needs
it brings up a grey window after every start. `change` makes them the same again.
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


def shut() -> bool:
    """Whether the store is locked at this moment. In a session it should be open."""
    from gi.repository import Gio, GLib
    if not state():
        return False
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        store = bus.call_sync(NAME, ROOT, SERVICE, "ReadAlias", GLib.Variant("(s)", ("default",)), None, Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]
        return store != "/" and bus.call_sync(NAME, store, "org.freedesktop.DBus.Properties", "Get", GLib.Variant("(ss)", ("org.freedesktop.Secret.Collection", "Locked")),
                                              None, Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]
    except GLib.Error:
        return False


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
