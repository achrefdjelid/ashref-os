"""What is being played on this computer, and its three keys, through the interface every player offers on the user's own bus (MPRIS).

A Watcher listens between start() and stop() only. The desktop has one for the whole session (Radio): it hears when something changes, and
asks for the place in a song only while a card that shows it is seen. A cover on the internet, as Spotify and web players name it, is
fetched once from the address the player gives (core/liner.py), unless "music.online" is off."""
from __future__ import annotations

from urllib.parse import unquote, urlsplit

from gi.repository import Gio, GLib

from . import liner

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
            "by": ", ".join(str(x) for x in ([by] if isinstance(by, str) else by) if x), "cover": cover(str(meta.get("mpris:artUrl") or "")) or liner.kept_cover(str(meta.get("mpris:artUrl") or "")), "art": str(meta.get("mpris:artUrl") or ""),
            "previous": bool(props.get("CanGoPrevious")), "next": bool(props.get("CanGoNext")), "play": bool(props.get("CanPlay") or props.get("CanPause")),
            "seek": bool(props.get("CanSeek")), "length": number(meta.get("mpris:length")) / 1e6, "track": str(meta.get("mpris:trackid") or "")}


def number(value) -> float:
    """Some players write a number as words, or leave it out."""
    try:
        return max(0.0, float(value or 0))
    except (TypeError, ValueError):
        return 0.0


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

    def show(self) -> bool:
        """Brings the window of the player to the front. False where nothing plays."""
        if not (self.bus and (name := choose(self.players))):
            return False
        self.bus.call(name, PATH, PREFIX[:-1], "Raise", None, None, Gio.DBusCallFlags.NO_AUTO_START, 1500, None, None)
        return True

    def position(self, done) -> None:
        """Asks how far the song is, in seconds."""
        if self.bus and (name := choose(self.players)):
            self.ask(name, PATH, "org.freedesktop.DBus.Properties", "Get", GLib.Variant("(ss)", (PLAYER, "Position")), lambda v: v and done(number(v[0]) / 1e6))

    def seek(self, seconds: float) -> None:
        now, name = self.now, choose(self.players)
        if self.bus and now and now["seek"] and GLib.Variant.is_object_path(now["track"]):
            self.bus.call(name, PATH, PLAYER, "SetPosition", GLib.Variant("(ox)", (now["track"], int(seconds * 1e6))), None, Gio.DBusCallFlags.NO_AUTO_START, 1500, None, None)


class Radio(Watcher):
    """The one that listens for the whole desktop. Whoever shows what plays says so with listen()."""
    def __init__(self, bus=None, online=lambda: False, work=None):
        """`online()` says whether covers may be fetched; `work(what, then)` runs `what` in a thread."""
        super().__init__(self.spread, bus)
        self.ears: list = []
        self.online, self.work, self.tried = online, work, set()

    def fetch(self) -> None:
        """The cover of what plays now, when it is on the internet and was not asked for yet."""
        now = self.now
        if not now or now["cover"] or not self.work or now["art"] in self.tried or not liner.fit(now["art"]) or not self.online():
            return
        art = now["art"]
        self.tried.add(art)

        def there(path):
            for p in self.players.values() if path else ():
                if p["art"] == art:
                    p["cover"] = path
            if path:
                self.spread()
            else:
                GLib.timeout_add_seconds(60, lambda: self.tried.discard(art) or False)      # it may have been the connection
        self.work(lambda: liner.cover(art), there)

    def start(self) -> None:
        if not self.hooks:
            super().start()
            if self.hooks:
                self.hooks.append(self.bus.signal_subscribe(None, PLAYER, "Seeked", PATH, None, Gio.DBusSignalFlags.NONE, lambda *_: self.spread()))

    def spread(self) -> None:
        self.fetch()
        for ear in list(self.ears):
            ear()

    def listen(self, ear):
        """Returns what ends it again."""
        self.ears.append(ear)
        return lambda: ear in self.ears and self.ears.remove(ear)
