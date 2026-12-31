"""The first moment of a session: the wallpaper is ready before the desktop is. And a drive that takes its time holds nobody up."""
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("ASHREF_SHARE", str(ROOT / "data"))

try:
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
except (ImportError, ValueError):
    GdkPixbuf = None

from ashref.core import dawn, wfconfig  # noqa: E402
from ashref.core.config import Settings  # noqa: E402


@unittest.skipIf(GdkPixbuf is None, "needs GdkPixbuf")
class Dawn(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        for p in (mock.patch.object(dawn.paths, "CACHE", self.dir / "cache"),):
            p.start()
            self.addCleanup(p.stop)

    def picture(self, name="a.png", w=301, h=200, color=0x336699FF, alpha=False):
        p = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, alpha, 8, w, h)
        p.fill(color)
        at = self.dir / name
        p.savev(str(at), "png", [], [])
        return at

    def settings(self, wall):
        s = Settings(self.dir / "s.json")
        s.set("appearance.wallpaper", str(wall))
        return s

    def dots(self):
        head, comment, size, most, rest = dawn.file().read_bytes().split(b"\n", 4)
        w, h = map(int, size.split())
        self.assertEqual((head, most, len(rest)), (b"P6", b"255", w * h * 3))
        self.assertTrue(comment.startswith(b"# "))
        return w, h, rest

    def test_made_once_and_again_for_another_picture(self):
        wall = self.picture()                                # 301 dots: its rows are padded in memory, and must not be in the file
        s = self.settings(wall)
        self.assertTrue(dawn.make(s, [(150, 90)]))
        w, h, rest = self.dots()
        self.assertGreaterEqual(w, 150)
        self.assertGreaterEqual(h, 90)
        self.assertEqual(set(zip(rest[::3], rest[1::3], rest[2::3])), {(0x33, 0x66, 0x99)})
        self.assertEqual(dawn.file().stat().st_mode & 0o777, 0o600)
        self.assertFalse(dawn.make(s, [(150, 90)]))
        self.picture(color=0xFF0000FF)
        os.utime(wall, (1, 1))
        self.assertTrue(dawn.make(s, [(150, 90)]))
        self.assertEqual(self.dots()[2][:3], b"\xff\x00\x00")
        self.assertEqual([p.name for p in dawn.file().parent.iterdir()], ["dawn.ppm"])

    def test_never_larger_than_the_picture(self):
        dawn.make(self.settings(self.picture()), [(2880, 1800)])
        self.assertEqual(self.dots()[:2], (301, 200))

    def test_one_that_can_be_seen_through_lies_on_the_colour(self):
        dawn.make(self.settings(self.picture(color=0x00000000, alpha=True)), [(100, 60)])
        self.assertGreater(sum(self.dots()[2][:3]), 0)

    def test_without_displays_or_with_a_broken_picture(self):
        self.assertFalse(dawn.make(self.settings(self.picture()), []))
        broken = self.dir / "broken.png"
        broken.write_bytes(b"no picture")
        try:
            dawn.make(self.settings(broken), [(100, 60)])
        except Exception:  # noqa: BLE001 - ashref.session.prepare goes on without it
            pass
        self.assertFalse(dawn.file().exists())

    def test_what_stands_on_the_screen_is_kept_for_the_next_start(self):
        s = self.settings(self.picture())
        self.assertEqual((dawn.has_icons(), dawn.compose(s)), (False, 0))
        screen, at = (1920, 1200), (0.0, 6.5, 2.0, 2.0)

        def part(n, **more):
            return {"output": "eDP-1", "screen": screen, "at": at, "dots": (2, 2), "data": bytes([n]) * 16, "name": "icons", "for": "", "sign": dawn.sign(s), "times": [], **more}
        bar = part(2, name="bar", **{"for": "ashref-panel"})
        dawn.keep_parts([bar, part(1), part(3, output="bad name\n"), part(4, dots=(2, 3))])
        self.assertEqual(dawn.parts_file().stat().st_mode & 0o777, 0o600)
        self.assertEqual(dawn.compose(s), 2)
        self.assertTrue(dawn.has_icons())
        f = dawn.icons_file()
        size = b"1920000 1200000 0 6500 2000 2000\n2 2\n255\n"
        self.assertEqual(f.read_bytes(), b"ICONS\neDP-1 " + size + bytes([1]) * 16 + b"\nPIECE\neDP-1 ashref-panel " + size + bytes([2]) * 16 + b"\n")
        self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        # what belongs to another day is replaced by what is always true
        dawn.keep_parts([part(1), bar | {"day": "2001-01-01"}, bar | {"data": bytes([5]) * 16}])
        self.assertEqual(dawn.compose(s), 2)
        self.assertIn(bytes([5]) * 16, f.read_bytes())
        # and under another look nothing of it is shown
        s.set("appearance.scheme", "light" if s.get("appearance.scheme") == "dark" else "dark")
        self.assertEqual((dawn.compose(s), dawn.has_icons()), (0, False))
        dawn.parts_file().write_bytes(b"junk")
        self.assertEqual(dawn.compose(s), 0)

    def test_the_compositor_gets_it_only_if_it_knows_it(self):
        s = self.settings(self.picture())
        with mock.patch.object(wfconfig, "glass_mark", lambda: self.dir / "mark"):
            (self.dir / "mark").write_text("flow frame glass")
            self.assertNotIn("ashref-dawn ", wfconfig.render(s))
            (self.dir / "mark").write_text("dawn flow frame glass")
            text = wfconfig.render(s)
        self.assertIn("plugins = ashref-dawn ", text)
        self.assertIn(f"picture = {dawn.file()}", text)


class SlowDrive(unittest.TestCase):
    """Some sticks take seconds to say how much is free. The desktop goes on, and the words come when they are known."""

    def test_nobody_waits(self):
        try:
            from ashref.shell import drives
        except (ImportError, ValueError) as e:
            self.skipTest(str(e))
        said, asked = [], []

        class Notes:
            def post(self, title, body="", *a, replaces=0, **k):
                said.append((title, body, replaces))
                return replaces or 7

            def amend(self, ident, body):
                said.append((ident, body))
        go = threading.Event()

        def later(work, done, failed):
            asked.append((work, done))
        d = drives.Drives.__new__(drives.Drives)
        d.shell = types.SimpleNamespace(notifications=Notes(), settings=types.SimpleNamespace(get=lambda k: "say"), locked=lambda: False, log=mock.Mock())
        d.notes, d.first = [], {"drive": 5}
        mount = types.SimpleNamespace(get_name=lambda: "STICK", get_root=lambda: go.wait(3))
        with mock.patch.object(drives.ui, "run_async", later), mock.patch.object(drives, "size_of", lambda _r: "1 GB free of 2 GB"):
            t = time.monotonic()
            d.tell("drive", [], [mount], [])
            self.assertLess(time.monotonic() - t, 0.5)
            self.assertEqual(said, [("STICK", "Plugged in", 5)])          # in the place of "Reading what is on it"
            go.set()
            work, done = asked[0]
            done(work())
        self.assertEqual(said[-1], (5, "Plugged in · 1 GB free of 2 GB"))


if __name__ == "__main__":
    unittest.main()
