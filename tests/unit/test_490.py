"""4.9.0: one way of moving, one scale of type, and words that can be read on every ground."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
from ashref.core import config, looks, motion, theme  # noqa: E402

SHEETS = sorted((ROOT / "data/css").glob("*.css")) + sorted((ROOT / "data/css/looks").glob("*.css"))
STEPS = {0.8, 0.86, 0.92, 1, 1.06, 1.12, 1.2, 1.3, 1.5, 1.75, 2, 2.5, 4.4}          # the last is the number of a running clock


class Words(unittest.TestCase):
    def test_words_on_the_whole_of_a_coloured_key(self):
        for accent in config.ACCENTS:
            for scheme in ("dark", "light"):
                t = theme.tokens(scheme, accent)
                for ground in (t["accent"], theme._mix(t["accent"], "#ffffff", theme.GLOSS), t["accent2"]):
                    self.assertGreaterEqual(theme.contrast(ground, t["accent-ink"]), 4.5, (accent, scheme, ground))

    def test_the_small_line_of_a_chosen_row(self):
        for name in looks.LOOKS:
            for scheme in ("dark", "light"):
                v = theme.css_variables(scheme, looks.of(name).accent, look=name)
                self.assertIn("--dim-opacity: 78%", v)
                self.assertIn("--nx-ease-out: cubic-bezier" + motion.EASE_OUT, v)
                self.assertIn("--nx-settle: cubic-bezier" + motion.SETTLE, v)
        self.assertIn("--dim-opacity: 92%", theme.css_variables("dark", high_contrast=True))


class Sheets(unittest.TestCase):
    def test_every_name_that_is_used_exists(self):
        have = set()
        for name in looks.LOOKS:
            for scheme in ("dark", "light"):
                have |= set(re.findall(r"(--nx-[a-z0-9-]+):", theme.css_variables(scheme, look=name)))
        for sheet in SHEETS:
            text = sheet.read_text("utf-8")
            self.assertEqual(set(re.findall(r"var\((--nx-[a-z0-9-]+)\)", text)) - have - set(re.findall(r"(--nx-[a-z0-9-]+):", text)), set(), sheet.name)

    def test_one_scale_of_sizes_and_weights(self):
        for sheet in SHEETS:
            text = sheet.read_text("utf-8")
            self.assertEqual({float(x) for x in re.findall(r"font-size: ([\d.]+)em", text)} - STEPS - {0}, set(), sheet.name)
            self.assertEqual({int(x) for x in re.findall(r"font-weight: (\d+)", text)} - {300, 400, 500, 600, 700, 800}, set(), sheet.name)

    def test_nothing_starts_slowly_and_nothing_moves_all_at_once(self):
        for sheet in SHEETS:
            text = sheet.read_text("utf-8")
            self.assertIsNone(re.search(r"transition:\s*all|ease-in[;, ]", text), sheet.name)


if __name__ == "__main__":
    unittest.main()
