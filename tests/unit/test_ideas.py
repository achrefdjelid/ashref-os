"""The battery receipt, where files came from, files that belong together, the right moment and the curtain."""
import datetime as dt
import json
import os
import random
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from ashref.core import origin, receipt, sensors, together                                # noqa: E402


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path.home() / ".cache" if (Path.home() / ".cache").is_dir() else None)
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()


class Receipt(Folder):
    def test_the_bill_finds_what_was_put_in(self):
        """A computer that takes 6 W at rest and 8 W for each busy thread: the estimate must come near that."""
        f, rnd, true = self.dir / "r.json", random.Random(1), {"Browser": 0.0, "Game": 0.0}
        for _ in range(60):
            a, b = rnd.uniform(0, 0.6) * 60, rnd.choice((0, 0, 1.5)) * 60
            true["Browser"] += a * 8
            true["Game"] += b * 8
            receipt.add(60, 6 + 8 * (a + b) / 60 + rnd.gauss(0, 0.4), {"Browser": a, "Game": b}, dt.date(2026, 12, 31), f)
        data = receipt.read(f)
        day = data["days"]["2026-12-31"]
        items, rest = receipt.bill(day, data["points"])
        self.assertAlmostEqual(day["minutes"], 60, places=1)
        self.assertAlmostEqual(sum(i.minutes for i in items) + rest, 60, places=1)
        for i in items:
            self.assertAlmostEqual(i.minutes, true[i.name] / day["joule"] * 60, delta=2.0)
        self.assertEqual(os.stat(f).st_mode & 0o777, 0o600)

    def test_it_says_nothing_when_it_can_not_know(self):
        self.assertIsNone(receipt.line([[0.2, 7.0]] * 5))
        self.assertIsNone(receipt.line([[0.2, 7.0 + i / 10] for i in range(50)]))                       # always the same work
        self.assertIsNone(receipt.line([[i / 20, 9 - i / 20] for i in range(50)]))                      # more work, less power: that is something else
        self.assertIsNone(receipt.bill({"minutes": 0, "joule": 0, "apps": {}}, [[i / 20, 5 + i / 20] for i in range(50)]))

    def test_meter(self):
        f = self.dir / "r.json"
        m, b = receipt.Meter(f), {"watt": 8.0, "charging": False}
        look = lambda s: {"app-ashref-x-1.scope": (int(s * 1e6), 0, 1)}                                 # noqa: E731
        self.assertFalse(m.tick(0, b, look(5), lambda g, p: "X"))
        self.assertTrue(m.tick(60, b, look(35), lambda g, p: "X"))
        self.assertFalse(m.tick(120, b | {"charging": True}, look(60), lambda g, p: "X"))
        self.assertFalse(m.tick(180, b, look(90), lambda g, p: "X"))                                     # begins anew
        self.assertFalse(m.tick(9000, b, look(95), lambda g, p: "X"))                                    # it slept
        self.assertTrue(m.tick(9060, b, look(95), lambda g, p: "X"))
        day = next(iter(receipt.read(f)["days"].values()))
        self.assertEqual((day["minutes"], day["apps"], day["joule"]), (2.0, {"X": 30.0}, 960.0))

    def test_damaged_and_old(self):
        f = self.dir / "r.json"
        for text in ("", "[]", '{"days": 1}', '{"days": {"x": {}}, "points": []}', '{"days": {"2026-01-01": {"minutes": true, "joule": 1, "apps": {}}}, "points": [[1]]}'):
            f.write_text(text)
            self.assertEqual(receipt.read(f), {"days": {}, "points": []})
        for d in range(1, 31):
            receipt.add(60, 5, {}, dt.date(2026, 11, d), f)
        self.assertEqual(len(receipt.read(f)["days"]), receipt.KEEP)


class Origin(Folder):
    def test_clean(self):
        self.assertEqual(origin.clean("https://me:pw@example.org:8080/a/b.zip?token=secret#x"), "https://example.org:8080/a/b.zip")
        for bad in ("file:///etc/passwd", "data:text/plain,x", "blob:https://x/1", "", "http://[", "javascript:1"):
            self.assertEqual(origin.clean(bad), "")

    def test_write_read_forget(self):
        f = self.dir / "a.pdf"
        f.write_text("x")
        self.assertIsNone(origin.read(f))
        self.assertTrue(origin.new_file(f))
        if not origin.write(f, "https://cdn.example.org/a.pdf?sig=1", "https://example.org/page", "Browser", "Thesis", 1798722000):
            self.skipTest("no attributes on this drive")
        o = origin.read(f)
        self.assertEqual((o["url"], o["page"], o["app"], o["space"]), ("https://cdn.example.org/a.pdf", "https://example.org/page", "Browser", "Thesis"))
        self.assertTrue(origin.words(o).startswith("example.org, ") and origin.words(o).endswith("with Browser, in the space Thesis"), origin.words(o))
        self.assertFalse(origin.new_file(f))
        f.rename(self.dir / "b.pdf")
        self.assertEqual(origin.read(self.dir / "b.pdf"), o)
        origin.forget(self.dir / "b.pdf")
        self.assertIsNone(origin.read(self.dir / "b.pdf"))

    def test_not_finished(self):
        for n in ("a.crdownload", "b.PART", ".hidden", "empty"):
            (self.dir / n).write_text("" if n == "empty" else "x")
            self.assertFalse(origin.new_file(self.dir / n), n)


class Pairs(Folder):
    def setUp(self):
        super().setUp()
        self.t = together.Together(self.dir / "t.json")
        files = [self.dir / n for n in ("a.odt", "b b.ods", "c.txt")]
        for p in files:
            p.write_text("x")
        self.a, self.b, self.c = (p.as_uri() for p in files)
        self.files, self.settings, self.day = "app:org.ashrefos.Files", "app:org.ashrefos.Settings", "app:all.day"
        self.window = 0

    def see(self, open_, session="s", now=0.0):
        """`open_`: names; each gets a window of its own that stays the same while it is open."""
        at = self.at = {n: i for n, i in getattr(self, "at", {}).items() if n in open_}
        for n in open_:
            if n not in at:
                self.window += 1
                at[n] = str(self.window)
        return self.t.see(dict(at), session, now)

    def times(self, n, one, other, start=0):
        for i in range(n):
            self.see([one], now=start + i * 1000)
            self.assertEqual(self.see([one, other], now=start + i * 1000 + 5), {})
            self.see([], now=start + i * 1000 + 60)

    def test_on_until_somebody_turns_it_off(self):
        from ashref.core.config import SCHEMA
        self.assertIs(SCHEMA["flow.together"].default, True)
        self.assertIs(SCHEMA["flow.moments"].default, True)
        self.assertIs(SCHEMA["flow.landing"].default, True)

    def test_after_three_times(self):
        for one, other in ((self.a, self.b), (self.files, self.settings), (self.files, self.a)):
            with self.subTest(one=one):
                self.t.forget()
                self.times(2, one, other)
                self.assertEqual(self.see([one], now=5000), {})                         # twice is not enough
                self.see([one, other], now=5005)
                self.see([], now=5010)
                self.assertEqual(self.see([one], now=6000), {one: [other]})
                self.assertEqual(self.see([one], now=6001), {})                         # once, not again while it stays open
                self.see([], now=6002)
                self.assertEqual(self.see([other], now=7000), {other: [one]})           # and the other way round
                self.see([], now=7002)
                self.assertEqual(self.see([one, other], now=8000), {})                  # it is there already

    def test_closed_and_opened_between_two_looks(self):
        for i in range(3):
            self.t.see({self.files: str(i), self.settings: str(100 + i)}, "s", i * 10)
        self.assertEqual(self.t.see({self.files: "50"}, "s", 90), {self.files: [self.settings]})
        self.assertEqual(self.t.see({self.files: "50 51"}, "s", 91), {})                # a second window is no new opening

    def test_offered_with_the_window(self):
        F, S, E = "org.ashrefos.Files", "org.ashrefos.Settings", "org.ashrefos.Editor"
        self.assertEqual(self.t.expect(F, 900, {900: F}, "s"), [])                      # nothing is known yet
        self.times(3, self.files, self.settings)
        self.assertEqual(self.t.expect(F, 900, {900: F, 7: E}, "s"), [self.settings])
        self.assertEqual(self.t.expect(F, 900, {900: F, 7: S}, "s"), [])                # it is there
        self.assertEqual(self.t.expect(F, 901, {900: F, 901: F}, "s"), [])              # a second window
        self.assertEqual(self.t.expect(E, 902, {902: E}, "s"), [])
        self.see([self.files], now=9000)
        self.assertEqual(self.t.expect(F, int(self.at[self.files]), {int(self.at[self.files]): F}, "s"), [])      # the desktop came back, the window was there
        self.assertEqual(self.t.expect(F, int(self.at[self.files]), {int(self.at[self.files]): F}, "t"), [self.settings])     # another session counts its windows anew

    def test_an_application_that_runs_all_day_belongs_to_nothing(self):
        self.see([self.day], now=0)
        for i in range(1, 5):
            self.see([self.day, self.files], now=i * 1000)
            self.see([self.day], now=i * 1000 + 60)
        self.see([], now=9000)
        self.assertEqual(self.see([self.files], now=9500), {})

    def test_a_new_session_and_a_long_day_count_once(self):
        for i in range(20):
            self.see([self.a, self.b], now=i)
        self.assertEqual(self.t.load()["known"][self.a]["runs"], [[self.b]])
        self.see([self.a, self.b], "t", 30)
        self.assertEqual(self.t.load()["known"][self.a]["runs"], [[self.b], [self.b]])

    def test_not_what_is_only_sometimes_there(self):
        self.times(3, self.a, self.b)
        for i in range(3):
            self.see([self.a], now=5000 + i * 10)
            self.see([], now=5005 + i * 10)
        self.assertEqual(self.see([self.a], now=6000), {})

    def test_tired_and_gone(self):
        self.times(3, self.a, self.b)
        for i in range(together.TIRED):
            self.assertEqual(self.see([self.a], now=5000 + i * 10), {self.a: [self.b]})
            self.t.offered(self.a, [self.b])
            self.see([], now=5005 + i * 10)
        self.assertEqual(self.see([self.a], now=6000), {})
        self.see([self.a, self.b], now=6001)
        self.assertEqual(self.t.load()["known"][self.a]["no"], {})
        self.see([], now=6002)
        (self.dir / "b b.ods").unlink()
        self.assertEqual(self.see([self.a], now=6003), {})

    def test_what_counts(self):
        w = lambda i, app, *holds: {"id": i, "app": app, "holds": list(holds)}                                                      # noqa: E731
        seen = together.names([w(1, "x.Files", self.dir.as_uri()), w(2, "x.Reader", self.a, self.b), w(3, "x.Browser", "https://example.org/"), w(4, "x.Files"), w(5, "hidden")], lambda a: a != "hidden")
        self.assertEqual(seen, {"app:x.Files": "1 4", self.a: "2", self.b: "2", "app:x.Browser": "3"})

    def test_private_old_and_forgotten(self):
        self.see([self.a], now=1)
        self.assertEqual(os.stat(self.t.path).st_mode & 0o777, 0o600)
        self.see([self.b], now=1 + 91 * 86400)
        self.assertEqual(list(self.t.load()["known"]), [self.b])
        self.t.forget()
        self.assertEqual(self.t.load()["known"], {})
        for old in ('{"known": {"x": 1}, "open": {}, "session": ""}', '{"files": {}, "open": {}, "session": "s"}'):
            self.t.path.write_text(old)
            self.assertEqual(self.t.load()["known"], {})


class Browsers(unittest.TestCase):
    def test_which_are_asked(self):
        from ashref.core import handover
        for a in ("brave-browser", "google-chrome", "chromium", "firefox-esr", "org.mozilla.firefox", "com.brave.Browser", "microsoft-edge"):
            self.assertTrue(handover.is_browser(a), a)
        for a in ("org.ashrefos.Terminal", "org.example.Chat", "spotify", "code", "", "brave-app-abc-Default"):
            self.assertFalse(handover.is_browser(a), a)


class Handing(Folder):
    def test_kinds(self):
        from ashref.core import handover as h
        f = self.dir / "a b.txt"
        f.write_text("x")
        self.assertEqual([h.look(x)["kind"] for x in ("https://a.example/x", f.as_uri(), str(self.dir), "text:hello", "text:  ", "text:https://a.example/x", "", "nothing")],
                         ["page", "file", "folder", "text", "", "page", "", ""])
        t = h.look("text:\n  first line\nsecond")
        self.assertEqual((t["name"], t["text"], t["code"]), ("first line", "first line\nsecond", True))
        self.assertFalse(h.look("text:" + "ش" * 700)["code"])                            # bytes count, not letters
        e = h.look("event:BEGIN:VEVENT\r\nSUMMARY:Lunch\\, late\r\nEND:VEVENT")
        self.assertEqual((e["kind"], e["name"]), ("event", "Lunch, late"))

    def test_words_do_not_stand_in_the_list_of_processes(self):
        from ashref.core import handover as h
        with unittest.mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.dir)}):
            arg = h.wrap("text:secret ش")
            self.assertNotIn("secret", arg)
            self.assertEqual(os.stat(arg[5:]).st_mode & 0o777, 0o600)
            self.assertEqual(h.unwrap(arg), "text:secret ش")
            self.assertFalse(os.path.exists(arg[5:]))
            self.assertEqual(h.unwrap(arg), "")
        self.assertEqual(h.wrap("https://a.example"), "https://a.example")
        other = self.dir / "mine.txt"
        other.write_text("x")
        self.assertEqual(h.unwrap(f"held:{other}"), "")
        self.assertTrue(other.exists())

    def test_the_file_in_a_title(self):
        from ashref.core import handover as h
        a, b = self.dir / "report.odt", self.dir / "port.odt"
        a.write_text("x")
        b.write_text("x")
        self.assertEqual(h.named("report.odt — Writer", [b, a]), a)
        self.assertEqual(h.named("● Report.odt - Code", [b, a]), a)
        self.assertIsNone(h.named("report.odt.bak", [a, b]))
        self.assertIsNone(h.named("Writer", [a, b]))
        a.unlink()
        self.assertIsNone(h.named("report.odt", [a]))
        x = self.dir / "r.xbel"
        x.write_text(f'<xbel><bookmark href="file:///old.txt" modified="2026-01-01"/><bookmark href="{b.as_uri()}" modified="2026-02-01"/><bookmark href="https://a.example" modified="2026-03-01"/></xbel>')
        self.assertEqual(h.recent(x), [b, Path("/old.txt")])
        x.write_text("<xbel")
        self.assertEqual(h.recent(x), [])

    def test_a_folder_is_packed(self):
        import zipfile
        from ashref.core import handover as h, paths
        d = self.dir / "Trip"
        d.mkdir()
        (d / "a.txt").write_text("x")
        with unittest.mock.patch.object(paths, "CACHE", self.dir / "cache"):
            z = h.packed(d)
            self.assertEqual(z.name, "Trip.zip")
            self.assertIn("Trip/a.txt", zipfile.ZipFile(z).namelist())
            os.utime(z.parent, (1, 1))
            h.spot("next")
            self.assertFalse(z.exists())

    def test_one_appointment(self):
        import datetime as dt
        from ashref.core.calendar import Calendar
        c = Calendar(self.dir / "c.ics")
        e = c.put("Lunch", dt.datetime(2026, 1, 5, 12), dt.datetime(2026, 1, 5, 13), repeat="WEEKLY")
        text = c.one(e, dt.datetime(2026, 1, 12, 12))
        self.assertIn("20260112T120000", text)
        self.assertNotIn("RRULE", text)
        self.assertEqual(Calendar(self.dir / "c.ics").events[e.uid].repeat, "WEEKLY")

class Shared(unittest.TestCase):
    def test_screen(self):
        node = lambda state="running", **p: {"type": "PipeWire:Interface:Node", "info": {"state": state, "props": {k.replace("_", "."): v for k, v in p.items()}}}      # noqa: E731
        self.assertTrue(sensors.screen_shared([node(media_role="Screen", media_class="Video/Source")]))
        self.assertTrue(sensors.screen_shared([node(node_name="xdg-desktop-portal-wlr")]))
        self.assertFalse(sensors.screen_shared([node("suspended", media_role="Screen"), node(media_class="Video/Source", media_role="Camera"), {}, {"type": "x", "info": None}]))


class Moment(unittest.TestCase):
    """The order of things in the notification server, without a screen."""
    def setUp(self):
        from ashref.shell import notifications as N
        self.N, self.on = N, {"notifications.moment": True, "notifications.curtain": False, "notifications.known": {}, "notifications.dnd": False, "notifications.rules": {}, "focus.fullscreen": True, "focus.mode": "dnd", "focus.modes": {}}
        with mock.patch.object(N.Gio, "bus_own_name"):
            shell = types.SimpleNamespace(settings=types.SimpleNamespace(get=lambda k: self.on.get(k), set=self.on.__setitem__), windows=types.SimpleNamespace(types=True, views={}, focused=None), panels={},
                                          recorder=types.SimpleNamespace(now=None), log=mock.Mock())
            self.n = N.Notifications(shell)
        self.shown = []
        self.n.popups = types.SimpleNamespace(add=lambda note: self.shown.append(note.id), drop=lambda i: None, cards={})
        self.n.face = lambda: None
        self.shell = shell
        for p in (mock.patch.object(N.GLib, "timeout_add", return_value=7), mock.patch.object(N.ui, "find_app", return_value=None)):
            p.start()
            self.addCleanup(p.stop)

    def note(self, ident, urgency=1, category="", age=0):
        n = self.N.Note(ident, "Mail", "", "Hello", "secret words", [("default", ""), ("a", "Answer")], urgency, False, -1, category=category)
        n.created -= age
        return n

    def test_waits_and_comes(self):
        self.n.show(self.note(1))
        self.assertEqual((self.shown, self.n.history), ([], []))
        self.assertTrue(self.n.waited())
        self.shell.windows.types = False
        self.assertFalse(self.n.waited())
        self.assertEqual(self.shown, [1])

    def test_at_once(self):
        self.n.show(self.note(1, urgency=2))
        self.n.show(self.note(2, category="call.incoming"))
        self.n.show(self.note(3), sure=True)
        self.on["notifications.moment"] = False
        self.n.show(self.note(4))
        self.assertEqual(self.shown, [1, 2, 3, 4])

    def test_twenty_seconds_at_most_and_closed_meanwhile(self):
        self.n.show(self.note(1, age=21))
        self.n.show(self.note(2, age=17))
        self.n.close(2, 3)
        self.n.waited()
        self.assertEqual((self.shown, [n.id for n in self.n.history], self.n.waiting), ([1], [1], {}))

    def test_curtain(self):
        self.assertFalse(self.n.curtain())
        self.on["notifications.curtain"] = True
        self.assertFalse(self.n.curtain())
        self.shell.recorder.now = {"since": 1}
        self.assertTrue(self.n.curtain())
        seen = []
        with mock.patch.object(self.N, "label", side_effect=lambda text, *a, **k: seen.append(text) or mock.Mock()), mock.patch.object(self.N, "box"), mock.patch.object(self.N, "button", side_effect=lambda *a, **k: seen.append(k.get("label"))), \
                mock.patch.object(self.N, "Picture"), mock.patch.object(self.N, "Gtk"):
            self.n.row(self.note(1), True)
            words = json.dumps(seen)
            self.assertIn("Mail", words)
            for secret in ("Hello", "secret words", "Answer"):
                self.assertNotIn(secret, words)
            self.n.row(self.note(1), False)                                            # the list, which one opens oneself
            self.assertIn("secret words", json.dumps(seen))


if __name__ == "__main__":
    unittest.main()
