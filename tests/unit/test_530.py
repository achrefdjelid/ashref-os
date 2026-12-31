"""5.3.0: a renamed file is found at once, and a closed panel gives its memory back."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Fake
from unittest import mock

sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(Path(__file__).resolve().parents[2] / "src"))

try:
    from ashref.core import fileops, places, why
    WHY = ""
except (ImportError, ValueError, OSError) as e:
    WHY = str(e)
try:
    from ashref.shell import layer
    NO_LAYER = ""
except (ImportError, ValueError, OSError) as e:             # needs the layer shell
    NO_LAYER = str(e) or "no layer shell"


@unittest.skipIf(WHY, WHY)
class Renamed(unittest.TestCase):
    def test_the_file_behind_an_old_name(self):
        with tempfile.TemporaryDirectory() as d:
            a, b, c = (Path(d) / n for n in "abc")
            c.write_text("x")
            names = {str(a): b, str(b): c}
            self.assertEqual(fileops.now_called(a, names), c)
            a.write_text("another file with the old name")   # what is there is meant itself
            self.assertEqual(fileops.now_called(a, names), a)
            self.assertEqual(fileops.now_called(Path(d) / "gone", names), Path(d) / "gone")
            a.unlink(), c.unlink()
            names[str(c)] = a                                # there and back again, and then deleted elsewhere: it has to come to an end
            fileops.now_called(a, names)


@unittest.skipIf(NO_LAYER, NO_LAYER)
class Closed(unittest.TestCase):
    def panel(self, **values):
        return Fake(**{"idle": 7, "leaving": 0, "get_visible": lambda: False, "get_realized": lambda: True, "unrealize": mock.Mock()} | values)

    def test_only_a_panel_nobody_sees_is_given_back(self):
        p = self.panel()
        self.assertFalse(layer.Overlay.release(p))
        p.unrealize.assert_called_once_with()
        self.assertEqual(p.idle, 0)
        for state in ({"get_visible": lambda: True}, {"leaving": 3}, {"get_realized": lambda: False}):
            p = self.panel(**state)
            layer.Overlay.release(p)
            p.unrealize.assert_not_called()

    def test_opening_it_puts_an_end_to_the_wait(self):
        p = self.panel()
        with mock.patch.object(layer.GLib, "source_remove") as stop:
            layer.Overlay.awake(p)
            layer.Overlay.awake(p)
        stop.assert_called_once_with(7)


@unittest.skipIf(WHY, WHY)
class Why(unittest.TestCase):
    """The answers of core/why.py, from numbers that are given."""

    def facts(self, **values):
        base = {"seconds": 4.0, "threads": 16, "use": [("Brave", 1.0, 900_000_000), ("Desktop", 0.4, 300_000_000)], "waits": {"cpu": 1.0, "memory": 0.0, "io": 0.5}, "heat": 50.0,
                "memory_free": 0.6, "battery": {"watt": 7.0, "percent": 80, "charging": False}, "screen": 50, "profile": "balanced"}
        return why.Facts(**(base | values))

    def told(self, question, **values):
        return [c.title for c in why.causes(self.facts(**values)) if c.question == question]

    def test_a_quiet_computer_gets_no_invented_reason(self):
        self.assertEqual(why.causes(self.facts()), [])

    def test_a_high_number_alone_is_not_slow(self):
        self.assertEqual(self.told(why.SLOW, use=[("Render", 60.0, 1)]), [])            # busy, and nobody has to wait
        self.assertEqual(self.told(why.SLOW, use=[("Render", 60.0, 1)], waits={"cpu": 40.0}), ["Render keeps the processor busy"])

    def test_memory_drive_and_heat(self):
        self.assertIn("The memory is nearly full", self.told(why.SLOW, memory_free=0.05))
        self.assertIn("Programs wait for the drive", self.told(why.SLOW, waits={"io": 50.0}))
        self.assertIn("The drive is nearly full", self.told(why.SLOW, disk_free=10 ** 9))
        self.assertEqual(self.told(why.HOT, heat=94.0, use=[("Render", 90.0, 1)]), ["Render makes it warm"])
        self.assertEqual(self.told(why.HOT, heat=94.0), ["It is hot, and no program is the reason"])
        self.assertEqual(self.told(why.HOT, heat=None), [])

    def test_the_battery(self):
        self.assertEqual(self.told(why.BATTERY, screen=100), ["The screen is bright"])
        self.assertEqual(self.told(why.BATTERY, screen=100, battery={"watt": 7.0, "percent": 80, "charging": True}), [])
        self.assertEqual(self.told(why.BATTERY, screen=100, battery=None), [])

    def test_names(self):
        self.assertEqual([why.plain(g) for g in ("app-ashref-brave-48593272231.scope", "app-com.spotify.Client-1887.scope", "app-ashref-code\\x2durl-1.scope", "ssh.service")],
                         ["brave", "com.spotify.Client", "code-url", "ssh"])
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "7").mkdir()
            (Path(d) / "7/cmdline").write_text("python3\0-m\0ashref.apps.music\0")
            self.assertEqual(why.called("ashref-app", 7, Path(d)), "Music")
        self.assertEqual((why.called("session-3", 0), why.called("ashref-shell", 0)), ("Desktop", "Desktop"))

    def test_two_looks_and_a_program_that_came_between(self):
        a = why.Look(0.0, {"app-a-1.scope": (1_000_000, 5, 0)}, {"cpu": 0}, 3)
        b = why.Look(2.0, {"app-a-1.scope": (3_000_000, 5, 0), "app-b-2.scope": (9_000_000, 7, 0)}, {"cpu": 500_000}, 3)
        with mock.patch.object(why.os, "cpu_count", return_value=4):
            f = why.compare(a, b)
        self.assertEqual((f.use, f.waits, f.throttled), ([("A", 25.0, 5), ("B", 0.0, 7)], {"cpu": 25.0}, 0))

    def test_what_fell(self):
        lines = ['{"__REALTIME_TIMESTAMP": "2000000", "MESSAGE": "ashref-shell.service: Failed with result \'core-dump\'."}', "broken", '{"MESSAGE": [1]}',
                 '{"__REALTIME_TIMESTAMP": "9000000", "MESSAGE": "app-ashref-brave-1.scope: Failed with result \'oom-kill\'."}', '{"__REALTIME_TIMESTAMP": "1", "MESSAGE": "x.service: Failed with result \'exit-code\'."}']
        self.assertEqual(why.fallen(lines), [(9.0, "Brave", "was ended because the memory was full"), (2.0, "Desktop", "crashed")])


class Icons(unittest.TestCase):
    def test_a_desktop_without_a_free_cell(self):
        """A display that has just come, or is tiny, may be covered by the widgets: every icon still gets a cell of its own."""
        closed = {(x, y) for x in range(9) for y in range(2)}
        got = places.arrange(["a", "b", "c"], {"a": (0, 0)}, (1, 1), closed)
        self.assertEqual(len(set(got.values())), 3)
        self.assertFalse(set(got.values()) & closed)


if __name__ == "__main__":
    unittest.main()
