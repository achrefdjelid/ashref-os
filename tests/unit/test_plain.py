"""The first page of the Security Center: what it says, and that it hides nothing."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ashref.core import guardian, plain
from ashref.core.security import ATTENTION, GOOD, INFO, Check

KEYS = ("firewall", "updates", "channel", "encryption", "secure-boot", "lock", "ask", "lockout", "account", "apparmor", "kernel")


def checks(**state):
    return [Check(k, k, state.get(k.replace("-", "_"), GOOD), "said") for k in KEYS]


class Words(unittest.TestCase):
    def test_all_in_place(self):
        f = plain.front(checks(), waiting=[], age=3, backup=100, lock_after=300)
        self.assertEqual((f.state, f.todos, f.hints), (GOOD, [], []))
        self.assertEqual({s for _w, s in f.areas.values()}, {GOOD})
        self.assertIn("5 minutes", f.areas["entry"][0])

    def test_whatever_is_off_is_said(self):
        for k in KEYS:
            f = plain.front(checks(**{k.replace("-", "_"): ATTENTION}), waiting=[], age=3)
            self.assertEqual([t.key for t in f.todos + f.hints], [k], k)
            self.assertNotIn("nothing you have to do", f.text)
        f = plain.front([Check("new", "Something new", ATTENTION, "It is off")])
        self.assertEqual([(t.title, t.go) for t in f.hints], [("Something new", "checks")])

    def test_what_can_be_done_here_comes_first(self):
        f = plain.front(checks(firewall=ATTENTION, encryption=ATTENTION), halted=1, waiting=[{"security": True}, {"security": False}], age=2)
        self.assertEqual([t.go for t in f.todos], ["watch", "firewall-on", "store"])
        self.assertEqual((f.state, f.title), (ATTENTION, "3 things need you"))
        self.assertEqual([f.areas[a][1] for a in ("firewall", "watch", "updates")], [ATTENTION] * 3)
        self.assertEqual(f.areas["updates"][0], "1 repair waits")

    def test_what_is_not_known_is_not_called_good(self):
        f = plain.front(checks(firewall=INFO), waiting=None)
        self.assertEqual((f.areas["firewall"][1], f.areas["updates"][1], f.areas["recovery"][1]), (INFO, INFO, INFO))
        self.assertEqual(plain.front(checks(), waiting=[], age=24 * 30).areas["updates"][1], INFO)
        self.assertEqual(plain.front([]).state, INFO)

    def test_who_uses_the_camera(self):
        self.assertEqual(plain.front(checks(), users=("Brave", "Brave")).areas["privacy"][0], "In use by Brave")
        self.assertEqual(plain.front(checks(), off=("camera",)).areas["privacy"][0], "The camera is switched off")

    def test_an_address_with_a_zone(self):
        got = guardian.parse_listening('udp UNCONN 0 0 [fe80::1:86de]%wlan0:546 [::]:* users:(("NetworkManager",pid=1,fd=2))')
        self.assertEqual((got[0]["address"], got[0]["port"]), ("fe80::1:86de", "546"))


class Menu(unittest.TestCase):
    def test_every_section_can_be_reached(self):
        text = (Path(__file__).resolve().parents[2] / "src/ashref/apps/security.py").read_text()
        ids = set(re.findall(r'^    "(\w+)": \("', text[text.index("SECTIONS = {"):text.index("AREAS = [")], re.M))
        menu = text[text.index("AREAS = ["):text.index("MARK = {")]
        built = text[text.index("self.classes = {"):text.index("self.home = Home(self)")]
        for i in ids:
            self.assertIn(f'"{i}"', menu, i)
            self.assertIn(f'"{i}": ', built, i)
        for old in ("firewall", "permissions", "apparmor", "boot", "kernel", "encryption", "updates", "holes", "watch", "traffic", "privacy", "events", "integrity", "recovery", "audit"):
            self.assertIn(old, ids)


if __name__ == "__main__":
    unittest.main()
