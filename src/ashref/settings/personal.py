"""Settings pages about how the desktop looks and behaves for this user."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf  # noqa: E402

from ..core import extensions, fonts, looks, paths, plugins, theme  # noqa: E402
from ..core.config import ACCENT_PAIRS, ACCENTS  # noqa: E402
from ..core.gallery import Cards, Gallery  # noqa: E402
from ..core.ui import Adw, Gdk, Gio, GLib, Gtk, button, find_app, label, run_async, software_rendering  # noqa: E402
from .assistant_page import Assistant  # noqa: E402
from .icons_page import Icons  # noqa: E402
from .widgets import Page, Rows, action, choice_row, info, note  # noqa: E402

PICTURES = (".jpg", ".jpeg", ".png", ".webp")


def without_card() -> str:
    """What to say when the desktop is drawn by the processor."""
    return "This computer draws without its graphics card's 3D driver, so blur, bending windows and the cube are left out" if software_rendering() else ""


class Animations(Page):
    """Everything that moves, each with a switch of its own."""
    PARTS = [
        ("Windows", [("motion.snap", "Maximise and snap", "Windows glide to their new size and place"),
                     ("appearance.elastic", "Elastic windows", "Windows bend while you drag them")]),
        ("Taskbar", [("motion.bar_hide", "Slide when hiding", "The taskbar glides out of sight and back. Needs “Hide automatically” on the Taskbar page"),
                     ("motion.bar_icons", "Icons", "They grow under the pointer, hop when an application starts, and slide in and out")]),
        ("Menus and messages", [("motion.panels", "Menus and Control Center", "They grow and fade in like applications do"),
                                ("motion.notifications", "Notifications", "They grow and fade in")]),
        ("Workspaces", [("motion.workspaces", "Change of workspace", "The screen slides to the next workspace"),
                        ("motion.overview", "Overview", "All windows glide into view with Super + Tab"),
                        ("motion.switcher", "Window switcher", "Windows turn past with Alt + Tab"),
                        ("appearance.cube", "Cube", "Ctrl + Super + arrow turns the workspaces like a cube")]),
        ("Desktop and applications", [("motion.desktop", "Icons and widgets", "They settle in when they appear"),
                                      ("motion.wallpaper", "Wallpaper", "A new wallpaper fades in over the old one"),
                                      ("motion.hover", "Buttons and cards", "They answer to the pointer"),
                                      ("motion.scroll", "Scrolling", "Pages glide when you turn the mouse wheel"),
                                      ("motion.pages", "Pages", "One page fades into the next")])]
    CARD = ("appearance.elastic", "appearance.cube")        # only with a 3D driver

    def build(self):
        g = self.group()
        self.switch(g, "motion.on", "Animations", "Turns all movement on or off at once")
        self.speed = self.choice(g, "motion.speed", "Speed", [(1.7, "Slow"), (1.0, "Normal"), (0.6, "Fast")])
        self.parts = []
        for title, rows in self.PARTS:
            g = self.group(title)
            self.parts.append(g)
            if title == "Windows":
                self.choice(g, "motion.windows", "Open and close", [("zoom", "Zoom"), ("fade", "Fade"), ("fire", "Fire"), ("none", "Off")], "Menus and the Control Center open the same way")
                self.choice(g, "motion.minimize", "Minimise", [("icon", "Into its icon"), ("place", "On the spot"), ("none", "Off")], "Where a window goes when you put it away, and where it comes back from")
                self.choice(g, "motion.minimize_length", "Time to minimise", [(320, "Short"), (450, "Medium"), (800, "Long"), (1500, "Very long")])
            for key, name, about in rows:
                row = self.switch(g, key, name, about)
                if key in self.CARD and software_rendering():
                    row.set_sensitive(False)
                    row.set_subtitle("Needs the graphics card's 3D driver, which isn't in use on this computer")
        self.settings.on_change(lambda key, _v: key == "motion.on" and self.follow())
        self.follow()

    def follow(self):
        for w in (self.speed, *self.parts):
            w.set_sensitive(self.settings.get("motion.on"))


class Templates(Page):
    """Whole designs, each shown by a picture of the desktop that wears it."""

    def build(self):
        s = self.settings
        g = self.group("", "Every template changes the colours, the glass, the icons, the wallpaper and the arrangement of the desktop. Each has a day and a night. "
                           "What you change in one of them stays with it.")
        row = Adw.ActionRow(title="Style", subtitle="Night is dark, Day is light")
        self.modes = {}
        modes = Gtk.Box(css_classes=["linked"], valign=Gtk.Align.CENTER)
        for key, text in (("dark", "Night"), ("light", "Day")):
            b = self.modes[key] = Gtk.ToggleButton(label=text, group=next(iter(self.modes.values()), None))
            b.connect("toggled", lambda b, key=key: b.get_active() and s.get("appearance.scheme") != key and s.set("appearance.scheme", key))
            modes.append(b)
        row.add_suffix(modes)
        g.add(row)
        g = self.group("Designs")
        g.add(Gallery(s, 236, across=2, widest=1080))
        g = self.group("This template")
        _row, self.back = action(g, "Start again with it", "Forgets the colours, the wallpaper and the arrangement you chose while it was in use", "Reset", lambda: s.reset(*looks.KEYS))
        action(g, "Colours and glass", "Change parts of the template", "Style", lambda: self.app.open_page("appearance"))
        s.on_change(lambda key, _v: key in looks.KEYS + ("appearance.template",) and self.refresh())
        self.refresh()

    def refresh(self):
        self.modes[self.settings.get("appearance.scheme")].set_active(True)
        self.back.set_sensitive(any(k in self.settings._values for k in looks.KEYS))


class Appearance(Page):
    def build(self):
        s = self.settings
        g = self.group("Colours")
        row = Adw.ActionRow(title="Style", subtitle="Night is dark, Day is light")
        modes = Gtk.Box(css_classes=["linked"], valign=Gtk.Align.CENTER)
        first, schemes = None, {}
        for key, text in (("dark", "Night"), ("light", "Day")):
            b = schemes[key] = Gtk.ToggleButton(label=text, active=s.get("appearance.scheme") == key, group=first)
            first = first or b
            b.connect("toggled", lambda b, key=key: not self.showing and b.get_active() and s.set("appearance.scheme", key))
            modes.append(b)
        self.follow_setting("appearance.scheme", lambda v: v in schemes and schemes[v].set_active(True))
        row.add_suffix(modes)
        g.add(row)
        row = Adw.ActionRow(title="Accent colour", subtitle="Used for buttons, selections and highlights")
        swatches = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        first = None
        css = Gtk.CssProvider()
        css.load_from_string("".join(f".swatch-{k} {{ background-image: linear-gradient(135deg, {v}, {ACCENT_PAIRS[k]}); }}" for k, v in ACCENTS.items()))
        accents = {}
        own, foreign = looks.of(s.get("appearance.template")).accent, {v.accent for v in looks.LOOKS.values()} - {"lagoon"}
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 3)
        for key in (own, *(k for k in ACCENTS if k != own and (k not in foreign or k == s.get("appearance.accent")))):      # the template's own colour comes first
            b = accents[key] = Gtk.ToggleButton(css_classes=["swatch", f"swatch-{key}"], tooltip_text=key.capitalize(), active=s.get("appearance.accent") == key, group=first)
            first = first or b
            b.update_property([Gtk.AccessibleProperty.LABEL], [f"{key} accent colour"])
            b.connect("toggled", lambda b, key=key: not self.showing and b.get_active() and s.set("appearance.accent", key))
            swatches.append(b)
        self.follow_setting("appearance.accent", lambda v: v in accents and accents[v].set_active(True))
        row.add_suffix(swatches)
        g.add(row)

        g = self.group("Glass")
        self.combo(g, "appearance.effects", "Transparency and blur", [("auto", "Automatic"), ("full", "Full"), ("reduced", "No blur"), ("off", "Off")],
                   without_card() or "Automatic blurs what is behind windows and menus where the graphics card can do it")


class Fonts(Page):
    def build(self):
        s = self.settings
        g = self.group("Letters")
        have = {f.get_name() for f in self.get_pango_context().get_font_map().list_families()}
        self.combo(g, "appearance.typeface", "Typeface", [(k, t) for k, t, family in fonts.FACES if family in have])
        self.choice(g, "appearance.font_weight", "Thickness", [(k, t) for k, t, _w in fonts.WEIGHTS])
        self.spin(g, "appearance.font_size", "Letter size", 8, 18, 1, "In points; 11 is normal")
        self.choice(g, "appearance.font_sharp", "Edges", [("auto", "Automatic"), ("sharp", "Sharp"), ("smooth", "Smooth")], "Sharp fits letters to the pixels, which suits ordinary displays")
        g = self.group("Reading")
        self.slider(g, "Enlarge everything written", 0.75, 2.0, 0.05, s.get("appearance.text_scale"), lambda v: s.set("appearance.text_scale", round(v, 2)),
                    marks={1.0: "100 %", 1.5: "150 %", 2.0: "200 %"})
        action(g, "Windows, words and icons together", "Larger or smaller, for each display", "Displays", lambda: self.app.open_page("display"))


class Wallpaper(Page):
    def build(self):
        self.walls = Gtk.Box(layout_manager=Cards(least=170, gap=10))
        g = self.group("Pictures", suffix=button(label="Choose a picture…", click=self.choose_wallpaper, css=("flat",)))
        g.add(self.walls)
        self.load_walls()
        self.settings.on_change(lambda key, _v: key == "appearance.scheme" and self.get_mapped() and GLib.idle_add(lambda: self.load_walls() and False))

    def load_walls(self):
        while c := self.walls.get_first_child():
            self.walls.remove(c)
        chosen = self.settings.get("appearance.wallpaper")
        files = sorted((paths.SHARE / "wallpapers").glob("*.jpg"), key=lambda p: (p.name not in looks.of(self.settings.get("appearance.template")).walls, not p.stem.startswith("terrace"), not p.stem.startswith("ridge"), not p.stem.startswith("plain"), p.stem))
        if chosen and Path(chosen) not in files and Path(chosen).is_file():
            files.append(Path(chosen))
        first, wanted = None, []
        for f in files:
            picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, height_request=104, can_shrink=True)
            wanted.append((f, picture))
            b = Gtk.ToggleButton(css_classes=["wall"], group=first, tooltip_text=f.stem.replace("-", " ").capitalize(), child=picture)
            first = first or b
            b.set_active(str(f) == chosen or (not chosen and f == theme.wallpaper(self.settings.get("appearance.scheme"), self.settings.get("appearance.template"))))
            b.connect("toggled", lambda b, f=f: b.get_active() and self.settings.set("appearance.wallpaper", str(f)))
            self.walls.append(b)

        def small():                                     # forty large pictures: read aside, so that the page is there at once
            for f, picture in wanted:
                try:
                    t = Gdk.Texture.new_for_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_scale(str(f), 320, 200, True))
                except GLib.Error:
                    continue
                GLib.idle_add(lambda p=picture, t=t: p.set_paintable(t) and False)
        run_async(small)

    def choose_wallpaper(self):
        def picked(files):
            self.settings.set("appearance.wallpaper", str(files[0]))
            self.load_walls()
        self.app.pick_open(picked, "Choose a wallpaper", patterns=("image/*",))


class Accessibility(Page):
    def build(self):
        s = self.settings
        g = self.group("Seeing")
        self.switch(g, "appearance.high_contrast", "High contrast", "Stronger borders and no transparency")
        self.slider(g, "Text size", 0.75, 2.0, 0.05, s.get("appearance.text_scale"), lambda v: s.set("appearance.text_scale", round(v, 2)),
                    marks={1.0: "100 %", 1.5: "150 %", 2.0: "200 %"})
        self.spin(g, "appearance.cursor_size", "Pointer size", 16, 96, 8)
        row = Adw.SwitchRow(title="Reduce motion", subtitle="Turns all animations off", active=not s.get("motion.on"))
        row.connect("notify::active", lambda r, _p: not self.showing and s.set("motion.on", not r.get_active()))
        self.follow_setting("motion.on", lambda v: row.set_active(not v))
        g.add(row)
        note(g, "Magnifier", "Hold Super and scroll to zoom the whole screen", "zoom-in-symbolic")
        g = self.group("Hearing and speaking")
        self.switch(g, "a11y.screen_reader", "Screen reader", "Orca reads what is on screen aloud. Needs working sound output.")
        g = self.group("Typing")
        self.switch(g, "a11y.on_screen_keyboard", "On-screen keyboard", "Shows a keyboard at the bottom of the screen")
        note(g, "Keyboard shortcuts", "Every desktop action has a shortcut: press Super + / to see them all", "input-keyboard-symbolic")


class Search(Page):
    def build(self):
        g = self.group("File search", "The launcher finds your files by name and by their text. The index is stored on this computer only, in ~/.cache/ashref.")
        self.switch(g, "search.index", "Index my home folder", "Turning this off deletes the index")
        self.switch(g, "search.index_content", "Also index the text inside documents", "Plain text, code and notes up to 1 MB each")
        self.state = info(g, "Index", "…", copyable=False)
        action(g, "Rebuild now", "Normally the index is refreshed every ten minutes in the background", "Rebuild", self.rebuild)
        g = self.group("Clipboard history", "Super + V shows everything you copied. It is kept in memory and gone when you sign out, except what you pinned. "
                       "What password managers copy is never kept.")
        self.switch(g, "clipboard.enabled", "Remember what I copy", "Text, links and files")
        self.switch(g, "clipboard.pictures", "Pictures too", "Up to 20 MB each")
        self.switch(g, "clipboard.paste", "Paste at once", "Choosing an entry puts it into the window you came from. Off: it is only copied.")
        self.spin(g, "clipboard.limit", "Entries to keep", 5, 500, 5)

    def shown(self):
        db = paths.CACHE / "index.db"
        if not db.exists():
            return self.state.set_subtitle("No index yet")
        import sqlite3
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)
            count = con.execute("select count(*) from files").fetchone()[0]
            con.close()
        except sqlite3.Error:
            return self.state.set_subtitle("The index is being built")
        from ..core.fileops import human_size
        self.state.set_subtitle(f"{count:,} files · {human_size(db.stat().st_size)} on disk")

    def rebuild(self):
        r = subprocess.run(["systemctl", "--user", "restart", "ashref-indexer.service"], capture_output=True, text=True)
        if r.returncode:
            return self.app.error("Couldn't start the indexer", r.stderr.strip())
        self.app.toast("Rebuilding the index in the background")
        GLib.timeout_add_seconds(3, lambda: self.shown() and False)


class Plugins(Page):
    """Extensions, which run in a container of their own, and plugins, which run inside the desktop."""

    def build(self):
        self.mine = Rows(self.group("Extensions", "Small programs of others: a card on the desktop, a switch, answers in the search, or a theme. Each runs shut in, and may only what is listed under it.",
                                    suffix=button("list-add-symbolic", label="Install from a file", css=("flat",), click=self.choose)))
        self.list = Rows(self.group("Plugins", "These run inside the desktop with everything you may do yourself, so only switch on ones you trust. Changes count at once."))
        g = self.group("Make your own")
        action(g, "Plugin folder", "Put a plugin's folder here, then reopen this page", "Open folder", self.open_folder)
        note(g, "Developer tools", "“ashref-dev new org.example.name” in the terminal makes an extension that works; “ashref-dev run” tries it. /usr/share/doc/ashref-desktop/DEVELOPING.md tells the rest.", "ashref-code-symbolic")
        self.settings.on_change(lambda key, _v: key == "extensions.on" and self.get_mapped() and self.show_mine())

    def open_folder(self):
        folder = paths.ensure(paths.DATA / "plugins")
        Gio.AppInfo.launch_default_for_uri(folder.as_uri(), None)

    # -- extensions
    def choose(self):
        self.app.pick_open(lambda got: self.offer(got[0]), "Install an extension", (extensions.ENDING[1:],))

    def offer(self, file: Path):
        """What it is and what it may, before anything of it is written."""
        def read():
            if file.stat().st_size > extensions.LARGEST:
                raise extensions.Bad("It is too large for an extension.")
            data = file.read_bytes()
            return data, extensions.unpack(data)[0], next((o for o in extensions.installed() if o.id == extensions.unpack(data)[0].id), None)

        def ask(found):
            data, x, old = found
            new = [m for m in x.may if old and m not in old.may]
            words = [x.about, f"Made by {x.maker} (this name isn't checked by anyone). Signature: {x.key}", "Adds " + ", ".join(extensions.KINDS[p] for p in x.provides) + "."]
            words.append("It may:\n" + "\n".join(f"•  {extensions.MAY[m]}" + (" (new)" if m in new else "") for m in x.may) if x.may else "It asks for no permissions: no files, no internet.")
            if "internet" in x.may and any(m.startswith("read-") for m in x.may):
                words.append("Together these let it send your files away. Install it only if you trust its maker.")
            title = f"Update “{x.name}” from {old.version} to {x.version}?" if old else f"Install “{x.name}” {x.version}?"
            self.app.confirm(title, "\n\n".join(w for w in words if w), "Update" if old else "Install", lambda: self.install(data, x), destructive=False)
        run_async(read, ask, lambda e: self.app.error("This extension can't be installed", e))

    def install(self, data: bytes, x):
        def done(there):
            if there.run:
                self.settings.set("extensions.on", [*(i for i in self.settings.get("extensions.on") if i != x.id), x.id])
                self.tell_shell(f"extension-again {x.id}")
            self.app.toast(f"“{x.name}” is installed")
            self.show_mine()
        run_async(lambda: extensions.install(data), done, lambda e: self.app.error("It wasn't installed", e))

    def show_mine(self):
        on, rows = self.settings.get("extensions.on"), []
        for x in extensions.installed():
            may = "May: " + ", ".join(extensions.MAY[m][0].lower() + extensions.MAY[m][1:] for m in x.may) if x.may else "No permissions"
            row = Adw.ActionRow(title=GLib.markup_escape_text(x.name), subtitle_lines=4, subtitle=GLib.markup_escape_text(f"{x.about}\n{may} · {x.maker} · {x.version}".strip()), tooltip_text=f"{x.id}\nSignature: {x.key}")
            if "theme" in x.provides:
                b = button(label="Use", tip="Put on this theme. Recent changes takes it back", click=lambda x=x: self.run(lambda: extensions.wear(self.settings, x), what="The theme wasn't put on"))
                b.set_valign(Gtk.Align.CENTER)
                row.add_suffix(b)
            b = button("user-trash-symbolic", tip="Remove it, with all it has kept", css=("flat",), click=lambda x=x: self.app.confirm(f"Remove “{x.name}”?", "Everything it has kept is deleted with it.", "Remove", lambda: self.away(x)))
            b.set_valign(Gtk.Align.CENTER)
            row.add_suffix(b)
            if x.run:
                w = Gtk.Switch(active=x.id in on, valign=Gtk.Align.CENTER)
                w.update_property([Gtk.AccessibleProperty.LABEL], [x.name])
                w.connect("notify::active", lambda w, _p, i=x.id: self.settings.set("extensions.on", [k for k in self.settings.get("extensions.on") if k != i] + ([i] if w.get_active() else [])))
                row.add_suffix(w)
            rows.append(row)
        self.mine.set(rows or [Adw.ActionRow(title="None yet", subtitle="An extension is one file that ends in .ashx")])

    def away(self, x):
        try:
            extensions.remove(self.settings, x.id)
        except (OSError, ValueError) as e:
            self.app.error("It wasn't removed", e)
        self.show_mine()

    def shown(self):
        self.show_mine()
        enabled = self.settings.get("plugins.enabled")
        rows = []
        for p in plugins.discover():
            row = Adw.SwitchRow(title=GLib.markup_escape_text(p.name), active=p.id in enabled, subtitle_lines=3,
                                subtitle=GLib.markup_escape_text(f"{p.description}\n{'Bundled' if p.system else 'Yours'} · provides {', '.join(p.provides)} · {p.id} {p.version}".strip()))
            def toggled(r, _p, ident=p.id):
                have = [i for i in self.settings.get("plugins.enabled") if i != ident]
                self.settings.set("plugins.enabled", have + [ident] if r.get_active() else have)
            row.connect("notify::active", toggled)
            rows.append(row)
        self.list.set(rows or [Adw.ActionRow(title="No plugins are installed")])


PAGES = {"templates": Templates, "icons": Icons, "appearance": Appearance, "wallpaper": Wallpaper, "fonts": Fonts, "animations": Animations, "accessibility": Accessibility, "search": Search, "assistant": Assistant, "plugins": Plugins}
__all__ = ["PAGES", "label", "info"]
