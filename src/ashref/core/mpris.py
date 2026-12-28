"""Says to the rest of the desktop what an application of ours plays (MPRIS), and takes the keys of the Control Center, the bar and the keyboard."""
from __future__ import annotations

from gi.repository import Gio, GLib

PATH, ROOT, PLAYER = "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2", "org.mpris.MediaPlayer2.Player"
_P = lambda n, t, a="read": f'<property name="{n}" type="{t}" access="{a}"/>'                 # noqa: E731
XML = (f'<node><interface name="{ROOT}"><method name="Raise"/><method name="Quit"/>' + "".join(_P(n, "b") for n in ("CanQuit", "CanRaise", "HasTrackList"))
       + _P("Identity", "s") + _P("DesktopEntry", "s") + _P("SupportedUriSchemes", "as") + _P("SupportedMimeTypes", "as") + "</interface>"
       f'<interface name="{PLAYER}">' + "".join(f'<method name="{m}"/>' for m in ("Next", "Previous", "Pause", "PlayPause", "Stop", "Play"))
       + '<method name="Seek"><arg type="x" direction="in"/></method><method name="SetPosition"><arg type="o" direction="in"/><arg type="x" direction="in"/></method>'
       '<method name="OpenUri"><arg type="s" direction="in"/></method><signal name="Seeked"><arg type="x"/></signal>'
       + _P("PlaybackStatus", "s") + _P("Rate", "d") + _P("MinimumRate", "d") + _P("MaximumRate", "d") + _P("Metadata", "a{sv}") + _P("Volume", "d", "readwrite") + _P("Position", "x")
       + "".join(_P(n, "b") for n in ("CanGoNext", "CanGoPrevious", "CanPlay", "CanPause", "CanSeek", "CanControl")) + "</interface></node>")


def metadata(number: int, title: str, by: str = "", album: str = "", length: float = 0, cover: str = "", path: str = "", words: str = "") -> GLib.Variant:
    out = {"mpris:trackid": GLib.Variant("o", f"/org/ashrefos/Music/{number}"), "xesam:title": GLib.Variant("s", title)}
    if by:
        out["xesam:artist"] = GLib.Variant("as", [by])
    if album:
        out["xesam:album"] = GLib.Variant("s", album)
    if length:
        out["mpris:length"] = GLib.Variant("x", int(length * 1e6))
    for key, file in (("mpris:artUrl", cover), ("xesam:url", path)):
        if file:
            out[key] = GLib.Variant("s", Gio.File.new_for_path(file).get_uri())
    if words:
        out["xesam:asText"] = GLib.Variant("s", words)
    return GLib.Variant("a{sv}", out)


class Voice:
    """`player` answers: state (Playing, Paused, Stopped), meta (a variant from metadata()), position (seconds), volume, can_next, can_previous,
    can_play, and does: play, pause, toggle, next, previous, stop, seek_to(seconds), set_volume(0 to 1), open_uri(uri), raise_."""

    def __init__(self, name: str, identity: str, entry: str, player):
        self.player, self.identity, self.entry, self.bus, self.ids, self.told = player, identity, entry, None, [], {}
        self.owner = Gio.bus_own_name(Gio.BusType.SESSION, f"{ROOT}.{name}", Gio.BusNameOwnerFlags.NONE, self._there, None, None)

    def _there(self, bus, _name):
        self.bus = bus
        self.ids = [bus.register_object(PATH, i, self._called, self._read, self._written) for i in Gio.DBusNodeInfo.new_for_xml(XML).interfaces]

    def close(self):
        for i in self.ids:
            self.bus.unregister_object(i)
        self.ids = []
        Gio.bus_unown_name(self.owner)

    def value(self, name: str) -> GLib.Variant | None:
        p = self.player
        b, s = (lambda v: GLib.Variant("b", bool(v))), (lambda v: GLib.Variant("s", v))
        return {"CanQuit": lambda: b(True), "CanRaise": lambda: b(True), "HasTrackList": lambda: b(False), "Identity": lambda: s(self.identity), "DesktopEntry": lambda: s(self.entry),
                "SupportedUriSchemes": lambda: GLib.Variant("as", ["file"]), "SupportedMimeTypes": lambda: GLib.Variant("as", ["audio/mpeg", "audio/flac", "audio/ogg", "audio/mp4"]),
                "PlaybackStatus": lambda: s(p.state), "Rate": lambda: GLib.Variant("d", 1.0), "MinimumRate": lambda: GLib.Variant("d", 1.0), "MaximumRate": lambda: GLib.Variant("d", 1.0),
                "Metadata": lambda: p.meta, "Volume": lambda: GLib.Variant("d", p.volume), "Position": lambda: GLib.Variant("x", int(p.position * 1e6)),
                "CanGoNext": lambda: b(p.can_next), "CanGoPrevious": lambda: b(p.can_previous), "CanPlay": lambda: b(p.can_play), "CanPause": lambda: b(p.can_play),
                "CanSeek": lambda: b(p.can_play), "CanControl": lambda: b(True)}[name]()

    def _read(self, _bus, _sender, _path, _iface, name):
        return self.value(name)

    def _written(self, _bus, _sender, _path, _iface, name, value):
        if name == "Volume":
            self.player.set_volume(min(1.0, max(0.0, value.unpack())))
        return name == "Volume"

    def _called(self, _bus, _sender, _path, _iface, method, args, call):
        p, a = self.player, args.unpack()
        do = {"Raise": p.raise_, "Quit": p.quit, "Next": p.next, "Previous": p.previous, "Pause": p.pause, "Play": p.play, "PlayPause": p.toggle, "Stop": p.stop}
        if method in do:
            do[method]()
        elif method == "Seek":
            p.seek_to(p.position + a[0] / 1e6)
        elif method == "SetPosition":
            p.seek_to(a[1] / 1e6)
        elif method == "OpenUri":
            p.open_uri(a[0])
        call.return_value(None)

    def tell(self) -> None:
        """After a change: everybody who listens hears what is different now."""
        if not self.bus or not self.ids:
            return
        now = {n: self.value(n) for n in ("PlaybackStatus", "Metadata", "Volume", "CanGoNext", "CanGoPrevious", "CanPlay", "CanPause", "CanSeek")}
        new = {n: v for n, v in now.items() if n not in self.told or not v.equal(self.told[n])}
        if new:
            self.told = now
            self.bus.emit_signal(None, PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged", GLib.Variant("(sa{sv}as)", (PLAYER, new, [])))

    def jumped(self) -> None:
        if self.bus and self.ids:
            self.bus.emit_signal(None, PATH, PLAYER, "Seeked", GLib.Variant("(x)", (int(self.player.position * 1e6),)))
