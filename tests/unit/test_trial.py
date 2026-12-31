"""Trial Run: the program sees the files, and the real ones stay as they are until somebody says so."""
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from ashref.core import trial                                                             # noqa: E402

WORK = """
echo more >> Documents/a.txt; echo new > Documents/new.txt; rm Documents/b.txt; cat Documents/same.txt > /tmp/s; cat /tmp/s > Documents/same.txt
rm -r Old; mkdir Old; echo x > Old/fresh; mkdir -p .config/prog; echo s > .config/prog/set; mkdir Empty; chmod 755 Documents/touched.txt; chmod 644 Documents/touched.txt
ls .ssh > Documents/keys.txt 2>&1; (echo no > /etc/hostname) 2>/dev/null; tail -n +3 /proc/net/dev | wc -l > Documents/nets.txt; ln -s /etc/passwd link; touch /var/tmp/outside
mkdir -p "$HOME/.local/share/ashref"; echo bad > "$HOME/.local/share/ashref/notes"
"""


def able() -> bool:
    if not shutil.which("bwrap"):
        return False
    with tempfile.TemporaryDirectory(dir="/var/tmp") as d:
        for n in "abc":
            os.mkdir(f"{d}/{n}")
        return os.system(f"bwrap --ro-bind / / --overlay-src {d}/a --overlay {d}/b {d}/c {d}/a true 2>/dev/null") == 0 and (os.system(f"chmod -R 700 {d}/c") == 0)


@unittest.skipUnless(able(), "no container with a layer here")
class Real(unittest.TestCase):
    def setUp(self):
        self.top = Path(tempfile.mkdtemp(dir="/var/tmp"))
        self.home, self.bin = self.top / "home", self.top / "bin"
        self.bin.mkdir()
        for name, text in {"Documents/a.txt": "one\n", "Documents/b.txt": "two\n", "Documents/same.txt": "same\n", "Documents/touched.txt": "t\n", "Old/one": "1", "Old/two": "2", ".ssh/id": "secret"}.items():
            p = self.home / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        os.mkdir(self.top / "trials", 0o700)

    def tearDown(self):
        os.system(f"chmod -R u+rwX '{self.top}'")
        shutil.rmtree(self.top)

    def state(self):
        return {str(p.relative_to(self.home)): p.read_text() for p in self.home.rglob("*") if p.is_file() and not p.is_symlink()}

    def go(self, script=WORK, internet=False):
        t = trial.create("Test", ["sh", "-c", script], internet, self.home, self.top / "trials")
        r = trial.Run(t)
        r.start({k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY",)} | {"HOME": str(self.home)})
        self.assertTrue(trial.runs(t))
        self.assertEqual(trial.left_over(self.top / "trials"), [])
        end = time.time() + 20
        while not r.over() and time.time() < end:
            time.sleep(0.05)
        self.assertTrue(r.over(), r.words())
        return t, r

    def trash(self, path):
        (self.bin / path.name).unlink(missing_ok=True) if not (self.bin / path.name).is_dir() else None
        shutil.move(path, self.bin / path.name)

    def test_nothing_real_changes_and_all_is_told(self):
        before = self.state()
        t, r = self.go()
        self.assertEqual(self.state(), before, r.words())
        self.assertFalse(Path("/var/tmp/outside").exists())
        found = {(c.kind, str(c.path.relative_to(self.home))): c for c in trial.changes(t)}
        self.assertEqual(set(found), {("changed", "Documents/a.txt"), ("new", "Documents/new.txt"), ("deleted", "Documents/b.txt"), ("deleted", "Old/one"), ("deleted", "Old/two"), ("new", "Old/fresh"),
                                      ("new", ".config/prog/set"), ("new", "Empty"), ("new", "Documents/keys.txt"), ("new", "Documents/nets.txt"), ("new", "link")})
        self.assertTrue(found["new", ".config/prog/set"].own)
        self.assertEqual((t.layer / "Documents/keys.txt").read_text(), "")                # no key is seen in there
        self.assertEqual((t.layer / "Documents/nets.txt").read_text().strip(), "1")                 # only itself

    def test_keep_and_throw(self):
        t, _r = self.go()
        found = [c for c in trial.changes(t) if not c.own]
        self.assertEqual(trial.keep(t, found, self.trash), [])
        s = self.state()
        self.assertEqual((s["Documents/a.txt"], s["Documents/new.txt"], s["Old/fresh"]), ("one\nmore\n", "new\n", "x\n"))
        self.assertNotIn("Documents/b.txt", s)
        self.assertNotIn("Old/one", s)
        self.assertNotIn(".config/prog/set", s)
        self.assertTrue((self.home / "Empty").is_dir() and (self.home / "link").is_symlink())
        self.assertEqual((self.bin / "a.txt").read_text() + (self.bin / "b.txt").read_text(), "one\ntwo\n")          # the old ones can be brought back
        self.assertEqual([p.name for p in trial.left_over(self.top / "trials") for p in [p.folder]], [t.folder.name])
        trial.throw(t)
        self.assertFalse(t.folder.exists())

    def test_both_stay_when_the_real_one_changed_meanwhile(self):
        t, _r = self.go("echo trial > Documents/a.txt; rm Documents/b.txt; echo n > Documents/n.txt")
        for n, text in (("a.txt", "mine\n"), ("b.txt", "mine\n"), ("n.txt", "mine\n")):
            (self.home / "Documents" / n).write_text(text)
            os.utime(self.home / "Documents" / n, (time.time() + 5,) * 2)
        bad = trial.keep(t, trial.changes(t), self.trash)
        s = self.state()
        self.assertEqual([s[f"Documents/{n}"] for n in ("a.txt", "b.txt", "n.txt", "a (from the trial).txt", "n (from the trial).txt")], ["mine\n"] * 3 + ["trial\n", "n\n"])
        self.assertEqual(len(bad), 1)
        self.assertIn("stays", bad[0])

    def test_no_link_leads_out(self):
        t, _r = self.go("mkdir -p Work; echo x > Work/file")
        other = self.top / "other"
        other.mkdir()
        found = trial.changes(t)
        (self.home / "Work").symlink_to(other)
        self.assertEqual(len(trial.keep(t, found, self.trash)), 1)
        self.assertEqual(list(other.iterdir()), [])

    def test_end(self):
        t = trial.create("Long", ["sh", "-c", "sleep 300 & sleep 300"], False, self.home, self.top / "trials")
        r = trial.Run(t)
        r.start({k: v for k, v in os.environ.items() if k != "WAYLAND_DISPLAY"} | {"HOME": str(self.home)})
        time.sleep(0.5)
        with self.assertRaises(RuntimeError):
            trial.throw(t)
        r.end()
        self.assertFalse(trial.runs(t))
        self.assertEqual(trial.changes(t), [])
        trial.throw(t)

    def test_a_folder_of_others_is_refused(self):
        os.chmod(self.top / "trials", 0o777)
        with self.assertRaises(PermissionError):
            trial.create("Test", ["true"], False, self.home, self.top / "trials")


if __name__ == "__main__":
    unittest.main()
