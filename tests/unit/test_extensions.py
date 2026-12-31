"""Extensions: packages that were changed or are cunning, installing and removing, the container, and what they say."""
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(ROOT / "src"))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from ashref.core import extensions as ext, paths  # noqa: E402
from ashref.core.config import Settings  # noqa: E402

GOOD = {"api": 1, "id": "org.example.one", "name": "One", "version": "1.0", "maker": "Me", "run": "main.py", "provides": ["widget"], "may": []}


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        p = mock.patch.object(paths, "DATA", self.dir / "data")
        p.start()
        self.addCleanup(p.stop)
        self.key = Ed25519PrivateKey.generate()

    def make(self, code="import ashref_sdk\n", key=None, more=None, **manifest):
        d = Path(tempfile.mkdtemp(dir=self.dir))
        (d / "manifest.json").write_text(json.dumps(GOOD | manifest))
        (d / "main.py").write_text(code)
        for name, data in (more or {}).items():
            (d / name).write_bytes(data)
        ext.pack(d, self.dir / "x.ashx", key or self.key)
        return (self.dir / "x.ashx").read_bytes()


class Packages(Temp):
    def rezip(self, data, change):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            files = {i.filename: z.read(i) for i in z.infolist()}
        change(files)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for n, c in files.items():
                z.writestr(n if isinstance(n, zipfile.ZipInfo) else zipfile.ZipInfo(n), c)
        return out.getvalue()

    def refused(self, data, words=""):
        with self.assertRaises(ext.Bad) as e:
            ext.install(data)
        self.assertIn(words, str(e.exception))
        self.assertEqual(ext.installed(), [])
        self.assertFalse(any(ext.home().iterdir()) if ext.home().exists() else False)

    def test_in_and_out(self):
        s = Settings(self.dir / "s.json")
        x = ext.install(self.make(more={"wall.jpg": b"x"}))
        self.assertEqual([(i.id, i.version, i.key) for i in ext.installed()], [("org.example.one", "1.0", x.key)])
        ext.data_of(x.id).mkdir(parents=True)
        s.update({"extensions.on": [x.id, "org.other.two"], "appearance.wallpaper": str(x.folder / "wall.jpg")})
        ext.remove(s, x.id)
        self.assertEqual((ext.installed(), ext.data_of(x.id).exists(), s.get("extensions.on"), "wall.jpg" in s.get("appearance.wallpaper")), ([], False, ["org.other.two"], False))

    def test_changed_on_the_way(self):
        data = self.make()
        self.refused(self.rezip(data, lambda f: f.update({"main.py": b"import os\n"})), "changed after")
        self.refused(self.rezip(data, lambda f: f.update({"extra.py": b""})), "changed after")
        self.refused(self.rezip(data, lambda f: f.pop("SIGNATURE")), "isn't signed")
        self.refused(self.rezip(data, lambda f: f.update({"SIGNATURE": b"[]"})))
        self.refused(b"no zip at all", "damaged")
        self.refused(data[:-40], "damaged")

    def test_names_that_lead_elsewhere(self):
        data = self.make()
        for name in ("../../.bashrc", "/etc/passwd", "a/../../b", ".hidden", "a\\b", "a//b"):
            self.refused(self.rezip(data, lambda f, n=name: f.update({n: b"x"})), "name")
        link = zipfile.ZipInfo("link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.refused(self.rezip(data, lambda f: f.update({link: b"/etc/passwd"})), "name")

    def test_too_large(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("zeros", bytes(ext.LARGEST + 1))
        self.assertLess(len(out.getvalue()), 200000)
        self.refused(out.getvalue(), "large")

    def test_updates_come_from_the_same_maker(self):
        ext.install(self.make())
        self.assertEqual(ext.install(self.make(version="1.10")).version, "1.10")
        with self.assertRaises(ext.Bad):
            ext.install(self.make(version="1.9"))
        with self.assertRaises(ext.Bad):
            ext.install(self.make(version="2.0", key=Ed25519PrivateKey.generate()))
        self.assertEqual([x.version for x in ext.installed()], ["1.10"])

    def test_manifests(self):
        for bad in ({"api": 2}, {"id": "One"}, {"id": "../x.y"}, {"name": ""}, {"name": "a\nb"}, {"version": "new"}, {"provides": []}, {"provides": ["root"]}, {"may": ["everything"]}, {"run": "../x.py"}, {"run": "gone.py"}, {"may": "internet"}):
            with self.assertRaises(ext.Bad, msg=str(bad)):
                self.make(**bad)
        with self.assertRaises(ext.Bad):
            self.make(code="def (:\n")

    def test_themes(self):
        s = Settings(self.dir / "s.json")
        x = ext.install(self.make(provides=["theme"], run="", more={"theme.json": b'{"scheme": "dark", "accent": "rose", "wallpaper": "w.png"}', "w.png": b"p"}))
        ext.wear(s, x)
        self.assertEqual((s.get("appearance.scheme"), s.get("appearance.accent"), s.get("appearance.wallpaper")), ("dark", "rose", str(x.folder / "w.png")))
        for t in (b"{}", b'{"accent": "no"}', b'{"wallpaper": "/etc/passwd"}', b'{"wallpaper": "gone.png"}', b"["):
            with self.assertRaises(ext.Bad, msg=t):
                self.make(provides=["theme"], run="", more={"theme.json": t})


class Saying(unittest.TestCase):
    def test_cards(self):
        c = ext.card({"title": "a" * 100, "value": 5, "progress": 7, "icon": "../../x", "lines": [["a", "b"], "bad", ["a"]], "buttons": [{"id": "x", "title": "Go"}, {"id": "y"}, 5]})
        self.assertEqual((len(c["title"]), c["value"], c["progress"], c["icon"], c["lines"], c["buttons"]), (40, "5", 1.0, "application-x-addon-symbolic", [("a", "b")], [("x", "Go")]))
        for v in (None, [], {}, "x", {"progress": True}):
            self.assertIsNone(ext.card(v))

    def test_results_never_run_a_program(self):
        got = ext.results([{"title": "a", "command": ["rm"]}, {"title": "b", "open": "file:///etc/passwd"}, {"title": "c", "open": "https://e.org"}, {"title": "d", "copy": "x"}, 5, {"copy": "x"}])
        self.assertEqual([r["do"] for r in got], [("open", "https://e.org"), ("copy", "x")])


@unittest.skipUnless(shutil.which("bwrap") and subprocess.run(["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True).returncode == 0, "no containers here")
class Container(Temp):
    """With a real container."""

    def say(self, code, may=(), ask=""):
        x = ext.install(self.make(code=code, may=list(may)))
        ext.data_of(x.id).mkdir(parents=True, exist_ok=True)
        r = subprocess.run(ext.container(x, self.dir / "home"), input=ask, capture_output=True, text=True, timeout=20, preexec_fn=ext.limits)
        return r.stdout, r.stderr

    LOOK = """
import os, socket, json
def can(f):
    try:
        f(); return True
    except Exception:
        return False
print(json.dumps({"home": os.path.exists(%r), "etc": os.path.exists("/etc/passwd"), "run": os.path.exists("/run/user"), "write": can(lambda: open("/extension/x", "w")), "usr": can(lambda: open("/usr/x", "w")), "data": can(lambda: open("/data/x", "w")),
 "net": [n for _i, n in socket.if_nameindex()], "others": len([p for p in os.listdir("/proc") if p.isdigit()]) > 5, "docs": os.path.exists("/files/documents/d.txt"), "docwrite": can(lambda: open("/files/documents/n", "w")), "env": sorted(k for k in os.environ if "DBUS" in k or "WAYLAND" in k)}))
"""

    def test_it_is_shut_in(self):
        said = json.loads(self.say(self.LOOK % str(Path.home()))[0])
        self.assertEqual(said, {"home": False, "etc": False, "run": False, "write": False, "usr": False, "data": True, "net": ["lo"], "others": False, "docs": False, "docwrite": False, "env": []})

    def test_what_was_agreed_to(self):
        docs = self.dir / "home/Documents"
        docs.mkdir(parents=True)
        (docs / "d.txt").write_text("x")
        with mock.patch.object(ext, "folder_of", lambda name, home: docs):
            said = json.loads(self.say(self.LOOK % str(Path.home()), ["read-documents", "internet"])[0])
        self.assertEqual((said["docs"], said["docwrite"], len(said["net"]) > 1, said["home"], said["env"]), (True, False, True, False, []))

    def test_the_example_works(self):
        from ashref.sdk import dev
        with mock.patch.object(dev, "Path", lambda p: self.dir / p):
            folder = dev.new("org.example.sample", 'My "own" one')
        ext.pack(folder, self.dir / "s.ashx", self.key)
        x = ext.install((self.dir / "s.ashx").read_bytes())
        ext.data_of(x.id).mkdir(parents=True)
        ask = '{"do": "press", "id": "more"}\n{"do": "search", "text": "shout hi", "n": 4}\nnonsense\n{"do": "press", "id": "more"}\n'
        r = subprocess.run(ext.container(x), input=ask, capture_output=True, text=True, timeout=20, preexec_fn=ext.limits)
        said = [json.loads(line) for line in r.stdout.splitlines()]
        self.assertEqual(ext.results(next(m for m in said if "results" in m)["results"])[0]["do"], ("copy", "HI"))
        self.assertEqual(next(m for m in said if "results" in m)["n"], 4)
        self.assertEqual((ext.data_of(x.id) / "count.json").read_text(), "2")

    def test_it_can_not_take_all_the_memory(self):
        out, err = self.say("x = bytearray(2 * 2**30)\nprint('had it')\n")
        self.assertEqual(out, "")
        self.assertIn("MemoryError", err)


if __name__ == "__main__":
    unittest.main()
