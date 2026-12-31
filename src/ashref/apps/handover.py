"""Handover: what is open here goes on on the phone. ashref-app handover ADDRESS-OR-FILE…"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from ..core import handover, phone
from ..core.ui import Adw, AshrefApp, Gio, GLib, Gtk, Pango, box, button, label, run_async
from .share import Code


class Handover(AshrefApp):
    name = "Handover"
    size = (420, 560)

    def __init__(self):
        super().__init__(Gio.ApplicationFlags.HANDLES_COMMAND_LINE | Gio.ApplicationFlags.NON_UNIQUE)

    def title(self) -> str:
        return "Handover"

    def do_command_line(self, line):
        args = [handover.unwrap(a) for a in line.get_arguments()[1:]] or [""]
        self.what = handover.look(args[0])
        self.more = [w["path"] for w in map(handover.look, args[1:]) if w["kind"] == "file"] if self.what["kind"] == "file" else []
        self.activate()
        return 0

    def build(self):
        w, kind = self.what, self.what["kind"]
        body = box(vertical=True, spacing=14, margin_start=24, margin_end=24, margin_top=6, margin_bottom=24, valign=Gtk.Align.CENTER, vexpand=True)
        if not kind:
            body.append(Adw.StatusPage(icon_name="phone-symbolic", title="Nothing to hand over", description="Click into a page, a file, a note, a song or an appointment, or highlight some words, and try again."))
            return self.window(body, Adw.HeaderBar(show_title=False), title="Handover")
        body.append(label(w["name"] if not self.more else f"{len(self.more) + 1} files", "title-2", halign=Gtk.Align.CENTER, ellipsize=Pango.EllipsizeMode.MIDDLE))
        if w["where"]:
            body.append(label(w["where"].replace(str(Path.home()), "~", 1) if w["path"] else w["where"], ("dim-label", "caption"), halign=Gtk.Align.CENTER, ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=40))
        if kind == "page" and w["code"] and not w["home"]:
            code = Code()
            code.show(w["where"], 372)
            body.append(code)
            body.append(label("Point the phone's camera at the code. The page opens there; nothing goes through this computer or another service.", "dim-label", wrap=True, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER))
        elif kind == "page":
            body.append(label("This page is on this computer only, so the phone can't open it." if w["home"] else "The address is too long for a code. Send it over the phone link, or copy it.", wrap=True, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER))
        elif kind in ("text", "event") and w["code"]:
            code = Code()
            code.show(w["text"] if kind == "text" else f"BEGIN:VCALENDAR\nVERSION:2.0\n{w['text']}\nEND:VCALENDAR", 372)
            body.append(code)
            body.append(label("Point the phone's camera at the code. The words appear there, to be read or copied." if kind == "text" else "Point the phone's camera at the code. The phone offers to put it into its own calendar.", "dim-label", wrap=True, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER))
        elif kind in ("text", "event"):
            body.append(label("This is too long for a code. It goes as a file.", wrap=True, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER))
            self.big(body, "Offer it as a file", self.as_file)
        elif kind == "folder":
            body.append(label("A folder is packed into one file first.", "dim-label", wrap=True, halign=Gtk.Align.CENTER))
            self.big(body, "Pack it and offer it", self.pack)
        self.phones = box(vertical=True, spacing=8)
        body.append(self.phones)
        if kind == "file":
            self.big(body, "Offer it with a code" if not self.more else "Offer them with a code", lambda: self.offer([self.what["path"], *self.more]))
            body.append(label(f"Quick Share opens with {'these files. They go' if self.more else 'this file. It goes'} encrypted over your own network.", "dim-label", wrap=True, justify=Gtk.Justification.CENTER, halign=Gtk.Align.CENTER))
        if kind in ("page", "file") and not w.get("home") and self.settings.get("phone.on"):
            run_async(phone.devices, self.show_phones, lambda e: self.log.info("phones: %s", e))
        return self.window(body, Adw.HeaderBar(show_title=False), title="Handover")

    def show_phones(self, found: list[dict]):
        for d in found:
            if d["paired"] and d["reachable"]:
                b = button(label=f"Send to {d['name']}", css=("pill",), click=lambda d=d: self.send(d))
                b.set_halign(Gtk.Align.CENTER)
                self.phones.append(b)

    def send(self, d: dict):
        uris = [self.what["where"]] if self.what["kind"] == "page" else [p.as_uri() for p in (self.what["path"], *self.more)]
        run_async(lambda: phone.send(d["id"], uris), lambda _r: (self.toast(f"Sent to {d['name']}"), GLib.timeout_add(1400, lambda: self.quit() or False)), lambda e: self.error("It wasn't sent", e))

    @staticmethod
    def big(body, words: str, run):
        b = button(label=words, css=("pill", "suggested-action"))
        b.connect("clicked", lambda b: (b.set_sensitive(False), run()))
        b.set_halign(Gtk.Align.CENTER)
        body.append(b)

    def offer(self, files: list[Path]):
        subprocess.Popen(["ashref-app", "share", *map(str, files)], start_new_session=True)
        self.quit()

    def as_file(self):
        def write():
            path = handover.spot(self.what["name"][:40] + (".txt" if self.what["kind"] == "text" else ".ics"))
            path.write_text(self.what["text"] if self.what["kind"] == "text" else f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{self.what['text']}\r\nEND:VCALENDAR\r\n", "utf-8")
            return path
        run_async(write, lambda p: self.offer([p]), lambda e: self.error("It couldn't be made ready", e))

    def pack(self):
        run_async(lambda: handover.packed(self.what["path"]), lambda p: self.offer([p]), lambda e: self.error("The folder couldn't be packed", e))


if __name__ == "__main__":
    sys.exit(Handover().run(sys.argv))
