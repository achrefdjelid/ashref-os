"""Faults of the desktop: broken launchers, parts that were never freed, large pictures, reports and timers that got lost."""
import gc
import os
import sys
import tempfile
import time
import unittest
import weakref
from pathlib import Path
from types import SimpleNamespace as Fake
from unittest import mock

sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(Path(__file__).resolve().parents[2] / "src"))

try:
    from ashref.shell import layer  # first: the layer shell has to be loaded before GTK
    from ashref.core import fileops, ui
    from ashref.core.ui import Gdk, Gio, GLib, Gtk
    from ashref.shell import apps, desktop, flow, focus, icons, island, launcher, main, notifications, panels, quick, shield, side, taskbar, tray, windows
    NO = "" if Gtk.init_check() else "no graphical session"
except (ImportError, ValueError, OSError) as e:
    NO = str(e) or "no layer shell"


def settle(seconds: float = 0.2):
    context, until = GLib.MainContext.default(), time.monotonic() + seconds
    while time.monotonic() < until:
        context.iteration(False)


def freed(refs) -> bool:
    """Lets ui.scrap do its work without its wait, and says whether every part is gone."""
    settle()
    for _ in range(3):
        gc.collect()
        settle(0.05)
    return all(r() is None for r in refs)


def at_once():
    real = GLib.timeout_add
    return mock.patch.object(ui.GLib, "timeout_add", lambda _ms, fn, *a: real(1, fn, *a))


def now(work, done=None, failed=None):
    try:
        result = work()
    except Exception as e:  # noqa: BLE001
        return failed(e)
    return done and done(result)


class Settings(dict):
    def on_change(self, _fn):
        return lambda: None

    def set(self, key, value):
        self[key] = value


@unittest.skipIf(NO, NO)
class Launchers(unittest.TestCase):
    def test_a_broken_one_is_a_file_like_any_other(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("empty", ""), ("garbage", "hello"), ("gone", "[Desktop Entry]\nType=Application\nName=X\nExec=/no/such/program\n")):
                p = Path(d) / f"{name}.desktop"
                p.write_text(text)
                p.chmod(0o755)
                self.assertIsNone(desktop.launcher_info(p), name)
                with mock.patch.object(desktop.openers, "launch") as opened:
                    desktop.Desktop.open(mock.MagicMock(), p)
                opened.assert_called_once()

    def test_a_file_that_cannot_be_read_is_told_of(self):
        with tempfile.TemporaryDirectory() as d:
            source, here = Path(d) / "from" / "folder", Path(d) / "desk"
            source.mkdir(parents=True)
            here.mkdir()
            (source / "good").write_text("x")
            (source / "locked").write_text("x")
            (source / "locked").chmod(0)
            if os.access(source / "locked", os.R_OK):
                self.skipTest("everything can be read here")
            me = mock.MagicMock()
            me.icons.grabbed, me.folder = None, here
            with mock.patch.object(desktop.ui, "run_async", now):
                desktop.Desktop.dropped(me, None, Gdk.FileList.new_from_list([Gio.File.new_for_path(str(source))]), 0, 0)
            title, text = me.shell.notifications.post.call_args.args[:2]
            self.assertEqual(title, "Some items were skipped")
            self.assertIn("locked", text)
            self.assertTrue((here / "folder" / "good").exists())


@unittest.skipIf(NO, NO)
class Icons(unittest.TestCase):
    def test_icons_that_are_laid_out_anew_are_freed(self):
        field = icons.Field(Settings({"desktop.icon_size": "medium"}))
        for n in range(5):
            field.add(icons.Icon(field, str(n), Gio.ThemedIcon.new("text-x-generic"), Path(f"/nowhere/{n}")))
        pulled = field.grabbed = field.icons[0]
        refs = [weakref.ref(i) for i in field.icons[1:]]
        with at_once():
            field.clear()
            self.assertTrue(freed(refs))
        self.assertEqual(pulled.key, "0")                # the one in the hand stays whole

    def test_the_first_change_is_shown_at_once_and_a_burst_only_once_more(self):
        me = Fake(icons_due=0, icons_missed=False, load_icons=mock.Mock())
        me.rested = lambda: desktop.Desktop.rested(me)
        me.folder_changed = lambda: desktop.Desktop.folder_changed(me)
        with mock.patch.object(desktop.GLib, "timeout_add", return_value=5):
            for _ in range(100):
                me.folder_changed()
            self.assertEqual(me.load_icons.call_count, 1)
            me.rested()
            self.assertEqual(me.load_icons.call_count, 2)
            me.rested()
            self.assertEqual((me.load_icons.call_count, me.icons_due), (2, 0))


@unittest.skipIf(NO, NO)
class Parts(unittest.TestCase):
    def test_buttons_of_the_tray_are_freed(self):
        item = Fake(props={}, title="t", image=Gtk.Image, send=None)
        me = Fake(tray=Gtk.Box(), shell=Fake(tray=Fake(items={"a": item}), settings=Settings()))
        with mock.patch.object(taskbar, "quiet"):
            taskbar.Taskbar.load_tray(me)
            refs = [weakref.ref(me.tray.get_first_child())]
            me.shell.tray.items = {}
            taskbar.Taskbar.load_tray(me)
        self.assertTrue(freed(refs))

    def scrapped(self, module, work) -> list:
        with mock.patch.object(module.ui, "scrap") as scrap:
            work()
        return [c.args[0] for c in scrap.call_args_list]

    def test_tiles_of_the_menu_are_let_go_of(self):
        flow_box = Gtk.FlowBox()
        flow_box.append(Gtk.Label())
        old = flow_box.get_first_child()
        me = Fake(pinned=flow_box, children=launcher.Launcher.children, known=[], columns=4, shell=Fake(settings=Settings({"panel.pinned": []})))
        self.assertEqual(self.scrapped(launcher, lambda: launcher.Launcher.fill_pinned(me)), [old])
        grid = Gtk.FlowBox()
        grid.append(Gtk.Label())
        old = grid.get_first_child()
        me = Fake(title=Gtk.Label(), built=None, known=[], grid=grid, children=launcher.Launcher.children)
        self.assertEqual(self.scrapped(launcher, lambda: launcher.Launcher.show_group(me, "all")), [old])

    def test_tiles_of_the_page_of_applications_are_let_go_of(self):
        old = Gtk.Label()
        me = Fake(tiles={"a": old}, laid=["a"], apps=lambda: [], show_apps=lambda: None)
        kind = next(c for c in vars(apps).values() if isinstance(c, type) and "show_apps" in vars(c))
        me.forget = lambda: kind.forget(me)
        self.assertEqual(self.scrapped(apps, lambda: kind.fill(me)), [old])
        self.assertEqual(me.tiles, {})

    def test_entries_of_the_side_panel_are_let_go_of(self):
        rows = Gtk.Box()
        old = Gtk.Button()
        rows.append(old)
        me = Fake(places=[("n", old, "", old)], rows=rows, kept=lambda: [], load_front=lambda: None)
        self.assertEqual(self.scrapped(side, lambda: side.SidePanel.load_places(me)), [old])

    def test_switches_of_plugins_are_let_go_of(self):
        me = mock.MagicMock()
        me.form, me.tiles, me.extra, me.across, me.wide, me.battery = "tiles", [], [], 2, 1, Gtk.Label()
        me.pages.measure.return_value = (1,)
        me.monitor.get_geometry.return_value.height = 800
        me.shell.insets.return_value = {"top": 0, "bottom": 0}
        me.shell.plugins.call.return_value = [("p", {"title": "One", "get": lambda: False, "set": lambda _v: None})]
        me.shell.extensions.switches.return_value = []
        with mock.patch.object(quick.ui, "clear"), mock.patch.object(quick.ui, "run_async"):
            first = self.scrapped(quick, lambda: quick.Quick.refresh(me))
            made = list(me.extra)
            second = self.scrapped(quick, lambda: quick.Quick.refresh(me))
        self.assertEqual((first, len(made), second), ([], 1, made))


@unittest.skipIf(NO, NO)
class Pictures(unittest.TestCase):
    def test_a_large_picture_is_taken_as_one_block(self):
        data = bytes(range(256)) * 16 * 4
        image = GLib.Variant("(iiibiiay)", (64, 64, 256, True, 8, 4, data))
        hints = {"image-data": image, "urgency": GLib.Variant("y", 2), "image-path": GLib.Variant("s", "face"), "desktop-entry": GLib.Variant("s", "a.b")}
        params = GLib.Variant("(susssasa{sv}i)", ("app", 3, "icon", "title", "body", ["k", "Yes"], hints, -1))
        got, old = notifications.arguments(params), list(params.unpack())
        self.assertIsInstance(got[6]["image-data"], tuple)
        self.assertIsInstance(got[6]["image-data"][6], bytes)
        self.assertEqual(got[6]["image-data"], (*old[6]["image-data"][:6], data))
        got[6].pop("image-data"), old[6].pop("image-data")
        self.assertEqual(got, old)
        self.assertIsNotNone(notifications.raw_texture((64, 64, 256, True, 8, 4, data)))

    def test_the_tray_takes_its_picture_the_same_way(self):
        maps = GLib.Variant("a(iiay)", [(2, 2, b"0123456789abcdef")])
        reply = GLib.Variant("(a{sv})", ({"IconPixmap": maps, "Title": GLib.Variant("s", "T"), "AttentionIconPixmap": maps},))
        self.assertEqual(tray.properties(reply), {"IconPixmap": [(2, 2, b"0123456789abcdef")], "Title": "T"})


@unittest.skipIf(NO, NO)
class Reports(unittest.TestCase):
    def test_a_report_that_fails_does_not_end_the_reading(self):
        me = mock.MagicMock()
        me.event.side_effect = OSError("disk full")
        shield.Shield.next(me)
        got = me.lines.read_line_async.call_args.args[2]
        stream = mock.Mock()
        stream.read_line_finish_utf8.return_value = ('{"kind": "spoil"}', 1)
        got(stream, None)
        me.next.assert_called_once_with()

    def test_the_question_is_asked_even_if_it_cannot_be_written_down(self):
        me = mock.MagicMock()
        me.log.add.side_effect, me.unwritten, me.notes = OSError("disk full"), {}, {}
        me.log.load.return_value = []
        event = {"kind": "spoil", "marks": [[4242, "1"]], "count": 30, "name": "x\udcff", "files": []}
        shield.Shield.ask(me, event)
        actions = dict(me.shell.notifications.post.call_args.kwargs["actions"])
        self.assertEqual(set(actions), {"Show", "End it", "Let it go on"})
        ident = next(iter(me.notes))
        with mock.patch.object(shield.watcher, "send") as send:
            shield.Shield.settle(me, ident, "ended")
        send.assert_called_once_with([[4242, "1"]], shield.signal.SIGKILL)

    def test_a_title_that_keeps_changing_is_written_all_the_same(self):
        me = Fake(ending=False, on=lambda: True, timer=0, pair_timer=0, look=None, look_pairs=None, shell=Fake(settings=Settings({"flow.together": False})))
        with mock.patch.object(flow.GLib, "timeout_add_seconds", side_effect=[7, 8]), mock.patch.object(flow.GLib, "source_remove") as removed:
            flow.Flow.touch(me)
            flow.Flow.touch(me)
        self.assertEqual(me.timer, 7)
        removed.assert_not_called()

    def test_a_timeout_at_the_start_is_tried_again(self):
        me = Fake(wf=mock.Mock(), _event=None, _lost=None, _connect=None)
        me.wf.watch.side_effect = TimeoutError("timed out")
        with mock.patch.object(windows.GLib, "timeout_add_seconds") as later:
            self.assertFalse(windows.Windows._connect(me))
        later.assert_called_once_with(2, None)

    def test_the_bars_are_loaded_only_when_what_they_show_has_changed(self):
        bar = mock.Mock()
        net = {"kind": "wifi", "label": "home", "strength": 90}
        me = Fake(settings=Settings({"focus.schedule": []}), seen="", sign=None, shell=Fake(bars={1: [bar]}, status=Fake(network=lambda: net)))
        me.showing = lambda: focus.Focus.showing(me)
        focus.Focus.look(me)
        focus.Focus.look(me)
        self.assertEqual(bar.load_status.call_count, 1)
        net["strength"] = 20
        focus.Focus.look(me)
        self.assertEqual(bar.load_status.call_count, 2)


@unittest.skipIf(NO, NO)
class Island(unittest.TestCase):
    def test_a_message_behind_a_newer_one_does_not_run_out_unseen(self):
        me = Fake(cards={1: Fake(id=1, urgency=1)}, timers={1: 11}, key=None, opened="", render=lambda: None)
        me.stop = lambda ident: me.timers.pop(ident, None)
        island.Island.add(me, Fake(id=2, urgency=1))
        self.assertEqual((list(me.cards), me.timers), ([1, 2], {}))

    def test_the_displays_are_passed_on_to_the_island(self):
        me = mock.MagicMock()
        me.connected.return_value, me.main_monitor.return_value = [], None
        me.desktops, me.sides, me.bars, me.struts, me.dimmers, me.wide = {}, {}, {}, {}, {}, {}
        me.settings.get.return_value = "all"
        with mock.patch.object(main.ui, "run_async"), mock.patch.object(main.GLib, "timeout_add"):
            kind = next(c for c in vars(main).values() if isinstance(c, type) and "sync_monitors" in vars(c))
            kind.sync_monitors(me)
        me.island.moved.assert_called_once_with()


@unittest.skipIf(NO, NO)
class Closed(unittest.TestCase):
    """What the layer shell does when a display goes: it closes the windows on it."""
    def bare(self, kind, **values):
        w = kind.__new__(kind)
        Gtk.Window.__init__(w)
        for k, v in values.items():
            setattr(w, k, v)
        self.addCleanup(Gtk.Window.destroy, w)
        return w

    def test_windows_that_are_used_again_are_only_hidden(self):
        for kind, values in ((panels.Osd, {"timer": 0}), (notifications.Popups, {"cards": {}, "timers": {}}), (layer.Overlay, {"leaving": 0, "aside": False, "shell": None})):
            self.assertTrue(self.bare(kind, **values).emit("close-request"), kind.__name__)

    def test_the_island_comes_again(self):
        me = mock.MagicMock()
        with mock.patch.object(island.GLib, "timeout_add") as later:
            self.assertTrue(island.Island.taken(me))
        me.ended.assert_called_once_with()
        later.call_args.args[1]()
        me.soon.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
