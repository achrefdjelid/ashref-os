"""What is played now, as a card with its cover: on the desktop, in the Control Center. The song may come from any player, a browser too."""
from __future__ import annotations

import time

from ..core import covers, motion
from ..core.covers import rect, rgba, rounded
from ..core.ui import Gdk, GLib, Gtk, Pango, box, button, label


class Line(Gtk.Widget):
    """How far the song is. It counts by itself while it is seen, and asks the player only after a change; a click goes to that place."""
    def __init__(self, radio):
        super().__init__(css_classes=["np-line"], hexpand=True)
        self.radio, self.at, self.since, self.long, self.runs, self.tick = radio, 0.0, 0.0, 0.0, False, 0
        g = Gtk.GestureClick()
        g.connect("pressed", lambda g, *_: g.set_state(Gtk.EventSequenceState.CLAIMED))
        g.connect("released", self._go)
        self.add_controller(g)
        self.connect("map", lambda *_: self.follow())
        self.connect("unmap", lambda *_: self._rest())

    def do_measure(self, orientation, _for):
        return (30, 60, -1, -1) if orientation == Gtk.Orientation.HORIZONTAL else (14, 14, -1, -1)

    def follow(self):
        """After every change of what plays."""
        now = self.radio.now
        self.long, self.runs = (now["length"], now["state"] == "Playing") if now else (0.0, False)
        self.set_visible(self.long > 1)
        if self.long > 1 and self.get_mapped():
            self.radio.position(self._heard)
        if self.runs and self.long > 1 and self.get_mapped():
            self.tick = self.tick or GLib.timeout_add(1000, lambda: self.queue_draw() or True)
        else:
            self._rest()

    def _heard(self, seconds):
        self.at, self.since = seconds, time.monotonic()
        self.queue_draw()

    def _rest(self):
        if self.tick:
            GLib.source_remove(self.tick)
            self.tick = 0

    def _go(self, _g, _n, x, _y):
        if self.long > 1 and self.radio.now and self.radio.now["seek"]:
            self.at, self.since = self.long * max(0.0, min(1.0, x / max(1, self.get_width()))), time.monotonic()
            self.radio.seek(self.at)
            self.queue_draw()

    def do_snapshot(self, snapshot):
        w, h, color = self.get_width(), self.get_height(), self.get_color()
        at = self.at + (time.monotonic() - self.since if self.runs else 0.0)
        part = max(0.0, min(1.0, at / self.long)) if self.long else 0.0
        faint = color.copy()
        faint.alpha *= 0.30
        for wide, c in ((w, faint), (w * part, color)):
            if wide > 0:
                r = rect(0, h / 2 - 2, wide, 4)
                snapshot.push_rounded_clip(rounded(r, 2))
                snapshot.append_color(c, r)
                snapshot.pop()


class Shade(Gtk.Widget):
    """Dark towards the foot, so that the words can be read on any cover."""
    def __init__(self, corner: float, even: float = 0.0):
        super().__init__(can_target=False, hexpand=True, vexpand=True)
        self.corner, self.even = corner, even

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        whole, black = rect(0, 0, w, h), lambda a: rgba((6, 7, 12), a)                       # noqa: E731
        p = lambda y: covers.Graphene.Point().init(0, y)                                    # noqa: E731
        snapshot.push_rounded_clip(rounded(whole, self.corner))
        snapshot.append_linear_gradient(whole, p(0), p(h), [covers.stop(0, black(max(self.even, 0.10))), covers.stop(0.30, black(max(self.even, 0.34))), covers.stop(0.62, black(0.72)), covers.stop(1, black(0.82))])
        snapshot.pop()


class Keys(Gtk.Box):
    def __init__(self, radio, css: str = "np-key"):
        super().__init__(css_classes=["np-keys"], halign=Gtk.Align.CENTER, spacing=4)
        self.keys = {}
        for key, icon, tip in (("Previous", "media-skip-backward-symbolic", "Previous"), ("PlayPause", "media-playback-start-symbolic", "Play"), ("Next", "media-skip-forward-symbolic", "Next")):
            b = self.keys[key] = button(icon, tip=tip, click=lambda key=key: radio.press(key), css=("flat", "circular", css, *(["main"] if key == "PlayPause" else [])))
            b.set_cursor(Gdk.Cursor.new_from_name("pointer"))
            self.append(b)

    def show(self, now: dict | None):
        runs = bool(now and now["state"] == "Playing")
        self.keys["PlayPause"].set_icon_name("media-playback-pause-symbolic" if runs else "media-playback-start-symbolic")
        self.keys["PlayPause"].set_tooltip_text("Pause" if runs else "Play")
        for key, can in (("Previous", "previous"), ("PlayPause", "play"), ("Next", "next")):
            self.keys[key].set_sensitive(bool(now and now[can]))


class Card(Gtk.Overlay):
    """`kind`: "desk" for the desktop, "tile" for the square place in the Control Center of Liquid Glass, "row" for the line in the others."""
    def __init__(self, shell, kind: str, corner: float = 18, there=lambda on: None):
        super().__init__(css_classes=["nowplaying", f"np-{kind}"])
        self.radio, self.kind, self.there, self.seen = shell.radio, kind, there, None
        disc = kind == "desk" and shell.settings.get("music.card") == "disc"
        E = Pango.EllipsizeMode.END
        self.title, self.by = label("", "np-title", ellipsize=E, max_width_chars=14, hexpand=True), label("", "np-by", ellipsize=E, max_width_chars=14, hexpand=True)
        self.keys, self.line, self.aura = Keys(self.radio), Line(self.radio), None
        names = box(self.title, self.by, vertical=True, hexpand=True, valign=Gtk.Align.CENTER)
        if kind == "row":
            self.cover = covers.Cover(corner=10, dots=128, width_request=44, height_request=44, valign=Gtk.Align.CENTER)
            self.set_child(box(self.cover, box(names, self.line, vertical=True, hexpand=True, valign=Gtk.Align.CENTER), self.keys, spacing=12, css=("np-words",)))
        elif disc:
            self.aura = covers.Aura(deep=0.42, corner=corner)
            self.cover = covers.Cover(disc=True, dots=256, width_request=92, height_request=92, valign=Gtk.Align.CENTER)
            self.set_child(self.aura)
            side = box(names, self.line, self.keys, vertical=True, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
            self.add(box(self.cover, side, spacing=12, css=("np-words",)))
        else:
            self.cover = covers.Cover(corner=corner, dots=512, hexpand=True, vexpand=True)
            self.set_child(self.cover)
            self.shade = Shade(corner)
            self.add_overlay(self.shade)
            self.add(box(box(vexpand=True), names, self.line, self.keys, vertical=True, spacing=2, css=("np-words",)))
        self.disc = disc
        self.off = self.radio.listen(self.load)
        self.connect("destroy", lambda *_: self.off())
        self.load()

    def add(self, words):
        self.add_overlay(words)
        self.set_measure_overlay(words, True)

    def load(self):
        now = self.radio.now
        on = now is not None
        if on:
            self.title.set_label(now["title"] or "Playing")
            self.by.set_label(now["by"])
            self.by.set_visible(bool(now["by"]))
            self.title.set_tooltip_text(now["title"])
            self.cover.show(now["cover"], now["title"] or "Playing")
            if self.aura:
                found = covers.get(now["cover"], 256, lambda _t, c: self.aura.show(c))
                if found or not now["cover"]:
                    self.aura.show(found[1] if found else covers.own_colours(now["title"] or "Playing"))
        self.keys.show(now)
        self.line.follow()
        if self.disc:
            self.cover.spin(on and now["state"] == "Playing")
        if on != self.seen:
            self.seen = on
            self.there(on)


def appear(widget: Gtk.Widget, settings) -> None:
    if motion.on(settings, "pages"):
        motion.travel(widget, "in")
