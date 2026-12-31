"""Go on with it on the phone: finds what is in front, and opens a small window with it (ashref.apps.handover).

In this order: an icon chosen on the desktop; what one of our own applications says of itself; the address bar of a browser; what a player plays;
the file whose name stands in the title of the window; words that are highlighted; what was copied."""
from __future__ import annotations

import shutil
import subprocess
import time

from ..core import handover, ui
from ..core.ui import Gio, GLib
from . import clipboard

PLAYER, PLAYER_AT = "org.mpris.MediaPlayer2", "/org/mpris/MediaPlayer2"


def begin(shell, chosen: int | None = None):
    """`chosen`: a window; without one it is the one in front."""
    windows = shell.windows
    if chosen is None and windows.focused is None and (icons := [p for d in shell.desktops.values() for p in d.selected()]):
        return show(shell, [p.as_uri() for p in icons])
    view = windows.views.get(chosen if chosen is not None else windows.focused if windows.focused is not None else windows.last)
    app = view["app-id"] if view else ""
    if app.startswith("org.ashrefos."):
        def answer(bus, res):
            try:
                held = bus.call_finish(res).unpack()[0]
            except GLib.Error:                           # a window that keeps nothing, or is busy
                held = []
            if held:
                show(shell, held)
            else:
                others(shell, None)
        return Gio.bus_get_sync(Gio.BusType.SESSION, None).call(app, "/org/ashrefos/Holds", "org.ashrefos.Holds", "Here", None, GLib.VariantType("(as)"), Gio.DBusCallFlags.NO_AUTO_START, 1000, None, answer)
    if handover.is_browser(app) and shutil.which("wtype"):
        if chosen is not None:
            windows.activate(chosen)
        elif windows.focused is None:                    # the search of the menu had the keyboard until now
            windows.give_back()
        shell.deaf = time.monotonic() + 4                # what is copied here is no copy of the person's
        return ui.run_async(ask, lambda found: show(shell, [found]) if found else others(shell, view), lambda e: (shell.log.info("handover: %s", e), others(shell, view)))
    others(shell, view)


def keys(*args) -> None:
    subprocess.run(["wtype", *args], timeout=3, check=True, stderr=subprocess.DEVNULL)


def offered(*more) -> list[str]:
    return subprocess.run(["wl-paste", "--list-types", *more], capture_output=True, text=True, timeout=3).stdout.split()


def ask() -> str:
    """The address of the page in front, taken out of the address bar as a person would: Ctrl+L, Ctrl+C. What was on the clipboard is put back."""
    before = clipboard.read()
    if before is None and offered():                     # a password, or something that couldn't be put back
        return ""
    time.sleep(0.25)
    subprocess.run(["wl-copy", "--clear"], timeout=3)
    found = ""
    try:
        keys("-M", "ctrl", "-k", "l", "-m", "ctrl")
        time.sleep(0.12)
        keys("-M", "ctrl", "-k", "c", "-m", "ctrl")
        until = time.monotonic() + 1
        while not found and time.monotonic() < until:
            time.sleep(0.05)
            if any(t.startswith("text/plain") for t in offered()):
                found = handover.address(subprocess.run(["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=3).stdout)
                break
        keys("-k", "Escape")                             # out of the address bar again
    finally:
        if before:
            clipboard.write(*before)
        else:
            subprocess.run(["wl-copy", "--clear"], timeout=3)
    return found


def played(pid: int, app: str) -> str:
    """What the player in this window plays, when it says where that is: a song in Spotify has a page, a film in a player is a file."""
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def call(name, at, iface, method, args, kind):
        return bus.call_sync(name, at, iface, method, args, GLib.VariantType(kind), Gio.DBusCallFlags.NO_AUTO_START, 700, None).unpack()
    for name in call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames", None, "(as)")[0]:
        if not name.startswith(PLAYER + "."):
            continue
        try:
            owner = call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetConnectionUnixProcessID", GLib.Variant("(s)", (name,)), "(u)")[0]
            if owner != pid and app.casefold().split(".")[-1] not in name.removeprefix(PLAYER).casefold().split("."):
                continue
            url = str(call(name, PLAYER_AT, "org.freedesktop.DBus.Properties", "Get", GLib.Variant("(ss)", (PLAYER + ".Player", "Metadata")), "(v)")[0].get("xesam:url") or "")
        except GLib.Error:
            continue
        if handover.look(url)["kind"]:
            return url
    return ""


def marked(*more) -> str:
    """Words that are highlighted (--primary) or were copied. What a password manager marks as secret stays where it is."""
    types = offered(*more)
    if "x-kde-passwordManagerHint" in types or not any(t.startswith("text/plain") or t in ("UTF8_STRING", "STRING") for t in types):
        return ""
    text = subprocess.run(["wl-paste", "--no-newline", *more], capture_output=True, timeout=3).stdout.decode("utf-8", "replace").strip()
    return f"text:{text}" if text else ""


def others(shell, view: dict | None):
    """A program that says nothing of itself."""
    def find() -> str:
        if view:
            if url := played(view.get("pid", 0), view["app-id"]):
                return url
            if path := handover.named(view.get("title", ""), handover.held_open(view.get("pid", 0))) or handover.named(view.get("title", ""), handover.recent()):
                return path.as_uri()
        return marked("--primary") or marked()
    ui.run_async(find, lambda found: show(shell, [found] if found else []), lambda e: (shell.log.info("handover: %s", e), show(shell, [])))


def show(shell, what: list[str]):
    shell.spawn(["ashref-app", "handover", *(handover.wrap(w) for w in what)])
