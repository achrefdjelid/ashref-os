"""Unit tests for what version 2.0 brought: arranging displays, the Store's catalogue, the clock.

python3 -m unittest discover -s tests/unit"""
import datetime as dt
import gzip
import hashlib
import http.server
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import unittest.mock
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(ROOT / "src"))
from ashref.core import catalogue, layout  # noqa: E402


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)


class Displays(unittest.TestCase):
    LEFT, RIGHT = (0, 0, 1920, 1080), (1920, 0, 1280, 1024)

    def test_scale_and_rotation_change_the_size(self):
        self.assertEqual(layout.logical_size(3840, 2160, 2.0), (1920, 1080))
        self.assertEqual(layout.logical_size(1920, 1080, 1.0, "90"), (1080, 1920))

    def test_the_second_display_can_stand_on_any_side(self):
        rects = {"A": self.LEFT, "B": self.RIGHT}
        for side, test in {"left": lambda a, b: b[0] + b[2] == a[0], "right": lambda a, b: a[0] + a[2] == b[0],
                           "above": lambda a, b: b[1] + b[3] == a[1], "below": lambda a, b: a[1] + a[3] == b[1]}.items():
            out = layout.beside(rects, "B", "A", side)
            self.assertTrue(test(out["A"], out["B"]), (side, out))
            self.assertFalse(layout.overlap(out["A"], out["B"]))
            self.assertEqual(min(min(r[0] for r in out.values()), min(r[1] for r in out.values())), 0, "the arrangement starts at 0,0")

    def test_displays_never_overlap_or_drift_apart(self):
        for at in ((300, 200), (-5000, 40), (9000, 9000), (1900, -2000), (0, 0)):
            out = layout.arrange({"A": self.LEFT, "B": (*at, 1280, 1024)}, "A")
            self.assertFalse(layout.overlap(out["A"], out["B"]), at)
            self.assertTrue(layout.touching(out["A"], out["B"]), at)


class Catalogue(Temp):
    def setUp(self):
        super().setUp()
        app = {"id": "x", "summary": "", "text": "", "group": "media", "icon": "a.png", "shots": [], "url": "", "licence": "", "by": "", "words": "", "users": 1, "part": "main"}
        apps = [app | {"pkg": "mpv", "name": "mpv Media Player", "summary": "Play films"}, app | {"pkg": "vlc", "name": "VLC", "summary": "Media player", "words": "vidéo"},
                app | {"pkg": "gimp", "name": "GIMP", "group": "create"}]
        with gzip.open(self.dir / "catalogue.json.gz", "wt") as f:
            json.dump({"apps": apps}, f)
        with zipfile.ZipFile(self.dir / "icons.zip", "w") as z:
            z.writestr("a.png", b"icon")
        self.store = catalogue.Catalogue(self.dir)

    def test_search_puts_the_name_first(self):
        self.assertEqual([a["pkg"] for a in self.store.search("VLC")], ["vlc"])
        self.assertEqual([a["pkg"] for a in self.store.search("media player")], ["mpv", "vlc"])
        self.assertEqual([a["pkg"] for a in self.store.search("video")], ["vlc"])
        self.assertEqual(self.store.search("  "), [])

    def test_missing_files_are_not_fatal(self):
        self.assertEqual(self.store.icon(self.store.by_pkg["vlc"]), b"icon")
        self.assertIsNone(self.store.shot(self.store.by_pkg["vlc"]))
        self.assertEqual(catalogue.Catalogue(self.dir / "nothing").apps, [])

    def test_pictures_that_moved_are_found_again(self):
        base = "https://example.org/media/v/vl/vlc.desktop/"
        pages = {base: '<a href="../">up</a><a href="NEW/">NEW/</a><a href="old.txt">x</a>',
                 base + "NEW/screenshots/": "".join(f'<a href="{n}">x</a>' for n in ("image-1_orig.png", "image-1_624x351.png", "image-1_1248x702.png", "image-2_224x126.png"))}
        with unittest.mock.patch.object(catalogue, "_get", lambda address, timeout=0: pages[address].encode()):
            self.assertEqual(catalogue.present([[base + "OLD/screenshots/image-1_624x351.png"] * 2]),
                             [[base + "NEW/screenshots/image-1_624x351.png", base + "NEW/screenshots/image-1_1248x702.png"], [base + "NEW/screenshots/image-2_224x126.png"] * 2])

    @unittest.skipUnless((ROOT / "data/store/catalogue.json.gz").exists(), "the catalogue is made during the build")
    def test_the_real_catalogue_is_complete(self):
        real = catalogue.Catalogue(ROOT / "data/store")
        self.assertGreater(len(real.apps), 1000)
        for a in real.apps:
            self.assertTrue(a["name"] and a["pkg"] and a["group"] in dict((g, 1) for g, _t, _i in catalogue.GROUPS), a["pkg"])
            self.assertTrue(real.icon(a), a["pkg"])
        self.assertIn("brave-browser", real.by_pkg)


class Clock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from ashref.apps import clock
        except (ImportError, ValueError) as e:
            raise unittest.SkipTest(f"the desktop libraries are not here: {e}")
        cls.clock = clock

    def test_next_time_the_clock_shows_it(self):
        now = dt.datetime(2026, 5, 4, 22, 30)
        self.assertEqual(self.clock.seconds_until(22, 45, now), 900)
        self.assertEqual(self.clock.seconds_until(6, 30, now), 8 * 3600)
        self.assertEqual(self.clock.seconds_until(22, 30, now), 86400)


if __name__ == "__main__":
    unittest.main()
