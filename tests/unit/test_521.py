"""5.2.1: a finger opens the sign-in screen after a start, with the password the computer's chip has sealed."""
import re
import stat
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
from ashref.core import seal  # noqa: E402
try:
    from ashref.daemon import fingerd
    from ashref.greeter import main as greeter
except (ImportError, ValueError):
    fingerd = greeter = None


class Sealed(unittest.TestCase):
    def setUp(self):
        self.d = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.d / "chip").mkdir()
        self.start("4", "a1"), self.start("7", "b2"), self.start("8", "c3")
        self.shadow("$y$j9T$one$two")
        self.calls, self.works = [], True

        def tool(argv, input=b"", **_k):
            self.calls.append(argv)
            done = types.SimpleNamespace(returncode=0 if self.works else 1, stdout=b"", stderr=b"no")
            done.stdout = b"S" + input[::-1] if argv[1] == "encrypt" else Path(argv[3]).read_bytes()[1:][::-1]
            return done
        self.seal = seal.Seal(self.d / "store", self.d / "chip", self.d / "shadow", tool)

    def start(self, n, value):
        (self.d / "chip" / n).write_text(value + "\n")

    def shadow(self, entry):
        (self.d / "shadow").write_text(f"root:*:1::::::\nanna:{entry}:20000:0:99999:7:::\n")

    def test_it_comes_back_after_the_same_start(self):
        self.assertFalse(self.seal.ready("anna", 1000))
        self.assertTrue(self.seal.keep("anna", 1000, "pässword ☂"))
        self.assertTrue(self.seal.ready("anna", 1000))
        self.assertEqual(self.seal.take("anna", 1000), "pässword ☂")
        self.assertIsNone(self.seal.take("ben", 1000))
        self.assertIsNone(self.seal.take("anna", 1001))

    def test_the_chip_and_this_start_are_part_of_the_seal(self):
        self.seal.keep("anna", 1000, "secret")
        made = self.calls[0]
        self.assertIn("--with-key=host+tpm2", made)
        self.assertIn("--tpm2-pcrs=4+7+8", made)
        self.assertNotIn("secret", " ".join(made))                    # a command line can be read by everybody

    def test_another_start_or_another_password_closes_it(self):
        for change in (lambda: self.start("4", "ff01"), lambda: self.start("8", "0d"), lambda: self.shadow("$y$j9T$one$three"), lambda: self.shadow("!$y$j9T$one$two"),
                       lambda: (self.d / "chip/7").unlink()):
            self.setUp()
            self.seal.keep("anna", 1000, "secret")
            change()
            self.calls.clear()
            self.assertIsNone(self.seal.take("anna", 1000))
            self.assertEqual(self.calls, [])

    def test_nothing_is_kept_without_a_measured_start(self):
        for value in ("0" * 64, "F" * 64):
            self.start("8", value)
            self.assertFalse(self.seal.keep("anna", 1000, "secret"))
            self.assertEqual(self.calls, [])
        self.assertIsNone(seal.measured(self.d / "none"))

    def test_only_root_can_read_it_and_the_password_is_nowhere_open(self):
        self.seal.keep("anna", 1000, "secret")
        self.assertEqual(stat.S_IMODE((self.d / "store").stat().st_mode), 0o700)
        for f in (self.d / "store").iterdir():
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
            self.assertNotIn(b"secret", f.read_bytes())

    def test_a_chip_that_refuses_ends_it_quietly(self):
        self.seal.keep("anna", 1000, "secret")
        self.works = False
        with self.assertLogs("ashref.seal", "WARNING") as said:
            self.assertIsNone(self.seal.take("anna", 1000))
        self.assertNotIn("secret", "".join(said.output))
        self.assertEqual(list((self.d / "store").iterdir()), [])


class Fences(unittest.TestCase):
    def test_only_the_sign_in_screen_may_ask(self):
        rules = (ROOT / "packaging/desktop/dbus/org.ashrefos.Finger1.conf").read_text()
        self.assertRegex(rules, r'context="default"><deny send_destination="org.ashrefos.Finger1"/>')
        self.assertEqual(re.findall(r'<policy user="(\w+)">', rules), ["root", "_greetd"])

    def test_the_service_keeps_nothing_in_swap_or_dumps(self):
        unit = (ROOT / "packaging/desktop/systemd-system/ashref-finger.service").read_text()
        for line in ("LimitCORE=0", "MemorySwapMax=0", "PrivateNetwork=yes", "NoNewPrivileges=yes", "StateDirectoryMode=0700", "DevicePolicy=closed"):
            self.assertIn(line + "\n", unit)

    @unittest.skipUnless(fingerd, "needs GTK")
    def test_no_account_of_the_system_itself(self):
        with self.assertRaises(KeyError):
            fingerd.Service.person("root")


@unittest.skipUnless(greeter, "needs GTK")
class SignIn(unittest.TestCase):
    def screen(self):
        g = mock.Mock(busy=False, listens=True, waits=0)
        g.set_busy = lambda on: setattr(g, "busy", on)
        g.message.has_css_class.return_value = False
        return g

    def test_a_recognised_finger_signs_in(self):
        g = self.screen()
        with mock.patch.object(greeter.GLib, "timeout_add_seconds", return_value=7), mock.patch.object(greeter.GLib, "source_remove") as removed:
            greeter.Greeter.heard(g, "match", "")
            self.assertTrue(g.busy)
            greeter.Greeter.heard(g, "open", "secret")
        g.login.assert_called_once_with("secret")
        removed.assert_called_once_with(7)
        self.assertFalse(g.busy)

    def test_a_password_that_nobody_waits_for_is_not_used(self):
        for busy in (True, False):
            g = self.screen()
            g.busy = busy
            greeter.Greeter.heard(g, "open", "secret")
            g.login.assert_not_called()

    def test_without_the_sealed_password_the_field_is_there_again(self):
        g = self.screen()
        with mock.patch.object(greeter.GLib, "timeout_add_seconds", return_value=7), mock.patch.object(greeter.GLib, "source_remove"):
            greeter.Greeter.heard(g, "match", "")
            greeter.Greeter.heard(g, "off", "")
        self.assertEqual((g.busy, g.listens), (False, False))
        g.login.assert_not_called()


if __name__ == "__main__":
    unittest.main()
