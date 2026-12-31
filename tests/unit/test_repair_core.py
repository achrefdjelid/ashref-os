"""Backups, the file index, the calendar, Flathub, songs, the watcher and the files they write. Standard library only."""
import datetime as dt
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(Path(__file__).resolve().parents[2] / "src"))
from ashref.core import backup, flathub, index, paths, shaders, tunes, watcher  # noqa: E402

try:
    from ashref.core import calendar
except ImportError:
    calendar = None

D = dt.datetime


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(self.clean)

    def clean(self):
        for folder, dirs, _files in os.walk(self.dir):
            for d in dirs:
                p = os.path.join(folder, d)
                if not os.path.islink(p):
                    os.chmod(p, 0o700)
        shutil.rmtree(self.dir, ignore_errors=True)


@unittest.skipIf(shutil.which("rsync") is None, "rsync is not installed here")
class Backups(Temp):
    def setUp(self):
        super().setUp()
        self.home, self.drive = self.dir / "home", self.dir / "drive"
        (self.home / "mod/pkg").mkdir(parents=True)
        (self.home / "mod/pkg/f").write_text("one")
        self.drive.mkdir()
        os.chmod(self.home / "mod/pkg", 0o555)

    def test_read_only_folders_are_removed(self):
        b = backup.Backup(self.drive, self.home)
        with mock.patch("time.time", return_value=1_700_000_000):
            first = b.create(keep=1)
        (b.root / "in-progress/a").mkdir(parents=True)
        (b.root / "in-progress/a/f").write_text("x")
        os.chmod(b.root / "in-progress/a", 0o555)
        with mock.patch("time.time", return_value=1_700_000_100):
            second = b.create(keep=1)
        self.assertEqual([s.name for s in b.snapshots()], [second.name])
        self.assertFalse(first.path.exists())
        b.delete(second)
        self.assertEqual(b.snapshots(), [])

    def test_one_at_a_time(self):
        b = backup.Backup(self.drive, self.home)
        seen = []

        def cancelled():
            return False
        real = b._create

        def during(keep, c):
            with self.assertRaisesRegex(backup.BackupError, "already running"):
                backup.Backup(self.drive, self.home).create()
            seen.append(True)
            return real(keep, c)
        b._create = during
        b.create(cancelled=cancelled)
        self.assertTrue(seen)
        backup.Backup(self.drive, self.home).delete(b.snapshots()[0])
        backup.Backup(self.drive, self.home).create()                # the lock is free again

    def test_second_restore_keeps_the_first_copies(self):
        os.chmod(self.home / "mod/pkg", 0o755)
        b = backup.Backup(self.drive, self.home)
        snap = b.create()
        for n, (text, at) in enumerate((("changed once", "20260101-100000"), ("changed again", "20260101-100500"))):
            (self.home / "mod/pkg/f").write_text(text)
            with mock.patch("time.strftime", return_value=at):
                b.restore(snap, into=self.home)
        self.assertEqual(sorted(p.read_text() for p in (self.home / "mod/pkg").glob("f.before-restore-*")), ["changed again", "changed once"])

    def test_scheduled_run_says_what_went_wrong(self):
        settings = SimpleNamespace(get=lambda k: str(self.drive) if k == "backup.target" else 3)
        with mock.patch("ashref.core.config.Settings", return_value=settings), mock.patch.object(backup.Backup, "create", side_effect=PermissionError("no")), \
                mock.patch("subprocess.run") as run:
            self.assertEqual(backup.main(), 1)
        self.assertIn("The automatic backup didn't run", run.call_args.args[0])


class Indexing(Temp):
    def test_a_name_that_is_not_utf8(self):
        home = self.dir / "home"
        home.mkdir()
        (home / "good.txt").write_text("x")
        os.mkdir(os.fsencode(home) + b"/dossi\xe9")
        open(os.fsencode(home) + b"/dossi\xe9/inside.txt", "wb").close()
        open(os.fsencode(home) + b"/caf\xe9.txt", "wb").close()
        i = index.Index(self.dir / "i.db")
        self.addCleanup(i.close)
        self.assertEqual(i.scan(home)["added"], 1)
        self.assertEqual(i.search("good"), [str(home / "good.txt")])


class Songs(Temp):
    def test_a_name_that_is_not_utf8(self):
        music = self.dir / "music"
        music.mkdir()
        open(os.fsencode(music) + b"/caf\xe9.mp3", "wb").close()
        reader = SimpleNamespace(read=lambda p: tunes.Tune(p, *tunes.name_of(p), stamp=os.stat(p).st_mtime))
        with mock.patch.object(paths, "CACHE", self.dir / "cache"), mock.patch.object(tunes, "Reader", return_value=reader):
            found = tunes.library([str(music)])
            self.assertEqual(tunes.remembered()[found[0].path].path, found[0].path)
        self.assertEqual(found[0].title, "caf\ufffd")
        self.assertTrue(os.path.exists(found[0].path))


class Watching(Temp):
    def test_a_folder_that_is_gone_at_once(self):
        quiet = str(self.dir / "quiet")
        w = watcher.Folders.__new__(watcher.Folders)
        w.fd, w.at, w.tops, w.quiet = -1, {1: str(self.dir)}, set(), {quiet}
        w.one = lambda path: False
        name = b"quiet\0\0\0"
        event = watcher.struct.pack("iIII", 1, watcher.ISDIR | watcher.CREATE, 0, len(name)) + name
        with mock.patch("os.read", side_effect=[event, BlockingIOError]):
            self.assertEqual(w.read(), [])


class Writing(Temp):
    def test_two_threads_one_file(self):
        target, names, real = self.dir / "f", [], os.replace

        def replace(a, b):
            names.append(Path(a).name)
            real(a, b)
        with mock.patch("os.replace", replace):
            paths.atomic_write(target, "a")
            t = threading.Thread(target=paths.atomic_write, args=(target, "b"))
            t.start()
            t.join()
        self.assertNotEqual(*names)

    def test_shaders_are_never_half_written(self):
        library = self.dir / "lib"
        library.write_text("x")
        program = shaders.PIECES + "".join(f"    case {p}:\n      rect = {r} (rect);\n" for p, r, _m in shaders.AFTER)
        with mock.patch.object(shaders, "LIBRARY", library), mock.patch.object(paths, "CACHE", self.dir / "cache"), \
                mock.patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=program)), mock.patch.object(paths, "atomic_write") as write:
            self.assertTrue(shaders.overlay())
        self.assertEqual(write.call_count, len(shaders.NAMES))


class Flathub(unittest.TestCase):
    def run_with(self, kind, ref):
        class Transaction:
            def __init__(self):
                self.told = {}

            def set_no_interaction(self, _on):
                pass

            def connect(self, name, do):
                self.told[name] = do

            def run(self, _c):
                op = SimpleNamespace(get_operation_type=lambda: kind, get_ref=lambda: ref)
                self.went_on = self.told["operation-error"](self, op, SimpleNamespace(message="disk full"), 0)
        t = Transaction()
        lib = SimpleNamespace(Transaction=SimpleNamespace(new_for_installation=lambda *_: t), TransactionOperationType=SimpleNamespace(INSTALL="install"))
        with mock.patch.object(flathub, "_lib", return_value=(lib, None, None)), mock.patch.object(flathub, "installation"):
            flathub._run(lambda _t: None, lambda *_: None)

    def test_a_failed_update_or_removal_is_told(self):
        for kind in ("update", "uninstall"):
            with self.assertRaisesRegex(RuntimeError, "org.example.App: disk full"):
                self.run_with(kind, "app/org.example.App/x86_64/stable")

    def test_a_translation_that_fails_does_not_undo_an_installation(self):
        self.run_with("install", "runtime/org.example.App.Locale/x86_64/stable")


OTHER = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//other//EN
X-WR-CALNAME:School
BEGIN:VTIMEZONE
TZID:Africa/Algiers
BEGIN:STANDARD
DTSTART:19700101T000000
TZOFFSETFROM:+0100
TZOFFSETTO:+0100
END:STANDARD
END:VTIMEZONE
BEGIN:VEVENT
UID:course
SUMMARY:Course
DTSTART:20270105T090000
DTEND:20270105T100000
RRULE:FREQ=WEEKLY;BYDAY=TU;COUNT=4
EXDATE:20270112T090000
LOCATION:Room 4
BEGIN:VALARM
ACTION:DISPLAY
TRIGGER:-PT15M
DESCRIPTION:soon
END:VALARM
END:VEVENT
BEGIN:VEVENT
UID:course
RECURRENCE-ID:20270119T090000
SUMMARY:Course, moved
DTSTART:20270120T140000
DTEND:20270120T150000
END:VEVENT
END:VCALENDAR
"""


@unittest.skipIf(calendar is None, "python3-icalendar is not installed here")
class Calendars(Temp):
    def setUp(self):
        super().setUp()
        self.file = self.dir / "c.ics"

    def days(self, c):
        return [(f"{when:%d %H}", e.title) for when, e in c.between(D(2027, 1, 1), D(2027, 3, 1))]

    def test_two_writers(self):
        app, other = calendar.Calendar(self.file), calendar.Calendar(self.file)
        mine = app.put("meeting", D(2027, 1, 1, 10), D(2027, 1, 1, 11))
        other.put("from elsewhere", D(2027, 1, 2, 10), D(2027, 1, 2, 11))
        app.put("another", D(2027, 1, 3, 10), D(2027, 1, 3, 11))
        other.remove(mine.uid)
        self.assertEqual(sorted(e.title for e in calendar.Calendar(self.file).events.values()), ["another", "from elsewhere"])

    def test_a_series_with_exceptions_survives(self):
        self.file.write_bytes(OTHER)                        # as an earlier import or another program left it
        c = calendar.Calendar(self.file)
        expected = [("05 09", "Course"), ("20 14", "Course, moved"), ("26 09", "Course")]
        self.assertEqual(self.days(c), expected)
        c.put("x", D(2027, 2, 2, 10), D(2027, 2, 2, 11))
        again = calendar.Calendar(self.file)
        self.assertEqual(self.days(again)[:3], expected)
        e = again.events["course"]
        again.put("Lecture", e.start, e.end, e.all_day, e.notes, e.repeat, e.uid)
        text = self.file.read_text()
        for kept in ("LOCATION:Room 4", "BEGIN:VALARM", "BEGIN:VTIMEZONE", "X-WR-CALNAME:School", "BYDAY=TU", "COUNT=4", "EXDATE", "RECURRENCE-ID:20270119T090000", "SUMMARY:Lecture"):
            self.assertIn(kept, text)

    def test_an_import_keeps_the_whole_series(self):
        c = calendar.Calendar(self.file)
        self.assertEqual(c.merge(OTHER), 1)
        self.assertEqual(c.merge(OTHER), 1)
        self.assertEqual(len(c.events), 2)
        self.assertEqual(self.file.read_text().count("BEGIN:VTIMEZONE"), 1)

    def test_moving_a_series_takes_its_exceptions_along(self):
        c = calendar.Calendar(self.file)
        c.merge(OTHER)
        e = c.events["course"]
        c.put(e.title, e.start.replace(hour=11), e.end.replace(hour=12), False, e.notes, e.repeat, e.uid)
        self.assertEqual(self.days(calendar.Calendar(self.file)), [("05 11", "Course"), ("20 14", "Course, moved"), ("26 11", "Course")])

    def test_one_changed_appointment(self):
        c = calendar.Calendar(self.file)
        c.merge(OTHER)
        moved = next(e for e in c.events.values() if e.rid)
        c.put("Moved again", D(2027, 1, 21, 8), D(2027, 1, 21, 9), uid=moved.uid, rid=moved.rid)
        self.assertEqual(self.days(c), [("05 09", "Course"), ("21 08", "Moved again"), ("26 09", "Course")])
        c.remove(moved.uid, moved.rid)
        self.assertEqual(self.days(calendar.Calendar(self.file)), [("05 09", "Course"), ("26 09", "Course")])
        c.remove("course")
        self.assertEqual(calendar.Calendar(self.file).events, {})

    def test_without_uid(self):
        self.file.write_bytes(b"BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:n\nDTSTART:20270101T100000\nEND:VEVENT\nEND:VCALENDAR\n")
        c = calendar.Calendar(self.file)
        c.remove(next(iter(c.events)))
        self.assertEqual(calendar.Calendar(self.file).events, {})

    def test_damage_is_told_until_it_was_seen(self):
        self.file.write_bytes(b"BEGIN:VCALENDAR\nnonsense")
        calendar.Calendar(self.file)                        # the desktop's widget, which says nothing
        app = calendar.Calendar(self.file)
        self.assertIn("damaged", app.error)
        app.seen_error()
        self.assertEqual(calendar.Calendar(self.file).error, "")


@unittest.skipIf(calendar is None, "python3-icalendar is not installed here")
class CalendarWindow(unittest.TestCase):
    def test_no_lookup_that_fails_on_a_rule_of_another_program(self):
        source = (Path(__file__).resolve().parents[2] / "src/ashref/apps/calendar.py").read_text()
        self.assertNotIn("REPEATS[ev.repeat]", source)
        self.assertNotIn("list(REPEATS).index", source)


if __name__ == "__main__":
    unittest.main()
