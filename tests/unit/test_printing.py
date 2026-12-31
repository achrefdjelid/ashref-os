import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from ashref.core import printing as P                                                  # noqa: E402

LIST = """HP_LaserJet_M110w_3F2A1C network none ipps://HP%20LaserJet%20M110w%20(3F2A1C)._ipps._tcp.local/
Canon_TS3300_series_USB_ network none ipp://Canon%20TS3300%20series%20(USB)._ipp._tcp.local/
Office permanent ipp://localhost/printers/Office socket://10.0.0.9:9100
"""


class Printers(unittest.TestCase):
    def test_list(self):
        got = P.read(LIST)
        self.assertEqual([(p.title, p.where) for p in got], [("Canon TS3300 series USB", "cable"), ("HP LaserJet M110w 3F2A1C", "network"), ("Office", "here")])
        self.assertEqual(P.read(""), [])
        self.assertEqual(P.read("lpstat: No destinations added.\n"), [])

    def test_waiting(self):
        got = P.read_jobs("Office-12              me             20480   Thu 31 Dec 2026 03:50:11\nHP_One-2-7 me 1024 Thu 31 Dec 2026 03:51:00\n")
        self.assertEqual([(j.ident, j.printer, j.size) for j in got], [("Office-12", "Office", 20480), ("HP_One-2-7", "HP_One-2", 1024)])

    def test_commands(self):
        ran = []

        def run(argv, **more):
            ran.append(argv)
            return subprocess.CompletedProcess(argv, 0, "system default destination: Office\n", "")
        with mock.patch.object(P.subprocess, "run", run):
            self.assertEqual(P.usual(), "Office")
            P.send(Path("/tmp/-a file.pdf"), "Office")
            P.cancel("Office-12")
        self.assertEqual(ran[1:], [["lp", "-d", "Office", "--", "/tmp/-a file.pdf"], ["cancel", "Office-12"]] if isinstance(ran[1], list) else [("lp", "-d", "Office", "--", "/tmp/-a file.pdf"), ("cancel", "Office-12")])

    def test_no_default_and_a_refusal(self):
        with mock.patch.object(P.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(argv, 0, "no system default destination\n", "")):
            self.assertEqual(P.usual(), "")
        with mock.patch.object(P.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(argv, 1, "", "lp: The printer or class does not exist.\n")):
            with self.assertRaisesRegex(RuntimeError, "^The printer or class does not exist"):
                P.send(Path("/x"), "None")

    def test_a_printer_that_went_away(self):
        with mock.patch.object(P.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(argv, 1, "", "lp: No such file or directory\n")):
            with self.assertRaisesRegex(RuntimeError, "doesn't answer"):
                P.send(Path(__file__), "Gone")

    def test_page(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "t.pdf"
            P.page(path, "HP_One")
            self.assertTrue(path.read_bytes().startswith(b"%PDF"))

    def test_waits_for_somebody_to_print(self):
        """Neither service may run from the start: that is the promise of the page and of the memory's figures."""
        script = (ROOT / "packaging/desktop.postinst").read_text()
        self.assertRegex(script, r"systemctl disable cups\.service avahi-daemon\.service avahi-daemon\.socket")
        self.assertIn("systemctl enable cups.socket", script)
        self.assertIn("PreserveJobFiles No", script)                                       # a copy kept for a day keeps cupsd awake for a day
        self.assertIn("s/^WebInterface Yes/WebInterface No/", script)                       # with it cupsd never leaves
        wanted = re.search(r"# --- printers.*\n(.*)\n", (ROOT / "build/packages.list").read_text())[1].split()
        depends = re.search(r'^deps="(.*)"', (ROOT / "build/02-packages.sh").read_text(), re.M)[1].split(", ")
        self.assertFalse(set(wanted) - set(depends))
        self.assertNotIn("cups-browsed", depends)
        self.assertIn("cups", depends)                         # it brings rastertopwg: without it only printers that read PDF print


if __name__ == "__main__":
    unittest.main()
