"""Runs the extensions that are switched on, each in its container (core/extensions.py), and draws what they say."""
from __future__ import annotations

import json
import time

from ..core import extensions as ext, fence, paths, ui
from ..core.ui import Gio, GLib, Gtk, Pango, box, button, label

SLOW, FLOOD, LONGEST = 5.0, 300, 65536                   # seconds without an answer; reports in ten seconds; letters of one report


class Runner:
    """One extension that runs."""

    def __init__(self, host, x):
        self.host, self.x, self.shell = host, x, host.shell
        self.card, self.switch, self.shown = None, None, []
        self.n, self.asked, self.answered, self.falls, self.done = 0, "", ("", []), 0, False
        self.said, self.noted, self.why = [], 0.0, ""
        self.process = None
        self.begin()

    def begin(self) -> bool:
        if self.done:
            return False
        if "internet" in self.x.may and not fence.scopes():
            self.fail(f"It didn't start: {fence.OPEN_X11}.")
            return False
        try:
            paths.ensure(ext.data_of(self.x.id))
            start = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE)
            # The limits are set by a small step in between: GLib offers no place to do it between fork and exec.
            self.process = start.spawnv(["/usr/bin/python3", "-c", "import resource,os,sys\nfor k,v in ((resource.RLIMIT_AS,int(sys.argv[1])),(resource.RLIMIT_CORE,0),(resource.RLIMIT_FSIZE,int(sys.argv[2])),(resource.RLIMIT_NOFILE,256)): resource.setrlimit(k,(v,v))\nos.nice(5); os.execvp(sys.argv[3],sys.argv[3:])",
                                         str(ext.MEMORY), str(ext.LARGEST * 4), *ext.container(self.x)])
        except (GLib.Error, OSError) as e:
            self.fail(f"It didn't start: {getattr(e, 'message', e)}")
            return False
        self.lines, self.rest = self.process.get_stdout_pipe(), b""
        self.process.wait_async(None, self.ended)
        self.next(self.lines)
        return False

    def next(self, stream):
        """Piece by piece: a line that never ends would otherwise be gathered in the desktop's memory."""
        def got(s, res):
            try:
                more = s.read_bytes_finish(res).get_data()
            except GLib.Error:
                return
            if self.done or s is not self.lines:
                return
            *lines, self.rest = (self.rest + (more or b"\n" * bool(self.rest))).split(b"\n")
            for line in lines:
                now = time.monotonic()
                self.said = [t for t in self.said if t > now - 10] + [now]
                if len(self.said) > FLOOD or len(line) > LONGEST:
                    self.fail("It said too much at once, so it was stopped.")
                    return
                try:
                    self.hear(json.loads(line.decode("utf-8", "replace")))
                except (ValueError, AttributeError, TypeError, OverflowError, RecursionError) as e:
                    self.shell.log.info("extension %s: %s", self.x.id, e)
                if self.done:
                    return
            if len(self.rest) > LONGEST:
                self.fail("It said too much at once, so it was stopped.")
            elif more:
                self.next(s)
        stream.read_bytes_async(LONGEST, GLib.PRIORITY_LOW, None, got)

    def tell(self, **what):
        if self.process and not self.done:
            self.process.get_stdin_pipe().write_all_async((json.dumps(what) + "\n").encode(), GLib.PRIORITY_DEFAULT, None, lambda s, r: self.wrote(s, r))

    @staticmethod
    def wrote(stream, res):
        try:
            stream.write_all_finish(res)
        except GLib.Error:
            pass                                         # it has just ended; `ended` says so

    def ended(self, process, _res):
        if self.done or process is not self.process:
            return
        self.process = None
        self.falls += 1
        if self.falls > 3:
            self.fail("It ended by itself several times.")
        else:
            GLib.timeout_add_seconds(2 ** self.falls, self.begin)

    def fail(self, why: str):
        self.why = why
        self.shell.log.warning("extension %s: %s", self.x.id, why)
        self.stop()
        self.host.failed[self.x.id] = why
        self.host.changed()

    def stop(self):
        self.done = True
        if self.process:
            self.process.force_exit()                    # the container goes with it: --die-with-parent
        self.shell.island.activity_over("", f"extension-{self.x.id}")
        self.card, self.switch = None, None
        self.draw()

    # -- what it says
    def hear(self, m: dict):
        if "widget" in m and "widget" in self.x.provides:
            self.falls = 0
            self.card = ext.card(m["widget"])
            self.draw()
        if "toggle" in m and "toggle" in self.x.provides and isinstance(m["toggle"], dict):
            self.switch = {"title": ext.words(m["toggle"].get("title"), 24) or self.x.name, "icon": ext.symbol(m["toggle"].get("icon")), "on": m["toggle"].get("on") is True}
        if "results" in m and m.get("n") == self.n:
            self.answered = (self.asked, ext.results(m["results"]))
            self.host.answered(self.asked)
        if "notify" in m and "notifications" in self.x.may and isinstance(m["notify"], dict) and time.monotonic() - self.noted > 10:
            self.noted = time.monotonic()
            self.shell.notifications.post(ext.words(m["notify"].get("title")) or self.x.name, f"{ext.words(m['notify'].get('text'), 200)}\n{self.x.name}".strip(), "application-x-addon-symbolic")
        if "island" in m and "island" in self.x.may:
            v = m["island"]
            if isinstance(v, dict):
                part = v.get("progress")
                self.shell.island.activity("", f"extension-{self.x.id}", self.x.name, ext.words(v.get("title"), 60), ext.words(v.get("text"), 80), float(part) if isinstance(part, (int, float)) and part == part else -1.0)
            else:
                self.shell.island.activity_over("", f"extension-{self.x.id}")

    def search(self, text: str) -> list[dict]:
        """What it answered to this text. The first time it is only asked, and the launcher looks again when the answer has come."""
        if self.answered[0] == text:
            return [r | {"extension": self} for r in self.answered[1]]
        if self.asked != text:
            self.asked, self.n = text, self.n + 1
            self.tell(do="search", text=text, n=self.n)
        return []

    # -- the card
    def widget(self) -> Gtk.Widget:
        w = box(vertical=True, spacing=6, css=("extension",))
        w.tile = w.desk = None
        self.shown.append(w)
        w.connect("unrealize", lambda *_: self.shown.remove(w) if w in self.shown else None)
        self.fill(w)
        return w

    def draw(self):
        for w in list(self.shown):
            self.fill(w)

    def fill(self, w: Gtk.Box):
        ui.clear(w)
        c = self.card
        if w.tile is not None and w.tile.there != (c is not None):         # a card with nothing to say leaves no empty pane
            w.tile.there = c is not None
            w.desk.leave_out()
        if c is None:
            return
        head = box(spacing=8)
        if c["icon"]:
            head.append(Gtk.Image(icon_name=c["icon"]))
        head.append(label(c["title"] or self.x.name, ("dim", "small"), xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
        w.append(head)
        if c["value"]:
            w.append(label(c["value"], "title-3", xalign=0, ellipsize=Pango.EllipsizeMode.END))
        if c["progress"] is not None:
            w.append(Gtk.ProgressBar(fraction=c["progress"]))
        if c["text"]:
            w.append(label(c["text"], ("dim", "small"), xalign=0, wrap=True, lines=3, ellipsize=Pango.EllipsizeMode.END, max_width_chars=26))
        for left, right in c["lines"]:
            w.append(box(label(left, "small", xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END), label(right, ("dim", "small")), spacing=8))
        if c["buttons"]:
            w.append(box(*(button(label=t, css=("small",), click=lambda i=i: self.tell(do="press", id=i)) for i, t in c["buttons"]), spacing=6))


class Extensions:
    def __init__(self, shell):
        self.shell, self.settings = shell, shell.settings
        self.running: dict[str, Runner] = {}
        self.failed: dict[str, str] = {}
        self.sync()
        self.settings.on_change(lambda key, _v: key == "extensions.on" and self.sync())

    def sync(self, again: str = ""):
        """`again`: this one was updated, so it starts anew."""
        there = {x.id: x for x in ext.installed() if x.run}
        want = [i for i in self.settings.get("extensions.on") if i in there]
        for i in [i for i in self.running if i not in want or i == again or self.running[i].x != there[i]]:
            self.running.pop(i).stop()
        for i in want:
            if i not in self.running:
                self.failed.pop(i, None)
                self.running[i] = Runner(self, there[i])
        self.changed()

    def changed(self):
        for d in self.shell.desktops.values():
            if d.primary:
                d.load_widgets()

    def runners(self, kind: str) -> list[Runner]:
        return [r for r in self.running.values() if kind in r.x.provides and not r.done]

    def search(self, text: str) -> list[dict]:
        return [a for r in self.runners("search") for a in r.search(text)] if len(text) >= 2 else []

    def answered(self, text: str):
        launcher = self.shell.panels.get("launcher")
        if launcher is not None and launcher.get_mapped() and launcher.entry.get_text() == text:
            launcher.update()

    def switches(self) -> list[dict]:
        return [{"title": r.switch["title"], "icon": r.switch["icon"], "get": lambda r=r: r.switch["on"], "set": lambda on, r=r: (r.switch.update(on=on), r.tell(do="set", on=on))}
                for r in self.running.values() if r.switch and not r.done]

    def choose(self, r: dict):
        """A result of the launcher was chosen."""
        what, value = r["do"]
        if what == "copy":
            ui.Gdk.Display.get_default().get_clipboard().set(value)
        elif what == "open":
            self.shell.spawn(["ashref-app", "browser", value]) if not Gio.AppInfo.get_default_for_uri_scheme("https") else Gio.AppInfo.launch_default_for_uri(value, None)
        else:
            r["extension"].tell(do="press", id=value)
