"""5.0.0: the window for opening and saving files, downloads that ask, and a password that is always asked for."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
from ashref.apps import picker  # noqa: E402
from ashref.core import config, security  # noqa: E402
from ashref.session import files  # noqa: E402


class Files(unittest.TestCase):
    def test_which_files_suit(self):
        G, M = picker.GLOB, picker.MIME
        for name, kind, rules, good in (("a.PNG", "image/png", [(G, "*.png")], True), ("a.txt", "text/plain", [(M, "image/*")], False), ("a.jpg", "image/jpeg", [(M, "image/*")], True),
                                        ("a.py", "text/x-python", [(M, "text/plain")], True), ("a", "", [(G, "*.*")], True), ("a.txt", "text/plain", [], True), ("a.pdf", "application/pdf", [(G, "*.txt"), (M, "application/pdf")], True)):
            self.assertEqual(picker.suits(name, kind, rules), good, (name, rules))

    def test_where_a_typed_name_leads(self):
        d = Path(tempfile.mkdtemp())
        (d / "sub").mkdir()
        self.assertEqual(picker.target(d, " x.txt "), d / "x.txt")
        self.assertEqual(picker.target(d, "sub/x.txt"), d / "sub/x.txt")
        self.assertEqual(picker.target(d, "/tmp/x"), Path("/tmp/x"))
        self.assertEqual(picker.target(d, "~/x"), Path.home() / "x")
        for bad in ("", "  ", ".", "..", "gone/x.txt", "a" * 300, "a\0b"):
            with self.assertRaises(ValueError, msg=bad):
                picker.target(d, bad)

    def test_the_ending_is_left_when_a_name_is_typed_over(self):
        for name, n in (("plan.pdf", 4), ("a.tar.gz", 1), ("README", 6), (".bashrc", 7), ("v1.2 final.zip", 10)):
            self.assertEqual(picker.stem(name), n, name)

    def test_what_a_program_wishes(self):
        w = picker.wishes("SaveFile", "Save", {"current_name": "../../x.txt", "current_folder": list(b"/tmp\0"), "filters": [("Text", [(0, "*.txt")])], "current_filter": ("All", [(0, "*")])})
        self.assertEqual((w["mode"], w["name"], w["folder"], w["chosen_filter"], [n for n, _r in w["filters"]]), (picker.SAVE, "x.txt", Path("/tmp"), 0, ["All", "Text"]))
        w = picker.wishes("SaveFile", "Save", {"current_file": list(b"/home/a/b.txt\0")})
        self.assertEqual((w["name"], w["folder"]), ("b.txt", Path("/home/a")))
        w = picker.wishes("OpenFile", "Open", {"directory": True, "multiple": True})
        self.assertEqual((w["mode"], w["multiple"]), (picker.FOLDER, False))
        self.assertIsNone(picker.place_of(list(b"relative\0")))

    def test_every_program_gets_it(self):
        d = ROOT / "packaging/desktop"
        self.assertIn("org.freedesktop.impl.portal.FileChooser=ashref\n", (d / "misc/ashref-portals.conf").read_text())
        self.assertIn(f"DBusName={files.NAME}\n", (d / "portal/ashref.portal").read_text())
        self.assertIn(f"Name={files.NAME}\nExec=/usr/bin/ashref-files-portal\n", (d / "portal" / f"{files.NAME}.service").read_text())
        used = [p.name for p in (ROOT / "src/ashref").rglob("*.py") if re.search(r"Gtk\.FileDialog|FileChooser(Dialog|Native)", p.read_text())]
        self.assertEqual(used, [])

    def test_what_answers_the_portal_is_small(self):
        code = "import sys; from ashref.session import files; print([m for m in sys.modules if m.startswith('gi.repository.G') or 'picker' in m])"
        out = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, PYTHONPATH=str(ROOT / "src")), capture_output=True, text=True).stdout
        self.assertNotIn("Gtk", out)
        self.assertNotIn("picker", out)

    def test_browsers_ask_where_a_download_goes(self):
        d = ROOT / "packaging/desktop/portal"
        self.assertIs(json.loads((d / "downloads-chromium.json").read_text())["PromptForDownloadLocation"], True)
        self.assertIs(json.loads((d / "downloads-firefox.json").read_text())["policies"]["PromptForDownloadLocation"], True)
        build = (ROOT / "build/02-packages.sh").read_text()
        self.assertIn("for b in brave chromium opt/chrome opt/edge", build)


class Password(unittest.TestCase):
    def test_the_lock_goes_with_the_screen(self):
        s = config.Settings(Path(tempfile.mkdtemp()) / "settings.json")
        for off, lock in ((900, 900), (300, 300), (0, security.AWAY)):
            s.set("power.screen_off_after", off)
            self.assertEqual(security.locks_after(s), lock)

    def test_no_choice_is_offered(self):
        text = "".join(p.read_text() for p in (ROOT / "src/ashref").rglob("*.py"))
        for gone in ("SetAutomaticLogin", "lock_on_sleep", "power.lock_after"):
            self.assertNotIn(gone, text)
        self.assertIn("#checkBoxDoAutoLogin", (ROOT / "packaging/installer/root/etc/calamares/branding/ashref/stylesheet.qss").read_text())
        self.assertIn("HandleLidSwitchDocked=lock", (ROOT / "packaging/desktop/misc/logind-ashref.conf").read_text())


class Panels(unittest.TestCase):
    def test_the_control_center_does_not_follow_what_is_in_it(self):
        text = (ROOT / "src/ashref/shell/quick.py").read_text()
        self.assertIn("hscrollbar_policy=Gtk.PolicyType.EXTERNAL", text)
        self.assertIn("self.scroll.set_size_request(max(self.wide,", text)


if __name__ == "__main__":
    unittest.main()
