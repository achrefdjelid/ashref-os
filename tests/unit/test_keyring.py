"""The store of saved passwords: what its file says, and that it opens by itself once it has no password (tried with the real daemon, on a bus of its own)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
from ashref.core import keyring  # noqa: E402

GO = '''
import sys
sys.path.insert(0, sys.argv[1])
from gi.repository import Gio, GLib
from ashref.core import keyring as k
bus = Gio.bus_get_sync(Gio.BusType.SESSION)
def call(path, iface, method, kind, *v): return bus.call_sync(k.NAME, path, iface, method, GLib.Variant(kind, v), None, 0, 5000, None).unpack()
s = call(k.ROOT, k.SERVICE, "OpenSession", "(sv)", "plain", GLib.Variant("s", ""))[1]
word = lambda w: (s, b"", w.encode(), "text/plain")
if sys.argv[2] == "make":
    c = call(k.ROOT, k.MASTER, "CreateWithMasterPassword", "(a{sv}(oayays))", {k.NAME.replace("secrets", "Secret.Collection.Label"): GLib.Variant("s", "login")}, word("first"))[0]
    call(k.ROOT, k.SERVICE, "SetAlias", "(so)", "default", c)
    call(c, "org.freedesktop.Secret.Collection", "CreateItem", "(a{sv}(oayays)b)", {"org.freedesktop.Secret.Item.Label": GLib.Variant("s", "x"), "org.freedesktop.Secret.Item.Attributes": GLib.Variant("a{ss}", {"k": "v"})}, word("hidden-word"), True)
elif sys.argv[2] == "change":
    try:
        k.change(*(w.strip("-") for w in sys.argv[3:5]))
    except k.Wrong:
        print("wrong")
else:
    _open, shut = call(k.ROOT, k.SERVICE, "SearchItems", "(a{ss})", {"k": "v"})
    got, window = call(k.ROOT, k.SERVICE, "Unlock", "(ao)", shut)
    print("asks" if window != "/" else "opens " + bytes(call((_open + got)[0], "org.freedesktop.Secret.Item", "GetSecret", "(o)", s)[0][2]).decode())
'''


class State(unittest.TestCase):
    def test_what_the_file_says(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            self.assertEqual(keyring.state(d), "")
            (d / "login.keyring").write_bytes(b"GnomeKeyring\n\r\0\n\0\0")
            self.assertEqual(keyring.state(d), "locked")
            (d / "default").write_text("../../mine")
            self.assertEqual(keyring.state(d), "")
            (d / "mine.keyring").write_bytes(b"[keyring]\ndisplay-name=x\n")
            self.assertEqual(keyring.state(d), "open")


@unittest.skipUnless(shutil.which("gnome-keyring-daemon") and shutil.which("dbus-run-session"), "no store of passwords here")
class Real(unittest.TestCase):
    def test_no_window_once_it_has_no_password(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(d + "/run", 0o700); os.makedirs(d + "/share/keyrings", 0o700)
            Path(d, "go.py").write_text(GO)
            env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS")} | {"HOME": d, "XDG_RUNTIME_DIR": d + "/run", "XDG_DATA_HOME": d + "/share"}

            def start(*what):          # every call is a new start of the computer for the store
                line = 'gnome-keyring-daemon --foreground --components=secrets 2>/dev/null & k=$!; sleep .5; "$@"; sleep .1; kill $k'
                return subprocess.run(["dbus-run-session", "--", "sh", "-c", line, "sh", sys.executable, d + "/go.py", str(ROOT / "src"), *what], env=env, capture_output=True, text=True, timeout=30).stdout.strip()
            start("make")
            self.assertEqual(start("look"), "asks")
            self.assertEqual(start("change", "-other", "-"), "wrong")
            self.assertEqual(start("look"), "asks")
            self.assertEqual(start("change", "-first", "-"), "")
            self.assertEqual(keyring.state(Path(d, "share/keyrings")), "open")
            self.assertEqual(start("look"), "opens hidden-word")
            self.assertEqual(start("change", "-", "-second"), "")
            self.assertEqual(start("look"), "asks")
            self.assertEqual(start("change", "-second", "-"), "")
            self.assertEqual(start("look"), "opens hidden-word")


if __name__ == "__main__":
    unittest.main()
