"""The window in which files are chosen and places to save are named, in the look of the template in use.

`Picker` is that window. Ashref OS applications open it through AshrefApp.pick_open and pick_save. All other programs (browsers, Electron
applications, everything from Flathub) ask the desktop portal for one; ashref.session.files answers it and opens `Windows`, so that they show
this window, too, and not the toolkit's own. What a program may read is still decided by the portal, which hands on what was chosen here.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..core import fileops, paths
from ..core.frame import Frame
from ..core.picture import Picture
from ..core.recent import recent_files
from ..core.ui import Adw, AshrefApp, Gdk, Gio, GLib, Gtk, Pango, box, button, fit, label, run_async, steady

ATTRS = "standard::name,standard::display-name,standard::icon,standard::content-type,standard::size,standard::type,standard::is-hidden,standard::is-backup,time::modified"
PLACES = [("Home", "user-home-symbolic", None), ("Desktop", "user-desktop-symbolic", GLib.UserDirectory.DIRECTORY_DESKTOP),
          ("Documents", "folder-documents-symbolic", GLib.UserDirectory.DIRECTORY_DOCUMENTS), ("Downloads", "folder-download-symbolic", GLib.UserDirectory.DIRECTORY_DOWNLOAD),
          ("Music", "folder-music-symbolic", GLib.UserDirectory.DIRECTORY_MUSIC), ("Pictures", "folder-pictures-symbolic", GLib.UserDirectory.DIRECTORY_PICTURES),
          ("Videos", "folder-videos-symbolic", GLib.UserDirectory.DIRECTORY_VIDEOS)]
OPEN, SAVE, FOLDER = "open", "save", "folder"
PICTURE = "picture"               # opening one, which has a folder of its own to begin in
GLOB, MIME = 0, 1
FOUND, SECONDS = 300, 6          # a search ends after so many files or seconds
REMEMBERED = paths.STATE / "picker.json"


# ---------------------------------------------------------------------------------------------------------------- without a window
def suits(name: str, kind: str, rules) -> bool:
    """Whether a file belongs to a choice such as "Pictures": a list of (GLOB, "*.png") and (MIME, "image/*")."""
    for how, what in rules:
        if how == GLOB and (what in ("*", "*.*") or fnmatch.fnmatchcase(name, what) or fnmatch.fnmatchcase(name.lower(), what.lower())):
            return True
        if how == MIME and (what in ("*", "*/*", "application/octet-stream") or (what.endswith("/*") and kind.startswith(what[:-1])) or (kind and Gio.content_type_is_a(kind, what))):
            return True
    return not rules


def target(folder: Path, text: str) -> Path:
    """Where the name that was typed leads: a name in this folder, or a way of its own ("~/x", "/tmp/x", "sub/x")."""
    text = text.strip()
    if text in ("", ".", "..") or "\0" in text:
        raise ValueError("Type a name for the file.")
    p = Path(os.path.normpath(folder / Path(text).expanduser()))
    if len(os.fsencode(p.name)) > 255:
        raise ValueError("That name is too long.")
    if not p.parent.is_dir():
        raise ValueError(f"There is no folder {p.parent}.")
    return p


def stem(name: str) -> int:
    """How much of a name is chosen for typing over: without the ending, "archive.tar.gz" included."""
    m = re.search(r"(\.tar)?\.[A-Za-z0-9]{1,8}$", name)
    return m.start() if m and m.start() > 0 else len(name)


def home_places() -> list[tuple[str, str, str]]:
    out, home = [], str(Path.home())
    for text, icon, special in PLACES:
        p = home if special is None else GLib.get_user_special_dir(special)
        if p and os.path.isdir(p) and (special is None or p != home):
            out.append((text, icon, p))
    return out


def last_folder(mode: str) -> Path:
    """Where this was done the last time; at first Downloads for saving, Pictures for a picture and the home folder for everything else."""
    try:
        p = Path(json.loads(REMEMBERED.read_text())[mode])
        if p.is_dir():
            return p
    except (OSError, ValueError, KeyError, TypeError):
        pass
    special = {SAVE: GLib.UserDirectory.DIRECTORY_DOWNLOAD, PICTURE: GLib.UserDirectory.DIRECTORY_PICTURES}.get(mode)
    p = GLib.get_user_special_dir(special) if special is not None else None
    return Path(p) if p and os.path.isdir(p) else Path.home()


def remember(mode: str, folder: Path) -> None:
    try:
        kept = json.loads(REMEMBERED.read_text())
    except (OSError, ValueError):
        kept = {}
    kept = kept if isinstance(kept, dict) else {}
    kept[mode] = str(folder)
    try:
        paths.atomic_write(REMEMBERED, json.dumps(kept))
    except OSError:
        pass


def info_of(path: Path) -> Gio.FileInfo | None:
    f = Gio.File.new_for_path(str(path))
    try:
        info = f.query_info(ATTRS, Gio.FileQueryInfoFlags.NONE, None)
    except GLib.Error:
        return None
    info.set_attribute_object("standard::file", f)
    return info


def search(top: Path, words: str, hidden: bool, folders: bool) -> list[Path]:
    words, out, end = words.casefold(), [], time.monotonic() + SECONDS
    for here, dirs, files in os.walk(top):
        if not hidden:
            dirs[:] = [d for d in dirs if not d.startswith(".")]
        out += [Path(here, n) for n in dirs + ([] if folders else files) if words in n.casefold() and (hidden or not n.startswith("."))]
        if len(out) >= FOUND or time.monotonic() > end:
            break
    return out[:FOUND]


def is_dir(info) -> bool:
    return info.get_file_type() == Gio.FileType.DIRECTORY


def path_of(info) -> Path:
    return Path(info.get_attribute_object("standard::file").get_path())


def when(info) -> str:
    m = info.get_modification_date_time()
    if m is None:
        return ""
    m = m.to_local()
    return m.format("%H:%M") if m.format("%F") == GLib.DateTime.new_now_local().format("%F") else m.format("%-d %b %Y")


# ---------------------------------------------------------------------------------------------------------------- the window
class Picker:
    """`done` gets the list of chosen paths, or None when the window was closed. `filters` are (name, rules); `choices` are the questions a
    program adds of its own: (id, text, [(id, text)…], first answer)."""

    def __init__(self, app, done, mode=OPEN, title="", verb="", multiple=False, folder: Path | None = None, name="", filters=(), chosen_filter=0, choices=(), parent=None):
        self.app, self.done, self.mode, self.multiple = app, done, mode, multiple
        self.filters, self.which, self.answered = list(filters), chosen_filter, False
        self.folder, self.back, self.special, self.hidden = None, [], "", False
        self.sort, self.down = "modified" if mode == OPEN else "name", False
        self.pool, self.thumbs, self.turn = ThreadPoolExecutor(max_workers=2), {}, 0
        title = title or {OPEN: "Open files" if multiple else "Open a file", SAVE: "Save as", FOLDER: "Choose a folder"}[mode]

        self.dir = Gtk.DirectoryList.new(ATTRS, None)
        self.dir.set_monitored(True)
        self.dir.connect("notify::loading", lambda *_: self.update())
        self.dir.connect("notify::error", lambda *_: self.update())
        self.list = Gio.ListStore.new(Gio.FileInfo)                  # what was used last, or what a search has found
        self.filter = Gtk.CustomFilter.new(self.visible)
        self.sorter = Gtk.CustomSorter.new(self.compare)
        self.shown = Gtk.FilterListModel(model=self.dir, filter=self.filter)
        ordered = Gtk.SortListModel(model=self.shown, sorter=self.sorter)
        self.selection = Gtk.MultiSelection(model=ordered) if multiple else Gtk.SingleSelection(model=ordered, autoselect=False, can_unselect=True)
        self.selection.connect("selection-changed", lambda *_: self.picked())
        self.selection.connect("items-changed", lambda *_: self.update())

        self.grid = Gtk.GridView(model=self.selection, factory=self.factory(self.grid_cell, self.grid_bind), max_columns=12, min_columns=2, enable_rubberband=multiple, css_classes=["files"])
        self.rows = Gtk.ColumnView(model=self.selection, enable_rubberband=multiple, css_classes=["picker-rows"])
        for title_, fill, wide in (("Name", None, True), ("Size", lambda i: "" if is_dir(i) else fileops.human_size(i.get_size()), False), ("Modified", when, False)):
            self.rows.append_column(Gtk.ColumnViewColumn(title=title_, expand=wide, factory=self.factory(*self.row_cell(fill))))
        for view in (self.grid, self.rows):
            view.connect("activate", lambda _v, at: self.activated(self.selection.get_item(at)))
        self.views = Gtk.Stack(vexpand=True)
        self.views.add_named(Gtk.ScrolledWindow(child=self.grid, hscrollbar_policy=Gtk.PolicyType.NEVER), "grid")
        self.views.add_named(Gtk.ScrolledWindow(child=self.rows, hscrollbar_policy=Gtk.PolicyType.NEVER), "list")
        self.empty = Adw.StatusPage(icon_name="folder-symbolic", title="", css_classes=["compact"])
        self.views.add_named(self.empty, "empty")
        pictures = self.filters and all(how == MIME and what.startswith(("image/", "video/")) for how, what in self.filters[self.which][1])
        self.view = "grid" if pictures else "list"
        self.habit = PICTURE if pictures and mode == OPEN else mode

        # above: back, the way to this folder, and the tools
        self.crumbs = box(spacing=2, css=("pathbar",))
        self.b_back = button("go-previous-symbolic", tip="Back (Alt+Left)", click=self.go_back)
        self.b_view = button("view-grid-symbolic", tip="Large pictures or a list", click=self.other_view)
        self.b_search = Gtk.ToggleButton(icon_name="system-search-symbolic", tooltip_text="Search (Ctrl+F)")
        header = Adw.HeaderBar(title_widget=Gtk.ScrolledWindow(child=self.crumbs, vscrollbar_policy=Gtk.PolicyType.NEVER, hscrollbar_policy=Gtk.PolicyType.EXTERNAL, hexpand=True))
        header.pack_start(self.b_back)
        menu = Gio.Menu()
        for text, action in (("Newest first", "win.sort::modified"), ("By name", "win.sort::name"), ("Largest first", "win.sort::size")):
            menu.append(text, action)
        more = Gio.Menu()
        more.append("Show hidden files", "win.hidden")
        menu.append_section(None, more)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Order and hidden files"))
        header.pack_end(self.b_view)
        header.pack_end(self.b_search)
        if mode != OPEN:
            header.pack_end(button("folder-new-symbolic", tip="New folder (Ctrl+Shift+N)", click=self.new_folder))
        self.words = Gtk.SearchEntry(placeholder_text="Search here. Enter looks into the folders, too", hexpand=True)
        self.words.connect("search-changed", self.searched)
        self.words.connect("activate", lambda *_: self.deep())
        self.words.connect("stop-search", lambda *_: self.b_search.set_active(False))
        bar = Gtk.SearchBar(child=self.words)
        bar.connect_entry(self.words)
        self.b_search.bind_property("active", bar, "search-mode-enabled", 1)
        self.b_search.connect("toggled", lambda b: None if b.get_active() else self.words.set_text(""))

        # below: the name, what is shown, the program's own questions, and the two keys
        self.name = Gtk.Entry(text=name, hexpand=True, activates_default=False, placeholder_text="Name")
        self.name.connect("activate", lambda *_: self.accept())
        self.name.connect("changed", lambda *_: self.update())
        foot = box(vertical=True, spacing=10, css=("picker-foot",))
        if mode == SAVE:
            foot.append(box(label("Name"), self.name, spacing=12))
        self.asked = {}
        questions = box(spacing=16)
        for ident, text, answers, first in choices:
            if answers:
                w = Gtk.DropDown.new_from_strings([t for _i, t in answers])
                w.set_selected(next((n for n, (i, _t) in enumerate(answers) if i == first), 0))
                questions.append(box(label(text), w, spacing=8))
                self.asked[ident] = lambda w=w, a=answers: a[w.get_selected()][0]
            else:
                w = Gtk.CheckButton(label=text, active=first == "true")
                questions.append(w)
                self.asked[ident] = lambda w=w: "true" if w.get_active() else "false"
        if self.asked:
            foot.append(questions)
        self.status = label("", ("dim", "small"), hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE)
        keys = box(self.status, spacing=10)
        if len(self.filters) > 1:
            kinds = Gtk.DropDown.new_from_strings([n for n, _r in self.filters])
            kinds.set_selected(self.which)
            kinds.connect("notify::selected", lambda d, _p: (setattr(self, "which", d.get_selected()), self.filter.changed(Gtk.FilterChange.DIFFERENT), self.update()))
            keys.append(kinds)
        verb = verb or {OPEN: "Open", SAVE: "Save", FOLDER: "Choose"}[mode]
        self.b_go = button(label=verb.replace("_", ""), click=self.accept, css=("suggested-action",))
        keys.append(button(label="Cancel", click=lambda: self.win.close()))
        keys.append(self.b_go)
        foot.append(keys)

        body = box(bar, self.views, foot, vertical=True)
        self.places: dict[str, Path | None] = {}
        self.frame = Frame(app, title, body, header, self.place, wide=190)
        width, height = fit(900, 600)
        self.win = Adw.ApplicationWindow(application=app, title=title, default_width=width, default_height=height, width_request=360, height_request=320, modal=True)
        if isinstance(parent, Gtk.Window):
            self.win.set_transient_for(parent)
        elif isinstance(parent, str) and parent.startswith("wayland:"):
            self.win.connect("realize", lambda w: self.belongs(w, parent.partition(":")[2]))
        self.win.set_content(self.frame)
        self.win.add_css_class("picker")
        self.win.connect("close-request", lambda *_: self.finish(None) or False)
        steady(self.win)
        self.actions()
        self.volumes = Gio.VolumeMonitor.get()
        self.watching = [self.volumes.connect(sig, lambda *_: self.load_places()) for sig in ("mount-added", "mount-removed")]
        self.load_places()
        start = folder if folder and folder.is_dir() else last_folder(self.habit)
        self.go(start)
        self.win.present()
        if mode == SAVE:
            self.name.grab_focus()
            self.name.select_region(0, stem(name))
        else:
            (self.grid if self.view == "grid" else self.rows).grab_focus()

    @staticmethod
    def belongs(window, handle):
        """Stand above the window of the program that asked."""
        try:
            window.get_surface().set_transient_for_exported(handle)
        except (AttributeError, TypeError):
            pass

    def actions(self):
        def add(name, run, *keys):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda *_: run())
            self.win.add_action(a)
            self.app.set_accels_for_action(f"win.{name}", list(keys))
        sort = Gio.SimpleAction.new_stateful("sort", GLib.VariantType("s"), GLib.Variant("s", self.sort))
        sort.connect("activate", lambda a, v: (a.set_state(v), setattr(self, "sort", v.unpack()), self.sorter.changed(Gtk.SorterChange.DIFFERENT)))
        self.win.add_action(sort)
        hidden = Gio.SimpleAction.new_stateful("hidden", None, GLib.Variant("b", False))
        hidden.connect("activate", lambda a, _p: (setattr(self, "hidden", not self.hidden), a.set_state(GLib.Variant("b", self.hidden)), self.filter.changed(Gtk.FilterChange.DIFFERENT)))
        self.win.add_action(hidden)
        self.app.set_accels_for_action("win.hidden", ["<Control>h"])
        add("pick-find", lambda: self.b_search.set_active(not self.b_search.get_active()), "<Control>f")
        add("pick-back", self.go_back, "<Alt>Left")
        add("pick-up", lambda: self.folder and self.go(self.folder.parent), "<Alt>Up")
        add("pick-folder", lambda: self.mode != OPEN and self.new_folder(), "<Control><Shift>n")
        add("pick-type", self.type_way, "<Control>l")
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", lambda _c, key, *_: key == Gdk.KEY_Escape and not self.b_search.get_active() and (self.win.close() or True))
        self.win.add_controller(keys)

    # -- what is listed
    def rules(self):
        return self.filters[self.which][1] if self.filters else []

    def visible(self, info) -> bool:
        if not self.hidden and (info.get_is_hidden() or info.get_is_backup()):
            return False
        words = self.words.get_text().strip().casefold()
        if words and self.special != "found" and words not in info.get_display_name().casefold():
            return False
        return is_dir(info) or (self.mode != FOLDER and suits(info.get_name(), info.get_content_type() or "", self.rules()))

    def compare(self, a, b, _data=None) -> int:
        if is_dir(a) != is_dir(b):
            return -1 if is_dir(a) else 1
        if self.sort == "size":
            ka, kb = b.get_size(), a.get_size()
        elif self.sort == "modified":
            ka, kb = b.get_attribute_uint64("time::modified"), a.get_attribute_uint64("time::modified")
        else:
            ka = kb = 0
        if ka == kb:
            ka, kb = a.get_display_name().casefold(), b.get_display_name().casefold()
        return (ka > kb) - (ka < kb)

    def factory(self, setup, bind):
        f = Gtk.SignalListItemFactory()
        f.connect("setup", lambda _f, item: setup(item))
        f.connect("bind", lambda _f, item: bind(item))
        return f

    def grid_cell(self, item):
        cell = box(Picture(pixel_size=56), label("", xalign=0.5, justify=Gtk.Justification.CENTER, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, lines=2,
                                                 ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=13, width_chars=13), vertical=True, spacing=6)
        item.set_child(cell)

    def grid_bind(self, item):
        info, cell = item.get_item(), item.get_child()
        cell.get_last_child().set_label(info.get_display_name())
        self.picture(info, item, cell.get_first_child())

    def row_cell(self, fill):
        def setup(item):
            item.set_child(label("", "dim") if fill else box(Picture(pixel_size=24), label("", ellipsize=Pango.EllipsizeMode.MIDDLE), spacing=10))

        def bind(item):
            info, cell = item.get_item(), item.get_child()
            if fill:
                cell.set_label(fill(info))
                return
            cell.get_last_child().set_label(info.get_display_name())
            cell.set_tooltip_text(str(path_of(info)) if self.special else None)
            self.picture(info, item, cell.get_first_child())
        return setup, bind

    def picture(self, info, item, image):
        image.set_from_gicon(info.get_icon() or Gio.ThemedIcon.new("text-x-generic"))
        if not (info.get_content_type() or "").startswith("image/") or info.get_size() > 30_000_000:
            return
        path = str(path_of(info))
        if path in self.thumbs:
            image.set_from_paintable(self.thumbs[path])
            return

        def show(texture):
            if len(self.thumbs) > 400:
                self.thumbs.clear()
            self.thumbs[path] = texture
            now = item.get_item()
            if now is not None and str(path_of(now)) == path:
                image.set_from_paintable(texture)

        def work():
            try:
                from gi.repository import GdkPixbuf
                texture = Gdk.Texture.new_for_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 112, 112, True))
            except GLib.Error:
                return
            GLib.idle_add(show, texture)
        if not self.answered:
            self.pool.submit(work)

    def other_view(self):
        self.view = "list" if self.view == "grid" else "grid"
        self.update()

    # -- going about
    def load_places(self):
        self.places, items = {}, []
        for ident, text, icon, path in [*([("recent", "Recent", "document-open-recent-symbolic", None)] if self.mode == OPEN else []),
                                        *((p, t, i, Path(p)) for t, i, p in home_places()),
                                        *((m.get_root().get_path(), m.get_name(), "drive-removable-media-symbolic", Path(m.get_root().get_path()))
                                          for m in self.volumes.get_mounts() if not m.is_shadowed() and m.get_root().get_path()),
                                        ("/", "Computer", "drive-harddisk-symbolic", Path("/"))]:
            items.append((ident, text, icon))
            self.places[ident] = path
        self.frame.set_items(items)
        self.mark()

    def mark(self):
        self.frame.choose("recent" if self.special == "recent" else str(self.folder) if str(self.folder) in self.places and not self.special else None)

    def place(self, ident):
        if ident == "recent":
            self.go_recent()
        elif self.places.get(ident) and (self.special or self.places[ident] != self.folder):
            self.go(self.places[ident])

    def go(self, folder: Path, record=True):
        if record and self.folder and folder != self.folder:
            self.back.append(self.folder)
        self.folder, self.special = folder, ""
        self.turn += 1
        self.b_search.set_active(False)
        self.dir.set_file(Gio.File.new_for_path(str(folder)))
        self.shown.set_model(self.dir)
        self.load_crumbs()
        self.mark()
        self.update()

    def go_back(self):
        if self.special:
            self.go(self.folder, record=False)
        elif self.back:
            self.go(self.back.pop(), record=False)

    def fill(self, special: str, found: list[Path]):
        self.special = special
        self.list.remove_all()
        for info in filter(None, map(info_of, found)):
            self.list.append(info)
        self.shown.set_model(self.list)
        self.mark()
        self.load_crumbs()
        self.update()

    def go_recent(self):
        if self.special == "recent":
            return
        self.turn += 1
        turn = self.turn
        run_async(lambda: recent_files(60), lambda found: turn == self.turn and self.fill("recent", found), lambda _e: None)

    def searched(self, *_):
        if self.special == "found":
            if self.words.get_text().strip() == self.sought:              # the entry tells of a change a moment late, after Enter
                return
            self.go(self.folder, record=False)
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self.update()

    def deep(self):
        words = self.words.get_text().strip()
        if words:
            self.turn += 1
            self.sought, turn, top = words, self.turn, self.folder
            self.status.set_label("Searching…")
            run_async(lambda: search(top, words, self.hidden, self.mode == FOLDER), lambda found: turn == self.turn and self.fill("found", found), lambda _e: None)

    def load_crumbs(self):
        while c := self.crumbs.get_first_child():
            self.crumbs.remove(c)
        if self.special:
            self.crumbs.append(label("Recent" if self.special == "recent" else f"Found in {self.folder.name or 'the computer'}", "heading"))
            return
        home, chain = Path.home(), [self.folder, *self.folder.parents]
        if home in chain:
            chain = chain[:chain.index(home) + 1]
        chain.reverse()
        for n, p in enumerate(chain):
            b = button(label="Home" if p == home else p.name or "Computer", click=lambda p=p: self.go(p), css=("flat", *(("heading",) if n == len(chain) - 1 else ())))
            self.crumbs.append(b)
            if n < len(chain) - 1:
                self.crumbs.append(label("/", "dim"))

    def type_way(self):
        """Type or paste where to go."""
        def run(text):
            p = Path(os.path.normpath(Path(self.folder, Path(text.strip()).expanduser())))
            if p.is_dir():
                self.go(p)
            elif p.is_file() and self.mode == OPEN:
                self.finish([p])
            else:
                self.trouble("That place doesn't exist", str(p))
        self.ask("Go to", str(self.folder), "Go", run)

    # -- choosing
    def chosen(self) -> list:
        bits = self.selection.get_selection()
        return [self.selection.get_item(bits.get_nth(i)) for i in range(bits.get_size())]

    def picked(self):
        got = self.chosen()
        if self.mode == SAVE and len(got) == 1 and not is_dir(got[0]):
            self.name.set_text(got[0].get_name())
        self.update()

    def activated(self, info):
        if is_dir(info):
            self.go(path_of(info))
        else:
            self.accept()

    def update(self):
        n, got = self.selection.get_n_items(), self.chosen()
        error = self.dir.get_error() if not self.special else None
        self.b_back.set_sensitive(bool(self.back or self.special))
        self.b_view.set_icon_name("view-list-symbolic" if self.view == "grid" else "view-grid-symbolic")
        if n or (self.dir.is_loading() and not self.special):
            self.views.set_visible_child_name(self.view)
        else:
            searching = bool(self.words.get_text().strip())
            self.empty.set_icon_name("system-search-symbolic" if searching else "folder-symbolic")
            self.empty.set_title("This folder can't be opened" if error else "Nothing found" if searching else "No folders in here" if self.mode == FOLDER else "This folder is empty" if not self.dir.get_n_items() or self.mode == SAVE else "Nothing here that fits")
            self.empty.set_description(error.message if error else "Enter looks into the folders, too" if searching and self.special != "found" else "")
            self.views.set_visible_child_name("empty")
        files = [i for i in got if not is_dir(i)]
        if len(files) > 1:
            self.status.set_label(f"{len(files)} files · {fileops.human_size(sum(i.get_size() for i in files))}")
        elif got:
            self.status.set_label(got[0].get_display_name())
        elif self.mode == OPEN or self.special:
            self.status.set_label(f"{n} item{'' if n == 1 else 's'}")
        else:
            self.status.set_label(f"{'Into' if self.mode == SAVE else 'This folder:'} {'Home' if self.folder == Path.home() else self.folder.name or 'Computer'}")
        self.b_go.set_sensitive(bool(self.name.get_text().strip()) if self.mode == SAVE else bool(got) if self.mode == OPEN else not self.special or bool(got))

    def accept(self):
        got = self.chosen()
        if self.mode == SAVE:
            try:
                p = target(self.folder, self.name.get_text())
            except ValueError as e:
                return self.trouble("It can't be saved like that", str(e))
            if p.is_dir():
                self.name.set_text("")
                return self.go(p)
            if not os.access(p.parent, os.W_OK):
                return self.trouble("It can't be saved here", f"You may not write in {p.parent}. Choose another folder.")
            if p.exists():
                return self.replace(p)
            return self.finish([p])
        if self.mode == FOLDER:
            return self.finish([path_of(i) for i in got] or [self.folder])
        if len(got) == 1 and is_dir(got[0]):
            return self.go(path_of(got[0]))
        files = [path_of(i) for i in got if not is_dir(i)]
        if files:
            self.finish(files)

    def replace(self, p: Path):
        d = Adw.AlertDialog(heading=f"Replace “{p.name}”?", body=f"There is a file with this name in {p.parent.name or 'this folder'}. What is in it now would be lost.",
                            close_response="cancel", default_response="cancel")
        for ident, text in (("cancel", "Cancel"), ("both", "Keep both"), ("go", "Replace")):
            d.add_response(ident, text)
        d.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        d.connect("response", lambda _d, r: self.finish([p]) if r == "go" else self.finish([fileops.unique(p)]) if r == "both" else None)
        d.present(self.win)

    def new_folder(self):
        def run(text):
            try:
                p = target(self.folder, text)
                p.mkdir()
            except (OSError, ValueError) as e:
                return self.trouble("The folder wasn't made", getattr(e, "strerror", None) or str(e))
            self.go(p)
        self.ask("New folder", "New folder", "Create", run)

    def ask(self, heading, value, verb, run):
        entry = Gtk.Entry(text=value, activates_default=True)
        d = Adw.AlertDialog(heading=heading, extra_child=entry, close_response="cancel", default_response="go")
        d.add_response("cancel", "Cancel")
        d.add_response("go", verb)
        d.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)
        d.connect("response", lambda _d, r: r == "go" and entry.get_text().strip() and run(entry.get_text()))
        d.present(self.win)
        entry.grab_focus()

    def trouble(self, heading, text):
        d = Adw.AlertDialog(heading=heading, body=text)
        d.add_response("ok", "Close")
        d.present(self.win)

    def finish(self, got: list[Path] | None):
        if self.answered:
            return
        self.answered = True
        self.pool.shutdown(wait=False, cancel_futures=True)
        for h in self.watching:
            self.volumes.disconnect(h)
        if got:
            remember(self.habit, got[0] if self.mode == FOLDER else got[0].parent)
        self.done(got)
        if got is not None:
            self.win.destroy()                            # not close(): with a question still on its way out that only closes the question


# ---------------------------------------------------------------------------------------------------------------- for all other programs
def place_of(raw) -> Path | None:
    """A path as the portal hands it on: bytes with a zero at the end."""
    text = os.fsdecode(bytes(raw or b"").rstrip(b"\0"))
    return Path(text) if text.startswith("/") else None


def wishes(method: str, title: str, o: dict) -> dict:
    """The portal's options as the words `Picker` understands."""
    filters = [(name, [(how, what) for how, what in rules]) for name, rules in o.get("filters", [])]
    first = o.get("current_filter")
    first = (first[0], [tuple(r) for r in first[1]]) if first else None
    if first and first not in filters:
        filters.insert(0, first)
    out = {"title": title, "verb": o.get("accept_label", ""), "filters": filters, "chosen_filter": filters.index(first) if first else 0,
           "choices": [(i, t, [tuple(a) for a in answers], now) for i, t, answers, now in o.get("choices", [])], "folder": place_of(o.get("current_folder"))}
    if method == "OpenFile":
        out |= {"mode": FOLDER if o.get("directory") else OPEN, "multiple": bool(o.get("multiple")) and not o.get("directory")}
    elif method == "SaveFile":
        old = place_of(o.get("current_file"))
        out |= {"mode": SAVE, "name": Path(o.get("current_name") or (old.name if old else "")).name, "folder": out["folder"] or (old.parent if old else None)}
    else:
        out |= {"mode": FOLDER}
    return out


class Windows(AshrefApp):
    """The windows that ashref.session.files opens for other programs. They count as those of Files: the dock shows them under that sign."""
    name = "Files"

    def __init__(self):
        super().__init__(flags=Gio.ApplicationFlags.NON_UNIQUE)

    def setup(self):
        self.action("quit", lambda: (w := self.get_active_window()) and w.close(), "<Control>q")      # others may be open for other programs

    def ask(self, method: str, parent: str, title: str, options: dict, answer):
        """Open one. `answer` gets the portal's number (0 chosen, 1 not) and its results; what comes back closes the window."""
        want = wishes(method, title, options)
        names = [Path(os.fsdecode(bytes(f).rstrip(b"\0"))).name for f in options.get("files", [])]

        def done(got):
            out = {}
            if got:
                if method == "SaveFiles":
                    taken, got = set(), [got[0] / n for n in names]
                    for n, p in enumerate(got):
                        p = fileops.unique(p)
                        while p in taken:
                            p = p.with_name(f"{p.stem} (2){p.suffix}")
                        taken.add(p)
                        got[n] = p
                out = {"uris": GLib.Variant("as", [p.as_uri() for p in got]), "choices": GLib.Variant("a(ss)", [(i, now()) for i, now in window.asked.items()])}
                if window.filters and options.get("filters"):
                    out["current_filter"] = GLib.Variant("(sa(us))", window.filters[window.which])
                if method == "OpenFile":
                    out["writable"] = GLib.Variant("b", True)
            answer(0 if got else 1, out)
        window = Picker(self, done, parent=parent, **want)
        return window.win.close
