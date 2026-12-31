"""Moments, a page of the Workspace application: what was open in the last days, and the way back to it (ashref.core.flow)."""
from __future__ import annotations

import datetime as dt
import uuid
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ..core import flow, spaces
from ..core.ui import Adw, Gio, Gtk, Pango, box, button, find_app, label

CENTER, END = Gtk.Align.CENTER, Pango.EllipsizeMode.END
SHOWN = 40


def key(*args, **props) -> Gtk.Button:
    b = button(*args, **props)
    b.set_valign(CENTER)
    return b


def named(uri: str) -> str:
    """A file by its name, a page by its site."""
    parts = urlsplit(uri)
    return parts.hostname.removeprefix("www.") if parts.hostname else Path(unquote(parts.path)).name or "/"


def day(when: dt.date, today: dt.date) -> str:
    return {0: "Today", 1: "Yesterday"}.get((today - when).days, f"{when:%A} {when.day} {when:%B}")


def times(m: dict) -> str:
    a, b = (f"{dt.datetime.fromtimestamp(m[k]):%H:%M}" for k in ("at", "until"))
    return a if a == b else f"{a} – {b}"


def told(windows: list[dict]) -> tuple[str, str]:
    """(the programs, what they held) of a moment, in words."""
    programs = [i.get_display_name() if (i := find_app(a)) else a.rsplit(".", 1)[-1].capitalize() for a in dict.fromkeys(w["app"] for w in windows)]
    return ", ".join(programs), ", ".join(dict.fromkeys(named(u) for w in windows for u in w["holds"]))


def as_space(store: spaces.Spaces, name: str, windows: list[dict], desks: int) -> spaces.Space:
    """A new space with the programs, files and pages of a moment, which opens as it lay."""
    used = {s.desk for s in store.load()}
    space = spaces.Space(uuid.uuid4().hex[:12], " ".join(name.split())[:40] or "Space", "work", "star", len(store.load()) % 4, next((n for n in range(2, max(2, desks) + 1) if n not in used), min(2, max(1, desks))))
    space.apps = [i.get_id() for a in dict.fromkeys(w["app"] for w in windows) if (i := find_app(a)) and i.get_id()]
    holds = list(dict.fromkeys(u for w in windows for u in w["holds"]))
    space.files = [unquote(urlsplit(u).path) for u in holds if u.startswith("file://")]
    space.sites = [u for u in holds if spaces.site(u) == u]
    store.save(space)
    flow.keep_windows(space.id, windows)
    return space


def page(app) -> Gtk.Widget:
    items, today = [m for m in reversed(flow.Moments().load())], dt.date.today()
    newest = items[0] if items else None
    items = [m for m in items if m["windows"]]
    parts = [box(label("Go back to a moment", "hub-hello", wrap=True),
                 label("Your windows come back with their files, to the place where they lay. Nothing that is open now is closed.", "hub-sub", wrap=True), vertical=True, spacing=4, css=("sp-head",))]
    on, group = app.settings.get("flow.moments"), None
    for m in items[:SHOWN]:
        when = dt.datetime.fromtimestamp(m["at"]).date()
        if when != group:
            group = when
            parts.append(label(day(when, today), "hub-title", margin_start=6, margin_top=4))
        parts.append(row(app, m, m is newest))
    if not items:
        parts.append(box(Gtk.Image(icon_name="document-open-recent-symbolic", pixel_size=40, css_classes=["dim"]), label("Nothing yet" if on else "Moments are switched off", "hub-title", xalign=0.5),
                         label("Work as usual. After a few minutes the first moment is here." if on else "Switch them on below, and work as usual.", "hub-under", xalign=0.5, wrap=True), vertical=True, spacing=8, css=("raised", "hub-card", "mo-empty")))
    group = Adw.PreferencesGroup()
    keep = Adw.SwitchRow(title="Remember what is open", subtitle="For three days, only on this computer. Private windows are never written down. Off: what was kept is deleted", active=on)
    ask = Adw.SwitchRow(title="Ask after a restart", subtitle="One press brings back what was open before", active=app.settings.get("flow.landing"), sensitive=on)

    pairs = Adw.SwitchRow(title="Offer what belongs together", subtitle="Open two applications or files together three times. From then on, when you open one, the other is offered. Off: nothing is learned, and what was is deleted", active=app.settings.get("flow.together"))
    pairs.connect("notify::active", lambda r, _p: app.settings.set("flow.together", r.get_active()))

    def switched(r, _p):
        app.settings.set("flow.moments", r.get_active())
        ask.set_sensitive(r.get_active())
        if not r.get_active():
            flow.Moments().forget()
            app.open_page("moments")
    keep.connect("notify::active", switched)
    ask.connect("notify::active", lambda r, _p: app.settings.set("flow.landing", r.get_active()))
    group.add(keep)
    group.add(pairs)
    group.add(ask)
    if items:
        clear = Adw.ActionRow(title="Forget all moments", subtitle="Your files and windows stay as they are")
        clear.add_suffix(key(label="Forget…", click=lambda: app.confirm("Forget all moments?", "What was open in the last days can't be brought back after that. Your files stay where they are.", "Forget", lambda: (flow.Moments().forget(), app.open_page("moments")))))
        group.add(clear)
    parts.append(app.card("How it works", group))
    return box(*parts, vertical=True, spacing=14, css=("hub", "sp-page"))


def row(app, m: dict, newest: bool) -> Gtk.Widget:
    programs, held = told(m["windows"])
    icons = box(spacing=4, valign=CENTER)
    for a in list(dict.fromkeys(w["app"] for w in m["windows"]))[:4]:
        info = find_app(a)
        icons.append(Gtk.Image(gicon=(info.get_icon() if info else None) or Gio.ThemedIcon.new("application-x-executable"), pixel_size=30))
    n = len(m["windows"])
    words = box(label(programs, "hub-title", ellipsize=END), label(f"{n} window{'s' * (n != 1)}" + (f" · {held}" if held else ""), "hub-under", ellipsize=END), vertical=True, spacing=1, hexpand=True, valign=CENTER)
    out = box(label(times(m), ("hub-under", "numeric"), width_chars=12), icons, words, spacing=16, css=("raised", "hub-card", "sp-rows"))

    def make(name: str):
        space = as_space(app.store, name, m["windows"], app.settings.get("workspaces.count"))
        app.ask("space-changed")
        app.items()
        app.open_page(space.id)
    out.append(key("list-add-symbolic", tip="Make a space of it", css=("flat", "circular"), click=lambda: app.prompt("A space like this moment", "", "Create", make)))
    if newest:
        out.append(label("Now", "sp-state", valign=CENTER, width_chars=7, xalign=0.5))
    else:
        out.append(key(label="Go back", css=("hub-small",), click=lambda: app.ask(f"flow-back {m['at']}")))
    return out
