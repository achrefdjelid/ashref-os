"""Music: the songs on this computer, leafed through by their covers. The rest of the desktop hears what plays and has its keys (core/mpris.py)."""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

from ..core import covers, motion, mpris, paths, tunes  # noqa: E402
from ..core import liner  # noqa: E402
from ..core.listing import Gio  # noqa: E402
from ..core.ui import Adw, AshrefApp, Gdk, GLib, Gtk, Pango, box, button, clear, label, run_async  # noqa: E402


def clock(seconds: float) -> str:
    s = max(0, int(seconds + 0.05))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


class Player:
    """Plays a list of songs, one after the other."""
    def __init__(self, changed, trouble):
        Gst.init(None)
        self.changed, self.trouble = changed, trouble
        self.queue: list[tunes.Tune] = []
        self.at, self.state, self.mixed, self.again, self.order = -1, "Stopped", False, "off", []
        self.words, self.begin, self.failed = "", 0.0, 0
        self.bin = Gst.ElementFactory.make("playbin3", None) or Gst.ElementFactory.make("playbin", None)
        self.bin.set_property("flags", 0x02 | 0x10)                       # sound, and a volume of its own; no pictures
        bus = self.bin.get_bus()
        bus.add_signal_watch()
        bus.connect("message::eos", lambda *_: self.ended())
        bus.connect("message::error", self.broken)
        bus.connect("message::async-done", lambda *_: self.ready())

    # -- what mpris.Voice asks for
    @property
    def now(self) -> tunes.Tune | None:
        return self.queue[self.at] if 0 <= self.at < len(self.queue) else None

    @property
    def meta(self):
        t = self.now
        return mpris.metadata(self.at, t.title, t.by, t.album, t.length, t.cover, t.path, self.words) if t else GLib.Variant("a{sv}", {})

    @property
    def position(self) -> float:
        if self.state == "Stopped" or self.begin:
            return self.begin
        ok, at = self.bin.query_position(Gst.Format.TIME)
        return at / Gst.SECOND if ok else 0.0

    @property
    def length(self) -> float:
        ok, long = self.bin.query_duration(Gst.Format.TIME)
        return long / Gst.SECOND if ok and long > 0 else (self.now.length if self.now else 0.0)

    volume = property(lambda self: self.bin.get_property("volume") ** (1 / 3))
    can_play = property(lambda self: self.now is not None)
    can_next = property(lambda self: self.beside(1) is not None)
    can_previous = property(lambda self: self.now is not None)

    def set_volume(self, v: float):
        self.bin.set_property("volume", max(0.0, min(1.0, v)) ** 3)        # as the ear hears it
        self.changed()

    # -- the list
    def load(self, queue: list[tunes.Tune], at: int = 0, play: bool = True, begin: float = 0.0):
        self.queue, self.failed = list(queue), 0
        self.shuffle(self.mixed, at)
        self.open(at, play, begin)

    def shuffle(self, on: bool, first: int | None = None):
        self.mixed, first = on, self.at if first is None else first
        self.order = list(range(len(self.queue)))
        if on:
            random.shuffle(self.order)
            if first in self.order:
                self.order.remove(first)
                self.order.insert(0, first)

    def beside(self, way: int) -> int | None:
        if self.at not in self.order:
            return None
        i = self.order.index(self.at) + way
        return self.order[i] if 0 <= i < len(self.order) else self.order[i % len(self.order)] if self.again == "all" and self.order else None

    def open(self, at: int, play: bool = True, begin: float = 0.0):
        if not 0 <= at < len(self.queue):
            return
        self.bin.set_state(Gst.State.NULL)
        self.at, self.begin, self.words = at, begin, ""
        self.bin.set_property("uri", Path(self.now.path).as_uri())
        self.bin.set_state(Gst.State.PLAYING if play else Gst.State.PAUSED)
        self.state = "Playing" if play else "Paused"
        self.changed()

    def ready(self):
        if self.begin:                                     # go on where it was left
            at, self.begin = self.begin, 0.0
            self.bin.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT, int(at * Gst.SECOND))
        self.failed = 0
        self.changed()

    def broken(self, _bus, message):
        error, _more = message.parse_error()
        self.bin.set_state(Gst.State.NULL)
        self.failed += 1
        name, there = self.now.title if self.now else "", bool(self.now and Path(self.now.path).exists())
        self.trouble(name, error.message if there else "The file is no longer there.")
        if self.state == "Playing" and (n := self.beside(1)) is not None and self.failed < min(5, len(self.queue)):
            self.open(n)
        else:
            self.state = "Stopped"
            self.changed()

    def ended(self):
        if self.again == "one":
            self.seek_to(0)
        elif (n := self.beside(1)) is not None:
            self.open(n)
        else:
            self.open(self.order[0] if self.order else 0, play=False)

    # -- keys
    def play(self):
        if self.now and self.state != "Playing":
            if self.state == "Stopped":
                return self.open(self.at)
            self.bin.set_state(Gst.State.PLAYING)
            self.state = "Playing"
            self.changed()

    def pause(self):
        if self.state == "Playing":
            self.bin.set_state(Gst.State.PAUSED)
            self.state = "Paused"
            self.changed()

    def toggle(self):
        self.pause() if self.state == "Playing" else self.play()

    def stop(self):
        self.bin.set_state(Gst.State.NULL)
        self.state, self.begin = "Stopped", 0.0
        self.changed()

    def next(self):
        if (n := self.beside(1)) is not None:
            self.open(n, self.state == "Playing")

    def previous(self):
        if self.position > 4 or (n := self.beside(-1)) is None:
            self.seek_to(0)
        else:
            self.open(n, self.state == "Playing")

    def seek_to(self, seconds: float):
        if self.now:
            end = self.length
            self.bin.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE, int(max(0.0, min(seconds, end - 0.3 if end else seconds)) * Gst.SECOND))
            self.jumped()

    def jumped(self):
        """Set by the application."""


class Words(Gtk.ScrolledWindow):
    """The words of a song. The line that is sung is bright and in the middle; pressing one goes there."""
    def __init__(self, app):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vscrollbar_policy=Gtk.PolicyType.EXTERNAL, hexpand=True, vexpand=True, css_classes=["words"])
        self.app, self.lines, self.rows, self.at = app, [], [], -2
        self.column = box(vertical=True, spacing=4, css=("words-column",), valign=Gtk.Align.START)
        self.set_child(self.column)
        self.glide = motion.Glide(self, lambda v: self.get_vadjustment().set_value(v))
        self.connect("notify::height-request", lambda *_: self.center(False))
        self.touched = 0.0
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll", lambda *_: self.hands_on() and False)
        self.add_controller(wheel)

    def hands_on(self):
        """Somebody looks for a line: the page stays with them for four seconds."""
        self.glide.stop()
        self.touched = GLib.get_monotonic_time() / 1e6

    def show(self, lines):
        clear(self.column)
        self.lines, self.rows, self.at = lines, [], -2
        timed = bool(lines) and lines[0][0] >= 0
        for t, text in lines:
            row = Gtk.Button(child=label(text or "♪", wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR), css_classes=["word-line"] + ([] if timed else ["still"]), has_frame=False, focus_on_click=False)
            if timed:
                row.connect("clicked", lambda _b, t=t: self.app.player.seek_to(t))
            else:
                row.set_can_target(False)
            self.rows.append(row)
            self.column.append(row)
        self.glide.stop()
        self.glide.at = 0.0
        self.get_vadjustment().set_value(0)

    def sing(self, seconds: float):
        n = tunes.line_at(self.lines, seconds + 0.15)
        if n == self.at:
            return
        for i, row in enumerate(self.rows):
            (row.add_css_class if i == n else row.remove_css_class)("sung")
            (row.add_css_class if i < n else row.remove_css_class)("past")
        self.at = n
        self.center(True)

    def center(self, move: bool):
        if not (0 <= self.at < len(self.rows)) or GLib.get_monotonic_time() / 1e6 - self.touched < 4:
            return
        ok, r = self.rows[self.at].compute_bounds(self.column)
        adj = self.get_vadjustment()
        if ok and self.get_height():
            goal = max(0.0, min(adj.get_upper() - adj.get_page_size(), r.get_y() + r.get_height() / 2 - self.get_height() * 0.42))
            self.glide.at = adj.get_value()
            self.glide.to(goal, motion.ms(self.app.settings, 620) if move and motion.on(self.app.settings, "pages") else 1, motion.ease_out)


class Music(AshrefApp):
    name = "Music"
    size = (1120, 740)
    scheme = "dark"                                        # the colours of the covers lie behind everything

    def __init__(self):
        super().__init__(flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.songs: list[tunes.Tune] = []
        self.albums: list[list[tunes.Tune]] = []
        self.shown: list[tunes.Tune] = []
        self.pending, self.reading, self.kept_open, self.ticks, self.sliding = [], False, False, 0, False
        self.wordless, self.looked = None, set()
        self.player = self.voice = self.win = None

    def title(self):
        return "Music"

    def setup(self):
        self.player = Player(self.sync, self.trouble)
        self.player.raise_, self.player.quit = self.come_back, self.quit
        self.player.open_uri = lambda uri: self.play_files([Gio.File.new_for_uri(uri)])
        self.voice = mpris.Voice("ashrefmusic", "Music", "org.ashrefos.Music", self.player)
        self.player.jumped = self.voice.jumped
        self.player.set_volume(self.settings.get("music.volume"))

    # -- the window
    def build(self):
        S, P = self.settings, self.player
        self.aura = covers.Aura()
        self.flow = covers.Flow(self.leafed, self.flow_pressed, S)
        self.flow_title, self.flow_by = label("", "flow-title", xalign=0.5, ellipsize=Pango.EllipsizeMode.END), label("", "flow-by", xalign=0.5, ellipsize=Pango.EllipsizeMode.END)
        flow = box(self.flow, self.flow_title, self.flow_by, vertical=True, css=("flow-page",))

        self.table = Gtk.ListView(factory=self.rows_factory(), single_click_activate=False, css_classes=["songs"])
        self.store = Gio.ListStore.new(Gtk.StringObject)
        self.table.set_model(Gtk.SingleSelection(model=self.store, autoselect=False, can_unselect=True))
        self.table.connect("activate", lambda _t, n: self.play_list(self.shown, n))
        songs = Gtk.ScrolledWindow(child=Adw.ClampScrollable(child=self.table, maximum_size=900), hscrollbar_policy=Gtk.PolicyType.NEVER)

        self.big = covers.Cover(corner=26, dots=640, hexpand=False, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, width_request=300, height_request=300)
        self.record = covers.Cover(disc=True, dots=640, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, width_request=300, height_request=300)
        self.faces = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=motion.ms(S, 260), valign=Gtk.Align.CENTER)
        self.faces.add_named(self.big, "cover"); self.faces.add_named(self.record, "disc")
        turn = Gtk.GestureClick()
        turn.connect("released", lambda *_: S.set("music.card", "cover" if S.get("music.card") == "disc" else "disc"))
        self.faces.add_controller(turn)
        self.faces.set_tooltip_text("Cover or record")
        self.now_title, self.now_by = label("", "now-title", xalign=0.5, ellipsize=Pango.EllipsizeMode.END, max_width_chars=26), label("", "now-by", xalign=0.5, ellipsize=Pango.EllipsizeMode.END, max_width_chars=30)
        self.words = Words(self)
        self.no_words = label("No words for this song.\nLay a file with the same name and the ending .lrc beside it, and they run along.", "no-words", wrap=True, xalign=0.5,
                              justify=Gtk.Justification.CENTER, valign=Gtk.Align.CENTER, vexpand=True, hexpand=True)
        self.sheet = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hexpand=True)
        self.sheet.add_named(self.words, "words"); self.sheet.add_named(self.no_words, "none")
        self.left = box(self.faces, self.now_title, self.now_by, vertical=True, spacing=6, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, css=("now-left",))
        now = box(self.left, self.sheet, homogeneous=True, spacing=20, css=("now-page",))

        self.empty = Adw.StatusPage(icon_name="org.ashrefos.Music", title="No music yet", description="Songs in your Music folder show up here by themselves. You can choose another folder, too, or drop songs here.")
        self.empty.set_child(box(button(label="Choose a folder…", click=self.add_folder, css=("pill", "suggested-action")), button(label="Open songs…", click=self.open_dialog, css=("pill",)),
                                 spacing=10, halign=Gtk.Align.CENTER))
        self.wait_text = label("Reading your songs…", "dim", xalign=0.5)
        wait = box(Adw.Spinner(width_request=36, height_request=36, halign=Gtk.Align.CENTER), self.wait_text, vertical=True, spacing=12, valign=Gtk.Align.CENTER)
        self.stack = Gtk.Stack(vexpand=True)
        for name, w in (("flow", flow), ("songs", songs), ("now", now), ("empty", self.empty), ("wait", wait)):
            self.stack.add_named(w, name)

        # on top
        self.view_keys = {}
        views, first = box(css=("music-views",), spacing=2), None
        for name, text in (("flow", "Covers"), ("songs", "Songs"), ("now", "Playing")):
            b = Gtk.ToggleButton(label=text, css_classes=["view-key"], focus_on_click=False)
            if first:
                b.set_group(first)
            first = first or b
            b.connect("toggled", lambda b, name=name: b.get_active() and self.show_view(name))
            self.view_keys[name] = b
            views.append(b)
        header = Adw.HeaderBar(title_widget=views)
        self.find = Gtk.SearchEntry(placeholder_text="Search songs", width_request=190)
        self.find.connect("search-changed", lambda *_: self.sift())
        self.find.connect("stop-search", lambda e: e.set_text(""))
        menu = Gio.Menu()
        for text, action in (("Open songs…", "app.open"), ("Add a folder…", "app.add-folder"), ("Read the folders again", "app.again"), ("Only the Music folder", "app.only-music")):
            menu.append(text, action)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu", primary=True))
        header.pack_end(self.find)

        # the player: one long pane of glass
        self.b_prev = button("media-skip-backward-symbolic", tip="Previous", click=P.previous, css=("flat", "circular", "play-key"))
        self.b_play = button("media-playback-start-symbolic", tip="Play or pause (Space)", click=self.toggle, css=("flat", "circular", "play-key", "main"))
        self.b_next = button("media-skip-forward-symbolic", tip="Next", click=P.next, css=("flat", "circular", "play-key"))
        self.small = covers.Cover(corner=8, dots=128, width_request=42, height_request=42, valign=Gtk.Align.CENTER)
        self.s_title, self.s_by = label("Nothing is playing", "ptitle", ellipsize=Pango.EllipsizeMode.END, hexpand=True), label("", "pby", ellipsize=Pango.EllipsizeMode.END, hexpand=True)
        self.wave = covers.Wave()
        self.gone, self.left_ = label("0:00", ("ptime",)), label("0:00", ("ptime",))
        self.line = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, draw_value=False, hexpand=True, css_classes=["pline"], adjustment=Gtk.Adjustment(lower=0, upper=1, step_increment=5, page_increment=15))
        self.line.connect("change-value", self.slide)
        words = box(box(self.s_title, self.s_by, vertical=True, valign=Gtk.Align.CENTER, hexpand=True), self.wave, spacing=8)
        inset = box(self.small, box(words, box(self.gone, self.line, self.left_, spacing=8), vertical=True, hexpand=True, valign=Gtk.Align.CENTER), css=("inset",), spacing=11, hexpand=True)
        look = Gtk.GestureClick()
        look.connect("released", lambda *_: P.now and self.view_keys["now"].set_active(True))
        self.small.add_controller(look)
        self.b_mix = Gtk.ToggleButton(icon_name="media-playlist-shuffle-symbolic", tooltip_text="Any order", css_classes=["flat", "circular", "play-key"], active=S.get("music.mixed"))
        self.b_mix.connect("toggled", lambda b: (P.shuffle(b.get_active()), S.set("music.mixed", b.get_active()), self.sync()))
        self.b_again = button("media-playlist-repeat-symbolic", tip="Again", click=self.turn_again, css=("flat", "circular", "play-key"))
        self.loud = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, draw_value=False, width_request=92, css_classes=["pline"], adjustment=Gtk.Adjustment(lower=0, upper=1, step_increment=0.05, page_increment=0.1, value=S.get("music.volume")))
        self.loud.connect("value-changed", lambda s: P.set_volume(s.get_value()))
        self.b_loud = Gtk.Image(icon_name="audio-volume-high-symbolic", css_classes=["loud"])
        self.pill = box(self.b_prev, self.b_play, self.b_next, inset, self.b_mix, self.b_again, self.b_loud, self.loud, spacing=5, css=("player",))
        self.quiet_parts = (self.b_loud, self.loud, self.b_mix, self.b_again)

        view = Adw.ToolbarView(content=box(self.stack, self.pill, vertical=True))
        view.add_top_bar(header)
        self.over = Gtk.Overlay(child=self.aura)
        self.over.add_overlay(view)
        self.win = w = self.window(self.over)
        w.add_css_class("music")
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 760px"))
        for part in self.quiet_parts:
            narrow.add_setter(part, "visible", False)
        narrow.add_setter(self.find, "visible", False)
        narrow.add_setter(self.left, "visible", False)
        w.add_breakpoint(narrow)
        for name, run, keys in (("open", self.open_dialog, ["<Control>o"]), ("add-folder", self.add_folder, []), ("again", lambda: self.read(True), ["F5"]), ("only-music", lambda: (S.set("music.folders", []), self.read()), []),
                                ("find", self.find.grab_focus, ["<Control>f"]), ("flow", lambda: self.view_keys["flow"].set_active(True), ["<Control>1"]),
                                ("songs", lambda: self.view_keys["songs"].set_active(True), ["<Control>2"]), ("now", lambda: self.view_keys["now"].set_active(True), ["<Control>3"]),
                                ("next", P.next, ["<Control>Right"]), ("previous", P.previous, ["<Control>Left"]),
                                ("louder", lambda: self.loud.set_value(self.loud.get_value() + 0.05), ["<Control>Up"]), ("quieter", lambda: self.loud.set_value(self.loud.get_value() - 0.05), ["<Control>Down"])):
            self.action(name, run, *keys)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.key)
        w.add_controller(keys)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", lambda _t, value, *_: self.play_files(value.get_files()) or True)
        w.add_controller(drop)
        w.connect("close-request", self.closing)
        w.connect("map", lambda *_: self.beat())
        S.on_change(self.on_setting)
        P.again = S.get("music.again")
        P.mixed = S.get("music.mixed")
        self.face()
        self.show_again()
        if self.pending:
            self.play_files(self.pending)
        else:
            self.last_time()
        self.read()
        self.sync()
        return w

    def key(self, _c, key, _code, state):
        if isinstance(self.win.get_focus(), Gtk.Text) or state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if key == Gdk.KEY_space:
            self.toggle()
            return True
        if key in (Gdk.KEY_Left, Gdk.KEY_Right) and self.flow.get_mapped() and not isinstance(self.win.get_focus(), (Gtk.Range, Gtk.ToggleButton)):
            return self.flow.turn(key)               # the covers are what lies in front, wherever the keyboard is
        return False

    def on_setting(self, key, _v):
        if key == "music.card":
            self.face()

    def face(self):
        self.faces.set_visible_child_name(self.settings.get("music.card"))

    def rows_factory(self):
        f = Gtk.SignalListItemFactory()

        def setup(_f, item):
            cover, title, by, album, long, wave = covers.Cover(corner=8, dots=128, width_request=40, height_request=40), *(label("", c, ellipsize=Pango.EllipsizeMode.END, hexpand=c != "song-long") for c in ("song-title", "song-by", "song-by", "song-long")), covers.Wave()
            long.set_hexpand(False)
            long.set_xalign(1)
            long.set_size_request(48, -1)
            album.set_hexpand(False)
            album.set_size_request(210, -1)
            album.set_max_width_chars(1)
            slot = box(wave, width_request=20, valign=Gtk.Align.CENTER)
            row = box(cover, box(title, by, vertical=True, valign=Gtk.Align.CENTER, hexpand=True), slot, album, long, spacing=13, css=("song",))
            row.parts = cover, title, by, album, long, wave
            item.set_child(row)

        def bind(_f, item):
            t, (cover, title, by, album, long, wave) = self.shown[int(item.get_item().get_string())], item.get_child().parts
            cover.what = None
            cover.show(t.cover, t.album or t.title)
            cover.glide.to(1.0, 1)
            title.set_label(t.title); by.set_label(t.by or "Unknown"); album.set_label(t.album); long.set_label(clock(t.length))
            self.mark(item, t, wave)
        f.connect("setup", setup)
        f.connect("bind", bind)
        self.bound = {}
        f.connect("bind", lambda _f, item: self.bound.__setitem__(item.get_position(), item))
        f.connect("unbind", lambda _f, item: self.bound.pop(item.get_position(), None))
        return f

    def mark(self, item, t, wave):
        on = bool(self.player.now and self.player.now.path == t.path)
        wave.set_visible(on)
        wave.run(on and self.player.state == "Playing")
        (item.get_child().add_css_class if on else item.get_child().remove_css_class)("on")

    # -- the library
    def folders(self) -> list[str]:
        own = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_MUSIC)
        return [f for f in dict.fromkeys([own, *self.settings.get("music.folders")]) if f and f != str(Path.home()) and Path(f).is_dir()]

    def read(self, all_again: bool = False):
        if self.reading:
            return
        if all_again:
            (paths.CACHE / "songs.json").unlink(missing_ok=True)
        self.reading = True
        if not self.songs:
            GLib.timeout_add(250, lambda: self.reading and not self.songs and self.stack.set_visible_child_name("wait") or False)

        def step(n, of):
            GLib.idle_add(lambda: self.wait_text.set_label(f"Reading your songs… {n} of {of}") and False)

        def done(songs):
            self.reading = False
            self.take(songs)

        def failed(e):
            self.reading = False
            self.log.exception("songs could not be read", exc_info=e)
            self.take([])
        run_async(lambda: tunes.library(self.folders(), step), done, failed)

    def take(self, songs):
        self.songs = songs
        self.sift()
        self.sync()

    def sift(self):
        words = self.find.get_text().strip().casefold().split()
        self.shown = [t for t in self.songs if all(w in f"{t.title} {t.by} {t.album}".casefold() for w in words)]
        self.albums = tunes.albums(self.shown)
        now = self.player.now
        at = next((i for i, a in enumerate(self.albums) if now and any(t.path == now.path for t in a)), 0)
        self.flow.fill([(a[0].cover, a[0].album or a[0].title) for a in self.albums], at)
        self.store.splice(0, self.store.get_n_items(), [Gtk.StringObject.new(str(i)) for i in range(len(self.shown))])
        if self.albums:
            self.leafed(at)
        self.show_view()

    def show_view(self, name: str | None = None):
        chosen = next((n for n, b in self.view_keys.items() if b.get_active()), None)
        if chosen is None:
            return self.view_keys["flow"].set_active(True)
        there = self.shown or self.reading
        page = chosen if chosen == "now" and self.player.now else chosen if self.shown else "wait" if self.reading else "empty"
        searching = bool(self.find.get_text().strip())
        self.empty.set_title("Nothing found" if searching and not there else "No music yet")
        self.empty.get_child().set_visible(not searching)
        self.empty.set_description("No song, artist or album is called that." if searching else "Songs in your Music folder show up here by themselves. You can choose another folder, too, or drop songs here.")
        before = self.stack.get_visible_child_name()
        self.stack.set_visible_child_name(page)
        self.look_up()
        order = list(self.view_keys)
        if before != page and motion.on(self.settings, "pages"):
            motion.travel(self.stack.get_visible_child(), "ahead" if before in order and page in order and order.index(page) > order.index(before) else "back" if before in order and page in order else "in")
        self.beat()

    def leafed(self, n: int):
        a = self.albums[n]
        self.flow_title.set_label(a[0].album or a[0].title)
        by = a[0].by if len({t.by for t in a}) == 1 else "Several artists"
        self.flow_by.set_label((by or "Unknown") + (f"  ·  {len(a)} songs" if len(a) > 1 else ""))
        if not self.player.now or self.player.state != "Playing":
            self.light(a[0])

    def light(self, t):
        """The colours of a song behind everything."""
        name, path = t.album or t.title, t.cover
        self.lit = path or name

        def there(_texture, colours):
            if self.lit == (path or name):
                self.aura.show(colours)
        found = covers.get(path, 512, there)
        if found or not path:
            self.aura.show(found[1] if found else covers.own_colours(name))

    def flow_pressed(self, n: int):
        a, now = self.albums[n], self.player.now
        if now and any(t.path == now.path for t in a):
            return self.toggle()
        first = self.shown.index(a[0])
        self.play_list(self.shown, first)

    def play_list(self, songs, at):
        self.player.load(songs, at)

    def play_files(self, files):
        paths_ = [f.get_path() for f in files if f.get_path()]
        self.pending = []

        def work():
            reader, out = tunes.Reader(), []
            known = {t.path: t for t in self.songs} or tunes.remembered()
            for p in paths_:
                for one in (tunes.sound_files([p]) if Path(p).is_dir() else [p]):
                    out.append(known.get(one) or reader.read(one))
            return out

        def done(found):
            if not found:
                return self.toast("There is no music in what you dropped")
            self.player.load(found, 0)
            self.view_keys["now"].set_active(True)
        run_async(work, done, lambda e: self.error("These songs couldn't be opened", str(e)))

    def here(self, _window):
        return [Path(self.player.now.path).as_uri()] if self.player.now else []

    def do_open(self, files, _n, _hint):
        if self.win is None:
            self.pending = list(files)
            self.activate()
        else:
            self.play_files(files)
            self.come_back()

    def open_dialog(self):
        self.pick_open(lambda found: self.play_files([Gio.File.new_for_path(str(p)) for p in found]), "Open songs", patterns=("audio/*",), multiple=True)

    def add_folder(self):
        def got(found):
            folder = str(found[0] if isinstance(found, (list, tuple)) else found)
            self.settings.set("music.folders", list(dict.fromkeys([*self.settings.get("music.folders"), folder])))
            self.read()
        self.pick_open(got, "Choose a folder with music", folder=True)

    # -- playing
    def toggle(self):
        if self.player.now is None and self.shown:
            return self.play_list(self.shown, self.shown.index(self.albums[self.flow.goal][0]) if self.albums else 0)
        self.player.toggle()

    def turn_again(self):
        P = self.player
        P.again = {"off": "all", "all": "one", "one": "off"}[P.again]
        self.settings.set("music.again", P.again)
        self.show_again()
        self.sync()

    def show_again(self):
        how = self.player.again
        self.b_again.set_icon_name("media-playlist-repeat-song-symbolic" if how == "one" else "media-playlist-repeat-symbolic")
        self.b_again.set_tooltip_text({"off": "Play once", "all": "All again and again", "one": "This song again and again"}[how])
        (self.b_again.add_css_class if how != "off" else self.b_again.remove_css_class)("lit")

    def sync(self):
        """After every change of what plays."""
        P = self.player
        if self.voice:
            self.voice.tell()
        if self.win is None:
            return
        t, runs = P.now, P.state == "Playing"
        self.b_play.set_icon_name("media-playback-pause-symbolic" if runs else "media-playback-start-symbolic")
        self.b_play.set_tooltip_text("Pause (Space)" if runs else "Play (Space)")
        self.b_next.set_sensitive(P.can_next); self.b_prev.set_sensitive(P.can_previous); self.line.set_sensitive(t is not None)
        self.b_play.set_sensitive(t is not None or bool(self.shown))
        self.wave.run(runs)
        self.record.spin(runs)
        v = P.volume
        self.b_loud.set_from_icon_name(f"audio-volume-{'muted' if v < 0.01 else 'low' if v < 0.34 else 'medium' if v < 0.67 else 'high'}-symbolic")
        if t is not None and t is not getattr(self, "shown_song", None):
            self.shown_song = t
            self.s_title.set_label(t.title); self.s_by.set_label(t.by or t.album or "Unknown")
            self.now_title.set_label(t.title); self.now_by.set_label(" — ".join(x for x in (t.by, t.album) if x))
            for c in (self.small, self.big, self.record):
                c.show(t.cover, t.album or t.title)
            self.win.set_title(f"{t.title} – {t.by}" if t.by else t.title)
            self.light(t)
            at = next((i for i, a in enumerate(self.albums) if any(x.path == t.path for x in a)), None)
            if at is not None and at != self.flow.goal:
                self.flow.go(at)
            self.find_words(t)
        for item in list(self.bound.values()):
            if item.get_item() is not None:
                self.mark(item, self.shown[int(item.get_item().get_string())], item.get_child().parts[5])
        self.beat()

    def find_words(self, t):
        self.wordless = None

        def done(lines):
            if t is not self.player.now:
                return
            if not lines and self.wordless is not t:       # nothing lies beside it: looked for on the internet, once the page is open
                self.wordless = t
                self.look_up()
            self.words.show(lines)
            self.sheet.set_visible_child_name("words" if lines else "none")
            self.player.words = "\n".join(f"[{int(s // 60):02d}:{s % 60:05.2f}]{x}" if s >= 0 else x for s, x in lines)
            self.voice.tell()
        self.words.show([])
        self.words_done = done
        run_async(lambda: tunes.Reader().words(t.path), done, lambda _e: done([]))

    def look_up(self):
        t, done = self.wordless, getattr(self, "words_done", None)
        if t is None or t is not self.player.now or t.path in self.looked or not t.by or not self.settings.get("music.online") or self.stack.get_visible_child_name() != "now":
            return
        self.looked.add(t.path)
        run_async(lambda: tunes.parse_lrc(liner.words(t.title, t.by, t.album, t.length)), lambda lines: lines and done(lines), lambda _e: None)

    def beat(self):
        """The clock of the window runs only while something plays and is seen."""
        self.tick()
        fast = self.stack.get_visible_child_name() == "now" and self.words.lines and self.words.lines[0][0] >= 0
        want = (100 if fast else 500) if self.player.state == "Playing" and self.win.get_mapped() else 0
        if getattr(self, "pace", 0) != want:
            self.pace = want
            if self.ticks:
                GLib.source_remove(self.ticks)
            self.ticks = GLib.timeout_add(want, self.tick) if want else 0

    def tick(self):
        P = self.player
        if P.now is None:
            return True
        at, long = P.position, P.length
        if not self.sliding:
            self.line.get_adjustment().set_upper(max(1.0, long))
            self.line.set_value(at)
        for l, text in ((self.gone, clock(at)), (self.left_, clock(long))):
            if l.get_label() != text:
                l.set_label(text)
        if self.stack.get_visible_child_name() == "now":
            self.words.sing(at)
        return True

    def slide(self, _s, _how, value):
        """While the line is drawn the song follows every tenth of a second, not with every dot."""
        self.goal = value
        if not self.sliding:
            self.sliding = True

            def there():
                self.sliding = False
                self.words.touched = 0.0
                self.player.seek_to(self.goal)
                return False
            GLib.timeout_add(100, there)
        return False

    def trouble(self, name, why):
        self.log.warning("%s: %s", name, why)
        if self.win:
            self.toast(f"“{name}” can't be played: {why}")

    # -- coming and going
    def last_time(self):
        """The song that was heard last, where it was left, and quiet until somebody presses play."""
        try:
            last = json.loads(self.memory().read_text("utf-8"))
            known = tunes.remembered()
            queue = [known[p] for p in last["queue"] if p in known and Path(p).exists()]
            at = next(i for i, t in enumerate(queue) if t.path == last["path"])
        except (OSError, ValueError, KeyError, TypeError, StopIteration):
            return
        self.player.load(queue, at, play=False, begin=float(last.get("at", 0)))

    @staticmethod
    def memory() -> Path:
        return paths.ensure(paths.CACHE) / "music-last.json"

    def keep(self):
        P = self.player
        if P and P.now:
            near = P.queue[max(0, P.at - 200):P.at + 800]
            paths.atomic_write(self.memory(), json.dumps({"path": P.now.path, "at": P.position, "queue": [t.path for t in near]}))

    def closing(self, w):
        self.keep()
        self.settings.set("music.volume", round(self.player.volume, 3))
        if self.player.state != "Playing":
            return False
        if not self.kept_open:                             # the song goes on; the card on the desktop and the Control Center have its keys
            self.kept_open = True
            self.hold()
            GLib.timeout_add_seconds(30, self.still_wanted)
        w.set_visible(False)
        self.beat()
        return True

    def still_wanted(self):
        """Without a window it stays for as long as it plays, and a few minutes longer."""
        if not self.kept_open:
            return False
        self.idle = 0 if self.player.state == "Playing" else getattr(self, "idle", 0) + 1
        if self.idle > 10:
            self.quit()
            return False
        return True

    def come_back(self):
        if self.kept_open:
            self.kept_open = False
            self.release()
        if self.win:
            self.win.set_visible(True)
            self.win.present()
            self.beat()
        else:
            self.activate()

    def do_activate(self):
        if self.win is not None:
            return self.come_back()
        AshrefApp.do_activate(self)

    def do_shutdown(self):
        if self.player:
            self.keep()
            self.player.bin.set_state(Gst.State.NULL)
        AshrefApp.do_shutdown(self)


def main() -> int:
    return Music().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
