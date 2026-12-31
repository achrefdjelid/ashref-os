"""The island: how its drop moves, and what it shows when several things want to be seen."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
from ashref.core import drop  # noqa: E402


def run(d, seconds, hz=120):
    out = []
    for _ in range(round(seconds * hz)):
        on = d.step(1 / hz)
        out.append((d.w.at, d.h.at, d.y.at, d.thread(), d.seen.at))
        if not on:
            break
    return out


class Moves(unittest.TestCase):
    def test_the_spring_does_not_care_how_often_it_is_asked(self):
        for damping in (0.6, 0.8, 1.0):
            a, b = drop.Spring(0, 0.4, damping), drop.Spring(0, 0.4, damping)
            a.goal = b.goal = 100
            for _ in range(48):
                a.step(1 / 240)
            b.step(0.2)
            self.assertAlmostEqual(a.at, b.at, 6)
            self.assertAlmostEqual(a.speed, b.speed, 4)

    def test_it_falls_opens_and_comes_to_rest(self):
        d = drop.Drop()
        d.show(400, 90, 8)
        way = run(d, 3)
        self.assertEqual((d.state, d.w.at, d.h.at, d.y.at, d.seen.at), ("open", 400, 90, 8, 1.0))
        self.assertLess(len(way) / 120, 1.5)
        self.assertGreater(max(t for *_x, t, _s in way[:20]), 2)             # it hangs on a thread of water first
        self.assertEqual(way[-1][3], 0)                                     # and has let go
        self.assertLess(max(w for w, *_ in way), 400 * 1.08)                 # past the mark, but only a little
        self.assertGreater(max(w for w, *_ in way), 400)
        self.assertGreaterEqual(min(min(w, h) for w, h, *_ in way), 0)

    def test_nothing_leaps(self):
        d = drop.Drop()
        d.show(400, 90, 8)
        way = run(d, 0.3) or []
        d.show(230, 36, 8)                                                   # something else, in the middle of it
        way += run(d, 0.1)
        d.leave()
        way += run(d, 0.05)
        d.show(300, 60, 8)
        way += run(d, 2)
        self.assertLess(max(abs(a[0] - b[0]) for a, b in zip(way, way[1:])), 40)
        self.assertEqual((d.state, d.w.at), ("open", 300))

    def test_it_goes_back_into_the_edge(self):
        d = drop.Drop()
        d.show(400, 90, 8)
        run(d, 3)
        d.leave()
        way = run(d, 3)
        self.assertEqual(d.state, "away")
        self.assertLess(len(way) / 120, 0.8)
        self.assertGreater(max(t for *_x, t, _s in way), 1)

    def test_without_movement_it_is_simply_there(self):
        d = drop.Drop()
        d.show(400, 90, 8)
        d.jump()
        self.assertEqual((d.state, d.w.at, d.y.at, d.seen.at), ("open", 400, 8, 1.0))
        d.leave()
        d.jump()
        self.assertEqual(d.state, "away")


try:
    from ashref.core import activity
    from ashref.shell import island
except (ImportError, ValueError, OSError):
    island = None


@unittest.skipUnless(island, "needs GTK")
class Chooses(unittest.TestCase):
    """What is shown when several things want to be seen."""

    def make(self, cover="", **values):
        i = island.Island.__new__(island.Island)
        have = {"island.on": True, "island.live": True, "island.music": True} | values
        i.settings = mock.Mock(get=have.get)
        i.shell = mock.Mock()
        i.acts, i.cards, i.level, i.brief, i.opened, i.over, i.timers = {}, {}, None, None, "", False, {}
        i.covered, i.soon = (lambda: cover), (lambda: None)
        return i

    def act(self, i, name, rank):
        i.begin(island.Act(name, rank, None, None, None))

    def test_order(self):
        i = self.make()
        self.assertEqual(i.choose(), (None, None))
        self.act(i, "music", 10)
        self.assertEqual(i.choose(), (("small", "music"), None))
        self.act(i, "record", 40)
        self.assertEqual(i.choose(), (("small", "record"), "music"))
        i.opened = "music"
        self.assertEqual(i.choose(), (("large", "music"), None))
        i.brief = ("icon", "Neon Coast", "", "")
        self.assertEqual(i.choose()[0][0], "brief")
        i.cards[7] = mock.Mock(id=7, count=1)
        self.assertEqual(i.choose(), (("note", 7, 1, 1), None))
        i.level = ("icon", 40, None)
        self.assertEqual(i.choose()[0][0], "level")
        i.end("music")
        self.assertEqual(i.opened, "")

    def test_it_makes_room(self):
        i = self.make("window")
        self.act(i, "music", 10)
        self.assertEqual(i.choose()[0][0], "bead")
        i.over = True
        self.assertEqual(i.choose()[0][0], "small")
        i = self.make("full")
        self.act(i, "music", 10)
        self.assertEqual(i.choose(), (None, None))

    def test_switches(self):
        i = self.make(**{"island.live": False})
        self.act(i, "music", 10)
        self.assertEqual(i.choose(), (None, None))
        i.cards[1] = mock.Mock(id=1, count=1)
        self.assertIsNotNone(i.choose()[0])
        i = self.make(**{"island.on": False})
        i.cards[1] = mock.Mock(id=1, count=1)
        self.assertEqual(i.choose(), (None, None))

    def test_what_has_gone_is_not_brought_up_to_date(self):
        i = self.make()
        i.blob, i.window, i.key, i.second, i.mains, i.sides = mock.Mock(), mock.Mock(), None, None, [], []
        i.region, i.show_small, i.show_large = (lambda: None), (lambda _i: (mock.Mock(), 1)), (lambda _i: (mock.Mock(), 1))
        i.refreshers, i.centred, late = i.mains, (lambda w: w), mock.Mock()
        self.act(i, "timer", 30)
        self.act(i, "record", 40)
        i.acts["timer"].sign = lambda: i.refreshers.append(late) or mock.Mock()
        with mock.patch.object(island, "box", mock.Mock()):
            i.render()
            i.render()
            self.assertEqual((i.second, late.call_count), ("timer", 1))
            i.opened = "record"                          # the small one goes, and its ring with it
            i.render()
            i.render()
        self.assertEqual((i.second, i.sides, late.call_count), (None, [], 1))

    def test_only_a_few_messages_wait_but_no_urgent_one_is_lost(self):
        i = self.make()
        i.render = lambda: None
        for n in range(8):
            i.add(mock.Mock(id=n, urgency=2 if n == 0 else 1))
        self.assertEqual(list(i.cards), [0, 5, 6, 7])


@unittest.skipUnless(island, "needs GTK")
class Tells(unittest.TestCase):
    def test_a_program_does_not_flood_the_bus_and_says_the_end_once(self):
        bus = mock.Mock()
        a = activity.Activity("org.example", "Copying", "x", bus)
        a.tell(0.1)
        a.over()
        self.assertEqual(bus.call.call_count, 0)                     # too short for a word
        a = activity.Activity("org.example", "Copying", "x", bus)
        a.begun -= 5
        for _ in range(50):
            a.tell(0.5)
        self.assertEqual(bus.call.call_count, 1)
        self.assertEqual(bus.call.call_args[0][4].unpack(), ("x", "org.example", "Copying", "", 0.5))
        a.last = 0
        a.tell(None)
        self.assertEqual(bus.call.call_args[0][4].unpack()[4], -1.0)
        a.over(), a.over(), a.tell(0.9)
        self.assertEqual(bus.call.call_count, 3)


if __name__ == "__main__":
    unittest.main()
