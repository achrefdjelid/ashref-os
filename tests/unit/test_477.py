"""What 4.7.7 changed: computers without 3D, the open NVIDIA driver, a desktop that comes back."""
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from ashref.core import glprobe  # noqa: E402
from ashref.session import prepare  # noqa: E402


class Case(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def card(self, driver: str, render: bool) -> str:
        """A /sys with one card of that driver."""
        sys_dir = Path(tempfile.mkdtemp(dir=self.dir))
        (sys_dir / "drivers" / driver).mkdir(parents=True)
        for name in ("card0", *(["renderD128"] if render else [])):
            (sys_dir / "class/drm" / name / "device").mkdir(parents=True)
            (sys_dir / "class/drm" / name / "device/driver").symlink_to(sys_dir / "drivers" / driver)
        return str(sys_dir)


class Cards(Case):
    def test_drivers(self):
        self.assertEqual(glprobe.drivers(self.card("i915", True)), {"i915"})
        self.assertEqual(glprobe.drivers(str(self.dir)), set())

    def test_a_3d_device_that_cannot_draw(self):
        self.assertTrue(glprobe.hollow(self.card("vmwgfx", True)))
        self.assertTrue(glprobe.hollow(self.card("nouveau", True)))
        self.assertFalse(glprobe.hollow(self.card("simple-framebuffer", False)))
        self.assertFalse(glprobe.hollow(self.card("virtio_gpu", True)))

    def exports(self, renderer: str, hollow: bool, soft: bool, driver: str = "i915") -> list[str]:
        f = self.dir / "soft.so"
        f.touch() if soft else f.unlink(missing_ok=True)
        out = io.StringIO()
        with unittest.mock.patch.object(prepare, "SOFT", f), unittest.mock.patch.object(prepare, "safe_graphics", lambda: False), \
                unittest.mock.patch.object(prepare.paths, "STATE", self.dir), unittest.mock.patch.object(glprobe, "renderer", lambda: renderer), \
                unittest.mock.patch.object(glprobe, "hollow", lambda: hollow), unittest.mock.patch.object(glprobe, "drivers", lambda: {driver}), \
                unittest.mock.patch.object(sys, "argv", ["prepare", "--env-only"]), contextlib.redirect_stdout(out):
            self.assertEqual(prepare.main(), 0)
        return out.getvalue().splitlines()

    def test_the_helper_only_where_it_is_needed(self):
        self.assertIn("LD_PRELOAD", "".join(self.exports("llvmpipe", True, True)))
        for case in (("llvmpipe", False, True), ("llvmpipe", True, False), ("Mesa Intel(R) Iris(R) Xe Graphics", True, True)):
            self.assertNotIn("LD_PRELOAD", "".join(self.exports(*case)))

    def test_a_card_that_failed_is_spared_until_its_driver_changes(self):
        mark = self.dir / "card-failed"
        self.assertEqual(self.exports("NV174", False, True, "nouveau"), [])
        mark.touch()
        self.assertIn("export ASHREF_SAFE_GRAPHICS=1", self.exports("NV174", False, True, "nouveau"))
        self.assertTrue(mark.exists())
        self.assertEqual(self.exports("NVIDIA", False, True, "nvidia"), [])
        self.assertFalse(mark.exists())


class ComesBack(Case):
    """packaging/desktop/bin/ashref-session with stand-ins for the programs it calls."""

    def session(self, codes: list[int], locked: bool = False, log: str = "", up: bool = True) -> tuple[int, int, str]:
        bin_, run, home = self.dir / "bin", self.dir / "run", self.dir / "home"
        for d in (bin_, run, home):
            d.mkdir(exist_ok=True)
        text = (ROOT / "packaging/desktop/bin/ashref-session").read_text()
        text = re.sub(r"(?m)^(\[ -r .*|n=0; while.*|ls /dev/dri.*)$", "", text).replace("/usr/lib/ashref/no-display", str(bin_ / "no-display"))
        (self.dir / "codes").write_text("\n".join(map(str, codes)))
        (self.dir / "count").write_text("")
        programs = {
            "systemd-cat": f"""echo x >> {self.dir}/count; n=$(wc -l < {self.dir}/count); {f': > {run}/ashref-desktop-up;' if up else ''} {f': > {run}/ashref-locked;' if locked else ''}
exit $(sed -n "${{n}}p" {self.dir}/codes)""",
            "systemctl": "exit 0", "python3": "exit 0", "xdg-user-dirs-update": "exit 0", "journalctl": f"echo '{log}'", "no-display": "exit 77"}
        for name, body in programs.items():
            (bin_ / name).write_text("#!/bin/sh\n" + body + "\n")
            (bin_ / name).chmod(0o755)
        p = subprocess.run(["sh", "-c", text], env={"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(home), "XDG_RUNTIME_DIR": str(run)}, capture_output=True, text=True, timeout=20)
        return p.returncode, len((self.dir / "count").read_text().split()), p.stderr

    def test_after_a_crash(self):
        self.assertEqual(self.session([255, 0]), (0, 2, ""))
        self.assertTrue((self.dir / "run/ashref-came-back").exists())
        self.assertFalse((self.dir / "home/.local/state/ashref/card-failed").exists())

    def test_leaving_is_leaving(self):
        self.assertEqual(self.session([0, 0])[:2], (0, 1))

    def test_never_past_a_lock(self):
        self.assertEqual(self.session([255, 0], locked=True)[:2], (255, 1))

    def test_not_for_ever(self):
        self.assertEqual(self.session([255] * 9)[:2], (255, 4))

    def test_that_never_showed_anything_explains(self):
        self.assertEqual(self.session([255, 0], up=False)[:2], (77, 1))

    def test_the_card_is_marked(self):
        self.session([255, 0], log="nouveau: kernel rejected pushbuf: No such device")
        self.assertTrue((self.dir / "home/.local/state/ashref/card-failed").exists())


class Thrifty(unittest.TestCase):
    """core/ui.py thrifty(): what threads read is given back."""

    def test_pictures_of_many_threads_are_given_back(self):
        code = """
import ctypes, re, sys, threading
sys.path.insert(0, sys.argv[1])
if sys.argv[2] == "1":
    src = open(sys.argv[1] + "/ashref/core/ui.py").read()
    exec(re.search(r"def thrifty.*?\\n\\n\\n", src, re.S).group(0)); thrifty()
c = ctypes.CDLL(None); c.malloc.restype = ctypes.c_void_p; c.malloc.argtypes = [ctypes.c_size_t]; c.free.argtypes = [ctypes.c_void_p]
go = threading.Barrier(8)
def read():
    for size in (8 << 20, 24 << 20, 24 << 20):
        p = c.malloc(size); ctypes.memset(p, 1, size); go.wait(); keep = c.malloc(64); c.free(p)
ts = [threading.Thread(target=read) for _ in range(8)]
[t.start() for t in ts]; [t.join() for t in ts]
print(int(re.search(r"VmRSS:\\s+(\\d+)", open("/proc/self/status").read()).group(1)) // 1024)
"""
        held = [int(subprocess.run([sys.executable, "-c", code, str(ROOT / "src"), on], capture_output=True, text=True, check=True, timeout=40).stdout) for on in "01"]
        self.assertLess(held[1], 60, held)


class ThrownAway(unittest.TestCase):
    """core/ui.py scrap() on the parts GTK builds itself."""

    def test_nothing_is_left_and_nothing_complains(self):
        code = """
import weakref, gc, sys
from ashref.core import ui
from ashref.core.ui import Gtk, GLib
if not Gtk.init_check(): sys.exit(77)
w = Gtk.Window(); col = Gtk.Box(); w.set_child(col)
class Row(Gtk.Box): pass
row = Row(); row.b = Gtk.Button(); row.b.connect("clicked", lambda *_: row); row.append(row.b)
for c in (Gtk.Scale(), Gtk.Switch(), Gtk.SearchEntry(), Gtk.ProgressBar(), Gtk.ScrolledWindow(child=Gtk.ListBox()), Gtk.MenuButton(popover=Gtk.Popover(child=Gtk.Label())), row): col.append(c)
seen = weakref.ref(row); del row, c
ui.scrap(w); w.destroy(); del w, col
loop = GLib.MainLoop(); GLib.timeout_add(3600, loop.quit); loop.run(); gc.collect()
sys.exit(0 if seen() is None else 5)
"""
        p = subprocess.run([sys.executable, "-c", code], env=os.environ | {"PYTHONPATH": str(ROOT / "src"), "GSK_RENDERER": "cairo"}, capture_output=True, text=True, timeout=40)
        if p.returncode in (1, 77) and ("No module" in p.stderr or "not available" in p.stderr or "be initialized" in p.stderr or p.returncode == 77):
            self.skipTest("no display or no GTK here")
        self.assertEqual(p.returncode, 0, p.stderr[-600:])
        self.assertNotRegex(p.stderr, "still has children|GTK_IS_RANGE|during dispose")


if __name__ == "__main__":
    unittest.main()
