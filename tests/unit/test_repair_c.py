"""The parts in C and C++: what a program may send the compositor, gestures on the locked screen, the covers and the finger on the lock screen.

The sources themselves are compiled, each with a small piece around it that stands for the desktop. Without a compiler and the headers those tests are left out.
"""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NEAR = ROOT.parent / "toolroot/in.sh"                      # runs a command with a compiler that isn't installed in the system
GTK = "$(pkg-config --cflags gtk+-3.0 epoxy)"
GTK_LIBS = "$(pkg-config --libs gtk+-3.0 epoxy) -lm"


def shell(line, folder):
    start = [] if shutil.which("g++") and shutil.which("pkg-config") else [str(NEAR)]
    return subprocess.run([*start, "sh", "-c", line], cwd=folder, capture_output=True, text=True, timeout=120)


def can(line):
    try:
        return shell(line, "/").returncode == 0
    except OSError:
        return False


CPP, C = can("g++ --version"), can("gcc --version && pkg-config --exists gtk+-3.0 epoxy")
JSON = CPP and can("echo '#include <nlohmann/json.hpp>' | g++ -std=c++17 -E -x c++ - -o /dev/null")


class Compiled(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def said(self, name, text, command):
        """What the compiled piece writes, line by line."""
        (self.dir / name).write_text(text)
        done = shell(f"{command} && ./piece", self.dir)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        return done.stdout.split("\n")[:-1]


class Compositor(Compiled):
    @unittest.skipUnless(JSON, "no compiler or no nlohmann-json here")
    def test_a_strange_message_does_not_end_the_session(self):
        source = (ROOT / "src/wayfire/overview.cpp").read_text()
        asked = re.search(r'register_method\("ashref-overview/show".*?get_active_output\(\), (.+?)\);\n', source, re.S)[1]
        helper = re.search(r"    static bool is_wanted\(.*?\n    \}\n", source, re.S)
        text = "#include <iostream>\n#include <nlohmann/json.hpp>\n" + (helper[0] if helper else "") + """
int main()
{
    for (auto text : {"null", "[]", "7", "{}", "{\\"wanted\\": 3}", "{\\"wanted\\": null}", "{\\"wanted\\": true}", "{\\"wanted\\": false}"})
    {
        nlohmann::json data = nlohmann::json::parse(text);
        try { std::cout << (""" + asked + """) << "\\n"; } catch (std::exception& e) { std::cout << "thrown\\n"; }
    }
}
"""
        self.assertEqual(self.said("piece.cpp", text, "g++ -std=c++17 -o piece piece.cpp"), ["1"] * 7 + ["0"])

    STAND_IN = """#pragma once
#include <functional>
#include <iostream>
#include <map>
#include <memory>
#include <string>
struct wlr_pointer_swipe_begin_event { uint32_t fingers; };
struct wlr_pointer_swipe_update_event { double dx, dy; };
namespace wf
{
struct plugin_interface_t { virtual void init() {} virtual ~plugin_interface_t() = default; };
template<class T> struct input_event_signal { T *event; };
namespace signal { template<class T> struct connection_t { std::function<void(T*)> call; template<class F> connection_t(F f) : call(f) {} }; }
namespace ipc { struct method_repository_t { void call_method(std::string name, std::map<std::string, bool> data) { std::cout << name << " " << data["wanted"] << "\\n"; } }; }
namespace shared_data { template<class T> struct ref_ptr_t { T it; T *operator ->() { return &it; } }; }
struct output_t { bool locked = false; bool is_inhibited() const { return locked; } };
struct seat_t { output_t *active; output_t *get_active_output() { return active; } };
struct core_t
{
    std::unique_ptr<seat_t> seat = std::make_unique<seat_t>();
    signal::connection_t<input_event_signal<wlr_pointer_swipe_begin_event>> *begin;
    signal::connection_t<input_event_signal<wlr_pointer_swipe_update_event>> *update;
    void connect(decltype(begin) c) { begin = c; }
    void connect(decltype(update) c) { update = c; }
    void run(std::string command) { std::cout << command.substr(command.rfind(' ') + 1) << "\\n"; }
};
inline core_t& get_core() { static core_t core; return core; }
}
#define DECLARE_WAYFIRE_PLUGIN(name) using the_plugin = name;
"""

    @unittest.skipUnless(CPP, "no compiler here")
    def test_fingers_open_nothing_behind_the_locked_screen(self):
        source = (ROOT / "src/wayfire/swipe.cpp").read_text()
        (self.dir / "stand-in.hpp").write_text(self.STAND_IN)
        for name in re.findall(r"#include <(wayfire/.+?)>", source):
            (self.dir / name).parent.mkdir(parents=True, exist_ok=True)
            (self.dir / name).write_text('#include "stand-in.hpp"\n')
        text = source + """
static void swipe(uint32_t fingers, double dy)
{
    wlr_pointer_swipe_begin_event b{fingers};
    wf::input_event_signal<wlr_pointer_swipe_begin_event> begin{&b};
    wf::get_core().begin->call(&begin);
    for (int i = 0; i < 10; i++)
    {
        wlr_pointer_swipe_update_event u{0, dy};
        wf::input_event_signal<wlr_pointer_swipe_update_event> update{&u};
        wf::get_core().update->call(&update);
    }
}

int main()
{
    wf::output_t display;
    the_plugin plugin;
    plugin.init();
    auto all = [&] (const char *when) { std::cout << when << "\\n"; swipe(3, -10); swipe(3, 10); swipe(4, -10); swipe(4, 10); };
    wf::get_core().seat->active = &display;
    all("open");
    display.locked = true;
    all("locked");
    wf::get_core().seat->active = nullptr;
    all("no display");
    display.locked = false;
    wf::get_core().seat->active = &display;
    all("open again");
}
"""
        four = ["apps-open", "apps-close", "ashref-overview/show 1", "ashref-overview/show 0"]
        self.assertEqual(self.said("piece.cpp", text, "g++ -std=c++17 -I. -o piece piece.cpp"), ["open", *four, "locked", "no display", "open again", *four])


class Lock(Compiled):
    MUSIC = f'#include "{ROOT}/src/lock/music.c"' + """
void finger_begin(void (*say)(const char *, gboolean), void (*open)(void)) { (void)say; (void)open; }
static void got(GObject *o, GAsyncResult *r, gpointer d) { (void)o; Art *a = g_task_propagate_pointer(G_TASK(r), NULL); puts(a ? "cover" : "none"); if(a) art_free(a); *(gboolean *)d = TRUE; }
static void picture(int w, int h) {
	GdkPixbuf *p = gdk_pixbuf_new(GDK_COLORSPACE_RGB, FALSE, 8, w, h);
	gdk_pixbuf_fill(p, 0x336699ff);
	gdk_pixbuf_save(p, "cover.png", "png", NULL, NULL);
	gboolean done = FALSE;
	GTask *t = g_task_new(NULL, NULL, got, &done);
	g_task_set_task_data(t, g_strdup("cover.png"), g_free);
	g_task_run_in_thread(t, art_work);
	while(!done) g_main_context_iteration(NULL, TRUE);
}
static void start(void) {
	S.views = g_ptr_array_new();
	S.lines = g_array_new(FALSE, FALSE, sizeof(Line));
	S.mix = 1;
	S.art = g_strdup("");
	S.dots_w = 2 * SOFT_W;
	S.dots_h = 2 * SOFT_H;
}
/* What a player says of a song, and then all that follows from it. */
static void song(const char *path) {
	take_art(path);
	while(g_main_context_iteration(NULL, FALSE));
}
"""
    BUILD = f"gcc -std=gnu11 -o piece piece.c {GTK} {GTK_LIBS}"

    @unittest.skipUnless(C, "no compiler or no GTK 3 headers here")
    def test_a_cover_like_a_thread_is_none(self):
        text = self.MUSIC + "int main(void) { start(); picture(10, 200); picture(200, 10); picture(20, 20); picture(32, 18); picture(18, 32); }\n"
        self.assertEqual(self.said("piece.c", text, self.BUILD), ["none", "none", "cover", "cover", "cover"])

    @unittest.skipUnless(C, "no compiler or no GTK 3 headers here")
    def test_songs_without_a_cover_do_not_begin_anew_at_every_message(self):
        text = self.MUSIC + """
static void tell(void) { printf("%d %d %g\\n", S.shown, S.art_id, S.mix); }
int main(void) {
	start();
	S.there = TRUE;
	song(NULL); tell();                            /* the first song, without a cover: shown at once */
	song(NULL); song(NULL); tell();
	g_free(S.art); S.art = g_strdup("/tmp/cover"); /* one with a cover plays, and after it one without */
	S.cover = cairo_image_surface_create(CAIRO_FORMAT_RGB24, 1, 1);
	S.soft = cairo_image_surface_create(CAIRO_FORMAT_RGB24, 1, 1);
	song(NULL); tell();
	S.mix = 0.5;
	song(NULL); tell();
	puts(S.old_soft ? "the last light fades" : "the last light is gone");
	S.shown = FALSE; S.url = g_strdup("https://"); /* a cover that is still being fetched is waited for */
	song(NULL); tell();
}
"""
        self.assertEqual(self.said("piece.c", text, self.BUILD), ["1 0 1", "1 0 1", "1 1 0", "1 1 0.5", "the last light fades", "0 1 0.5"])

    @unittest.skipUnless(C, "no compiler or no GTK 3 headers here")
    def test_the_reader_is_asked_by_one_timer_only(self):
        """The service ends while it is asked: its going plans a try, and then the call that was never answered comes back as an error."""
        text = """#include <gtk/gtk.h>
#define G_DBUS_PROXY(o) ((GDBusProxy *)(void *)(o))
#define g_dbus_proxy_call_finish(p, r, e) (g_set_error_literal((e), G_IO_ERROR, G_IO_ERROR_FAILED, "gone"), (GVariant *)NULL)
#define g_dbus_proxy_get_name_owner(p) ((char *)NULL)
""" + f'#include "{ROOT}/src/lock/finger.c"' + """
int main(void) {
	F.device = (GDBusProxy *)(void *)g_object_new(G_TYPE_OBJECT, NULL);
	F.claimed = TRUE;
	on_owner(G_OBJECT(F.device), NULL, NULL);
	guint first = F.again;
	started(G_OBJECT(F.device), NULL, NULL);
	printf("%d %d %d\\n", first != 0, g_main_context_find_source_by_id(NULL, first) != NULL, F.again && F.again != first && g_main_context_find_source_by_id(NULL, F.again));
	(void)finger_begin;
}
"""
        self.assertEqual(self.said("piece.c", text, self.BUILD), ["1 0 1"])

    def test_nothing_behind_the_lock_screen_can_show_through(self):
        source = (ROOT / "src/lock/music.c").read_text()
        self.assertRegex(source, r'"window\.np-own \{ background-image: none; background-color: #[0-9a-f]{6}; \}"')


if __name__ == "__main__":
    unittest.main()
