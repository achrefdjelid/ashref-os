"""5.2.0: the signs at the end of the bar, the sign-in screen in the size of the desktop, a finger instead of the password."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
try:
    from ashref.core import finger, system
    from ashref.core.ui import Gdk, Gsk
    from ashref.greeter import main as greeter
    from ashref.shell import signs
except (ImportError, ValueError):
    signs = None


@unittest.skipUnless(signs, "needs GTK")
class Signs(unittest.TestCase):
    def test_the_battery_is_filled_as_far_as_it_is(self):
        self.assertEqual([signs.filled(p, 100) for p in (0, 20, 27, 60, 100, 130)], [0, 20, 27, 60, 100, 100])
        self.assertGreater(signs.filled(1, 16), 0)
        for p in range(0, 101):
            name = system.battery_icon(p, False)
            self.assertLessEqual(abs(int(re.search(r"\d+", name)[0]) - p), 5, name)
        self.assertEqual((system.battery_icon(60, True), system.battery_icon(100, True)), ("battery-level-60-charging-symbolic", "battery-level-100-charged-symbolic"))

    def test_more_signal_and_more_sound_light_more(self):
        for f in (signs.arcs, signs.waves):
            steps = [f(n) for n in range(101)]
            self.assertEqual(steps, sorted(steps))
            self.assertEqual(steps[0], 0)
        self.assertEqual((signs.arcs(100), signs.waves(100)), (3, 2))

    def test_the_colour_tells_what_matters(self):
        white, black = Gdk.RGBA(1, 1, 1, 1), Gdk.RGBA(0, 0, 0, 1)
        for fg in (white, black):
            self.assertIs(signs.tint(fg, 60, False), fg)
            low, full = signs.tint(fg, 10, False), signs.tint(fg, 10, True)
            self.assertGreater(low.red, low.green)
            self.assertGreater(full.green, full.red)

    def test_every_drawing_can_be_read(self):
        for path in (signs.BLUETOOTH, signs.DOT, *signs.ARCS, signs.SPEAKER, *signs.WAVES, signs.CROSS, signs.WIRED, signs.SLASH, signs.BOLT):
            shape = Gsk.Path.parse(path)
            self.assertIsNotNone(shape, path)
            ok, b = shape.get_bounds()
            self.assertTrue(ok and b.get_x() >= 0 and b.get_y() >= 0 and b.get_x() + b.get_width() <= 16 and b.get_y() + b.get_height() <= 16, path)


@unittest.skipUnless(signs, "needs GTK")
class SignIn(unittest.TestCase):
    def test_it_is_as_large_as_the_desktop(self):
        monitor = mock.Mock(**{"get_connector.return_value": "eDP-1", "get_scale.return_value": 1.0})
        with tempfile.TemporaryDirectory() as d, mock.patch.object(greeter, "LOOK", Path(d) / "look.json"), \
                mock.patch.object(greeter.sizes, "connected", return_value=[("eDP-1", 2880, 1800, (302, 189))]):
            suits = greeter.fineness(monitor)
            for scales, wanted in (({"eDP-1": 1.5}, 1.5), ({"DP-9": 1.5}, suits), ({"eDP-1": 99}, suits), ({"eDP-1": "x"}, suits), (None, suits)):
                greeter.LOOK.write_text(json.dumps({"template": "haven", "accent": "amber", "scales": scales}))
                self.assertEqual(greeter.fineness(monitor), wanted, scales)

    def test_the_service_can_be_started(self):
        from ashref.daemon import ashrefd
        text = (ROOT / "src/ashref/daemon/ashrefd.py").read_text()
        self.assertIn('"ssa{sd}"', (ROOT / "src/ashref/shell/main.py").read_text())
        self.assertIn('<method name="SetLoginLook"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="a{{sd}}" direction="in"/></method>', text)
        self.assertTrue(ashrefd.Service)


@unittest.skipUnless(signs, "needs GTK")
class Finger(unittest.TestCase):
    def test_a_computer_without_a_reader(self):
        with mock.patch.object(system, "call", side_effect=system.SystemProblem("No devices available")):
            self.assertIsNone(finger.reader())
            self.assertEqual(finger.added("/x"), [])

    def test_only_the_one_finger_is_forgotten(self):
        with mock.patch.object(system, "call") as call:
            finger.remove("/x", "left-thumb")
        self.assertEqual([c.args[3] for c in call.call_args_list], ["Claim", "DeleteEnrolledFinger", "Release"])
        self.assertEqual(call.call_args_list[1].args[-1], "left-thumb")

    def test_the_reader_is_given_back_when_removing_fails(self):
        def answer(_n, _p, _i, method, *_a, **_k):
            if method == "DeleteEnrolledFinger":
                raise system.SystemProblem("no")
        with mock.patch.object(system, "call", side_effect=answer) as call, self.assertRaises(system.SystemProblem):
            finger.remove("/x", "left-thumb")
        self.assertEqual(call.call_args.args[3], "Release")

    def adding(self):
        """An Adding whose work runs at once, and what it asked for and said."""
        asked, said, ended = [], [], []
        with mock.patch.object(system, "call", side_effect=lambda _n, _p, _i, m, *a, **k: asked.append(m)), mock.patch.object(finger.Gio, "bus_get_sync"), \
                mock.patch.object(finger, "run_async", side_effect=lambda work, done=None, failed=None: (work(), done and done(None))):
            a = finger.Adding({"path": "/x", "stages": 4}, "left-thumb", lambda *s: said.append(s), ended.append)
            yield a, asked, said, ended

    def test_adding_a_finger(self):
        for a, asked, said, ended in self.adding():
            tell = lambda r, done=False: a.on_status(0, 0, 0, 0, 0, mock.Mock(**{"unpack.return_value": (r, done)}))  # noqa: E731
            for _ in range(2):
                tell("enroll-stage-passed")
            self.assertEqual(said[-1][1:], (0.5, False))
            tell("enroll-retry-scan")
            self.assertEqual(said[-1][1:], (0.5, True))
            tell("enroll-completed", True)
            tell("enroll-failed", True)                       # after the end of adding nothing of it counts any more
            self.assertEqual(ended, [])                       # first the reader has to know the finger
            tried = lambda r, done=False: a.on_try(0, 0, 0, 0, 0, mock.Mock(**{"unpack.return_value": (r, done)}))  # noqa: E731
            tried("verify-no-match", True)
            self.assertTrue(said[-1][2])
            tried("verify-match", True)
            tried("verify-no-match", True)
            self.assertEqual(ended, [None])
            self.assertEqual(asked, ["Claim", "EnrollStart", "EnrollStop", "VerifyStart", "VerifyStop", "VerifyStart", "VerifyStop", "Release"])

    def test_a_finger_the_reader_did_not_keep(self):
        """Some readers say that the finger is added and keep nothing: that is said, instead of "Done"."""
        kept, said, ended = [], [], []

        def answer(_n, _p, _i, method, *_a, **_k):
            kept.append(method)
            if method == "VerifyStart":
                raise system.SystemProblem("NoEnrolledPrints")

        def at_once(work, done=None, failed=None):
            try:
                got = work()
            except system.SystemProblem as e:
                return failed(e)
            return done and done(got)
        with mock.patch.object(system, "call", side_effect=answer), mock.patch.object(finger.Gio, "bus_get_sync"), mock.patch.object(finger, "run_async", side_effect=at_once):
            a = finger.Adding({"path": "/x", "stages": 4}, "left-thumb", lambda *s: said.append(s), ended.append)
            a.on_status(0, 0, 0, 0, 0, mock.Mock(**{"unpack.return_value": ("enroll-completed", True)}))
        self.assertEqual(ended, [finger.NOT_KEPT])
        self.assertEqual(kept[-1], "Release")

    def test_a_new_finger_that_is_never_recognised(self):
        for a, asked, _said, ended in self.adding():
            a.on_status(0, 0, 0, 0, 0, mock.Mock(**{"unpack.return_value": ("enroll-completed", True)}))
            for _ in range(finger.TRIES + 2):
                a.on_try(0, 0, 0, 0, 0, mock.Mock(**{"unpack.return_value": ("verify-no-match", True)}))
            self.assertEqual(len(ended), 1)
            self.assertIn("doesn't recognise", ended[0])
            self.assertEqual(asked[-1], "Release")

    def test_closing_the_window_gives_the_reader_back(self):
        for a, asked, _said, ended in self.adding():
            a.cancel()
            a.cancel()
            self.assertEqual((ended, asked), ([], ["Claim", "EnrollStart", "EnrollStop", "Release"]))

    def test_the_lock_opens_for_one_answer_only(self):
        text = (ROOT / "src/lock/finger.c").read_text()
        self.assertEqual(text.count("F.open();"), 1)
        self.assertRegex(text, r'if\(!strcmp\(result, "verify-match"\)\) \{\s+F\.over = TRUE;\s+let_go\(\);[^}]*F\.open\(\);')
        self.assertIn("G_BUS_TYPE_SYSTEM", text)
        self.assertNotIn("G_BUS_TYPE_SESSION", text)
        self.assertIn("MISSES = 5", text)

    def test_only_the_service_for_fingers_uses_the_newer_library(self):
        packing = (ROOT / "build/02-packages.sh").read_text()
        self.assertIn("LD_LIBRARY_PATH=/usr/lib/ashref/finger", packing)
        self.assertEqual(packing.count("LD_LIBRARY_PATH"), 1)
        self.assertIn('fprintd.service.d/ashref.conf"', packing)
        self.assertIn("systemctl stop fprintd.service", (ROOT / "packaging/desktop.postinst").read_text())
        self.assertRegex((ROOT / "build/finger.sh").read_text(), r"COMMIT=[0-9a-f]{40};")          # the source is one known state, not whatever is there today

    def test_the_password_stays_as_it_was(self):
        """No rule of the system for signing in is touched, and the service comes with the desktop."""
        self.assertFalse([p for p in (ROOT / "packaging").rglob("*") if p.is_file() and b"pam_fprintd" in p.read_bytes()])
        self.assertIn(" fprintd,", (ROOT / "build/02-packages.sh").read_text())
        self.assertIn("fprintd", (ROOT / "build/packages.list").read_text().split())      # the image is built without the network at that point


if __name__ == "__main__":
    unittest.main()
