"""5.2.2: a bar that hides itself leaves nothing in sight, whatever a template makes of its size."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
try:
    from ashref.shell import taskbar
except (ImportError, ValueError, OSError):
    taskbar = None


@unittest.skipUnless(taskbar, "needs GTK")
class Hidden(unittest.TestCase):
    def bar(self, room=47, height=53, width=1920, upright=False):
        b = mock.Mock(room=room, upright=upright, position="bottom")
        b.get_height.return_value, b.get_width.return_value = height, width
        b.depth = lambda: taskbar.Taskbar.depth(b)
        return b

    def shown(self, b, at):
        with mock.patch.object(taskbar.Layer, "set_margin") as margin:
            taskbar.Taskbar.place(b, at)
        return margin.call_args[0][2], b.get_child().set_opacity.call_args[0][0]

    def test_it_goes_as_far_as_it_really_reaches(self):
        self.assertEqual(self.bar().depth(), 53)                        # larger than its room
        self.assertEqual(self.bar(height=0).depth(), 47)                # not laid out yet
        self.assertEqual(self.bar(width=60, height=1200, upright=True).depth(), 60)

    def test_the_edge_that_calls_it_back_is_empty(self):
        b = self.bar()
        margin, seen = self.shown(b, b.depth() - taskbar.CALL)
        self.assertEqual((margin, seen), (-51, 0.0))
        self.assertGreaterEqual(taskbar.CALL, 1)                        # but it is there for the pointer

    def test_in_view_it_is_all_there(self):
        self.assertEqual(self.shown(self.bar(), 0), (0, 1.0))
        for at in range(0, 38):
            self.assertEqual(self.shown(self.bar(), at)[1], 1.0)
        fading = [self.shown(self.bar(), at)[1] for at in range(38, 52)]
        self.assertEqual(fading, sorted(fading, reverse=True))


if __name__ == "__main__":
    unittest.main()
