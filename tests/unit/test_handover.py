"""What can go on on the phone."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(ROOT / "src"))
from ashref.core import handover, wfconfig  # noqa: E402


class Look(unittest.TestCase):
    def test_pages(self):
        w = handover.look("https://www.example.org/a?b=c#d")
        self.assertEqual((w["kind"], w["name"], w["where"], w["code"], w["home"]), ("page", "example.org", "https://www.example.org/a?b=c#d", True, False))
        self.assertTrue(handover.look("http://127.0.0.1:8000/")["home"])
        self.assertFalse(handover.look("https://e.org/" + "x" * 1500)["code"])

    def test_only_an_address_is_taken_from_the_clipboard(self):
        for text in ("my secret password", "see https://e.org now", "javascript:alert(1)", "file:///etc/passwd", "https://e.org\nhttps://f.org", ""):
            self.assertEqual(handover.address(text), "", text)
        self.assertEqual(handover.address(" https://e.org/x \n"), "https://e.org/x")

    def test_files(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a b.txt"
            p.write_text("x")
            self.assertEqual((handover.look(p.as_uri())["path"], handover.look(str(p))["kind"], handover.look(d)["kind"]), (p, "file", "folder"))
            p.unlink()
            self.assertEqual(handover.look(str(p))["kind"], "")

    def test_its_keys_are_free(self):
        keys = [b.strip() for _n, binding, _c in wfconfig.KEYS + wfconfig.REPEAT for b in binding.split("|")]
        self.assertEqual(len(keys), len(set(keys)))


if __name__ == "__main__":
    unittest.main()
