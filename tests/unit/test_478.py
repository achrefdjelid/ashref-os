"""What 4.7.8 changed: a dock that keeps its size, and icons drawn for the dots they cover."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from ashref.core import looks, picture, sizes, theme, wfconfig  # noqa: E402
from ashref.core.config import Settings  # noqa: E402

PANEL = [("eDP-1", 2880, 1800, (302, 189))]               # 14 inches, 200 % suits it


class Held(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.s = Settings(Path(t.name) / "s.json")

    def at(self, scale):
        self.s.set("display.outputs", {"eDP-1": {"scale": scale}} if scale else {})
        self.s.set("display.size", sizes.plan(PANEL, self.s.get("display.outputs")))
        now = scale or 2.0
        return sizes.bar(self.s, "dock", round(2880 / now), round(1800 / now), sizes.held(self.s, "eDP-1")) * now

    def test_the_dock_covers_as_many_dots_at_every_scale(self):
        usual = self.at(None)
        for scale in (1.0, 1.1, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5):
            self.assertAlmostEqual(self.at(scale), usual, delta=2, msg=scale)

    def test_the_fitting_scale_is_known_when_another_was_chosen_first(self):
        self.assertEqual(sizes.plan(PANEL, {"eDP-1": {"scale": 1.0}}), {"eDP-1": 2.0})

    def test_a_chosen_scale_is_kept(self):
        self.at(1.5)
        self.assertIn("[output:eDP-1]\nscale = 1.5", wfconfig.render(self.s))

    def test_a_display_that_says_nothing_about_itself_is_left_as_it_was(self):
        self.assertEqual(sizes.held(self.s, "HDMI-A-1"), 1.0)
        self.assertEqual(sizes.held(self.s, None), 1.0)
        self.s.set("display.outputs", {"HDMI-A-1": {"scale": 1.5}})
        self.s.set("display.size", sizes.plan([("HDMI-A-1", 3840, 2160, (0, 0))], {}))
        self.assertEqual(sizes.held(self.s, "HDMI-A-1"), 1.0)


class Words(unittest.TestCase):
    def test_small_words_are_easy_to_read_in_every_template(self):
        for look in looks.LOOKS:
            for scheme in ("light", "dark"):
                t = theme.tokens(scheme, look=look)
                self.assertGreaterEqual(theme.contrast(t["dim"], t["window"]), 6.0, (look, scheme))


class Pictures(unittest.TestCase):
    def test_the_drawing_is_found_and_drawn_for_the_dots(self):
        from gi.repository import GdkPixbuf
        with tempfile.TemporaryDirectory() as d:
            for sub in ("48x48/apps", "scalable/apps"):
                (Path(d) / sub).mkdir(parents=True)
            drawing = Path(d) / "scalable/apps/a.svg"
            drawing.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><circle cx="32" cy="32" r="30" fill="red"/></svg>')
            self.assertEqual(picture.original(f"{d}/48x48/apps/a.png"), drawing)
            self.assertEqual(picture.original(f"{d}/48x48/apps/b.png"), Path(f"{d}/48x48/apps/b.png"))
            picture.make(drawing, 83, Path(d) / "out/a.png")
            made = GdkPixbuf.Pixbuf.new_from_file(f"{d}/out/a.png")
            self.assertEqual((made.get_width(), made.get_height()), (83, 83))
            self.assertEqual([p.name for p in (Path(d) / "out").iterdir()], ["a.png"])


if __name__ == "__main__":
    unittest.main()
