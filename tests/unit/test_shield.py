"""The brake for spoiled documents, permissions for a while, who talks to the network, and programs in unusual places."""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(ROOT / "src"))
from ashref.core import guard, shield, watcher  # noqa: E402
from ashref.core.config import Settings  # noqa: E402

SPOIL = """
import os, sys, time
for r, _, fs in os.walk(sys.argv[1]):
    for f in sorted(fs):
        p = os.path.join(r, f)
        with open(p, "r+b") as h:
            h.write(os.urandom(os.path.getsize(p)))
        time.sleep(0.01)
time.sleep(5)
"""


def ours(pid: int) -> bool:
    while pid > 1:
        if pid == os.getpid():
            return True
        pid = int(watcher.status(pid).get("PPid", "0"))
    return False


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)


class Noise(Temp):
    def spoiled(self, name, data):
        (self.dir / name).write_bytes(data)
        return watcher.spoiled(str(self.dir / name))

    def test_noise_under_a_documents_name(self):
        for name in ("a.pdf", "b.docx", "c.jpg", "d.txt", "e.mp3", "f.pdf.locked", "g.txt.enc"):
            self.assertTrue(self.spoiled(name, os.urandom(9000)), name)
        self.assertTrue(self.spoiled("small.txt", os.urandom(400)))

    def test_what_is_as_it_should_be(self):
        text = ("Un café, un thé. مرحبا بالعالم. " * 200).encode()
        for name, data in (("a.pdf", b"%PDF-1.7" + os.urandom(9000)), ("b.docx", b"PK\x03\x04" + os.urandom(9000)), ("c.txt", text), ("latin.txt", "déjà vu, ça va ".encode("latin-1") * 300), ("e.mp4", b"\0\0\0\x20ftypisom" + os.urandom(9000)),
                           ("empty.txt", b""), ("short.txt", os.urandom(40)), ("vault.gpg", os.urandom(9000)), ("disk.img", os.urandom(9000)), ("noname", os.urandom(9000)), ("a.txt.gz", b"\x1f\x8b" + zlib.compress(os.urandom(9000))),
                           ("wide.csv", ("a;b;c\n" * 900).encode("utf-16"))):
            self.assertFalse(self.spoiled(name, data), name)

    def test_a_link_is_not_followed(self):
        (self.dir / "x").write_bytes(os.urandom(9000))
        (self.dir / "x.txt").symlink_to(self.dir / "x")
        self.assertFalse(watcher.spoiled(str(self.dir / "x.txt")))


class Brake(Temp):
    """With real programs, in a folder of the test. No signal of it may reach a program that the test didn't start."""

    def setUp(self):
        super().setUp()
        self.docs = self.dir / "docs/deeper"
        self.docs.mkdir(parents=True)
        for i in range(120):
            (self.docs / f"d{i}.txt").write_text(f"line {i} of an ordinary document\n" * 300)
        self.events, self.strangers, send = [], [], watcher.send

        def careful(marks, sig):
            self.strangers += [m for m in marks if not ours(m[0])]
            return send([m for m in marks if ours(m[0]) and m[0] != os.getpid()], sig)
        p = mock.patch.object(watcher, "send", careful)
        p.start()
        self.addCleanup(p.stop)

    def follow(self, argv, seconds=4, w=None):
        w = w or watcher.Watcher([str(self.dir)], [], self.events.append)
        p = subprocess.Popen(argv, cwd="/", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        end = time.time() + seconds
        while time.time() < end and not self.events and p.poll() is None:
            time.sleep(0.005)
            w.files()
        time.sleep(0.05)
        w.files()
        self.assertEqual(self.strangers, [])
        return p, w

    def test_it_halts_what_spoils_and_only_that(self):
        p, w = self.follow([sys.executable, "-c", SPOIL, str(self.dir)])
        e, = self.events
        self.assertEqual((e["kind"], [m[0] for m in e["marks"]]), ("spoil", [p.pid]))
        self.assertEqual(watcher.status(p.pid)["State"][0], "T")
        left = sum((self.docs / f"d{i}.txt").read_bytes().startswith(b"line") for i in range(120))
        self.assertGreater(left, 90)
        w.said(f"allow {p.pid}")                          # the person says it is all right: it goes on and isn't halted again
        self.events.clear()
        watcher.send(e["marks"], signal.SIGCONT)
        end = time.time() + 1.6
        while time.time() < end:
            time.sleep(0.01)
            w.files()
        self.assertEqual(self.events, [])

    def test_ordinary_work_goes_on(self):
        for n, argv in enumerate((["cp", "-r", str(self.docs), str(self.dir / "copy")], ["gzip", "-rk", str(self.docs)], ["sh", "-c", f"sed -i s/ordinary/special/ {self.docs}/*.txt"], ["rm", "-r", str(self.docs)])):
            p, _w = self.follow(argv)
            self.assertEqual((p.wait(), self.events), (0, []), argv[0])

    def test_when_it_is_not_certain_nobody_is_halted(self):
        with mock.patch.object(watcher.Suspects, "worst", lambda _s: None):
            p, _w = self.follow([sys.executable, "-c", SPOIL, str(self.dir)])
        self.assertEqual(self.events[0]["marks"], [])
        self.assertNotEqual(watcher.status(p.pid)["State"][0], "T")
        self.assertIn("none was halted", shield.told(self.events[0])[2])

    def test_a_number_that_was_given_away(self):
        p = subprocess.Popen(["sleep", "5"])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        self.assertEqual(watcher.send([[p.pid, "1"], [p.pid, ""]], signal.SIGSTOP), 0)
        self.assertNotEqual(watcher.status(p.pid)["State"][0], "T")

    def test_folders_that_are_made_later(self):
        docs, auto = self.dir / "Documents", self.dir / "conf/autostart"
        auto.parent.mkdir()
        w = watcher.Watcher([str(docs)], [str(auto)], self.events.append)
        for _ in range(2):                                # also when it is thrown away and made again
            docs.mkdir()
            w.files()
            (docs / "a.txt").write_bytes(os.urandom(5000))
            w.files()
            self.assertEqual([os.path.basename(p) for _t, p in w.bad], ["a.txt"])
            shutil.rmtree(docs)
            w.files()
            w.bad.clear()
        auto.mkdir()
        (auto / "x.desktop").write_text("[Desktop Entry]\nExec=x\n")
        w.files()
        self.assertEqual({os.path.basename(e["path"]) for e in self.events}, {"x.desktop"})

    def test_what_starts_by_itself(self):
        auto = self.dir / "autostart"
        auto.mkdir()
        w = watcher.Watcher([], [str(auto), str(self.dir / ".bashrc")], self.events.append)
        (auto / "x.desktop").write_text("[Desktop Entry]\nName=Thing\nExec=thing\n")
        (self.dir / ".bashrc").write_text("thing &\n")
        (self.dir / "other").write_text("")
        w.files()
        self.assertEqual([os.path.basename(e["path"]) for e in self.events], ["x.desktop", ".bashrc"])
        self.assertIn("Thing", shield.told(self.events[0])[1])
        said = shield.says(str(auto / "x.desktop"))
        (auto / "x.desktop").write_text("[Desktop Entry]\nName=Thing\nExec=thing\nComment=new\n")
        self.assertEqual(shield.says(str(auto / "x.desktop")), said)
        (auto / "x.desktop").write_text("[Desktop Entry]\nName=Thing\nExec=thing\nHidden=true\n")
        self.assertEqual(shield.says(str(auto / "x.desktop")), "")


class Keyboards(Temp):
    def add(self, n, bus, key, name):
        d = self.dir / f"input{n}"
        (d / "id").mkdir(parents=True)
        (d / "capabilities").mkdir()
        for f, t in (("id/bustype", bus), ("id/vendor", "046d"), ("id/product", f"c0{n}"), ("capabilities/key", key), ("name", name)):
            (d / f).write_text(t + "\n")

    def test_only_what_can_type(self):
        self.add(10, "0003", "10000 7 ff800000000007ff febeffdff3cfffff fffffffffffffffe", "Keyboard")
        self.add(11, "0003", "70000 0 0 0 0", "Mouse")
        self.add(12, "0011", "402000000 3803078f800d001 feffffdfffefffff fffffffffffffffe", "Built in")
        self.assertEqual(watcher.keyboards(self.dir), {"046d:c010": "Keyboard"})


class Record(Temp):
    def test_a_decision(self):
        log = shield.Log(self.dir / "shield.json")
        p = subprocess.Popen(["sleep", "30"])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        marks = [[p.pid, watcher.begun(p.pid)]]
        watcher.send(marks, signal.SIGSTOP)
        e = log.add("spoil", "halted", marks=marks, state="halted")
        log.add("start", "other")
        log.forget()
        self.assertEqual([x["id"] for x in log.load()], [e["id"]])               # it is still halted, so it stays on the list
        log.settle(e["id"], "allowed")
        time.sleep(0.05)
        self.assertEqual(watcher.status(p.pid)["State"][0], "S")
        self.assertIsNone(log.settle(e["id"], "ended"))                          # decided once
        self.assertIsNone(p.poll())
        self.assertEqual(os.stat(log.file).st_mode & 0o777, 0o600)

    def test_a_damaged_list(self):
        f = self.dir / "shield.json"
        for bad in ("[", "{}", '[1, {"at": 1}]'):
            f.write_text(bad)
            self.assertEqual(shield.Log(f).load(), [])
        f.write_text('[{"id": 1, "at": 5, "title": "t", "marks": [[1, "2"], [-1, "3"], ["x", 1], [77, ""], [77, "9"]]}]')
        self.assertEqual(shield.Log(f).load()[0]["marks"], [[77, "9"]])          # never the first program, never a whole group


class Leases(Temp):
    def setUp(self):
        super().setUp()
        self.settings, self.applied = Settings(self.dir / "s.json"), []
        p = mock.patch.object(guard, "apply", lambda s, i: self.applied.append((i, guard.rules_of(s, i))))
        p.start()
        self.addCleanup(p.stop)

    def test_it_takes_itself_back(self):
        s = self.settings
        s.set("privacy.apps", {"a.desktop": {"microphone": False, "files": "downloads"}, "b.desktop": {"camera": False}})
        shield.lease(s, "a.desktop", "microphone", 15, now=1000)
        shield.lease(s, "a.desktop", "files", 60, now=1000)
        shield.lease(s, "b.desktop", "camera", 15, now=1000)
        self.assertEqual(s.get("privacy.apps"), {})
        self.assertEqual(shield.due(s, now=1800), [])
        s.set("privacy.apps", {"b.desktop": {"camera": False}})                    # switched off by hand meanwhile
        self.assertEqual([x["what"] for x in shield.due(s, now=1901)], ["microphone"])
        self.assertEqual(s.get("privacy.apps"), {"a.desktop": {"microphone": False}, "b.desktop": {"camera": False}})
        self.assertEqual([x["what"] for x in shield.due(s, now=9000)], ["files"])
        self.assertEqual((s.get("privacy.leases"), s.get("privacy.apps")["a.desktop"]), ([], {"microphone": False, "files": "downloads"}))

    def test_nothing_to_give(self):
        with self.assertRaises(ValueError):
            shield.lease(self.settings, "a.desktop", "camera", 15)
        with self.assertRaises(ValueError):
            shield.lease(self.settings, "a.desktop", "everything", 15)


class Reading(unittest.TestCase):
    def test_connections(self):
        text = '''tcp ESTAB 0 0 10.0.0.2:3 1.2.3.4:443 users:(("brave",pid=7,fd=2))
tcp ESTAB 0 0 10.0.0.2:4 1.2.3.4:443 users:(("brave",pid=7,fd=3))
tcp ESTAB 0 0 [::ffff:10.0.0.2]:5 [2a00::1]:443 users:(("brave",pid=7,fd=4))
tcp ESTAB 0 0 127.0.0.1:5 127.0.0.1:631 users:(("cups",pid=8,fd=4))
tcp LISTEN 0 5 *:1716 *:* users:(("kdeconnectd",pid=9,fd=4))
udp ESTAB 0 0 10.0.0.2%wlo1:68 10.0.0.1:67
nonsense'''
        self.assertEqual(shield.parse_network(text), {7: {"name": "brave", "to": {"1.2.3.4": 2, "2a00::1": 1}, "waits": []}, 8: {"name": "cups", "to": {}, "waits": []}, 9: {"name": "kdeconnectd", "to": {}, "waits": ["1716"]}})

    def test_places(self):
        for exe, odd in (("/usr/bin/x", False), ("/home/u/app/x", False), ("/home/u/.local/bin/x", False), ("/tmp/x", True), ("/dev/shm/x (deleted)", True), ("/memfd:x (deleted)", True), ("/home/u/.cache/x", True), ("/usr/bin/x (deleted)", False), ("/home/u/.x", True)):
            self.assertEqual(bool(shield.place(exe, "/home/u")), odd, exe)


if __name__ == "__main__":
    unittest.main()
