"""Settings: printers."""
from __future__ import annotations

from ..core import handover, printing
from ..core.ui import Adw, GLib, Gtk, button, run_async
from .widgets import Page, Rows

WHERE = {"network": "On your network", "cable": "On the USB cable", "here": "Set up on this computer"}


class Printers(Page):
    def build(self):
        self.list = Rows(self.group("Printers", "Switch the printer on, and connect it to the same Wi-Fi or with a USB cable. It appears here by itself and in every Print window; nothing is installed.",
                                    suffix=button("view-refresh-symbolic", tip="Look again", css=("flat",), click=lambda: self.look())))
        self.jobs = Rows(self.group("Waiting to be printed"))
        self.timer = 0

    def hidden(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def shown(self):
        if not printing.there():
            self.list.set([Adw.ActionRow(title="Printing isn't installed", subtitle="It comes with the next update of the system")])
            return
        self.list.set([Adw.ActionRow(title="Looking for printers…")])
        self.look()
        self.hidden()
        self.timer = GLib.timeout_add_seconds(4, lambda: self.queue() or True)
        self.queue()

    def look(self):
        def work():
            try:
                printing.wake()
            except Exception as e:                       # a printer on the cable, or one set up by hand, is found all the same
                self.app.log.info("printers: %s", e)
            return printing.found(), printing.usual()
        run_async(work, lambda r: self.show(*r), lambda e: self.list.set([Adw.ActionRow(title="The printers can't be listed now", subtitle=GLib.markup_escape_text(str(e)))]))

    def show(self, found, usual):
        rows, first = [], None
        for p in found:
            row = Adw.ActionRow(title=GLib.markup_escape_text(p.title), subtitle=WHERE[p.where])
            pick = Gtk.CheckButton(active=p.name == usual or len(found) == 1, group=first, valign=Gtk.Align.CENTER, tooltip_text="Use this one unless I choose another")
            first = first or pick
            pick.connect("toggled", lambda b, p=p: b.get_active() and run_async(lambda: printing.choose(p.name), None, lambda e: self.app.error("It wasn't kept", e)))
            row.add_prefix(pick)
            b = button(label="Print a test page", css=("flat",))
            b.set_valign(Gtk.Align.CENTER)
            b.connect("clicked", lambda b, p=p: self.trial(b, p))
            row.add_suffix(b)
            rows.append(row)
        self.list.set(rows or [Adw.ActionRow(title="No printer found", subtitle="Is it switched on, and in the same network as this computer? Some need a minute after they were switched on. "
                                                                              "Printers from before about 2012 may not be found: they need a driver of their maker.")])

    def trial(self, b, p):
        b.set_sensitive(False)

        def work():
            path = handover.spot("Test page.pdf")
            printing.page(path, p.name)
            printing.send(path, p.name)
        run_async(work, lambda _r: (b.set_sensitive(True), self.app.toast("Sent to the printer"), self.queue()), lambda e: (b.set_sensitive(True), self.app.error("It wasn't printed", e)))

    def queue(self):
        run_async(printing.jobs, self.show_jobs, lambda _e: self.show_jobs([]))

    def show_jobs(self, jobs):
        rows = []
        for j in jobs:
            row = Adw.ActionRow(title=GLib.markup_escape_text(printing.Printer(j.printer).title), subtitle=f"{max(1, j.size // 1024)} KB")
            stop = button(label="Cancel", css=("flat",), click=lambda j=j: run_async(lambda: printing.cancel(j.ident), lambda _r: self.queue(), lambda e: self.app.error("It couldn't be cancelled", e)))
            stop.set_valign(Gtk.Align.CENTER)
            row.add_suffix(stop)
            rows.append(row)
        self.jobs.set(rows or [Adw.ActionRow(title="Nothing")])


PAGES = {"printers": Printers}
