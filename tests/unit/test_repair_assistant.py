"""Faults of the assistant and of Settings that were repaired: each test fails without its repair. Nothing is shown and nothing of the
person's is touched: the widgets, the keyring and the system are stand-ins, the folders temporary.

python3 -m unittest tests.unit.test_repair_assistant"""
import collections
import os
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
AWAY = tempfile.mkdtemp()
for _name in ("CONFIG", "DATA", "CACHE", "STATE"):
    os.environ.setdefault(f"XDG_{_name}_HOME", f"{AWAY}/{_name.lower()}")
from ashref.assist import cloud, talk  # noqa: E402
from ashref.core import acts, history  # noqa: E402
from ashref.core.config import Settings  # noqa: E402

try:
    from ashref.assist import hands
    from ashref.settings import desk, devices, displays, privacy_pages, system_pages, widgets
    from ashref.shell import assistant as panel
except (ImportError, ValueError):
    hands = widgets = panel = None


def tearDownModule():
    shutil.rmtree(AWAY, ignore_errors=True)


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.settings = Settings(self.dir / "settings.json")

    def patch(self, *args, **more):
        p = mock.patch.object(*args, **more)
        p.start()
        self.addCleanup(p.stop)


class Fake:
    """A widget that remembers what it was set to and calls back as GTK does."""

    def __init__(self, *_a, **props):
        self.props, self.signals, self.parent, self.children = dict(props), {}, None, []

    def connect(self, name, fn):
        self.signals.setdefault(name, []).append(fn)
        return len(self.signals[name])

    def emit(self, name, *args):
        for fn in self.signals.get(name, []):
            fn(self, *args)

    def change(self, key, value, signal):
        if self.props.get(key) != value:
            self.props[key] = value
            self.emit(signal, *([None] if signal.startswith("notify") else []))

    def get_active(self):
        return bool(self.props.get("active"))

    def set_active(self, v):
        self.change("active", v, "notify::active" if "notify::active" in self.signals else "toggled")

    def get_value(self):
        return self.props.get("value", 0)

    def set_value(self, v):
        self.change("value", v, "notify::value")

    def get_selected(self):
        return self.props.get("selected", 0)

    def set_selected(self, v):
        self.change("selected", v, "notify::selected")

    def append(self, child):
        child.parent = self
        self.children.append(child)

    add = add_suffix = append

    def remove(self, child):
        self.children.remove(child)
        child.parent = None

    def get_parent(self):
        return self.parent

    def is_ancestor(self, other):
        return bool(self.parent) and (self.parent is other or self.parent.is_ancestor(other))

    def set_title(self, v):
        self.props["title"] = v

    def set_subtitle(self, v):
        self.props["subtitle"] = v

    def set_digits(self, v):
        pass

    set_label = set_halign = set_visible = set_sensitive = set_icon_name = set_tooltip_text = set_digits


def fake_box(*children, **_more):
    b = Fake()
    for c in children:
        b.append(c)
    return b


def fake_key(*_a, **more):
    k = Fake(**more)
    k.press = more.get("click")
    return k


@unittest.skipIf(widgets is None, "needs GTK")
class RowsFollow(Temp):
    def setUp(self):
        super().setUp()
        spin = types.SimpleNamespace(new_with_range=lambda *_a: Fake())
        self.patch(widgets, "Adw", types.SimpleNamespace(SwitchRow=Fake, ActionRow=Fake, SpinRow=spin))
        self.patch(widgets, "Gtk", types.SimpleNamespace(Box=Fake, ToggleButton=Fake, Align=types.SimpleNamespace(CENTER=0)))
        self.patch(widgets, "choice_row", lambda *_a: Fake())
        self.page = types.SimpleNamespace(settings=self.settings, following=[], showing=False)
        for name in ("follow_setting", "release", "switch", "choice", "spin", "combo"):
            setattr(self.page, name, getattr(widgets.Page, name).__get__(self.page))

    def test_a_change_from_elsewhere_is_shown_and_not_written_back(self):
        group = Fake()
        night = self.page.switch(group, "display.night_light", "x")
        scheme = self.page.choice(group, "appearance.scheme", "x", [("dark", "Night"), ("light", "Day")])
        size = self.page.spin(group, "appearance.font_size", "x", 8, 18)
        ask = self.page.combo(group, "assistant.ask", "x", [("important", "a"), ("always", "b")])
        self.settings.update({"display.night_light": True, "appearance.scheme": "dark", "appearance.font_size": 14, "assistant.ask": "always"})
        chosen = self.settings.chosen()
        self.assertTrue(night.get_active())
        self.assertEqual((size.get_value(), ask.get_selected()), (14, 1))
        self.assertTrue(scheme.children[0].children[0].get_active())
        written = []
        self.patch(self.settings, "set", lambda *a: written.append(a))
        self.settings.reset("appearance.font_size", "display.night_light")           # back to the defaults: showing them is no choice
        self.assertFalse(night.get_active())
        self.assertEqual(written, [])
        self.assertNotIn("appearance.font_size", self.settings.chosen())
        self.assertNotEqual(chosen, self.settings.chosen())

    def test_a_page_thrown_away_hears_nothing_more(self):
        row = self.page.switch(Fake(), "display.night_light", "x")
        heard = len(self.settings._listeners)
        self.page.release()
        self.assertEqual(len(self.settings._listeners), heard - 1)
        self.settings.set("display.night_light", True)
        self.assertFalse(row.get_active())


class Line:
    script: list = []
    asked = 0

    def __init__(self, _key):
        pass

    def stop(self):
        pass

    def ask(self, _messages, _tools, on_text, _image=False):
        Line.asked += 1
        reply = Line.script.pop(0) if Line.script else {"role": "assistant", "content": ""}
        if reply["content"]:
            on_text(reply["content"])
        return reply


def words(text):
    return {"role": "assistant", "content": text}


def tool(name, arguments):
    return {"role": "assistant", "content": "", "tool_calls": [{"id": "c", "type": "function", "function": {"name": name, "arguments": arguments}}]}


@unittest.skipIf(hands is None, "needs GTK")
class Answers(Temp):
    def setUp(self):
        super().setUp()
        Line.script, Line.asked, self.ran, self.heard = [], 0, [], []
        hand = hands.Hand("poke", "x", {}, lambda: self.ran.append(1) or "ok", lambda _a: "Poke")
        face = types.SimpleNamespace(begin=lambda: None, said=self.heard.append, did=lambda *_a: None, show=lambda _w: None, ask=lambda *_a: True)
        shell = types.SimpleNamespace(settings=self.settings, acts=None)
        self.talk = talk.Talk(shell, face, {"poke": hand}, "k", Line)

    def test_an_empty_answer_is_asked_once_more_and_never_called_done(self):
        with self.assertRaisesRegex(cloud.CloudError, "No answer came"):
            self.talk.ask("delete my junk")
        self.assertEqual((Line.asked, self.talk.said), (2, []))
        Line.script = [words(""), words("Here.")]
        self.assertEqual(self.talk.ask("hi"), "Here.")

    def test_an_action_is_not_done_twice_for_want_of_words(self):
        Line.script = [tool("poke", "{}")]
        out = self.talk.ask("poke")
        self.assertEqual((self.ran, Line.asked), ([1], 3))
        self.assertIn("What was done", out)
        self.assertEqual((self.heard, self.talk.said[-1]), ([out], ("bot", out)))

    def test_a_cut_answer_says_that_it_is_cut(self):
        heard = []
        reply = cloud.Line("k").read([b'data: {"choices":[{"delta":{"content":"Half a"},"finish_reason":"length"}]}', b"data: [DONE]"], heard.append)
        self.assertIn("cut short", reply["content"])
        self.assertEqual("".join(heard), reply["content"])


@unittest.skipIf(hands is None, "needs GTK")
class Cards(Temp):
    def setUp(self):
        super().setUp()
        self.home = self.dir / "home"
        for d in ("Documents", "Downloads"):
            (self.home / d).mkdir(parents=True)
        (self.home / "Documents/thesis.txt").write_text("x")
        self.patch(hands.Path, "home", lambda: self.home)
        self.patch(hands, "dirs", lambda _k: None)
        self.patch(hands, "on_main", lambda fn, wait=0: fn())
        self.asked = []
        self.shell = types.SimpleNamespace(settings=self.settings, panels={}, lights=lambda: [], acts=types.SimpleNamespace(remember=lambda *_a: None))
        face = types.SimpleNamespace(did=lambda *_a: None, show=lambda _w: None, ask=lambda h, a, detail: self.asked.append((h.name, detail)) and False)
        self.table = hands.make(self.shell)
        self.talk = talk.Talk(self.shell, face, self.table, "k")

    def test_cards_name_the_folders(self):
        detail = self.table["organise_files"].detail({"moves": [{"file": "Documents/thesis.txt", "to": "Downloads/"}]})
        self.assertEqual(detail, ["Documents/thesis.txt  →  Downloads/"])
        self.assertEqual(self.table["read_file"].words({"file": str(self.home / "Documents/thesis.txt")}), "the text of “Documents/thesis.txt”")
        self.assertIn("gone.txt", self.table["read_file"].words({"file": "gone.txt"}))

    def test_an_address_too_long_to_be_seen_whole_is_refused(self):
        with mock.patch.object(hands.ui.Gio.AppInfo, "launch_default_for_uri") as opened:
            out = self.talk.act("open_web", {"what": "https://example.org/?q=" + "a" * 600})
        self.assertIn("too long", out.text)
        opened.assert_not_called()

    def test_a_kept_conversation_is_private_and_words_are_not_left_unasked(self):
        self.talk.recall([])
        self.assertFalse(self.talk.private)
        self.talk.recall([("me", "a"), ("bot", "b")])
        self.assertTrue(self.talk.private)
        for name, args in (("add_note", {"words": "call this number"}), ("add_event", {"title": "Pay", "start": "2027-01-02T10:00"}), ("remind", {"minutes": 5, "about": "pay"})):
            out = self.talk.act(name, args)
            self.assertIn("said no", out.text, name)
            self.assertEqual(self.asked[-1][0], name)
            self.assertTrue(self.asked[-1][1], name)

    def test_brightness_that_cannot_be_changed_is_not_reported_as_changed(self):
        with self.assertRaisesRegex(ValueError, "can't be changed"):
            self.table["adjust"].run(what="brightness", value="50")

    def test_undo_of_a_new_project_leaves_nothing(self):
        folder = acts.project("python", "x", self.home)
        recipe = {"made": [[str(p), history.stamp(p)] for p in folder.iterdir()], "folders": [str(folder)]}
        self.patch(history.fileops, "trash", lambda paths: [p.unlink() for p in paths])
        history.take_back(recipe, None)
        self.assertFalse(folder.exists())


def now(work, done=None, failed=None):
    try:
        got = work()
    except Exception as e:  # noqa: BLE001
        return failed(e) if failed else None
    return done(got) if done else None


@unittest.skipIf(panel is None, "needs GTK")
class Panel(Temp):
    def setUp(self):
        super().setUp()
        self.patch(panel, "box", fake_box)
        self.patch(panel, "label", lambda text="", *_a, **_m: Fake(label=text))
        self.patch(panel, "button", fake_key)
        self.log = Fake()
        self.me = types.SimpleNamespace(log=self.log, signing=None, sign_words=None, shell=types.SimpleNamespace(log=mock.Mock()))
        for name in ("tell_sign", "sign_in", "sign_key_pressed"):
            setattr(self.me, name, getattr(panel.Assistant, name).__get__(self.me))

    def test_what_goes_wrong_with_signing_in_is_seen_without_the_welcome_page(self):
        self.me.tell_sign("Nobody signed in for ten minutes.")
        self.assertEqual(len(self.log.children), 1)
        self.assertEqual(self.log.children[0].children[0].props["label"], "Nobody signed in for ten minutes.")
        self.me.tell_sign("")
        self.assertEqual(self.log.children, [])
        stale = Fake()                                          # the welcome page was there once and is gone
        fake_box(stale)
        self.me.sign_words = stale
        self.me.tell_sign("The browser could not be opened.")
        self.assertEqual(len(self.log.children), 1)

    def test_signing_in_again_takes_the_place_of_the_attempt_before(self):
        old = self.me.signing = mock.Mock()
        new = mock.Mock()
        new.begin.return_value = "https://openrouter.ai/auth"
        self.me.close_panel = lambda: None
        self.patch(panel.account, "SignIn", lambda: new)
        self.patch(panel.Gio.AppInfo, "launch_default_for_uri", mock.Mock())
        self.patch(panel.ui, "run_async", lambda *_a: None)
        self.me.sign_in()
        old.stop.assert_called_once()
        self.assertIs(self.me.signing, new)

    def test_a_sign_in_the_service_refuses_is_forgotten(self):
        forgot = []
        self.patch(panel.account, "sign_out", lambda: forgot.append(True))
        self.patch(panel.ui, "run_async", now)

        def refused(*_a):
            raise cloud.CloudError("Your sign-in is no longer valid.", "signed-out")
        conversation = types.SimpleNamespace(ask=refused, key="old")
        me = types.SimpleNamespace(talk=conversation, key="old", go=Fake(), shell=self.me.shell, settled=lambda: None, trouble=lambda _e: None)
        panel.Assistant.question(me, "hi", None, "", None)
        self.assertEqual((forgot, me.key, conversation.key), ([True], None, None))

    def test_a_new_conversation_answers_the_waiting_card(self):
        said = []
        me = types.SimpleNamespace(talk=mock.Mock(), waiting=said.append, shell=None, table={}, key="k", store=mock.Mock(), after=1, settled=lambda: None, show_all=lambda: None)
        self.patch(panel.talk, "Talk", mock.Mock())
        panel.Assistant.reset(me)
        self.assertEqual(said, [False])

    def test_the_old_worker_stops_waiting_when_its_conversation_is_stopped(self):
        old = types.SimpleNamespace(stopped=False)
        me = types.SimpleNamespace(talk=old)
        self.patch(panel.GLib, "idle_add", lambda _fn: 0)             # the card never gets drawn
        worker = threading.Thread(target=lambda: panel.Assistant.ask(me, None, {}, []), daemon=True)
        worker.start()
        time.sleep(0.1)
        me.talk = types.SimpleNamespace(stopped=False)
        old.stopped = True
        worker.join(4)
        self.assertFalse(worker.is_alive())


@unittest.skipIf(widgets is None, "needs GTK")
class Pages(Temp):
    def page(self, **more):
        def run(work, done=None, what="", after=None):
            try:
                got = work()
            except Exception:  # noqa: BLE001
                got = None
            else:
                if done:
                    done(got)
            if after:
                after()
        return types.SimpleNamespace(settings=self.settings, run=run, **more)

    def test_reset_leaves_what_it_does_not_speak_of(self):
        self.settings.update({"privacy.apps": {"x.desktop": {"camera": False}}, "backup.target": "/media/d", "assistant.ask": "always", "appearance.scheme": "dark"})
        page = self.page(app=types.SimpleNamespace(confirm=lambda _h, _b, _v, run, **_m: run(), toast=lambda _t: None))
        system_pages.Updates.reset(page)
        self.assertEqual((self.settings.get("privacy.apps"), self.settings.get("backup.target"), self.settings.get("assistant.ask")), ({"x.desktop": {"camera": False}}, "/media/d", "always"))
        self.assertNotEqual(self.settings.get("appearance.scheme"), "dark")

    def test_a_limit_that_was_not_set_is_not_shown(self):
        def fails(*_a):
            raise OSError("disk full")
        self.patch(privacy_pages.guard, "apply", fails)
        redrawn = []
        page = self.page(shown=lambda: redrawn.append(1), refill=None)
        privacy_pages.Privacy.allow(page, "x.desktop", "camera", False)
        self.assertEqual((self.settings.get("privacy.apps"), redrawn), ({}, [1]))
        self.patch(privacy_pages.guard, "apply", lambda *_a: None)
        privacy_pages.Privacy.allow(page, "x.desktop", "camera", False)
        self.assertEqual(self.settings.get("privacy.apps"), {"x.desktop": {"camera": False}})

    def test_a_power_mode_that_failed_is_read_again(self):
        def fails(_name):
            raise OSError("no")
        self.patch(devices.system, "choose_mode", fails)
        redrawn = []
        page = self.page(loading=False, profiles=["balanced", "performance"], shown=lambda: redrawn.append(1))
        devices.Power.set_profile(page, Fake(selected=1), None)
        self.assertEqual(redrawn, [1])

    def test_the_overview_claims_no_devices_nearby(self):
        lines = collections.defaultdict(Fake)
        self.patch(desk, "run_async", lambda _read, show, _failed: show(({}, [], {"available": "", "checked": 0, "installed": "1"}, None, None)))
        self.patch(desk.Path, "glob", lambda *_a: iter([1]))
        labels = {k: mock.Mock() for k in desk.Home.SHOW}
        lines.update(labels)
        desk.Home.shown(self.page(lines=lines, state=mock.Mock()))
        self.assertNotIn("nearby", labels["bluetooth"].set_label.call_args[0][0])

    def test_quitting_during_the_countdown_takes_the_displays_back(self):
        quit_: list = []
        app = types.SimpleNamespace(connect=lambda name, fn: quit_.append((name, fn)) or 1, disconnect=lambda _i: quit_.clear(), get_active_window=lambda: None)
        self.patch(displays, "Adw", mock.Mock())
        self.patch(displays, "GLib", mock.Mock())
        before = self.settings.get("display.outputs")
        page = self.page(app=app, pending={"eDP-1": {"scale": 2.0}}, rects={}, apply_button=mock.Mock())
        displays.Display.apply(page)
        self.assertNotEqual(self.settings.get("display.outputs"), before)
        self.assertEqual(quit_[0][0], "shutdown")
        quit_[0][1](app)
        self.assertEqual(self.settings.get("display.outputs"), before)


if __name__ == "__main__":
    unittest.main()
