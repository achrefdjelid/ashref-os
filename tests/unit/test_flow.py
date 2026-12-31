"""Flow: moments, the windows of a space, and the way back (ashref.core.flow)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(ROOT / "src"))
from ashref.core import flow, spaces  # noqa: E402

SCREEN = {"id": 1, "name": "eDP-1", "geometry": {"x": 0, "y": 0, "width": 1920, "height": 1200}, "workarea": {"x": 0, "y": 0, "width": 1920, "height": 1148}, "workspace": {"x": 1, "y": 0, "grid_width": 4, "grid_height": 1}}


def view(ident, app, x=100, title="", **more):
    return {"id": ident, "app-id": app, "title": title, "output-id": 1, "geometry": {"x": x, "y": 50, "width": 800, "height": 600}, "tiled-edges": 0, "minimized": False, "fullscreen": False, "pid": 0} | more


def win(app, *holds, desk=1, **more):
    return {"app": app, "title": "", "holds": list(holds), "desk": desk, "output": "eDP-1", "box": [100, 50, 800, 600], "room": [1920, 1200], "tiled": 0, "hidden": False} | more


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.store = flow.Moments(self.dir / "m.json")

    def apps(self):
        return [[w["app"] for w in m["windows"]] for m in self.store.load()]


class Capture(unittest.TestCase):
    def test_desktop_and_place_are_counted_from_the_desktop_of_the_window(self):
        a, b, c = flow.capture([view(1, "a"), view(2, "b", -1820), view(3, "c", 4000)], [SCREEN], {})           # the second desktop is in front
        self.assertEqual([(w["desk"], w["box"][0]) for w in (a, b, c)], [(2, 100), (1, 100), (4, 160)])
        for w, x in ((a, 100), (b, -1820), (c, 4000)):
            self.assertEqual(flow.place(w, SCREEN), (x, 50, 800, 600))                                       # and back again

    def test_each_window_gets_what_it_holds(self):
        views = [view(1, "org.ashrefos.Files", title="Music"), view(2, "org.ashrefos.Files", title="Documents")]
        out = flow.capture(views, [SCREEN], {"org.ashrefos.Files": [("Documents", ["file:///d"]), ("Music", ["file:///m"])]})
        self.assertEqual([w["holds"] for w in out], [["file:///m"], ["file:///d"]])

    def test_a_private_window_is_not_written_down(self):
        views = [view(1, "org.ashrefos.Browser", title="secret"), view(2, "org.ashrefos.Browser", title="News")]
        self.assertEqual([w["id"] for w in flow.capture(views, [SCREEN], {"org.ashrefos.Browser": [("News", ["https://n.dz"])]})], [2])
        self.assertEqual(flow.capture(views[:1], [SCREEN], {"org.ashrefos.Browser": []}), [])
        self.assertEqual(flow.of_command(["brave", "--incognito", __file__], Path("/")), [])

    def test_the_title_of_another_program_is_never_kept(self):
        self.assertEqual(flow.capture([view(1, "brave-browser", title="My bank")], [SCREEN], {})[0]["title"], "")

    def test_the_vault_and_our_own_window_are_left_out(self):
        self.assertEqual(flow.capture([view(1, "org.ashrefos.Vault"), view(2, "org.ashrefos.Workspace")], [SCREEN], {}), [])

    def test_full_screen_comes_back_as_large(self):
        self.assertEqual(flow.capture([view(1, "a", fullscreen=True)], [SCREEN], {})[0]["tiled"], 15)

    def test_files_of_a_command(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d).resolve()
            (home / ".config").mkdir()
            for f in ("a b.odt", ".config/x"):
                (home / f).write_text("")
            got = flow.of_command(["office", "--writer", str(home / "a b.odt"), str(home / ".config/x"), str(home / "gone"), "/etc/passwd", (home / "a b.odt").as_uri()], home)
            self.assertEqual(got, [(home / "a b.odt").as_uri()] * 2)


class History(Temp):
    def test_the_same_windows_are_one_moment(self):
        self.store.add([win("a")], "s", 1000)
        self.store.add([win("a", box=[7, 7, 500, 500])], "s", 1600)
        m, = self.store.load()
        self.assertEqual((m["at"], m["until"], m["windows"][0]["box"][0]), (1000, 1600, 7))
        self.assertEqual(os.stat(self.store.path).st_mode & 0o777, 0o600)

    def test_what_is_opened_one_after_another_is_one_moment(self):
        for n in range(1, 5):
            self.store.add([win(a) for a in "abcd"[:n]], "s", 1000 + n * 20)
        self.assertEqual(self.apps(), [["a", "b", "c", "d"]])
        self.assertEqual(self.store.load()[0]["at"], 1020)

    def test_closing_everything_keeps_what_there_was(self):
        self.store.add([win("a"), win("b"), win("c")], "s", 1000)               # open for a minute only
        self.store.add([win("a"), win("b")], "s", 1060)
        self.store.add([win("a")], "s", 1080)
        self.store.add([], "s", 1100)
        self.assertEqual(self.apps(), [["a", "b", "c"], []])
        self.store.add([win("a"), win("b"), win("c")], "s", 1150)               # and back at once: as if nothing had been
        self.assertEqual(self.apps(), [["a", "b", "c"]])

    def test_a_long_state_is_kept(self):
        self.store.add([win("a")], "s", 1000)
        self.store.add([win("a"), win("b")], "s", 5000)
        self.assertEqual(self.apps(), [["a"], ["a", "b"]])

    def test_after_a_restart(self):
        self.store.add([win("a")], "one", 1000)
        self.assertIsNone(self.store.before("one"))
        self.assertEqual(self.store.before("two")["windows"][0]["app"], "a")
        self.store.add([], "two", 1010)
        self.assertEqual(self.apps(), [["a"], []])                              # another session never takes away from the one before
        self.assertIsNone(self.store.before("three"))                          # everything had been closed

    def test_old_ones_go_and_times_are_unique(self):
        self.store.add([win("a")], "s", 1000)
        self.store.add([win("b")], "t", 1000)
        self.assertEqual([m["at"] for m in self.store.load()], [1000, 1001])
        self.store.add([win("c")], "u", 1000 + 4 * 86400)
        self.assertEqual(self.apps(), [["c"]])
        for n in range(flow.MOST + 20):
            self.store.add([win(str(n))], str(n), 500000 + n)
        self.assertEqual(len(self.store.load()), flow.MOST)
        self.store.forget(self.store.load()[0]["at"])
        self.assertEqual(len(self.store.load()), flow.MOST - 1)
        self.store.forget()
        self.assertEqual(self.store.load(), [])

    def test_a_damaged_file(self):
        good = win("a")
        for bad in ("{", "7", "null", '[1, {"at": "x"}]'):
            self.store.path.write_text(bad)
            self.assertEqual(self.store.load(), [])
        bad = [good | {"box": [1, 2]}, good | {"room": [0, 0]}, {"app": 3}, None, good | {"desk": "x", "tiled": 99, "holds": [1, "u"]}]
        self.store.path.write_text(json.dumps([{"at": 1, "until": 2, "windows": [good, *bad]}]))
        ok, last = self.store.load()[0]["windows"]
        self.assertEqual((ok, last["desk"], last["tiled"], last["holds"]), (good, 1, 0, ["u"]))


class Back(Temp):
    def steps(self, then, now):
        return [(s["window"]["app"], s["view"], s["open"]) for s in flow.plan(then, [w | {"id": n + 10} for n, w in enumerate(now)])]

    def test_what_is_there_is_used_and_the_rest_is_started(self):
        self.assertEqual(self.steps([win("a"), win("b", "file:///x")], [win("A")]), [("a", 10, []), ("b", None, ["file:///x"])])

    def test_two_windows_of_one_program(self):
        self.assertEqual(self.steps([win("a", desk=1), win("a", desk=2)], [win("a", desk=2)]), [("a", None, []), ("a", 10, [])])

    def test_a_folder_gets_a_window_of_its_own_and_a_page_a_tab(self):
        f, b = "org.ashrefos.Files", "org.ashrefos.Browser"
        self.assertEqual(self.steps([win(f, "file:///one")], [win(f, "file:///two")]), [(f, None, ["file:///one"])])
        self.assertEqual(self.steps([win(b, "https://a.dz", "https://b.dz")], [win(b, "https://b.dz", "https://c.dz")]), [(b, 10, ["https://a.dz"])])

    def test_a_smaller_display(self):
        small = SCREEN | {"geometry": {"x": 0, "y": 0, "width": 1280, "height": 800}, "workarea": {"x": 0, "y": 40, "width": 1280, "height": 760}, "workspace": {"x": 0, "y": 0, "grid_width": 2, "grid_height": 1}}
        self.assertEqual(flow.place(win("a", box=[1100, 500, 800, 900], desk=4), small), (1280 + 480, 40, 800, 760))
        self.assertEqual(flow.place(win("a", box=[960, 0, 960, 1200], tiled=11), small), (640, 40, 640, 760))

    def test_the_windows_of_a_space(self):
        path = self.dir / "w.json"
        flow.keep_windows("one", [win("a")], path)
        flow.keep_windows("two", [win("b")], path)
        flow.keep_windows("one", [], path)
        self.assertEqual({k: [w["app"] for w in v] for k, v in flow.read_windows(path).items()}, {"two": ["b"]})
        path.write_text("[")
        self.assertEqual(flow.read_windows(path), {})

    def test_an_older_space_comes_back_as_it_was_left(self):
        self.assertTrue(spaces._clean({"id": "abcd", "name": "Old"}).keep)
        self.assertFalse(spaces._clean({"id": "abcd", "keep": False}).keep)


if __name__ == "__main__":
    unittest.main()
