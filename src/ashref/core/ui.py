"""GTK foundation shared by all Ashref OS apps."""
from __future__ import annotations

import ctypes
import gc
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Callable

import gi

from . import shaders

shaders.use()               # before GTK is loaded
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, GObject, Graphene, Gsk, Gtk, Pango  # noqa: E402,F401

from . import fonts, forms, iconset, liquid, motion, paths, sizes, theme, wfconfig  # noqa: E402
from .config import Settings  # noqa: E402
from .log import setup  # noqa: E402
from .scroll import smooth  # noqa: E402

log = logging.getLogger("ashref.ui")


def look_file() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or "/nonexistent") / "ashref-look"


def software_rendering() -> bool:
    """Whether the desktop is drawn without a 3D driver. The shell asks the graphics driver and notes the answer for apps;
    without that note the session's environment says."""
    try:
        return look_file().read_text().strip() == "software"
    except OSError:
        return os.environ.get("GSK_RENDERER") == "cairo"


class Styler:
    """Loads the stylesheets and keeps colours in step with the settings."""

    def __init__(self, settings: Settings, sheets: list[str], app: bool = False, software: bool | None = None):
        """`software` says whether the desktop is drawn without a 3D driver; apps take the shell's word for it."""
        self.settings, self.app, self.texts = settings, app, {}
        self.software = software_rendering() if software is None else software
        display = Gdk.Display.get_default()
        self.vars, self.extra = Gtk.CssProvider(), Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(display, self.vars, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        Gtk.StyleContext.add_provider_for_display(display, self.extra, Gtk.STYLE_PROVIDER_PRIORITY_USER + 2)
        self.look = Gtk.CssProvider()                        # the style sheet of the template: above the common ones, below what moves
        self.look.connect("parsing-error", lambda _p, sec, err: log.warning("template css: %s: %s", sec.to_string(), err.message))
        Gtk.StyleContext.add_provider_for_display(display, self.look, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        for name in sheets:
            p = Gtk.CssProvider()
            p.connect("parsing-error", lambda _p, sec, err: log.warning("css: %s: %s", sec.to_string(), err.message))
            p.load_from_path(str(paths.SHARE / "css" / name))
            Gtk.StyleContext.add_provider_for_display(display, p, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.apply()
        self.due = 0
        settings.on_change(lambda key, _v: key.startswith(("appearance.", "motion.")) and self.soon())

    def put(self, provider: Gtk.CssProvider, text: str) -> None:
        """Every sheet that is loaded makes GTK work out the look of everything anew, also when nothing in it is new."""
        if self.texts.get(provider) != text:
            self.texts[provider] = text
            provider.load_from_string(text)

    def soon(self):
        """A template changes many settings at once; the styles are put together once for all of them."""
        def now():
            self.due = 0
            self.apply()
            return False
        self.due = self.due or GLib.idle_add(now, priority=GLib.PRIORITY_DEFAULT)

    def apply(self):
        s = self.settings
        scheme = s.get("appearance.scheme")
        Adw.StyleManager.get_default().set_color_scheme(
            Adw.ColorScheme.FORCE_DARK if scheme == "dark" else Adw.ColorScheme.FORCE_LIGHT)
        self.effects = wfconfig.effects(s.get("appearance.effects"), self.software)
        self.material = theme.material(self.effects, s.get("appearance.high_contrast"))
        self.depth = not self.software and self.effects != "off"   # GTK draws perspective only with a GPU renderer
        self.put(self.vars, theme.css_variables(scheme, s.get("appearance.accent"), s.get("appearance.high_contrast"),
                                                       self.material, self.app, s.get("appearance.template")))
        sheet = paths.SHARE / "css/looks" / f"{s.get('appearance.template')}.css"
        self.put(self.look, sheet.read_text() if sheet.is_file() and not s.get("appearance.high_contrast") else "")
        g = Gtk.Settings.get_for_display(Gdk.Display.get_default())
        for name, value in (("gtk-icon-theme-name", iconset.name(s)), ("gtk-decoration-layout", forms.of(s, "controls"))):
            if g.get_property(name) != value:
                g.set_property(name, value)
        self.put(self.extra, fonts.css(s) + motion.css(s))
        self.set_type()
        liquid.prepare(s)
        if self.app:
            if g.get_property("gtk-enable-animations") != motion.on(s, "pages"):
                g.set_property("gtk-enable-animations", motion.on(s, "pages"))


    def set_type(self):
        """The same as what the shell publishes for other programs, set directly so that it takes effect at once."""
        display = Gdk.Display.get_default()
        monitors, g = display.get_monitors(), Gtk.Settings.get_for_display(display)

        def give(name: str, value) -> None:              # GTK works everything out anew for each of these, also for the value it has
            if g.get_property(name) != value:
                g.set_property(name, value)
        give("gtk-cursor-blink", False)                  # it fades, and for that GTK draws the whole window without a pause, as long as a field has the keyboard
        crisp = fonts.crisp(self.settings, [monitors.get_item(i).get_scale() for i in range(monitors.get_n_items())])
        give("gtk-font-name", fonts.name(self.settings))
        give("gtk-font-rendering", Gtk.FontRendering.MANUAL if crisp else Gtk.FontRendering.AUTOMATIC)
        give("gtk-hint-font-metrics", crisp)
        give("gtk-xft-hinting", 1)
        give("gtk-xft-hintstyle", "hintslight")


def run_async(work: Callable, done: Callable | None = None, failed: Callable[[Exception], None] | None = None) -> threading.Thread:
    """Run `work` on a thread, then deliver the result or the exception on the main loop."""
    def body():
        try:
            result = work()
        except Exception as e:
            if failed:
                GLib.idle_add(lambda e=e: failed(e) and False)
            else:
                log.exception("background task failed")
            return
        if done:
            GLib.idle_add(lambda: done(result) and False)
    t = threading.Thread(target=body, daemon=True)
    t.start()
    return t


def typing(w: Gtk.Window) -> bool:
    """Do the keys belong to text now: a field has the keyboard, or a dialog lies over the window."""
    dialog = getattr(w, "get_visible_dialog", None)
    return isinstance(w.get_focus(), (Gtk.Editable, Gtk.TextView)) or (dialog is not None and dialog() is not None)


def takes_text(accel: str) -> bool:
    """Is this a key that a text field needs for itself?"""
    ok, key, mods = Gtk.accelerator_parse(accel)
    if not ok or mods & Gdk.ModifierType.ALT_MASK:
        return False
    if mods & Gdk.ModifierType.CONTROL_MASK:
        if mods & Gdk.ModifierType.SHIFT_MASK and key == Gdk.KEY_Delete:          # the Browser's "clear data", also from the address bar
            return False
        return Gdk.keyval_to_lower(key) in (Gdk.KEY_a, Gdk.KEY_c, Gdk.KEY_v, Gdk.KEY_x, Gdk.KEY_y, Gdk.KEY_z, Gdk.KEY_BackSpace, Gdk.KEY_Delete,
                                            Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Home, Gdk.KEY_End)
    if key in (Gdk.KEY_Delete, Gdk.KEY_BackSpace, Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Up, Gdk.KEY_Down,
               Gdk.KEY_Home, Gdk.KEY_End, Gdk.KEY_KP_Add, Gdk.KEY_KP_Subtract):
        return True
    return Gdk.keyval_to_unicode(key) >= 32          # what writes a letter; not Escape or the F keys


def button(icon: str | None = None, label: str | None = None, tip: str | None = None, click: Callable | None = None,
           css: tuple = ()) -> Gtk.Button:
    b = Gtk.Button()
    if icon and label:
        b.set_child(Adw.ButtonContent(icon_name=icon, label=label))
    elif icon:
        b.set_icon_name(icon)
    else:
        b.set_label(label or "")
    if tip:
        b.set_tooltip_text(tip)
        b.update_property([Gtk.AccessibleProperty.LABEL], [tip])
    if click:
        b.connect("clicked", lambda *_: click())
    for c in css:
        b.add_css_class(c)
    return b


def label(text: str = "", css: tuple | str = (), **props) -> Gtk.Label:
    props.setdefault("xalign", 0)
    l = Gtk.Label(label=text, **props)
    for c in (css,) if isinstance(css, str) else css:
        l.add_css_class(c)
    return l


def box(*children, vertical=False, spacing=0, css: tuple = (), **props) -> Gtk.Box:
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing, **props)
    for c in children:
        b.append(c)
    for c in css:
        b.add_css_class(c)
    return b


_tidy = 0


def thrifty() -> None:
    """Pictures go straight back to the system when they are let go. Without this the C library keeps a store of its own for every
    thread that ever read one: the shell held 30 MB more after each of the first eight wallpapers it had shown."""
    try:
        libc = ctypes.CDLL(None)
        libc.mallopt(-3, 256 * 1024)                     # M_MMAP_THRESHOLD: fixed, it grows to 32 MB by itself otherwise
        libc.mallopt(-8, 2)                              # M_ARENA_MAX
    except AttributeError:
        pass                                             # another C library than Debian's


thrifty()


def tidy() -> bool:
    """Give the memory of what was thrown away back to the system; the C library keeps it otherwise."""
    global _tidy
    _tidy = 0
    gc.collect()
    try:
        ctypes.CDLL(None).malloc_trim(0)
    except AttributeError:
        pass                                             # another C library than Debian's
    return False


# Widgets whose children are GTK's own business. They let go of those themselves when they are freed; taken apart before, the children stay.
WHOLE = (Gtk.Range, Gtk.Scrollbar, Gtk.Switch, Gtk.Entry, Gtk.SearchEntry, Gtk.PasswordEntry, Gtk.SpinButton, Gtk.Text, Gtk.ProgressBar, Gtk.LevelBar, Gtk.Spinner)


def scrap(widget: Gtk.Widget) -> None:
    """Call this right before a window is destroyed, or a part taken out of one, that is never shown again.

    A widget has a handler, the handler knows `self`, and `self` has the widget: Python can't see such a ring when one half of it lies in
    GTK, so nothing in it was ever freed. Every bar that was built anew stayed in memory, with all its icons. This cuts the rings, a
    little later, when timers and movements that still know the parts have ended. What has found a new place by then stays whole."""
    parts, todo = [], [widget]
    while todo:
        w = todo.pop()
        if w.__gtype__.name == "GtkTooltipWindow":       # the one bubble of the whole program hangs in the window that showed it last
            continue
        if w.__gtype__.name not in ("GtkPopoverContent", "GtkScrollbar"):      # GTK's own, like the insides of a switch: only it can take them apart
            parts.append(w)
        if isinstance(w, WHOLE):
            continue
        child = w.get_first_child()
        while child is not None:
            todo.append(child)
            child = child.get_next_sibling()

    def apart():
        own = {id(w) for w in parts}
        for w in parts:                                  # from the outside in: whoever holds a part lets go of it first
            root = w.get_root()
            if root is None or id(root) in own:
                for c in [*w.observe_controllers()]:         # GTK keeps these, and their handlers, until the widget itself is freed
                    w.remove_controller(c)
                    c.run_dispose()
                w.run_dispose()
                getattr(w, "__dict__", {}).clear()
        parts.clear()
        global _tidy
        _tidy = _tidy or GLib.timeout_add(400, tidy)
        return False
    GLib.timeout_add(2500, apart)


def clear(container) -> None:
    while child := container.get_first_child():
        container.remove(child)


def icon_for(app_id: str) -> Gio.Icon:
    """Icon of a desktop app from a window's app id, which may differ in case from the desktop file."""
    info = find_app(app_id)
    return info.get_icon() if info and info.get_icon() else Gio.ThemedIcon.new_from_names(
        [app_id, app_id.lower(), "application-x-executable-symbolic"])


_apps: dict[str, Gio.AppInfo] = {}


def refresh_apps(*_):
    _apps.clear()


def find_app(app_id: str):
    if not _apps:
        for a in Gio.AppInfo.get_all():
            key = (a.get_id() or "").removesuffix(".desktop").lower()
            _apps[key] = a
            wm = a.get_startup_wm_class() if hasattr(a, "get_startup_wm_class") else None
            if wm:
                _apps.setdefault(wm.lower(), a)
    key = app_id.lower().removesuffix(".desktop")
    return _apps.get(key) or next((a for k, a in _apps.items() if k.rsplit(".", 1)[-1] == key), None)


def fit(width: int, height: int) -> tuple[int, int]:
    """A start size for a window that fits on the smallest connected display and leaves the panel free."""
    display = Gdk.Display.get_default()
    monitors = display.get_monitors() if display else None
    every = [monitors.get_item(i) for i in range(monitors.get_n_items())] if monitors else []
    if not every:
        return width, height
    settings = Settings()
    rooms = [sizes.free(settings, m.get_geometry().width, m.get_geometry().height, sizes.held(settings, m.get_connector())) for m in every]
    return max(360, min(width, min(w for w, _h in rooms))), max(300, min(height, min(h for _w, h in rooms)))


CALM, QUICK = 8, 2           # pixels the pointer travels before a drag begins: for files and tabs, and for a window held by its title bar


def is_grip(w: Gtk.Widget | None) -> bool:
    """Whether pressing on this widget takes hold of the window, rather than of something in it."""
    while w is not None:
        if isinstance(w, Gtk.WindowHandle):
            return True
        if isinstance(w, (Gtk.Button, Gtk.Editable, Gtk.Range)) or any(isinstance(c, Gtk.DragSource) for c in w.observe_controllers()):
            return False
        w = w.get_parent()
    return False


def steady(w: Gtk.Window) -> None:
    """GTK lets a window go only after the pointer has travelled eight pixels, and then the window jumps after it. Held by its
    title bar it follows at once; two pixels are left, so that a hand that trembles can still double-click."""
    def pressed(_g, _n, x, y):
        w.get_settings().set_property("gtk-dnd-drag-threshold", QUICK if is_grip(w.pick(x, y, Gtk.PickFlags.DEFAULT)) else CALM)
    press = Gtk.GestureClick(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
    press.connect("pressed", pressed)
    w.add_controller(press)


ROOMY = 1240          # from this width on a window shows everything a little larger


HOLDS = '<node><interface name="org.ashrefos.Holds"><method name="Now"><arg type="a(sas)" direction="out"/></method><method name="Here"><arg type="as" direction="out"/></method></interface></node>'


class AshrefApp(Adw.Application):
    """Base class: application id, styling, standard shortcuts, error dialogs and toasts."""
    PREFIX = "org.ashrefos"
    name = "App"
    icon = "application-x-executable"
    size = (980, 680)
    scheme = ""                              # "dark" for one that is always dark

    def __init__(self, flags=Gio.ApplicationFlags.DEFAULT_FLAGS):
        super().__init__(application_id=f"{self.PREFIX}.{self.name}", flags=flags)
        self.settings = Settings()
        if self.scheme:
            self.settings.only["appearance.scheme"] = self.scheme
        self.log = setup(f"ashref-{self.name.lower()}")
        self.lent: dict[str, list[str]] = {}          # accelerators that wait while text is typed

    def do_startup(self):
        Adw.Application.do_startup(self)
        GLib.set_application_name(self.title())
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(paths.SHARE / "icons"))
        self.styler = Styler(self.settings, ["apps.css", "forms.css"], app=True)
        smooth(self, self.settings)
        motion.menus()
        self.connect("window-added", lambda _a, w: self.watch_keys(w))
        self.action("quit", self.close_all, "<Control>q")
        self.action("close-window", lambda: (w := self.get_active_window()) and w.close(), "<Control>w")
        self.setup()

    def close_all(self):
        """Ctrl+Q is the close button of every window, so each may still ask, refuse or only hide."""
        for w in list(self.get_windows()):
            w.close()

    def watch_keys(self, w):
        def heard(*_):
            if w.is_active():
                self.keys_for(w)
        for name in ("is-active", "focus-widget", "visible-dialog"):
            if w.find_property(name):
                w.connect(f"notify::{name}", heard)

    def keys_for(self, w):
        """While text is typed, its keys act on the text and not on what lies behind: an application's accelerator would come first."""
        for name, accels in self.lent.items():
            self.set_accels_for_action(name, accels)
        self.lent = {}
        if not typing(w):
            return
        for name in self.list_action_descriptions():
            accels = list(self.get_accels_for_action(name))
            kept = [a for a in accels if not takes_text(a)]
            if len(kept) != len(accels):
                self.lent[name] = accels
                self.set_accels_for_action(name, kept)

    def do_dbus_register(self, bus, path):
        """The desktop may ask what is open here, to be able to bring it back (ashref.core.flow)."""
        if not Adw.Application.do_dbus_register(self, bus, path):
            return False

        def called(_c, _s, _p, _i, method, _args, call):
            if method == "Here":
                try:
                    w = self.get_active_window()
                    held = [str(u) for u in self.here(w)] if w is not None and self.holds(w) is not None else []
                except Exception:
                    self.log.exception("what is in front")
                    held = []
                call.return_value(GLib.Variant("(as)", (held,)))
                return
            try:
                now = [(w.get_title() or "", [str(u) for u in held]) for w in self.get_windows() if (held := self.holds(w)) is not None]
            except Exception:                            # an answer is never worth a fault in the application
                self.log.exception("what is open")
                now = []
            call.return_value(GLib.Variant("(a(sas))", (now,)))
        try:
            bus.register_object("/org/ashrefos/Holds", Gio.DBusNodeInfo.new_for_xml(HOLDS).interfaces[0], called, None, None)
        except GLib.Error as e:
            self.log.info("holds: %s", e)
        return True

    def holds(self, window: Gtk.Window) -> list[str] | None:
        """The addresses of the files, folders or pages in this window. None: the window is private, and nobody is told of it."""
        return []

    def here(self, window: Gtk.Window) -> list[str]:
        """Of these, the one that is looked at now, to go on with it on the phone. Not asked for a private window."""
        return (self.holds(window) or [])[:1]

    def title(self) -> str:
        return self.name

    def setup(self):
        """Override to register actions."""

    def build(self) -> Gtk.Window:
        raise NotImplementedError

    def do_activate(self):
        w = self.get_active_window() or self.build()
        w.present()

    def window(self, content: Gtk.Widget, header: Gtk.Widget | None = None, size=None, title: str | None = None) -> Adw.ApplicationWindow:
        width, height = fit(*(size or self.size))
        w = Adw.ApplicationWindow(application=self, title=title or self.title(), default_width=width, default_height=height, width_request=360, height_request=300)
        w.toasts = Adw.ToastOverlay()
        if header is not None:
            view = Adw.ToolbarView(content=content)
            view.add_top_bar(header)
            w.toasts.set_child(view)
        else:
            w.toasts.set_child(content)
        w.set_content(w.toasts)

        def margins(key="bar.layout", _v=None):
            """In the studio layout a maximised window has a margin all round, so it keeps its round corners."""
            if key == "bar.layout":
                (w.add_css_class if self.settings.get("bar.layout") == "studio" else w.remove_css_class)("studio")
        margins()
        self.settings.on_change(margins)
        large = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(f"min-width: {ROOMY}px"))       # a large window has room for larger words
        large.connect("apply", lambda *_: w.add_css_class("roomy"))
        large.connect("unapply", lambda *_: w.remove_css_class("roomy"))
        w.add_breakpoint(large)
        steady(w)
        return w

    def action(self, name: str, run: Callable, *accels: str, param: str | None = None) -> Gio.SimpleAction:
        a = Gio.SimpleAction.new(name, GLib.VariantType(param) if param else None)
        a.connect("activate", lambda _a, p: run(p.unpack()) if param else run())
        self.add_action(a)
        if accels:
            self.set_accels_for_action(f"app.{name}", list(accels))
        return a

    def toast(self, text: str, action: str | None = None, run: Callable | None = None):
        w = self.get_active_window() or (self.get_windows() or [None])[0]
        if w is None or not hasattr(w, "toasts"):
            self.log.info("%s", text)
            return
        t = Adw.Toast(title=GLib.markup_escape_text(text), timeout=8 if action else 4)   # long enough to reach the button
        if action:
            t.set_button_label(action)
            t.connect("button-clicked", lambda *_: run())
        w.toasts.add_toast(t)

    def error(self, heading: str, e: Exception | str):
        text = e.message if isinstance(e, GLib.Error) else str(e)
        self.log.error("%s: %s", heading, text)
        d = Adw.AlertDialog(heading=heading, body=text)
        d.add_response("ok", "Close")
        d.present(self.get_active_window())

    def confirm(self, heading: str, body: str, verb: str, run: Callable, destructive=True, closed: Callable[[], None] = lambda: None):
        d = Adw.AlertDialog(heading=heading, body=body, close_response="cancel", default_response="cancel")
        d.add_response("cancel", "Cancel")
        d.add_response("go", verb)
        d.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE if destructive else Adw.ResponseAppearance.SUGGESTED)
        d.connect("response", lambda _d, r: run() if r == "go" else closed())
        d.present(self.get_active_window())

    def prompt(self, heading: str, value: str, verb: str, run: Callable[[str], None], body: str = "", select: tuple | None = None):
        entry = Gtk.Entry(text=value, activates_default=True)
        d = Adw.AlertDialog(heading=heading, body=body, extra_child=entry, close_response="cancel", default_response="go")
        d.add_response("cancel", "Cancel")
        d.add_response("go", verb)
        d.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)
        entry.connect("changed", lambda *_: d.set_response_enabled("go", bool(entry.get_text().strip())))
        d.connect("response", lambda _d, r: r == "go" and run(entry.get_text()))
        if select:                               # once the dialog is there: as it comes it gives the entry the keyboard, and GTK takes the whole text then
            entry.connect_after("map", lambda *_: GLib.idle_add(lambda: entry.select_region(*select) or False))
        d.present(self.get_active_window())
        entry.grab_focus()

    def pick_open(self, run: Callable[[list[Path]], None], title="Open", patterns: tuple = (), multiple=False, folder=False):
        """Choose files or a folder. `patterns` are kinds ("image/*") and endings ("pdf")."""
        from ..apps import picker
        rules = [(picker.MIME, p) if "/" in p else (picker.GLOB, f"*.{p}") for p in patterns]
        picker.Picker(self, lambda got: got and run(got), picker.FOLDER if folder else picker.OPEN, title, multiple=multiple, parent=self.get_active_window(),
                      filters=[("Files that fit", rules), ("All files", [(picker.GLOB, "*")])] if rules else [])

    def pick_save(self, run: Callable[[Path], None], name: str, title="Save as", folder: Path | None = None, closed: Callable[[], None] = lambda: None):
        """Ask for the place and the name of a file that is to be written. A file that is there is only named after a question."""
        from ..apps import picker
        picker.Picker(self, lambda got: run(got[0]) if got else closed(), picker.SAVE, title, name=name, folder=folder, parent=self.get_active_window())
