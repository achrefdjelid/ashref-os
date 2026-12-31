"""5.1.0: music and its words, what other players play, the lock screen's scene, windows that move into their icons."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
from ashref.core import config, liner, looks, motion, mpris, playing, theme, tunes, wfconfig  # noqa: E402


class Words(unittest.TestCase):
    def test_times_of_every_kind(self):
        got = tunes.parse_lrc("[ar:Somebody]\n[offset:+500]\n[00:10.5]one\n[00:20][01:00.25]twice\n[00:15.00]<00:15.10>a <00:15.50>b")
        self.assertEqual(got, [(10.0, "one"), (14.5, "a b"), (19.5, "twice"), (59.75, "twice")])
        self.assertEqual(tunes.parse_lrc("[ti:x]\nplain\n\nwords"), [(-1.0, "plain"), (-1.0, ""), (-1.0, "words")])

    def test_which_line_is_sung(self):
        lines = [(10.0, "a"), (20.0, "b")]
        self.assertEqual([tunes.line_at(lines, s) for s in (0, 10, 19.9, 20, 500)], [-1, 0, 0, 1, 1])
        self.assertEqual(tunes.line_at([(-1.0, "a")], 5), -1)
        self.assertEqual(tunes.line_at([], 5), -1)

    def test_there_and_back(self):
        lines = [(0.0, "a"), (75.5, "b"), (3601.25, "c")]
        self.assertEqual(tunes.parse_lrc(tunes.lrc(lines)), lines)
        self.assertEqual(tunes.lrc([(-1.0, "a"), (-1.0, "b")]), "a\nb")


class Others(unittest.TestCase):
    """What Spotify and web players tell is shown like our own."""
    SPOTIFY = {"PlaybackStatus": "Playing", "CanGoNext": True, "CanSeek": True, "Metadata": {
        "mpris:trackid": "/com/spotify/track/2X48", "mpris:length": 467586000, "mpris:artUrl": "https://i.scdn.co/image/ab67", "xesam:artist": ["Tame Impala"], "xesam:title": "Let It Happen"}}

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        for name in ("COVERS", "WORDS"):
            p = mock.patch.object(liner, name, self.home / name)
            p.start()
            self.addCleanup(p.stop)

    def test_only_ordinary_addresses(self):
        for url, good in (("https://i.scdn.co/image/a", True), ("https://lh3.googleusercontent.com/x=w544", True), ("http://i.scdn.co/a", False), ("https://192.168.1.1/a", False), ("https://[::1]/a", False),
                          ("https://localhost/a", False), ("https://box.lan/a", False), ("https://a.b.com:8443/a", False), ("https://u:p@a.com/a", False), ("file:///etc/passwd", False), ("https://[broken", False), ("", False)):
            self.assertEqual(liner.fit(url), good, url)

    def test_a_cover_is_fetched_once_and_must_be_a_picture(self):
        with mock.patch.object(liner, "_read", return_value=b"\xff\xd8\xffpicture") as read:
            path = liner.cover("https://a.com/1")
            self.assertEqual(Path(path).read_bytes(), b"\xff\xd8\xffpicture")
            self.assertEqual(liner.cover("https://a.com/1"), path)
            self.assertEqual(read.call_count, 1)
        with mock.patch.object(liner, "_read", return_value=b"<html>"):
            self.assertEqual(liner.cover("https://a.com/2"), "")
        with mock.patch.object(liner, "_read", side_effect=OSError):
            self.assertEqual(liner.cover("https://a.com/3"), "")

    def test_no_more_are_kept_than_agreed(self):
        with mock.patch.object(liner, "KEPT", 3):
            for n in range(6):
                liner._keep(liner.COVERS, f"{n}.jpg", b"x")
                os.utime(liner.COVERS / f"{n}.jpg", (n, n))
            self.assertEqual(sorted(p.name for p in liner.COVERS.iterdir()), ["3.jpg", "4.jpg", "5.jpg"])

    def test_words_fit_the_length(self):
        answers = {"get": None, "search": [{"duration": 300, "syncedLyrics": "[00:01.00]too long"}, {"duration": 201, "plainLyrics": "plain"}, {"duration": 202, "syncedLyrics": "[00:01.00]right"}]}
        with mock.patch.object(liner, "_ask", side_effect=lambda what, _a: answers[what]) as ask:
            self.assertEqual(liner.words("T", "A, B", "", 200), "[00:01.00]right")
            self.assertEqual(liner.words("t", "a, b", "", 200.3), "[00:01.00]right")
            self.assertEqual(ask.call_count, 2)
            self.assertEqual(ask.call_args.args[1]["artist_name"], "A")
            self.assertEqual(liner.words("", "A"), "")
        with mock.patch.object(liner, "_ask", side_effect=ValueError):
            self.assertEqual(liner.words("other", "A"), "")

    def test_the_desktop_fetches_a_cover_only_when_it_may(self):
        for may in (True, False):
            jobs, heard = [], []
            r = playing.Radio(None, lambda: may, lambda what, then: jobs.append(then))
            r.listen(lambda: heard.append(r.now["cover"]))
            r.take({"org.mpris.MediaPlayer2.spotify": playing.tell(self.SPOTIFY)})
            r.spread()
            self.assertEqual(len(jobs), int(may))                    # asked for once
            if may:
                jobs[0]("/tmp/c.jpg")
                self.assertEqual(heard[-1], "/tmp/c.jpg")

    def test_what_it_tells(self):
        t = playing.tell(self.SPOTIFY)
        self.assertEqual((t["title"], t["by"], round(t["length"]), t["seek"], t["track"]), ("Let It Happen", "Tame Impala", 468, True, "/com/spotify/track/2X48"))

    def test_our_own_words_go_out_with_the_song(self):
        self.assertEqual(mpris.metadata(1, "T", words="[00:01.00]x").unpack()["xesam:asText"], "[00:01.00]x")


class Settings(unittest.TestCase):
    OLD = ["clock", "weather", "performance", "storage", "calendar"]

    def test_the_music_card_comes_once_and_stays_away_when_sent_away(self):
        f = Path(tempfile.mkdtemp()) / "settings.json"
        f.write_text(json.dumps({"desktop.widgets": self.OLD}))
        s = config.Settings(f)
        self.assertIn("music", s.get("desktop.widgets"))
        s.set("desktop.widgets", self.OLD)
        self.assertEqual(config.Settings(f).get("desktop.widgets"), self.OLD)

    def test_the_dock_gets_music_once(self):
        now = config.SCHEMA["panel.pinned"].default
        old = [p for p in now if "Music" not in p]
        f = Path(tempfile.mkdtemp()) / "settings.json"
        f.write_text(json.dumps({"panel.pinned": old}))
        s = config.Settings(f)
        self.assertEqual(s.get("panel.pinned"), now)
        s.set("panel.pinned", old)
        self.assertEqual(config.Settings(f).get("panel.pinned"), old)

    def test_a_list_somebody_made_is_left(self):
        f = Path(tempfile.mkdtemp()) / "settings.json"
        f.write_text(json.dumps({"desktop.widgets": ["clock"]}))
        self.assertEqual(config.Settings(f).get("desktop.widgets"), ["clock"])


class Moving(unittest.TestCase):
    def test_what_the_compositor_does_not_know_is_not_written(self):
        mark = Path(tempfile.mkdtemp()) / "mark"
        with mock.patch.object(wfconfig, "glass_mark", return_value=mark):
            self.assertFalse(wfconfig.flows())
            mark.write_text("glass overview")
            self.assertFalse(wfconfig.flows())
            mark.write_text("flow glass overview")
            self.assertTrue(wfconfig.flows())
            text = wfconfig.render(config.Settings(mark.with_name("settings.json")))
            self.assertIn("animate/duration", text.split("spring = ")[1].splitlines()[0])       # into the icon: our own way, with our curve
            self.assertIn("vswipe/duration", text.split("settle = ")[1].splitlines()[0])

    def test_a_page_travels_anew_each_time(self):
        class W(set):
            has_css_class, add_css_class, remove_css_class = set.__contains__, set.add, set.discard
        w = W()
        motion.travel(w, "ahead")
        first = set(w)
        motion.travel(w, "ahead")
        self.assertNotEqual(first, set(w))
        self.assertEqual(len(w), 2)


class Lock(unittest.TestCase):
    def run_it(self, code, part=True, version="gtklock v4.0.0", mark=False, music="yes"):
        d = Path(tempfile.mkdtemp())
        (d / "part.so").write_text("x" if part else "")
        if not part:
            (d / "part.so").unlink()
        (d / "lock.ui").write_text("<interface/>")
        (d / "gtklock").write_text(f'#!/bin/sh\n[ "$1" = --version ] && {{ echo "{version}"; exit 0; }}\necho "$ASHREF_LOCK_MUSIC $*" > {d}/said; exit {code}\n')
        (d / "gtklock").chmod(0o755)
        if mark:
            (d / "ashref-lock-music").touch()
        script = (ROOT / "packaging/desktop/misc/lock-run").read_text().replace("/usr/lib/ashref/ashref-lock-music.so", str(d / "part.so"))
        r = subprocess.run(["sh", "-c", script, "lock-run", music, str(d / "lock.ui"), "--style", "a b"], env={"PATH": f"{d}:/usr/bin:/bin", "XDG_RUNTIME_DIR": str(d)})
        return r.returncode, (d / "said").read_text().strip().replace(str(d), "D"), (d / "ashref-lock-music").exists()

    def test_the_scene_is_loaded_and_left_out_after_a_fall(self):
        self.assertEqual(self.run_it(0), (0, "yes --modules D/part.so --layout D/lock.ui --style a b", False))
        self.assertEqual(self.run_it(139), (139, "yes --modules D/part.so --layout D/lock.ui --style a b", True))
        self.assertEqual(self.run_it(0, mark=True), (0, "yes --style a b", False))
        self.assertEqual(self.run_it(0, version="gtklock v5.0.1"), (0, "yes --style a b", False))
        self.assertEqual(self.run_it(0, part=False, music="no"), (0, "no --layout D/lock.ui --style a b", False))

    def test_the_layout_has_every_part_the_lock_screen_looks_for(self):
        tree = ET.fromstring((ROOT / "data/css/lock.ui").read_text())
        ids = {o.get("id") for o in tree.iter("object")}
        self.assertLessEqual({"window-box", "info-box", "time-box", "clock-label", "date-label", "body-revealer", "body-grid", "input-label", "input-field", "message-revealer", "message-scrolled-window", "message-box",
                              "unlock-button", "error-label", "warning-label"}, ids)
        field = next(o for o in tree.iter("object") if o.get("id") == "input-field")
        self.assertEqual({p.get("name"): p.text for p in field.findall("property")}["visibility"], "0")            # what is typed stays covered
        self.assertIn(("activate", "window_pw_check"), {(s.get("name"), s.get("handler")) for s in field.findall("signal")})
        self.assertIn("@who@", (ROOT / "data/css/lock.ui").read_text())

    def test_no_colour_is_left_out(self):
        self.assertFalse(re.search(r"@[a-z-]+@", theme.cover((ROOT / "data/css/lock.css").read_text(), "liquid")))

    def test_the_scene_never_reads_the_password(self):
        source = (ROOT / "src/lock/music.c").read_text()
        for word in ("gtk_entry_get_text(", "gtk_entry_get_buffer", "http", "g_socket"):
            self.assertNotIn(word, source.replace('"https://"', ""), word)

    def test_the_child_that_asks_for_the_password_always_ends(self):
        """gtklock waits for a child it forks; the graphics driver would keep that child from ending, and nobody could get in again."""
        source = (ROOT / "src/lock/music.c").read_text()
        self.assertIn("pthread_atfork(NULL, NULL, in_child);", source.split("void on_activation(")[1].split("\n}")[0])
        self.assertIn("on_exit(leave, NULL);", source)
        self.assertIn("alarm(30);", source)

    def test_what_is_typed_is_seen(self):
        """gtklock has made its window before it tells the scene: whoever waits for that never hears that something was typed."""
        made = (ROOT / "src/lock/music.c").read_text().split("void on_window_create(")[1].split("\n}")[0]
        self.assertIn("if(gtk_widget_get_realized(win->window)) on_window(win->window, v);", made)
        self.assertIn('<property name="invisible-char">●</property>', (ROOT / "data/css/lock.ui").read_text())

    def test_the_sign_in_screen_grows_with_the_display(self):
        from ashref.greeter import main
        self.assertEqual(main.larger("a { min-width: 40px; margin: -14px 0 1.5px; opacity: 0.4; color: rgba(1, 2, 3, 0.5); }", 2),
                         "a { min-width: 80px; margin: -28px 0 3px; opacity: 0.4; color: rgba(1, 2, 3, 0.5); }")

        class Display:
            def __init__(self, name, scale=1.0): self.name, self.scale = name, scale
            def get_connector(self): return self.name
            def get_scale(self): return self.scale
        with mock.patch.object(main.sizes, "connected", return_value=[("eDP-1", 2880, 1800, (302, 189)), ("HDMI-A-1", 1920, 1080, (530, 300))]), \
                mock.patch.object(main, "LOOK", ROOT / "nobody-has-chosen-yet.json"):
            self.assertEqual([main.fineness(d) for d in (Display("eDP-1"), Display("eDP-1", 2.0), Display("HDMI-A-1"), Display("DP-9"), None)], [2.0, 1.0, 1.0, 1.0, 1.0])

    def test_the_sign_in_screen_has_the_field_of_the_lock_screen(self):
        source, sheet = (ROOT / "src/ashref/greeter/main.py").read_text(), (ROOT / "data/css/greeter.css").read_text()
        self.assertIn('set_invisible_char("●")', source)
        for part in ("g-ring", "g-pill", "g-go", "g-entry", "g-form"):
            self.assertIn(part, source)
            self.assertIn("." + part, sheet)

    def test_the_volume_can_be_changed_there(self):
        source, shell = (ROOT / "src/lock/music.c").read_text(), (ROOT / "src/ashref/shell/main.py").read_text()
        for key in ("RaiseVolume", "LowerVolume", "Mute", "Play", "Next", "Prev"):
            self.assertIn("GDK_KEY_Audio" + key, source)
        self.assertIn('"Volume", g_variant_new("(s)"', source)
        self.assertIn('<method name="Volume"><arg type="s" direction="in"/><arg type="i" direction="out"/><arg type="b" direction="out"/></method>', shell)


class Bars(unittest.TestCase):
    """The title bars of programs that bring none of their own."""
    def rendered(self, look, scheme, known="flow glass frame"):
        with tempfile.TemporaryDirectory() as d:
            mark = Path(d) / "mark"
            mark.write_text(known)
            with mock.patch.object(wfconfig, "glass_mark", return_value=mark):
                s = config.Settings(mark.with_name("settings.json"))
                s.update({"appearance.template": look, "appearance.scheme": scheme})
                return wfconfig.render(s)

    def test_ours_takes_the_place_of_the_grey_one(self):
        plugins = self.rendered("atelier", "dark").split("plugins = ")[1].splitlines()[0].split()
        self.assertIn("ashref-frame", plugins)
        self.assertNotIn("decoration", plugins)
        plugins = self.rendered("atelier", "dark", "flow glass").split("plugins = ")[1].splitlines()[0].split()       # right after an update
        self.assertIn("decoration", plugins)
        self.assertNotIn("ashref-frame", plugins)

    def test_it_looks_like_the_template(self):
        known = {o.get("name") for o in ET.parse(ROOT / "src/wayfire/ashref-frame.xml").iter("option")}
        for look in looks.LOOKS:
            for scheme in ("dark", "light"):
                part = dict(line.split(" = ", 1) for line in self.rendered(look, scheme).split("[ashref-frame]\n")[1].split("\n\n")[0].splitlines() if " = " in line)
                self.assertEqual(set(part), known)
                back, text = ("#" + "".join(f"{round(float(x) * 255):02x}" for x in part[k].split()[:3]) for k in ("back", "text"))
                self.assertGreaterEqual(theme.contrast(back, text), 4.5, (look, scheme))


class Saver(unittest.TestCase):
    def session(self, d, percent, charging, profile):
        """One look at the battery in a session that has just begun; returns the mode it asks for."""
        from types import SimpleNamespace as N
        from ashref.shell import extras
        asked = []
        battery = {"charging": charging, "percent": percent, "to_empty": 0}
        status = N(battery=battery, profile=profile, profiles=["power-saver", "balanced", "performance"], set_quick=lambda on: None, set_profile=asked.append)
        with mock.patch.multiple(extras, SAVED=Path(d) / "a", LOOKED=Path(d) / "b"):
            me = N(shell=N(status=status, settings={"power.saver_at": 20}, calm_displays=lambda: None, notifications=N(post=lambda *a, **k: None)),
                   fed=None, speed=lambda: None, before=extras.saved_mode(), told=set())
            extras.Extras.power(me)
        return asked

    def test_the_usual_mode_comes_back_after_a_restart(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.session(d, 20, False, "performance"), ["power-saver"])
            self.assertEqual(self.session(d, 18, False, "power-saver"), [])                 # restarted, still low
            self.assertEqual(self.session(d, 94, False, "power-saver"), ["performance"])    # charged while it was off
            self.assertEqual(self.session(d, 90, False, "power-saver"), [])                 # chosen by hand after that: stays

    def test_a_computer_that_was_left_in_the_saver_is_put_right_once(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.session(d, 94, False, "power-saver"), ["balanced"])
            self.assertEqual(self.session(d, 94, False, "power-saver"), [])


class SmallThings(unittest.TestCase):
    """Found while everything was tried by hand."""
    def test_the_monitor_names_the_computer(self):
        from ashref.core import system
        self.assertIn('info.get("device")', (ROOT / "src/ashref/apps/monitor.py").read_text())
        self.assertIn("device", system.summary())

    def test_a_new_name_is_marked_when_the_entry_is_there(self):
        source = (ROOT / "src/ashref/core/ui.py").read_text().split("def prompt")[1].split("def pick_open")[0]
        self.assertIn('entry.connect_after("map"', source)

    def test_every_script_has_letters(self):
        for f in ("build/packages.list", "build/02-packages.sh"):
            self.assertIn("fonts-droid-fallback", (ROOT / f).read_text())


class Quick(unittest.TestCase):
    def test_full_speed_without_the_charger_while_somebody_is_there(self):
        from ashref.shell import extras
        self.assertEqual(config.Settings(Path("/nonexistent/settings.json")).get("power.quick"), "use")
        run, full = {"charging": False, "percent": 60}, {"charging": True, "percent": 60}
        self.assertTrue(extras.quick_now(run, "use", True))
        self.assertFalse(extras.quick_now(run, "use", False))
        self.assertTrue(extras.quick_now(run, "always", False))
        self.assertFalse(extras.quick_now(run, "never", True))
        for wished in ("use", "always"):
            self.assertFalse(extras.quick_now(full, wished, True))                      # the charger gives it already
            self.assertFalse(extras.quick_now({"charging": False, "percent": 20}, wished, True))

    def test_the_power_service_is_only_told_when_it_changes(self):
        from types import SimpleNamespace as N
        from ashref.shell import extras
        told = []
        shell = N(status=N(battery={"charging": False, "percent": 60}, profile="balanced", profiles=["balanced"], set_quick=told.append, set_boost=lambda on: None), settings={"power.quick": "use"}, windows=N(used=False, busy=False))
        me = N(shell=shell, quick=None, boost=False, until=0.0)
        for used in (False, True, True, True, False, False):
            shell.windows.used = used
            extras.Extras.speed(me)
        self.assertEqual(told, [False, True, False])
        shell.settings["power.quick"], me.quick, told[:] = "never", None, []
        shell.windows.used = True
        extras.Extras.speed(me)
        self.assertEqual(told, [])

    def test_at_its_fastest_while_it_is_touched(self):
        from ashref.shell import extras
        run, full, low = ({"charging": c, "percent": p} for c, p in ((False, 60), (True, 9), (False, 20)))
        for battery, wished, used, profile, wanted in ((run, "use", True, "balanced", True), (full, "use", True, "balanced", True), (None, "always", True, "balanced", True), (run, "use", False, "balanced", False),
                                                       (low, "use", True, "balanced", False), (run, "never", True, "balanced", False), (run, "use", True, "power-saver", False), (run, "use", True, "performance", False)):
            self.assertIs(extras.boost_now(battery, wished, used, profile), wanted, (battery, wished, used, profile))

    def test_at_its_fastest_until_what_was_started_is_there(self):
        from types import SimpleNamespace as N
        from ashref.shell import extras
        told, now = [], [100.0]
        shell = N(status=N(battery={"charging": False, "percent": 60}, profile="balanced", profiles=["balanced"], set_quick=lambda on: None, set_boost=told.append),
                  settings={"power.quick": "use"}, windows=N(used=False, busy=False))
        me = extras.Extras.__new__(extras.Extras)
        me.shell, me.quick, me.boost, me.waited = shell, None, False, 0
        timers = []
        with mock.patch.object(extras.time, "monotonic", lambda: now[0]), mock.patch.object(extras.GLib, "timeout_add", lambda ms, f: timers.append((ms, f)) or len(timers)), \
                mock.patch.object(extras.GLib, "source_remove"):
            me.hurry(8)
            now[0] += 2
            me.arrived()                                   # the window is there: a little longer, and no more
            self.assertEqual((told, timers[-1][0]), ([True], 1520))
            self.assertEqual(me.still, now[0] + 1.5)       # and nothing else is made ready meanwhile
            now[0] += 0.5
            me.arrived()
            self.assertEqual(len(timers), 2)
            now[0] += 1.2
            timers[-1][1]()
            self.assertEqual(told, [True, False])
            me.hurry(12, True)                             # the desktop itself: a window that opens meanwhile does not end it
            me.arrived()
            me.hurry(8)
        self.assertEqual((told, me.until, me.still), ([True, False, True], now[0] + 12, now[0] + 8))
        self.assertIn("time.monotonic() > self.extras.still", (ROOT / "src/ashref/shell/main.py").read_text().split("def ready_panels")[1].split("\n    def ")[0])

    def test_no_picture_is_read_while_a_page_is_drawn(self):
        """Neither one that is kept nor, after an update, the theme's: the page asks, draws nothing, and is told."""
        import tempfile
        import time
        from types import SimpleNamespace as N
        from ashref.core import picture
        from ashref.core.ui import GLib, Gtk
        with tempfile.TemporaryDirectory() as d:
            png = Path(d, "a.png")
            picture.GdkPixbuf.Pixbuf.new(picture.GdkPixbuf.Colorspace.RGB, True, 8, 64, 64).savev(str(png), "png", [], [])
            broken = Path(d, "b.png")
            broken.write_text("no picture")
            found = lambda name, *_a: N(get_file=lambda: N(get_path=lambda: str(png if name == "a" else broken)), is_symbolic=lambda: False)
            theme = N(lookup_icon=found, connect=lambda *_: None)
            loop = GLib.MainContext.default()

            def until(what):
                end = time.monotonic() + 5
                while not what() and time.monotonic() < end:
                    loop.iteration(False)
                self.assertTrue(what())
            fresh = {k: type(getattr(picture, k))() for k in ("_held", "_asked", "_known", "_rough", "_broken")}
            slow, make = [False], picture.make
            with mock.patch.multiple(picture, FOLDER=Path(d, "kept"), _themes=[theme], **fresh), mock.patch.object(picture.Gdk.Display, "get_default"), \
                    mock.patch.object(Gtk.IconTheme, "get_for_display", return_value=theme), \
                    mock.patch.object(picture, "make", side_effect=lambda *a: (until_free(), make(*a))):
                def until_free():
                    while slow[0]:
                        time.sleep(0.002)
                told, slow[0] = [], True
                ask = lambda name: picture.get(None, name, 20, lambda: told.append(name), patient=True)
                self.assertIsNone(ask("a"))
                until(lambda: told)                                           # the theme's is read; the right one is still being made
                self.assertEqual(ask("a").get_width(), 64)
                slow[0] = False
                until(lambda: len(told) == 2)
                self.assertEqual((ask("a").get_width(), dict(picture._rough), dict(picture._asked)), (20, {}, {}))
                picture._held.clear()                                         # the next start: kept, only to be read
                self.assertIsNone(ask("a"))
                until(lambda: len(told) == 3)
                self.assertEqual(ask("a").get_width(), 20)
                self.assertIsNone(ask("b"))                                   # nobody can read it: the theme says what is shown, and it is not tried again
                until(lambda: told[-1] == "b")
                self.assertIsNotNone(ask("b"))
                self.assertFalse(picture._asked)

    def test_the_chosen_mode_stays_the_chosen_one(self):
        from ashref.core import system
        ours, other = [{"ApplicationId": system.HOLDER}], [{"ApplicationId": "a.game"}]
        self.assertEqual([system.chosen("performance", h) for h in (ours, other, [])], ["balanced", "performance", "performance"])
        self.assertEqual(system.chosen("power-saver", ours), "power-saver")
        told = []
        with mock.patch.object(system, "prop", return_value=ours), mock.patch.object(system, "call", side_effect=lambda *a, **k: told.append(a[-1].unpack())):
            system.choose_mode("performance")
            system.choose_mode("power-saver")
        self.assertEqual(told, ["balanced", "performance", "power-saver"])

    def test_what_the_service_says_is_understood(self):
        from types import SimpleNamespace as N
        from ashref.core import system
        from ashref.shell import status
        said = {"ActiveProfile": "performance", "ActiveProfileHolds": [{"ApplicationId": system.HOLDER, "Profile": "performance"}],
                "Profiles": [{"Profile": n, "CpuDriver": "intel_pstate"} for n in ("performance", "balanced", "power-saver")]}
        me = N(profile="", profiles=[], emit=lambda *_: None)
        with mock.patch.object(system, "call", return_value=said), mock.patch.object(status, "run_async", lambda work, done, _failed: done(work())):
            status.Status.load_profiles(me)
        self.assertEqual((me.profile, me.profiles), ("balanced", ["power-saver", "balanced", "performance"]))

    def test_the_speed_is_held_once_and_let_go(self):
        from types import SimpleNamespace as N
        from ashref.core import system
        from ashref.shell import status
        told = []

        def call(_n, _p, _i, method, _s, *args, **_k):
            told.append((method, args[-1]))
            if len(told) == 2:
                raise system.SystemProblem("gone")
            return 0                                   # a number like any other
        me = N(boost=True, _hold=None)
        with mock.patch.object(system, "call", call):
            for me.boost in (True, True, False, False, True):
                status.Status._follow_boost(me)
        self.assertEqual([m for m, _ in told], ["HoldProfile", "ReleaseProfile", "HoldProfile"])

    def test_the_compositor_says_when_and_nothing_else(self):
        source = (ROOT / "src/wayfire/overview.cpp").read_text()
        self.assertEqual(source.count("send_json"), 1)
        self.assertIn('{{"event", "ashref-in-use"}, {"used", used}, {"busy", busy}, {"types", types}}', source)
        self.assertIn("key      = [=] (auto) { typed(); }", source)                 # that somebody writes, never what


if __name__ == "__main__":
    unittest.main()
