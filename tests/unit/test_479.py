"""What 4.7.9 changed: graphics that start fast on mains power, icons on whole dots, what is played, and glass that letters can be read on."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from ashref.core import forms, looks, picture, playing, wfconfig  # noqa: E402
from ashref.core.config import Settings  # noqa: E402

FLOOR = ROOT / "packaging/desktop/misc/graphics-floor"


class Floor(unittest.TestCase):
    """The script a udev rule calls, against a /sys of our own."""
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)

    def put(self, path, text):
        f = self.root / "sys/class" / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"{text}\n")
        return f

    def chip(self, vendor="0x8086", top=1450, low=100):
        self.put("drm/card0/device/vendor", vendor)
        self.put("drm/card0/gt_RP0_freq_mhz", top)
        self.put("drm/card0/gt_RPn_freq_mhz", low)
        return self.put("drm/card0/gt_min_freq_mhz", low)

    def supply(self, name, **values):
        for k, v in values.items():
            self.put(f"power_supply/{name}/{k}", v)

    def run_it(self):
        subprocess.run(["sh", str(FLOOR), str(self.root)], check=True, timeout=10)

    def test_half_until_the_battery_is_nearly_empty(self):
        lowest = self.chip()
        self.supply("BAT1", type="Battery")
        self.supply("ADP1", type="Mains", online=1)
        self.run_it()
        self.assertEqual(lowest.read_text().strip(), "700")
        self.supply("ADP1", online=0)
        self.supply("ucsi", type="USB", online=1)         # a laptop with a plug of its own goes by the plug
        for left, clock in ((80, "700"), (21, "700"), (20, "100"), (5, "100"), (22, "700")):
            self.supply("BAT1", capacity=left)
            self.run_it()
            self.assertEqual(lowest.read_text().strip(), clock, left)
        self.supply("BAT1", capacity=9)
        self.supply("ADP1", online=1)
        self.run_it()
        self.assertEqual(lowest.read_text().strip(), "700")

    def test_a_computer_without_a_battery_is_on_mains(self):
        lowest = self.chip(top=1200, low=300)
        self.supply("mouse", type="Battery", scope="Device", capacity=4)
        self.run_it()
        self.assertEqual(lowest.read_text().strip(), "600")

    def test_charging_through_usb_only(self):
        lowest = self.chip()
        self.supply("BAT0", type="Battery")
        self.supply("ucsi", type="USB", online=1)
        self.run_it()
        self.assertEqual(lowest.read_text().strip(), "700")

    def test_other_chips_and_none_are_left_alone(self):
        self.run_it()
        lowest = self.chip(vendor="0x1002")
        self.run_it()
        self.assertEqual(lowest.read_text().strip(), "100")

    def test_the_newer_driver(self):
        self.put("drm/card1/device/vendor", "0x8086")
        at = "drm/card1/device/tile0/gt0/freq0/"
        lowest = self.put(at + "min_freq", 400)
        self.put(at + "rp0_freq", 2050)
        self.put(at + "rpn_freq", 400)
        self.run_it()
        self.assertEqual(lowest.read_text().strip(), "1000")

    def test_it_is_part_of_the_package(self):
        rules, build = (ROOT / "packaging/desktop/misc/60-ashref-power.rules").read_text(), (ROOT / "build/02-packages.sh").read_text()
        self.assertEqual(rules.count("/usr/lib/ashref/graphics-floor"), 2)
        self.assertEqual(build.count("ashref-guard,ashref-fence,graphics-floor,speakers,mend-formats"), 2)       # copied, and made a program


class Machine(unittest.TestCase):
    """The two scripts that put right what the driver and the installer leave wrong."""
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)

    def speakers(self, vendor, model):
        chip = self.root / "sys/class/sound/hwC0D0"
        chip.mkdir(parents=True, exist_ok=True)
        (chip / "vendor_id").write_text(vendor + "\n")
        (chip / "subsystem_id").write_text(model + "\n")
        subprocess.run(["sh", str(FLOOR.with_name("speakers")), str(self.root)], check=True, timeout=10)
        conf = self.root / "etc/modprobe.d/ashref-speakers.conf"
        return conf.read_text() if conf.exists() else ""

    def test_only_the_model_that_needs_it(self):
        self.assertEqual(self.speakers("0x10ec0298", "0x144dc886"), "")          # known to the driver
        self.assertEqual(self.speakers("0x10ec0287", "0x144dc882"), "")
        self.assertIn("\noptions snd-sof-intel-hda-generic hda_model=alc298-samsung-amp-v2-4-amps\n", self.speakers("0x10ec0298", "0x144dc882"))

    def mend(self, text):
        have, conf = self.root / "have", self.root / "locale.conf"
        have.write_text("C\nar_DZ.utf8\nen_GB.utf8\nen_US.utf8\n")
        conf.write_text(text)
        subprocess.run(["sh", str(FLOOR.with_name("mend-formats")), str(conf), str(have)], check=True, timeout=10)
        return conf.read_text()

    def test_formats_that_are_not_there(self):
        self.assertEqual(self.mend("LANG=en_US.UTF-8\nLC_TIME=zu_ZA.UTF-8\nLC_MONETARY=zu_ZA.UTF-8\nLC_PAPER=\"zu_ZA.UTF-8\""), "LANG=en_US.UTF-8\nLC_TIME=en_GB.UTF-8\nLC_PAPER=en_GB.UTF-8\n")

    def test_formats_that_are_there_stay(self):
        text = "LANG=en_US.UTF-8\nLC_TIME=ar_DZ.UTF-8\n"
        self.assertEqual(self.mend(text), text)


class Dots(unittest.TestCase):
    def test_an_icon_moves_to_the_next_whole_dot(self):
        for k in (1.0, 1.25, 1.5, 1.75, 2.0):
            for at in (0.0, 10.3, 17.0, 33.4, 101.77):
                moved = (at + picture.off(at, k)) * k
                self.assertAlmostEqual(moved, round(moved), places=6)
                self.assertLessEqual(abs(picture.off(at, k)) * k, 0.5 + 1e-9)


class Playing(unittest.TestCase):
    def test_the_words_of_a_player(self):
        said = playing.tell({"PlaybackStatus": "Playing", "CanGoNext": True, "CanPause": True,
                             "Metadata": {"xesam:title": " Song ", "xesam:artist": ["A", "B"], "mpris:artUrl": "file:///tmp/a%20b.png"}})
        self.assertEqual((said["title"], said["by"], said["cover"], said["next"], said["previous"], said["play"]), ("Song", "A, B", "/tmp/a b.png", True, False, True))
        self.assertEqual(playing.tell({})["state"], "Stopped")

    def test_no_cover_is_fetched_from_elsewhere(self):
        for url in ("https://example.org/a.png", "http://example.org/a.png", "file://example.org/a.png", "", "data:image/png;base64,AA"):
            self.assertEqual(playing.cover(url), "")

    def test_the_one_that_plays_comes_first(self):
        def one(state, title="x"):
            return {"state": state, "title": title}
        self.assertEqual(playing.choose({"a": one("Paused"), "b": one("Playing"), "c": one("Stopped")}), "b")
        self.assertEqual(playing.choose({"a": one("Paused", "")}), "")
        self.assertEqual(playing.choose({}), "")

    def test_nothing_is_heard_after_stop(self):
        class Bus:
            asked, let = 0, []

            def signal_subscribe(self, *_a):
                self.asked += 1
                return self.asked

            def signal_unsubscribe(self, n):
                self.let.append(n)

            def call(self, *_a):
                self.answer = _a[-1]
        bus, told = Bus(), []
        w = playing.Watcher(lambda: told.append(1), bus)
        w.start()
        w.start()
        self.assertEqual(bus.asked, 2)
        w.stop()
        self.assertEqual((sorted(bus.let), w.hooks), ([1, 2], []))


class Letters(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.s = Settings(Path(t.name) / "s.json")

    def test_the_glass_knows_the_colour_of_the_letters(self):
        real, wfconfig.bends = wfconfig.bends, lambda: True
        self.addCleanup(setattr, wfconfig, "bends", real)
        self.s.set("appearance.effects", "full")
        for template in looks.LOOKS:
            self.s.set("appearance.template", template)
            for scheme, sign in (("light", 1), ("dark", -1)):
                self.s.set("appearance.scheme", scheme)
                line = next(x for x in wfconfig.render(self.s).splitlines() if x.startswith("letters"))
                self.assertGreater(float(line.split("=")[1]) * sign, 0.4, (template, scheme))
        self.assertIn('<option name="letters" type="double">', (ROOT / "src/wayfire/ashref-glass.xml").read_text())

    def test_the_control_center_of_liquid_glass_hangs_free(self):
        self.assertEqual(forms.FORMS["liquid"]["quick"], "float")
        sheet = (ROOT / "data/css/looks/liquid.css").read_text()
        self.assertIn(".pane.afloat > .glass { background: none;", sheet)
        self.assertNotIn("quick-drops", sheet)

    def test_the_list_of_what_was_found_has_no_name_of_a_page(self):
        """The page "Search and clipboard" was empty: the list of results had taken its name in the stack."""
        import re

        from ashref.core.search import PAGES
        text = (ROOT / "src/ashref/settings/main.py").read_text()
        own = re.findall(r'self\.stack\.add_named\(.*, "([a-z]+)"\)', text)
        self.assertEqual(own, ["found"])
        self.assertFalse({p[0] for p in PAGES} & set(own))

    def test_a_panel_with_one_rate_has_no_calm_one(self):
        from ashref.core import rates
        one = {"width": 2880, "height": 1800, "refresh": 120.001, "current": True}
        self.assertFalse(rates.can_calm([{"name": "eDP-1", "enabled": True, "modes": [one]}]))
        self.assertTrue(rates.can_calm([{"name": "eDP-1", "enabled": True, "modes": [one, {**one, "refresh": 60.0, "current": False}]}]))
        self.assertFalse(rates.can_calm([]))


if __name__ == "__main__":
    unittest.main()
