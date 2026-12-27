"""What a program in a sandbox may see of the desktop, wrong passwords, easy passwords."""
import array
import json
import os
import re
import socket
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from ashref.core import fence, guard, guardian, validate  # noqa: E402

POWERFUL = ("screencopy", "dmabuf_manager", "virtual_keyboard", "virtual_pointer", "data_control", "foreign_toplevel", "layer_shell", "session_lock", "output_manager_v1", "output_power", "gamma",
            "input_method", "input_panel", "zwf_shell", "security_context", "copy_capture", "drm_lease", "idle_notifier", "xwayland_shell")


class Display(threading.Thread):
    """A display that knows just enough of the protocol to be asked for a door."""

    def __init__(self, path, fence_offered=True):
        super().__init__(daemon=True)
        self.offered, self.asked, self.fds = fence_offered, [], []
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(path))
        self.server.listen(1)

    def run(self):
        c, _ = self.server.accept()
        left = b""
        while True:
            data, more, _flags, _a = c.recvmsg(65536, socket.CMSG_SPACE(8))
            if not data:
                return
            for _l, _t, raw in more:
                a = array.array("i")
                a.frombytes(raw[:len(raw) // 4 * 4])
                self.fds += a
            left += data
            while len(left) >= 8:
                target, word = struct.unpack("=II", left[:8])
                if len(left) < word >> 16:
                    break
                body, left = left[8:word >> 16], left[word >> 16:]
                self.asked.append((target, word & 0xffff, body))
                if (target, word & 0xffff) == (fence.DISPLAY, 0):
                    if body == fence._number(fence.SYNC):
                        for i, name in enumerate(["wl_compositor"] + ["wp_security_context_manager_v1"] * self.offered, 7):
                            c.sendall(fence._message(fence.REGISTRY, 0, fence._number(i), fence._text(name), fence._number(1)))
                    c.sendall(fence._message(struct.unpack("=I", body)[0], 0, fence._number(0)))


class Fence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_nothing_powerful_is_allowed_inside(self):
        source = (ROOT / "src/wayfire/fence.cpp").read_text()
        allowed = set(re.findall(r'"(\w+)"', source.partition("ALLOWED = {")[2].partition("};")[0]))
        self.assertIn("xdg_wm_base", allowed)
        self.assertIn("wl_seat", allowed)
        self.assertEqual([a for a in allowed if a != "zxdg_output_manager_v1" and any(p in a for p in POWERFUL)], [])

    def test_the_desktop_loads_it_first(self):
        self.assertIn('plugins = ("ashref-fence ', (ROOT / "src/ashref/core/wfconfig.py").read_text())
        self.assertTrue((ROOT / "src/wayfire/ashref-fence.xml").is_file())

    def test_a_door_is_asked_for_and_handed_over(self):
        d = Display(self.dir / "wayland-1")
        d.start()
        r, w = os.pipe()
        fence.door(self.dir / "wayland-1", self.dir / "door", "org.example.App", r)
        self.assertEqual(len(d.fds), 2)
        codes = [(t, c) for t, c, _b in d.asked]
        self.assertEqual(codes[-6:], [(4, 1), (5, 1), (5, 2), (5, 3), (5, 4), (1, 0)])
        self.assertIn(b"org.example.App\0", b"".join(b for t, c, b in d.asked if (t, c) == (5, 2)))
        self.assertEqual((self.dir / "door").stat().st_mode & 0o777, 0o600)
        os.close(r), os.close(w)

    def test_without_a_fence_there_is_no_door(self):
        Display(self.dir / "wayland-1", fence_offered=False).start()
        with self.assertRaises(fence.Unfenced):
            fence.door(self.dir / "wayland-1", self.dir / "door", "x", 0)
        self.assertFalse((self.dir / "door").exists())
        with self.assertRaises(fence.Unfenced):
            fence.door(self.dir / "nothing", self.dir / "door", "x", 0)

    def test_the_sandbox_never_gets_the_real_display(self):
        script = (ROOT / "packaging/desktop/bin/ashref-sandbox").read_text()
        self.assertNotIn('"$run/$WAYLAND_DISPLAY"', script)
        self.assertIn('exec /usr/lib/ashref/ashref-fence "$name" bwrap', script)
        self.assertIn("ashref-fence", (ROOT / "build/02-packages.sh").read_text())

    def test_the_guard_uses_the_door(self):
        (self.dir / "wayland-1").touch()
        args = guard.container("a.desktop", guard.ALL | {"camera": False}, ["a"], {"WAYLAND_DISPLAY": "wayland-1"}, self.dir, self.dir, self.dir / "bus", self.dir, root=self.dir, screen=self.dir / "door")
        i = args.index(str(self.dir / "wayland-1"))
        self.assertEqual(args[i - 2:i], ["--ro-bind", str(self.dir / "door")])


def entry(text, uid="0", exe="/usr/sbin/greetd", when=1000):
    return json.dumps({"MESSAGE": text, "_UID": uid, "_EXE": exe, "__REALTIME_TIMESTAMP": str(when * 1_000_000)})


FAIL = "pam_unix({}:auth): {}; logname= uid=0 euid=0 tty= ruser= rhost=  user={}"


class Tries(unittest.TestCase):
    def test_only_the_doors_and_only_this_account(self):
        lines = [entry(FAIL.format("greetd", "authentication failure", "sara"), when=5), entry(FAIL.format("gtklock", "authentication failure", "sara"), "1000", "/usr/bin/gtklock", 9),
                 entry(FAIL.format("greetd", "2 more authentication failures", "sara"), when=7), entry(FAIL.format("greetd", "authentication failure", "omar")),
                 entry(FAIL.format("sudo", "authentication failure", "sara")), entry(FAIL.format("gtklock", "authentication failure", "sara"), "1000", "/home/sara/fake"), "no json", "{}"]
        self.assertEqual([(t["time"], t["place"], t["count"]) for t in guardian.parse_tries(lines, "sara")], [(5, "greetd", 1), (7, "greetd", 2), (9, "gtklock", 1)])

    def test_own_slips_are_nothing_to_tell(self):
        t = lambda when, n=1: {"time": when, "place": "gtklock", "count": n}      # noqa: E731
        self.assertIsNone(guardian.strangers([], 1000))
        self.assertIsNone(guardian.strangers([t(980), t(990)], 1000))
        self.assertIn("3 wrong passwords", guardian.strangers([t(980), t(985), t(990)], 1000)[0])
        title, text = guardian.strangers([t(100)], 1000)
        self.assertEqual(title, "A wrong password was typed")
        self.assertIn("lock screen", text)

    def test_the_lock_screen_shows_in_the_security_center(self):
        e = json.loads(entry(FAIL.format("gtklock", "authentication failure", "sara"), "1000", "/usr/bin/gtklock"))
        self.assertEqual(guardian.event(e)["text"], "Wrong password for sara (lock screen)")
        self.assertIsNone(guardian.event(e | {"_EXE": "/tmp/any"}))
        self.assertIsNone(guardian.event(e | {"MESSAGE": "new user: name=evil"}))


class PowerCut(unittest.TestCase):
    def test_the_login_screen_survives_one_after_an_update(self):
        lines = (ROOT / "packaging/desktop.postinst").read_text().splitlines()
        self.assertFalse([l for l in lines if l.startswith("install ") and l.endswith(" /etc/greetd/config.toml")])
        at = next(i for i, l in enumerate(lines) if l.startswith("mv ") and l.endswith("/etc/greetd/config.toml"))
        self.assertTrue(lines[at - 1].startswith("sync /etc/greetd/"))
        self.assertEqual(lines[-1], "sync -f /etc || true")


class Easy(unittest.TestCase):
    def test_well_known_ones_are_refused(self):
        for p in ("password1", "P@ssw0rd!", "azerty123", "12345678", "19901225", "Mohamed2024!", "bismillah123", "sara2026", "passwordpassword"):
            with self.assertRaises(ValueError, msg=p):
                validate.password(p, "sara")

    def test_others_are_not(self):
        for p in ("dzair-foot-7788", "correct horse battery", "aZ9!kk2Lp", "kamel-1987-vert"):
            self.assertEqual(validate.password(p, "sara"), p)


if __name__ == "__main__":
    unittest.main()
