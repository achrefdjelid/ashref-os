"""What the desktop leaves for its next start: pictures of its icons, its widgets, the bars and the side panel (ashref.core.dawn).

The compositor is there most of a second before the desktop has drawn anything. With these pictures everything is on the screen in its very
first frame, and each is replaced by the real thing in the frame in which that appears. They are taken once nothing has changed for a while.
What would be wrong the next time is not in them: the time is written anew before the start, and the signs that come and go are left out."""
from __future__ import annotations

import hashlib
import json
import math
import time

from ..core import dawn, ui, wfconfig
from ..core.ui import Gdk, GLib, Gtk, Pango
from . import glass
from .glass import Graphene

WAIT = 4                     # seconds without a change
ROUND = 40                   # points around the widgets, for their shadows


def below(widget):
    child = widget.get_first_child()
    while child:
        yield child
        yield from below(child)
        child = child.get_next_sibling()


class Dusk:
    def __init__(self, shell):
        self.shell, self.due, self.kept, self.missing = shell, 0, "", True
        shell.settings.on_change(lambda k, _v: k.startswith(dawn.LOOKS) and self.soon())
        shell.windows.connect("changed", lambda *_: self.missing and not self.shell.windows.views and self.soon())

    def soon(self) -> None:
        if wfconfig.dawns():
            if self.due:
                GLib.source_remove(self.due)
            self.due = GLib.timeout_add_seconds(WAIT, self.take)

    def take(self) -> bool:
        self.due = 0
        shell, sign = self.shell, dawn.sign(self.shell.settings)
        parts, wide = {}, False
        for monitor, desk in shell.desktops.items():
            if desk.get_mapped() and desk.primary:
                if desk.previews:                        # what is changing now is drawn again afterwards, and this comes back
                    return False
                if icons := self.icons(desk):
                    parts["icons"] = icons
                if shell.radio.now is None:          # a player that is there now will not be there then
                    parts, wide = parts | self.widgets(desk, sign), True
        # A bar as it is with no window open, on the first workspace: that is how a session begins.
        first = not shell.windows.views and all(o["workspace"]["x"] == 0 for o in shell.windows.outputs)
        self.missing = not first
        if first:
            try:
                lies = [v for v in shell.windows.wf.call("window-rules/list-views") if v.get("mapped") and v.get("app-id") in ("ashref-panel", "ashref-side")]
            except Exception as e:  # noqa: BLE001 - without the compositor's answer the bars are left out
                shell.log.info("dusk: %s", e)
                lies = []
            for monitor in shell.desktops:
                for bar in [*shell.bars.get(monitor, ()), *([shell.sides[monitor]] if monitor in shell.sides else [])]:
                    if part := self.bar(bar, monitor, lies, sign):
                        parts[part["name"]] = part
        glass.redraw()

        def write():
            nonlocal parts
            was = {p.get("name", "") + p.get("day", ""): p for p in dawn.load_parts() if p.get("sign") == sign and (p.get("for") and not first or p.get("name") == "widgets" and not wide)}
            parts = was | parts                          # what could not be taken now, but is still true
            new = hashlib.sha256()
            for name in sorted(parts):
                new.update(json.dumps([name, {k: v for k, v in parts[name].items() if k != "data"}]).encode() + parts[name]["data"])
            if new.hexdigest() != self.kept:
                dawn.keep_parts(list(parts.values()))
                self.kept = new.hexdigest()
        ui.run_async(write, lambda _r: None, lambda e: shell.log.info("dusk: %s", e))
        return False

    # -- the three kinds
    def dots(self, window, node, area: tuple) -> bytes:
        load = Gdk.TextureDownloader.new(window.get_renderer().render_texture(node, Graphene.Rect().init(*area)))
        load.set_format(Gdk.MemoryFormat.R8G8B8A8_PREMULTIPLIED)
        raw, stride = load.download_bytes()
        raw, wide = raw.get_data(), area[2] * 4
        return raw[:wide * area[3]] if stride == wide else b"".join(raw[y * stride:y * stride + wide] for y in range(area[3]))

    def part(self, window, monitor, draw, box: tuple, at: tuple = (0, 0), **more) -> dict | None:
        """`box`: the part of the window in points; `at`: where the window's corner is on the display."""
        renderer, surface, geo = window.get_renderer(), window.get_surface(), monitor.get_geometry()
        if renderer is None or surface is None or not window.get_mapped():
            return None
        k = surface.get_scale()
        x0, y0 = max(0, math.floor(box[0] * k)), max(0, math.floor(box[1] * k))
        x1, y1 = min(round(window.get_width() * k), math.ceil((box[0] + box[2]) * k)), min(round(window.get_height() * k), math.ceil((box[1] + box[3]) * k))
        if x1 <= x0 or y1 <= y0:
            return None
        whole = Gtk.Snapshot()                           # drawn as large as the display's own dots are
        whole.scale(k, k)
        draw(whole)
        node = whole.to_node()
        if node is None:
            return None
        return {"output": monitor.get_connector() or "?", "screen": [geo.width, geo.height], "at": [at[0] + x0 / k, at[1] + y0 / k, (x1 - x0) / k, (y1 - y0) / k],
                "dots": [x1 - x0, y1 - y0], "data": self.dots(window, node, (x0, y0, x1 - x0, y1 - y0)), "sign": "", "for": "", **more}

    def icons(self, desk) -> dict | None:
        lie = [(r, look) for i, look in desk.icons.looks() if (r := i.compute_bounds(desk))[0] and look is not None]
        if not lie:
            return None
        x0, y0 = (min(getattr(r[1].origin, c) for r, _l in lie) - 6 for c in "xy")
        x1, y1 = max(r[1].origin.x + r[1].size.width for r, _l in lie) + 6, max(r[1].origin.y + r[1].size.height for r, _l in lie) + 6

        def draw(s):
            for r, look in lie:
                s.save()
                s.translate(r[1].origin)
                s.append_node(look)
                s.restore()
        return self.part(desk, desk.monitor, draw, (x0, y0, x1 - x0, y1 - y0), name="icons")

    def widgets(self, desk, sign: str) -> dict:
        there, r = desk.widgets.compute_bounds(desk)
        if not there or not desk.widgets.get_first_child() or r.size.width < 1:
            return {}
        box, out = (r.origin.x - ROUND, r.origin.y - ROUND, r.size.width + 2 * ROUND, r.size.height + 2 * ROUND), {}
        dated = any(getattr(w, "dated", False) for w in below(desk.widgets))
        for day in (time.strftime("%Y-%m-%d"), "") if dated else ("",):           # a calendar shows today: on another day, its empty pane
            with Still(desk.widgets, without_days=dated and not day) as still:
                part = self.part(desk, desk.monitor, lambda s: desk.layer.snapshot_child(desk.widgets, s), box, name="widgets", sign=sign, day=day)
                if part:
                    out["widgets" + day] = part | {"times": still.times(desk, (0, 0), desk.get_surface().get_scale())}
        return out

    def bar(self, bar, monitor, lies: list[dict], sign: str) -> dict | None:
        name = "ashref-side" if bar in self.shell.sides.values() else "ashref-panel"
        w, h, child = bar.get_width(), bar.get_height(), bar.get_child()
        away, edge = (getattr(bar, "slide", None).at if getattr(bar, "auto", False) else 0), getattr(bar, "position", "")
        found = [v["geometry"] for v in lies if v["app-id"] == name and v.get("output-name") == monitor.get_connector() and abs(v["geometry"]["width"] - w) < 2 and abs(v["geometry"]["height"] - h) < 2]
        if not found or child is None:
            return None
        # Two of the same size and name: the one at the edge this one belongs to.
        far = {"bottom": lambda g: -g["y"], "top": lambda g: g["y"], "left": lambda g: g["x"], "right": lambda g: -g["x"]}.get(edge)
        g = min(found, key=far) if far else found[0]
        dx, dy = {"bottom": (0, -away), "top": (0, away), "left": (away, 0), "right": (-away, 0)}.get(edge, (0, 0))
        at, seen = (g["x"] + dx, g["y"] + dy), child.get_opacity()
        child.set_opacity(1)
        try:
            with Still(bar) as still:
                part = self.part(bar, monitor, lambda s: bar.snapshot_child(child, s), (0, 0, w, h), at, name=f"{name} {getattr(bar, 'role', '')} {monitor.get_connector()}", sign=sign, **{"for": name})
                return part and part | {"times": still.times(bar, at, bar.get_surface().get_scale())}
        finally:
            child.set_opacity(seen)


class Still:
    """A surface as it is drawn for its picture: with the frosted wallpaper of its panes, which the compositor supplies otherwise, without the
    time and without what comes and goes. Nothing of it reaches the screen: all is as it was before the next frame."""

    def __init__(self, root, without_days: bool = False):
        self.root, self.days = root, without_days
        self.hidden, self.told = [], []

    def __enter__(self):
        for w in below(self.root):
            if form := getattr(w, "when", None):
                now = time.strftime(form)
                if w.get_mapped() and w.get_label() in (now, now.upper()):
                    self.told.append((w, w.get_label() != now))
                self.hide(w)
            elif getattr(w, "fleeting", False) or self.days and getattr(w, "dated", False):
                self.hide(w)
            elif getattr(w, "fleeting_parts", False):
                for x in below(w):
                    if isinstance(x, (Gtk.DrawingArea, Gtk.Label)) and not getattr(x, "when", None) and not (getattr(x, "dated", False) and not self.days):
                        self.hide(x)
        self.material, glass.state.material = glass.state.material, "mica" if glass.state.material == "blur" else glass.state.material
        glass.redraw()
        return self

    def hide(self, w):
        self.hidden.append((w, w.get_opacity()))
        w.set_opacity(0)

    def __exit__(self, *_):
        for w, was in reversed(self.hidden):
            w.set_opacity(was)
        glass.state.material = self.material
        glass.redraw()

    def times(self, window, at: tuple, k: float) -> list:
        out = []
        for w, upper in self.told:
            ok, p = w.compute_point(window, Graphene.Point())
            if not ok:
                continue
            layout, (x, y), c, xalign = w.get_layout(), w.get_layout_offsets(), w.get_color(), w.get_xalign()
            wide = layout.get_pixel_size()[0]
            seen = 1.0
            up = w
            while up is not None and up is not window:           # the words of a pane that is itself only half to be seen
                seen *= next((was for h, was in self.hidden if h is up), up.get_opacity())
                up = up.get_parent()
            out.append([layout.serialize(Pango.LayoutSerializeFlags.DEFAULT).get_data().decode(), w.when, upper,
                        at[0] + p.x + x + wide * xalign, at[1] + p.y + y, xalign, [c.red, c.green, c.blue, c.alpha * seen], k, (layout.get_font_description() or layout.get_context().get_font_description()).to_string()])
        return out
