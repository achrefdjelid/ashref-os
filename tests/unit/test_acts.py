"""The history of changes with its way back, plans of several steps, routines, and what a model may do."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(ROOT / "src"))
from ashref.core import acts, ai, fileops, history  # noqa: E402
from ashref.core.config import Settings  # noqa: E402


def tool(name, params=None):
    return ai.Tool(name, "", params or {}, lambda **a: name)


TEXT, NUMBER, FLAG = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
TOOLS = {t.name: t for t in (tool("open_app", {"name": TEXT}), tool("set_theme", {"scheme": TEXT | {"enum": ["dark", "light"]}}), tool("set_volume", {"percent": NUMBER}), tool("set_reminder", {"seconds": NUMBER, "text": TEXT}),
                             tool("create_note", {"text": TEXT}), tool("search_files", {"query": TEXT}), tool("tidy_folder", {"path": TEXT}), tool("run_command", {"command": TEXT}), tool("find_cause"), tool("undo_last"), tool("go_back"),
                             tool("new_project", {"kind": TEXT | {"enum": list(acts.PROJECTS)}, "name": TEXT}), tool("set_power", {"mode": TEXT | {"enum": ["power-saver", "balanced", "performance"]}}))}


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.settings, self.store = Settings(self.dir / "settings.json"), history.History(self.dir / "history.json")

    def change(self, now=1000, **values):
        """As the desktop does it: what the file says before and after."""
        before = self.settings.chosen()
        self.settings.update({k.replace("__", "."): v for k, v in values.items()})
        return self.store.settings(history.differ(before, self.settings.chosen()), now=now)


class Undo(Temp):
    def test_a_setting_goes_back(self):
        e = self.change(display__night_light=True)
        self.assertEqual(e["text"], "Display: night light, on")
        self.assertEqual(self.store.undo(e["id"], self.settings), "Undone")
        self.assertNotIn("display.night_light", self.settings.chosen())               # as if nobody had ever chosen
        with self.assertRaises(ValueError):
            self.store.undo(e["id"], self.settings)
        self.assertEqual(os.stat(self.store.path).st_mode & 0o777, 0o600)

    def test_what_was_changed_again_stays(self):
        e = self.change(appearance__accent="rose")
        self.change(now=5000, appearance__accent="moss")
        with self.assertRaises(ValueError):
            self.store.undo(e["id"], self.settings)
        self.assertEqual(self.settings.get("appearance.accent"), "moss")

    def test_a_slider_is_one_entry_and_back_again_is_none(self):
        for n, size in enumerate((11, 12, 13)):
            self.change(now=1000 + n, appearance__font_size=size)
        e, = self.store.load()
        self.assertEqual(e["text"], "Appearance: font size, 13")
        self.settings.reset("appearance.font_size")
        self.store.settings({"appearance.font_size": [[13], []]}, now=1005)
        self.assertEqual(self.store.load(), [])

    def test_a_template_comes_back_with_what_belonged_to_it(self):
        self.settings.update({"appearance.accent": "rose"})
        before = self.settings.chosen()
        self.settings.choose("onyx")
        e = self.store.settings(history.differ(before, self.settings.chosen()))
        self.assertEqual(e["text"], "Template: onyx")
        self.store.undo(e["id"], self.settings)
        self.assertEqual({k: v for k, v in self.settings.chosen().items() if k != "music.known"}, before)          # that one is written by the system

    def test_what_the_system_writes_is_not_listed(self):
        self.assertIsNone(self.change(notifications__dnd=True, music__volume=0.3))
        e = self.change(now=9000, notifications__dnd=False, island__music=False)
        self.assertEqual(list(e["undo"]["settings"]), ["island.music"])

    def test_files_go_back_only_where_nothing_is_in_the_way(self):
        a, b = self.dir / "a.txt", self.dir / "Documents"
        b.mkdir()
        (b / "a.txt").write_text("moved")
        recipe = {"moves": [[str(a), str(b / "a.txt")]], "folders": [str(b)]}
        a.write_text("new one")
        self.assertEqual(history.take_back(recipe, self.settings), (0, 1))
        self.assertEqual(a.read_text(), "new one")
        a.unlink()
        self.assertEqual(history.take_back(recipe, self.settings), (1, 0))
        self.assertEqual((a.read_text(), b.exists()), ("moved", False))

    def test_a_file_that_was_worked_on_is_not_thrown_away(self):
        p = self.dir / "made.txt"
        p.write_text("x")
        recipe = {"made": [[str(p), history.stamp(p)]]}
        p.write_text("my work")
        with mock.patch.object(fileops, "trash") as trash:
            self.assertEqual(history.take_back(recipe, self.settings), (0, 1))
            trash.assert_not_called()

    def test_a_damaged_list(self):
        for bad in ("[", "{}", '[1, {"id": "x"}]'):
            self.store.path.write_text(bad)
            self.assertEqual(self.store.load(), [])
        self.store.path.write_text(json.dumps([{"id": 1, "at": 2, "text": "t", "undo": [], "by": "me"}]))
        self.assertEqual(self.store.load()[0]["undo"], None)

    def test_old_ones_go(self):
        self.store.add("old", now=1000)
        self.store.add("new", now=1000 + 40 * 86400)
        self.assertEqual([e["text"] for e in self.store.load()], ["new"])

    def test_a_setting_that_no_longer_exists(self):
        self.settings.put_back({"gone.key": [1], "appearance.accent": ["no such colour"], "island.music": [False]})
        self.assertEqual(self.settings.chosen(), {"island.music": False})


class Plans(unittest.TestCase):
    parse = staticmethod(lambda t: ai.Offline(TOOLS).parse(t))

    def names(self, text):
        return [(n, *a.values()) for n, a in acts.plan(text, self.parse)]

    def test_several_wishes_in_one_sentence(self):
        self.assertEqual(self.names("dark mode, volume 30 and open files and notes"), [("set_theme", "dark"), ("set_volume", 30), ("open_app", "files"), ("open_app", "notes")])
        self.assertEqual(self.names("الوضع الليلي ثم افتح الملفات"), [("set_theme", "dark"), ("open_app", "Files")])
        self.assertEqual(self.names("mode sombre et volume 20 puis ouvre fichiers"), [("set_theme", "dark"), ("set_volume", 20), ("open_app", "Files")])

    def test_one_wish_stays_one(self):
        for text in ("remind me in 10 minutes to buy milk and bread", "note milk and eggs", "find holiday and beach", "volume 40", "how are you and why", "calc 1,5 + 2"):
            self.assertEqual(self.names(text), [], text)

    def test_too_many(self):
        self.assertEqual(self.names(", ".join(["volume 1"] * 13)), [])

    def test_the_new_commands(self):
        for text, want in (("why is my computer so slow?", ("find_cause", {})), ("علاش اللابتوب ثقيل", ("find_cause", {})), ("tidy up my downloads folder", ("tidy_folder", {"path": "downloads"})), ("رتب التحميلات", ("tidy_folder", {"path": "التحميلات"})),
                           ("undo that", ("undo_last", {})), ("bring back my windows", ("go_back", {})), ("power saver", ("set_power", {"mode": "power-saver"})), ("new python project weather", ("new_project", {"kind": "python", "name": "weather"})),
                           ("open notes", ("open_app", {"name": "notes"})), ("رجع", ("undo_last", {}))):
            self.assertEqual(self.parse(text), want, text)


class Rules(Temp):
    def test_a_command_is_always_asked_for(self):
        self.assertEqual({k: acts.rule(self.settings, k) for k in ("read_file", "open_app", "set_theme", "run_command")}, dict.fromkeys(("read_file", "open_app", "set_theme", "run_command"), "ask"))
        with self.assertRaises(ValueError):
            self.settings.set("ai.may_command", "allow")
        self.settings.update({"ai.may_look": "never", "ai.may_change": "allow"})
        self.assertEqual((acts.rule(self.settings, "read_file"), acts.rule(self.settings, "tidy_folder"), acts.rule(self.settings, "something_new")), ("never", "allow", "allow"))

    def test_routines_hold_only_what_can_be_done(self):
        raw = [{"id": "a", "name": " Even  ing ", "steps": [["set_theme", {"scheme": "dark"}], ["run_command", {"command": "rm -rf ~"}], ["set_volume", {"percent": "x"}], ["gone", {}]], "at": "21:30"}, {"name": "", "steps": []}, 7,
               {"id": "b", "name": "Empty", "steps": [["run_command", {"command": "x"}]]}, {"id": "c", "name": "Late", "steps": [["set_volume", {"percent": 5}]], "at": "25:00"}]
        r = acts.clean(raw, TOOLS)
        self.assertEqual([(x["name"], len(x["steps"]), x["at"]) for x in r], [("Even ing", 1, "21:30"), ("Late", 1, "")])
        self.assertEqual(acts.called(r, "even ing!")["id"], "a")
        self.assertIsNone(acts.called(r, "even"))


class Tidy(Temp):
    def test_sorting_and_back(self):
        d = self.dir / "Downloads"
        (d / "Pictures").mkdir(parents=True)
        (d / "Pictures/a.jpg").write_text("older")
        files = {"a.jpg": "new", "b.PDF": "1", "c.zip": "2", "noend": "3", "film.mkv.part": "4", "film.mkv": "5", ".hidden": "6", "go.desktop": "7"}
        for name, text in files.items():
            (d / name).write_text(text)
        (d / "folder").mkdir()
        (d / "link.pdf").symlink_to(d / "b.PDF")
        said, undo = acts.tidy(d)
        self.assertEqual(said, "Sorted 4 files in Downloads: 1 to Pictures, 1 to Documents, 1 to Archives, 1 to Other.")
        self.assertEqual((d / "Pictures/a.jpg").read_text(), "older")                                   # nothing is replaced
        self.assertEqual(sorted(p.name for p in d.iterdir() if p.is_file() or p.is_symlink()), sorted(["film.mkv.part", "film.mkv", ".hidden", "go.desktop", "link.pdf"]))
        self.assertEqual(history.take_back(undo, self.settings), (4, 0))
        self.assertEqual({p.name: p.read_text() for p in d.iterdir() if p.is_file() and not p.is_symlink()}, files)
        self.assertEqual(sorted(p.name for p in d.iterdir() if p.is_dir()), ["Pictures", "folder"])

    def test_nothing_to_tidy(self):
        (self.dir / "one.txt").write_text("")
        self.settings.path.unlink(missing_ok=True)
        self.assertEqual(acts.tidy(self.dir)[1], {})
        self.assertTrue((self.dir / "one.txt").exists())

    def test_a_project_never_touches_what_is_there(self):
        for kind in acts.PROJECTS:
            f = acts.project(kind, f"My {kind}", self.dir)
            self.assertEqual((f / "README.md").read_text(), f"# My {kind}\n")
        with self.assertRaises(ValueError):
            acts.project("web", "My web", self.dir)
        self.assertEqual(acts.project("empty", "../../x/y", self.dir).parent, self.dir / "Projects")
        with self.assertRaises(ValueError):
            acts.project("empty", " .. ", self.dir)


if __name__ == "__main__":
    unittest.main()
