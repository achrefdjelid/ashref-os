"""Login screen. Runs as the unprivileged _greetd user inside cage; greetd and PAM do the authentication."""
from __future__ import annotations

import json
import pwd
import re
import sys
import time

from pathlib import Path

from ..core import account, looks, paths, sizes, system, theme, ui
from ..core.config import ACCENTS
from ..core.log import setup
from ..core.ui import Adw, Gdk, Gio, GLib, Gtk, box, button, label
from .finger import Finger
from .greetd import AuthError, Greetd

SESSION = ["/usr/bin/ashref-session"]
LOOK = Path("/var/lib/ashref/login-look.json")


def users() -> list[tuple[str, str]]:
    found = [(u.pw_name, u.pw_gecos.split(",")[0] or u.pw_name) for u in pwd.getpwall()
             if 1000 <= u.pw_uid < 60000 and not u.pw_shell.endswith(("nologin", "false"))]
    return sorted(found, key=lambda u: u[1].casefold())


def login_look() -> tuple[str, str]:
    """The template and the accent colour the login screen wears: those of the person who chose last (see ashrefd, SetLoginLook)."""
    try:
        found = json.loads(LOOK.read_text())
        look, accent = found["template"], found["accent"]
    except (OSError, ValueError, KeyError, TypeError):
        look, accent = looks.DEFAULT, ""
    look = look if look in looks.LOOKS else looks.DEFAULT
    return look, accent if accent in ACCENTS else looks.of(look).accent


def fineness(monitor) -> float:
    """How much larger everything has to be drawn: as large as the desktop after it. The compositor of this screen knows no scale. What somebody chose
    for this display goes first, else the size that suits it."""
    if monitor is None:
        return 1.0
    try:
        chosen = float(json.loads(LOOK.read_text())["scales"][monitor.get_connector()])
        if sizes.STEPS[0] <= chosen <= sizes.STEPS[-1]:
            return chosen / monitor.get_scale()
    except (OSError, ValueError, KeyError, TypeError):
        pass
    found = next((sizes.suits(name, w, h, mm) for name, w, h, mm in sizes.connected() if name == monitor.get_connector()), 1.0)
    return max(1.0, found / monitor.get_scale())


def larger(sheet: str, k: float) -> str:
    """A style sheet with every length multiplied."""
    return re.sub(r"(\d+(?:\.\d+)?)px", lambda m: f"{round(float(m[1]) * k, 2):g}px", sheet)


class Greeter(Adw.Application):
    def __init__(self):
        super().__init__(application_id="org.ashrefos.Greeter", flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.log, self.busy, self.finger, self.listens, self.waits = setup("ashref-greeter"), False, None, False, 0

    def do_activate(self):
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(paths.SHARE / "icons"))
        look, accent = login_look()
        Gtk.Settings.get_default().set_property("gtk-icon-theme-name", looks.of(look).icons)      # our mark as this template draws it
        k = fineness(Gdk.Display.get_default().get_monitors().get_item(0))

        def px(n):
            return round(n * k)
        Gtk.Settings.get_default().set_property("gtk-cursor-theme-size", px(24))
        for css in (theme.css_variables("dark", accent, look=look), larger(theme.cover((paths.SHARE / "css/greeter.css").read_text(), look, accent), k)):
            p = Gtk.CssProvider()
            p.load_from_string(css)
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), p, Gtk.STYLE_PROVIDER_PRIORITY_USER)
        self.people = users()
        self.clock, self.date = label(css="g-clock", xalign=0.5), label(css="g-date", xalign=0.5)
        logo = Gtk.Image(icon_name=account.LOGO, pixel_size=px(42), halign=Gtk.Align.CENTER, hexpand=True)          # nobody's own picture can be read before they log in
        self.avatar = box(logo, halign=Gtk.Align.CENTER, css=("g-ring",))
        self.name = label(css="g-name", xalign=0.5)
        self.entry = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="Enter Password", css_classes=["g-entry"], hexpand=True)
        self.entry.get_delegate().set_invisible_char("●")            # as on the lock screen: large enough to be counted
        self.entry.connect("activate", lambda *_: self.login())
        self.go = button("go-next-symbolic", tip="Log in", click=self.login, css=("g-go", "circular"))
        self.go.set_valign(Gtk.Align.CENTER)
        self.message = label(css="g-msg", xalign=0.5, wrap=True)
        self.message.set_size_request(-1, px(16))
        self.say()
        self.picker = box(spacing=px(8), halign=Gtk.Align.CENTER, visible=len(self.people) > 1)
        self.toggles = []
        for i, (_u, full) in enumerate(self.people):
            b = Gtk.ToggleButton(child=box(Adw.Avatar(size=px(22), text=full, show_initials=True), label(full), spacing=px(8)), css_classes=["g-user"])
            if self.toggles:
                b.set_group(self.toggles[0])
            b.connect("toggled", lambda b, i=i: b.get_active() and self.choose(i))
            self.toggles.append(b)
            self.picker.append(b)
        form = box(self.avatar, self.name, box(self.entry, self.go, halign=Gtk.Align.CENTER, css=("g-pill",)), self.message, self.picker, vertical=True,
                   valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, css=("g-form",))
        top = box(self.date, self.clock, vertical=True, valign=Gtk.Align.START, halign=Gtk.Align.CENTER, margin_top=px(40))
        foot = box(*[button(i, tip=t, click=lambda m=m: self.power(m), css=("g-power", "circular")) for i, t, m in (
            ("weather-clear-night-symbolic", "Suspend", "Suspend"), ("system-reboot-symbolic", "Restart", "Reboot"), ("system-shutdown-symbolic", "Shut down", "PowerOff")) if system.can(m)],
            spacing=px(10), halign=Gtk.Align.END, valign=Gtk.Align.END, margin_end=px(26), margin_bottom=px(26))
        mark = box(Gtk.Image(icon_name="ashref-mark-symbolic", pixel_size=px(18)), label("Ashref OS", "g-mark"), spacing=px(9), halign=Gtk.Align.START, valign=Gtk.Align.END, margin_start=px(26), margin_bottom=px(34))
        layers = Gtk.Overlay(child=Gtk.Picture(file=Gio.File.new_for_path(str(theme.wallpaper("dark", look))), content_fit=Gtk.ContentFit.COVER))
        for w in (box(hexpand=True, vexpand=True, css=("g-shade",)), top, form, foot, mark):
            layers.add_overlay(w)
        self.win = Gtk.ApplicationWindow(application=self, child=layers, decorated=False)
        self.win.fullscreen()
        self.win.present()
        self.tick()
        GLib.timeout_add_seconds(5, lambda: self.tick() or True)
        if self.people:
            self.finger = Finger(self.heard)
            self.choose(0)
        else:
            self.say("No user accounts exist. Start Ashref OS recovery from the boot menu.")
            self.entry.set_sensitive(False)
            self.go.set_sensitive(False)

    def say(self, wrong: str = ""):
        """The line below the password: what went wrong, or what to do."""
        self.message.set_label(wrong or ("Enter your password or use your finger" if self.listens else "Enter your password to log in"))
        (self.message.add_css_class if wrong else self.message.remove_css_class)("wrong")

    def tick(self):
        self.clock.set_label(time.strftime("%H:%M"))
        self.date.set_label(time.strftime("%A, %-d %B"))

    def choose(self, i: int):
        self.user, full = self.people[i]
        self.name.set_label(full)
        self.listens = False
        self.finger.begin(self.user)
        self.say()
        self.entry.set_text("")
        self.entry.grab_focus()

    def power(self, method):
        ui.run_async(lambda: system.login1(method), failed=lambda e: self.say(str(e)))

    def set_busy(self, on: bool):
        self.busy = on
        for w in (self.entry, self.go, self.picker):
            w.set_sensitive(not on)

    def heard(self, what: str, secret: str):
        """What the reader for fingerprints says. While a password is being checked it has no say."""
        if what in ("open", "off") and self.waits:     # the answer after a recognised finger
            GLib.source_remove(self.waits)
            self.waits = 0
            self.set_busy(False)
            if what == "open":
                return self.login(secret)
            self.entry.grab_focus()
        if self.busy:
            return
        self.listens = what in ("on", "again", "wrong", "match")
        if what == "match":
            self.set_busy(True)
            self.message.set_label("One moment")
            self.message.remove_css_class("wrong")

            def late():
                self.waits = 0
                self.set_busy(False)
                self.heard("off", "")
                return False
            self.waits = GLib.timeout_add_seconds(20, late)
        elif what == "again":
            self.message.set_label("Lay your finger on it once more")
            self.message.remove_css_class("wrong")
        elif what in ("wrong", "over"):
            self.say("Finger not recognised. Try again" if what == "wrong" else "Too many tries. Enter your password")
        elif what == "off" or not self.message.has_css_class("wrong"):
            self.say()

    def login(self, opened: str = ""):
        """With the typed password, or with the one a finger has opened."""
        if self.busy:
            return
        self.set_busy(True)
        self.listens = False
        if not opened:
            self.finger.end()
            self.say()
        secret, user = opened or self.entry.get_text(), self.user

        def work():
            Greetd().login(user, secret, SESSION)
            if not opened:
                self.finger.keep(user, secret)

        def failed(e):
            self.set_busy(False)
            self.entry.set_text("")
            self.say(str(e) if isinstance(e, AuthError) else "The login service isn't responding.")
            if not opened:
                self.finger.begin(user)
            # The journal gets the reason for a refusal, never what was typed.
            (self.log.error if not isinstance(e, AuthError) else self.log.warning)("login refused: %s", e)
            self.entry.grab_focus()
        ui.run_async(work, lambda _r: self.quit(), failed)


if __name__ == "__main__":
    sys.exit(Greeter().run([sys.argv[0]]))
