"""Profiles go back to exactly what was there."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from ashref.core import profiles                                                          # noqa: E402
from ashref.core.config import SCHEMA, Settings                                           # noqa: E402

ALL = ["power-saver", "balanced", "performance"]


class Profiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s, self.set = Settings(Path(self.tmp.name) / "settings.json"), []
        self.keys = {k for p in profiles.PROFILES.values() for k in p.settings} | {"notifications.dnd"}

    def look(self):
        return {k: self.s.get(k) for k in self.keys}

    def test_there_and_back(self):
        self.s.set("power.suspend_after", 1800)
        for ident, p in profiles.PROFILES.items():
            before = self.look()
            self.set.clear()
            profiles.begin(self.s, ident, "power-saver", ALL, self.set.append)
            self.assertEqual((profiles.now(self.s), self.set), (ident, [p.power]))
            self.assertEqual({k: self.s.get(k) for k in p.settings}, p.settings)
            profiles.end(self.s, p.power, ALL, self.set.append)
            self.assertEqual((self.look(), self.set, profiles.now(self.s)), (before, [p.power, "power-saver"], ""))

    def test_what_the_person_changed_stays(self):
        profiles.begin(self.s, "gaming", "balanced", ALL, self.set.append)
        self.s.set("power.quick", "never")
        self.s.set("notifications.dnd", False)
        profiles.end(self.s, "power-saver", ALL, self.set.append)                  # and the mode, too
        self.assertEqual((self.s.get("power.quick"), self.set), ("never", ["performance"]))

    def test_from_one_to_the_other(self):
        before = self.look()
        profiles.begin(self.s, "gaming", "power-saver", ALL, self.set.append)
        profiles.begin(self.s, "development", "performance", ALL, self.set.append)
        self.assertEqual(self.set, ["performance", "power-saver", "balanced"])
        profiles.end(self.s, "balanced", ALL, self.set.append)
        self.assertEqual((self.look(), self.set[-1]), (before, "power-saver"))

    def test_a_focus_of_the_person_and_no_modes(self):
        self.s.set("notifications.dnd", True)
        profiles.begin(self.s, "gaming", "", [], self.set.append)
        profiles.end(self.s, "", [], self.set.append)
        self.assertEqual((self.s.get("notifications.dnd"), self.set), (True, []))

    def test_only_real_settings_and_no_protection(self):
        for p in profiles.PROFILES.values():
            for k, v in p.settings.items():
                self.assertIn(k, SCHEMA)
                self.assertFalse(k.startswith(("shield.", "privacy.", "security.", "lock.", "appearance.")), k)
                self.s.set(k, v)
                self.assertEqual(self.s.get(k), v)


class SessionOrder(unittest.TestCase):
    def test_nothing_holds_the_session_up_while_it_waits_for_the_desktop(self):
        """The session has begun once every unit it wants has started; services that wait for the session are asked by the desktop as it starts."""
        units = Path(__file__).resolve().parents[2] / "packaging/desktop/systemd-user"
        wanted = " ".join(line[6:] for line in (units / "ashref-session.target").read_text().splitlines() if line.startswith("Wants=")).split()
        self.assertIn("ashref-clipboard.service", wanted)
        for name in wanted:
            if (units / name).exists():
                for line in (units / name).read_text().splitlines():
                    self.assertFalse(line.startswith(("ExecStartPre=", "ExecStartPost=", "ExecCondition=")) and "org.ashrefos" in line, f"{name}: {line}")


if __name__ == "__main__":
    unittest.main()
