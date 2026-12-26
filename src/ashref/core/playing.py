"""What is being played on this computer, and its three keys, through the interface every player offers on the user's own bus (MPRIS).

Nothing is asked for while nobody looks: a Watcher listens between start() and stop() only. A cover is shown when it lies on this computer;
one on the internet is not fetched, since that would tell a stranger what is being heard."""
from __future__ import annotations

from urllib.parse import unquote, urlsplit

from gi.repository import Gio, GLib

PREFIX, PATH, PLAYER = "org.mpris.MediaPlayer2.", "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player"
ORDER = {"Playing": 0, "Paused": 1}


def cover(url: str) -> str:
    """The path of a cover that lies on this computer, or nothing."""
    parts = urlsplit(url or "")
    return unquote(parts.path) if parts.scheme == "file" and parts.netloc in ("", "localhost") else ""


def tell(props: dict) -> dict:
    """What a player says of itself, in the few words the desktop shows."""
    meta = props.get("Metadata") or {}
    by = meta.get("xesam:artist") or []
    return {"state": props.get("PlaybackStatus") or "Stopped", "title": str(meta.get("xesam:title") or "").strip(),
            "by": ", ".join(str(x) for x in ([by] if isinstance(by, str) else by) if x), "cover": cover(str(meta.get("mpris:artUrl") or "")),
            "previous": bool(props.get("CanGoPrevious")), "next": bool(props.get("CanGoNext")), "play": bool(props.get("CanPlay") or props.get("CanPause"))}


def choose(players: dict[str, dict]) -> str:
    """The player that matters: one that plays, then one that rests in the middle of something."""
    there = [n for n, p in players.items() if p["state"] in ORDER and (p["title"] or p["state"] == "Playing")]
    return min(there, key=lambda n: (ORDER[players[n]["state"]], n), default="")


class Watcher:
    """Keeps `players` true between start() and stop() and calls `changed` after every change."""
    def __init__(self, changed, bus=None):
        self.changed, self.bus, self.players, self.hooks, self.round = changed, bus, {}, [], 0

    def start(self) -> None:
        if self.hooks:
            return
        try:
            self.bus = self.bus or Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error:
            return
        none = Gio.DBusSignalFlags.NONE
        self.hooks = [self.bus.signal_subscribe(None, "org.freedesktop.DBus.Properties", "PropertiesChanged", PATH, PLAYER, none, lambda *_: self.look()),
                      self.bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", "/org/freedesktop/DBus", PREFIX[:-1],
                                                Gio.DBusSignalFlags.MATCH_ARG0_NAMESPACE, lambda *_: self.look())]
        self.look()

    def stop(self) -> None:
        self.round += 1                                    # an answer that is still on its way comes too late
        for h in self.hooks:
            self.bus.signal_unsubscribe(h)
        self.hooks = []

    def ask(self, name, path, of, method, args, done) -> None:
        now = self.round

        def answered(bus, result):
            try:
                value = bus.call_finish(result).unpack()
            except GLib.Error:                             # it has gone, or does not answer
                value = None
            if now == self.round:
                done(value)
        self.bus.call(name, path, of, method, args, None, Gio.DBusCallFlags.NO_AUTO_START, 1500, None, answered)

    def look(self) -> None:
        self.round += 1

        def named(answer):
            names = [n for n in (answer or [[]])[0] if n.startswith(PREFIX)]
            found, left = {}, len(names)
            if not names:
                return self.take({})

            def heard(name, value):
                nonlocal left
                left -= 1
                if value:
                    found[name] = tell(value[0])
                if not left:
                    self.take(found)
            for n in names:
                self.ask(n, PATH, "org.freedesktop.DBus.Properties", "GetAll", GLib.Variant("(s)", (PLAYER,)), lambda v, n=n: heard(n, v))
        self.ask("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames", None, named)

    def take(self, players: dict) -> None:
        if players != self.players:
            self.players = players
            self.changed()

    @property
    def now(self) -> dict | None:
        return self.players.get(choose(self.players))

    def press(self, key: str) -> None:
        """`key`: PlayPause, Next or Previous."""
        if self.bus and (name := choose(self.players)):
            self.bus.call(name, PATH, PLAYER, key, None, None, Gio.DBusCallFlags.NO_AUTO_START, 1500, None, None)
