"""Repairs around the containers, the account files, the extensions' reports and the audit log."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from ashref.core import extensions as ext, fence, guard, snapshots, trial  # noqa: E402

try:
    from ashref.daemon import ashrefd
    from ashref.shell import extensions as runner
    from ashref.core.ui import Gio, GLib
except (ImportError, ValueError):
    ashrefd = runner = None

BOXES = bool(shutil.which("bwrap")) and subprocess.run(["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True).returncode == 0
boxes = unittest.skipUnless(BOXES, "no containers here")
scopes = unittest.skipUnless(BOXES and fence.scopes(), "no containers or no scopes here")
CALL = "import socket,sys\ns=socket.socket(socket.AF_UNIX)\ntry: s.connect('\\0'+sys.argv[1]); print('REACHED')\nexcept OSError as e: print('blocked')\n"


class Temp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def listen(self):
        """A socket without a file, such as the X11 display has."""
        name = f"ashref-test-{os.getpid()}-{time.monotonic_ns()}"
        s = socket.socket(socket.AF_UNIX)
        self.addCleanup(s.close)
        s.bind("\0" + name)
        s.listen(8)
        return name


class Kernel:
    """Answers the three calls of scope() as told."""
    def __init__(self, ruleset=0, prctl=0, restrict=0):
        self.answers, self.prctl = {fence.RULESET: ruleset, fence.RESTRICT: restrict}, lambda *_a: prctl

    def syscall(self, number, *_a):
        return self.answers[number.value]


class Scope(Temp):
    def test_every_answer_of_the_kernel_counts(self):
        for wrong in ({"ruleset": -1}, {"prctl": -1}, {"restrict": -1}):
            fd = os.open("/dev/null", os.O_RDONLY)
            with mock.patch.object(fence, "_kernel", lambda w={"ruleset": fd, **wrong}: Kernel(**w)):
                self.assertFalse(fence.scope(), wrong)
            if "ruleset" in wrong:
                os.close(fd)
            else:
                self.assertRaises(OSError, os.fstat, fd)               # the rules are not left open
        for version, there in ((-1, False), (5, False), (6, True), (7, True)):
            with mock.patch.object(fence, "_kernel", lambda v=version: Kernel(ruleset=v)):
                self.assertEqual(fence.scopes(), there)

    def test_an_old_kernel(self):
        told = []
        with mock.patch.object(fence, "scope", lambda: False), mock.patch.object(os, "execvp", lambda *a: told.append(a)), mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": ""}), mock.patch.object(sys, "stderr") as err:
            self.assertEqual(fence.main(["x", "bwrap", "--unshare-all", "--share-net", "--", "true"]), 1)
            self.assertIn("so it was not started", "".join(c.args[0] for c in err.write.call_args_list))
            self.assertEqual(fence.main(["--scope", "true"]), 1)
            self.assertEqual(told, [])
            fence.main(["x", "bwrap", "--unshare-all", "--", "true", "--share-net"])           # without the internet all is as before
            self.assertEqual(len(told), 1)

    def sandbox(self, *argv):
        """The real script, with the starter of this source in place of the installed one."""
        home, starter, script = self.dir / "home", self.dir / "fence", self.dir / "sandbox"
        home.mkdir(exist_ok=True)
        starter.write_text(f'#!/bin/sh\nPYTHONPATH="{ROOT}/src" exec python3 -m ashref.core.fence "$@"\n')
        starter.chmod(0o755)
        text = (ROOT / "packaging/desktop/bin/ashref-sandbox").read_text()
        self.assertIn("/usr/lib/ashref/ashref-fence", text)
        script.write_text(text.replace("/usr/lib/ashref/ashref-fence", str(starter)))
        env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": str(self.dir)}
        return subprocess.run(["bash", str(script), *argv], env=env, capture_output=True, text=True, timeout=20)

    @scopes
    def test_ordinary_programs_still_start_in_the_sandbox(self):
        for net in ((), ("--network",)):
            r = self.sandbox(*net, "/bin/true")
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            r = self.sandbox(*net, "sh", "-c", "echo hi > a; sort a; ls /proc/net/dev")
            self.assertEqual((r.returncode, r.stdout), (0, "hi\n/proc/net/dev\n"), r.stderr)

    @scopes
    def test_a_sandbox_with_the_internet_reaches_no_socket_without_a_file(self):
        name = self.listen()
        self.assertEqual(subprocess.run([sys.executable, "-c", CALL, name], capture_output=True, text=True).stdout, "REACHED\n")
        r = self.sandbox("--network", "python3", "-c", CALL, name)
        self.assertEqual(r.stdout, "blocked\n", r.stderr)
        own = "import socket\na=socket.socket(socket.AF_UNIX); a.bind('\\0own'); a.listen(); b=socket.socket(socket.AF_UNIX); b.connect('\\0own'); print('fine')"
        self.assertEqual(self.sandbox("--network", "python3", "-c", own).stdout, "fine\n")

    def extension(self, may, code):
        folder = self.dir / "x"
        folder.mkdir(exist_ok=True)
        (folder / "main.py").write_text(code)
        x = types.SimpleNamespace(id="org.example.x", may=may, folder=folder, run="main.py")
        with mock.patch.object(ext, "data_of", lambda _i: self.dir):
            return ext.container(x, self.dir)

    @scopes
    def test_an_extension_with_the_internet(self):
        name = self.listen()
        args = self.extension(["internet"], CALL.replace("sys.argv[1]", repr(name)))
        r = subprocess.run(args, capture_output=True, text=True, timeout=20, preexec_fn=ext.limits)
        self.assertEqual(r.stdout, "blocked\n", r.stderr)
        self.assertEqual(self.extension([], "")[0], "bwrap")

    @boxes
    def test_an_extension_can_not_start_programs_without_end(self):
        code = "import os,time\nn=0\ntry:\n  while n<400:\n    if not os.fork(): time.sleep(5); os._exit(0)\n    n+=1\nexcept OSError: pass\nprint(n)"
        r = subprocess.run(self.extension([], code), capture_output=True, text=True, timeout=20, preexec_fn=ext.limits)
        self.assertTrue(200 < int(r.stdout) < ext.PROCESSES, r.stdout + r.stderr)

    def test_a_trial_with_the_internet(self):
        t = types.SimpleNamespace(home=self.dir, folder=self.dir, layer=self.dir, internet=True, argv=["true"])
        self.assertIn("--scope", trial.container(t, {}, self.dir))
        t.internet = False
        self.assertEqual(trial.container(t, {}, self.dir)[0], "bwrap")
        t.internet = True
        with mock.patch.object(fence, "scopes", lambda: False), mock.patch.object(trial.subprocess, "Popen") as popen, self.assertRaisesRegex(OSError, "without the internet"):
            trial.Run(t).start({})
        popen.assert_not_called()


LIMITED = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from ashref.core import guard
top = Path(sys.argv[2])
home, run = top / "home", top / "run"
ready, theirs = os.pipe()

guard.let_go_afterwards(home, guard.hold(home, run / "held"), ready)
os.set_inheritable(ready, True)
args = guard.container("a.desktop", {**guard.ALL, "camera": False}, [], {}, home, run, run / "bus", top / "tmp")
args[1:1] = ["--sync-fd", str(ready)]
os.execvp("bwrap", [*args, "sh", "-c", sys.argv[3]])
"""


class Limited(Temp):
    def setUp(self):
        super().setUp()
        for n in ("home", "run", "tmp"):
            (self.dir / n).mkdir()
        (self.dir / "run/bus").touch()
        self.home = self.dir / "home"

    def begin(self, script):
        p = subprocess.Popen([sys.executable, "-c", LIMITED, str(ROOT / "src"), str(self.dir), script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.PIPE, text=True, env={**os.environ, "HOME": str(self.home)})
        self.addCleanup(lambda: (p.stdin.close(), p.kill() if p.poll() is None else None, p.wait(), p.stdout.close()))
        return p

    def files(self):
        return sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*") if not p.is_dir())

    def settled(self, want):
        end = time.monotonic() + 5
        while self.files() != want and time.monotonic() < end:
            time.sleep(0.02)
        self.assertEqual(self.files(), want)

    PLANT = " ".join(f"(echo evil > {n}) 2>/dev/null && echo PLANTED {n}; rm -f {n} 2>/dev/null; [ -e {n} ] || echo GONE {n};" for n in guard.FIXED_FILES) \
        + " ".join(f"(mkdir -p {n} && echo evil > {n}/x) 2>/dev/null && echo PLANTED {n};" for n in guard.FIXED_FOLDERS)

    @boxes
    def test_nothing_that_starts_by_itself_can_be_planted(self):
        (self.home / ".profile").write_text("mine\n")
        p = self.begin(self.PLANT + "echo data > note; echo over")
        said = p.communicate(timeout=20)[0]
        self.assertEqual(said, "over\n")
        self.settled([".profile", "note"])                             # nothing of ours stays in the real home
        self.assertEqual((self.home / ".profile").read_text(), "mine\n")
        for n in guard.FIXED_FOLDERS:
            self.assertEqual((self.home / n).stat().st_mode & 0o777, 0o700, n)

    @boxes
    def test_the_folder_around_it_can_not_be_put_aside(self):
        (self.home / ".config/autostart").mkdir(parents=True)
        p = self.begin("mv .config aside 2>/dev/null && echo MOVED; echo data > .config/own; mv .config/own .config/own2 && echo over")
        self.assertEqual(p.communicate(timeout=20)[0], "over\n")
        self.assertEqual((self.home / ".config/own2").read_text(), "data\n")

    @boxes
    def test_the_last_one_tidies_up(self):
        wait = "echo in; read x; (echo evil > .bash_aliases) 2>/dev/null && echo PLANTED; echo out"
        a, b = self.begin(wait), self.begin(wait)
        self.assertEqual((a.stdout.readline(), b.stdout.readline()), ("in\n", "in\n"))
        a.stdin.write("\n"), a.stdin.flush()
        self.assertEqual(a.stdout.readline(), "out\n")
        a.wait(10)
        time.sleep(0.3)
        self.assertIn(".bash_aliases", self.files())                   # the other one still needs it
        b.stdin.write("\n"), b.stdin.flush()
        self.assertEqual(b.stdout.readline(), "out\n")
        self.settled([])

    def test_what_a_person_wrote_stays(self):
        fd = guard.hold(self.home, self.dir / "run/held")
        (self.home / ".zshrc").write_text("mine\n")
        guard.let_go(self.home, fd)
        os.close(fd)
        self.assertEqual(self.files(), [".zshrc"])

    def test_the_shell_reads_the_same_as_without(self):
        (self.home / ".profile").write_text("echo from-profile\n")
        shell = lambda: subprocess.run(["bash", "--login", "-c", "true"], env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=10).stdout  # noqa: E731
        before, fd = shell(), guard.hold(self.home, self.dir / "run/held")
        self.assertIn("from-profile", before)
        self.assertEqual(shell(), before)
        (self.home / ".bash_profile").unlink()
        self.assertEqual(shell(), before)
        os.close(fd)

    def test_the_lists(self):
        self.assertIn(".config/ashref-release", guard.SECRET)
        self.assertLessEqual({".bash_aliases", ".local/lib"}, set(guard.FIXED))
        (self.home / ".config/ashref-release").mkdir(parents=True)
        a = guard.container("a.desktop", {**guard.ALL, "camera": False}, [], {}, self.home, self.dir / "run", self.dir / "run/bus", self.dir / "tmp")
        self.assertEqual(a[a.index(str(self.home / ".config/ashref-release")) - 1], "--tmpfs")

    def test_a_limit_flatpak_did_not_take_is_told(self):
        entry = self.dir / "e.desktop"
        entry.write_text("[Desktop Entry]\nX-Flatpak=org.a.B\n")
        settings = types.SimpleNamespace(get=lambda _k: {"org.a.B.desktop": {"internet": False}})
        for bad, told in ((None, False), ("--unshare=network", True), ("permission-set", True)):
            def run(args, bad=bad, **_kw):
                wrong = bad in args
                return subprocess.CompletedProcess(args, int(wrong), "", "error: no room\n" if wrong else "")
            with mock.patch.object(guard, "original", lambda _i: entry), mock.patch.object(guard, "silence"), mock.patch.object(guard.subprocess, "run", run):
                if told:
                    with self.assertRaisesRegex(OSError, "may not hold: error: no room"):
                        guard.apply(settings, "org.a.B.desktop")
                    guard.refresh(settings)                            # the round after an update goes on all the same
                else:
                    guard.apply(settings, "org.a.B.desktop")


class Accounts(Temp):
    PASSWD = "root:x:0:0::/root:/bin/sh\n{}nobody:x:65534:65534::/:/bin/false\nann:x:1000:1000::/home/ann:/bin/bash\n"

    def test_a_deleted_account_stays_deleted(self):
        root, old = self.dir / "root", self.dir / "root" / snapshots.STORE / "20260101-000000"
        both = {"passwd": (self.PASSWD.format(""), self.PASSWD.format("cups:x:110:120::/:/bin/false\n") + "gone:x:1001:1001::/home/gone:/bin/bash\n"),
                "group": ("root:x:0:\nann:x:1000:\n", "root:x:0:\nlp:x:7:\nann:x:1000:\ngone:x:1001:\n"),
                "shadow": ("root:!:1::::::\nann:$y$new:1::::::\n", "root:!:1::::::\nann:$y$old:1::::::\ncups:!:1::::::\ngone:$y$hash:1::::::\n"),
                "gshadow": ("root:*::\nann:!::\n", "root:*::\nlp:!::\nann:!::\ngone:!::\n")}
        for name, (now, then) in both.items():
            for folder, text in ((root, now), (old, then)):
                (folder / "etc").mkdir(parents=True, exist_ok=True)
                (folder / "etc" / name).write_text(text)
        s = snapshots.Snapshots(root)
        with mock.patch.object(snapshots, "_run", lambda *_a, **_k: ""), mock.patch.object(s, "folder", lambda _i: old), mock.patch.object(snapshots, "STATE", ()), mock.patch.object(snapshots, "LINKED", ()), mock.patch.object(os, "sync"):
            s.restore("20260101-000000")
        got = {n: (root / "etc" / n).read_text() for n in both}
        self.assertNotIn("gone", "".join(got.values()))
        self.assertIn("\ncups:x:110:", got["passwd"])
        self.assertIn("\ncups:!:", got["shadow"])
        self.assertIn("\nlp:x:7:", got["group"])
        self.assertIn("\nlp:!:", got["gshadow"])
        self.assertIn("ann:$y$new:", got["shadow"])
        self.assertNotIn("$y$old", got["shadow"])
        self.assertEqual(got["passwd"].count("nobody:"), 1)


@unittest.skipUnless(runner, "needs PyGObject")
class Reports(Temp):
    def reader(self):
        r = runner.Runner.__new__(runner.Runner)
        r.heard, r.why, r.done, r.said, r.rest = [], "", False, [], b""
        r.x, r.shell = types.SimpleNamespace(id="x", may=(), provides=()), types.SimpleNamespace(log=mock.Mock())
        r.hear = r.heard.append
        r.fail = lambda why: (setattr(r, "why", why), setattr(r, "done", True))
        out, into = os.pipe()
        r.lines = Gio.UnixInputStream.new(out, True)
        r.next(r.lines)
        return r, into

    def turn(self, until, seconds=5):
        end = time.monotonic() + seconds
        while not until() and time.monotonic() < end:
            GLib.MainContext.default().iteration(False) or time.sleep(0.002)
        self.assertTrue(until())

    def test_a_line_without_end_is_stopped_early(self):
        r, into = self.reader()
        sent = []

        def write():
            try:
                while sum(sent) < 8 * 2**20:
                    sent.append(os.write(into, b"a" * 65536))
            except BrokenPipeError:
                pass
        t = threading.Thread(target=write, daemon=True)
        t.start()
        self.turn(lambda: r.done)
        self.assertIn("too much at once", r.why)
        self.assertLess(len(r.rest), 3 * runner.LONGEST)
        r.lines.close()
        t.join(5)
        self.assertLess(sum(sent), 2**20)
        os.close(into)

    def test_lines_in_pieces_and_several_at_once(self):
        r, into = self.reader()
        os.write(into, b'{"a": 1}\n{"b": 2}\n{"c"')
        self.turn(lambda: len(r.heard) == 2)
        os.write(into, b': "\xc3')
        self.turn(lambda: r.rest.endswith(b"\xc3"))
        os.write(into, b'\xa9"}\n{"last": 1}')
        os.close(into)                                                 # the last line needs no end
        self.turn(lambda: len(r.heard) == 4)
        self.assertEqual((r.heard, r.why), ([{"a": 1}, {"b": 2}, {"c": "é"}, {"last": 1}], ""))

    def test_a_report_that_can_not_be_read_does_not_silence_it(self):
        r, into = self.reader()
        r.hear = lambda m: r.heard.append(float(m["n"]))
        os.write(into, b'{"n": 1' + b"0" * 400 + b"}\n" + b"[" * 60000 + b"\nnonsense\n" + b'{"n": 2}\n')
        self.turn(lambda: r.heard == [2.0])
        os.close(into)

    def test_a_flood_is_stopped(self):
        r, into = self.reader()
        os.write(into, b"{}\n" * (runner.FLOOD + 50))
        self.turn(lambda: r.done)
        self.assertEqual(len(r.heard), runner.FLOOD)
        os.close(into)

    def test_without_scopes_it_says_why(self):
        r, into = self.reader()
        r.x.may = ("internet",)
        with mock.patch.object(fence, "scopes", lambda: False):
            self.assertFalse(r.begin())
        self.assertIn("It didn't start: this kernel", r.why)
        os.close(into)


@unittest.skipUnless(ashrefd, "needs PyGObject")
class Audit(Temp):
    def test_a_long_call_makes_a_short_line(self):
        log = self.dir / "log/audit.log"
        deep = "x"
        for _ in range(50):
            deep = [deep] * 2 if _ < 8 else [deep]
        with mock.patch.object(ashrefd, "AUDIT", log):
            for args in (("a" * 10**6,), (["b" * 1000] * 5000,), ({"c" * 1000 + str(i): 1 for i in range(500)},), (deep,)):
                ashrefd.audit(0, "SetLoginLook", ashrefd.redact("SetLoginLook", args), "failed: " + "z" * 10**6)
            ashrefd.audit(0, "CreateUser", ashrefd.redact("CreateUser", ("u" * 10**6, "", "secret", True)), "ok")
            ashrefd.audit(0, "AddFirewallRule", ashrefd.redact("AddFirewallRule", (22, "tcp", "allow")), "ok")
        lines = log.read_text().splitlines()
        self.assertEqual(len(lines), 6)
        self.assertLess(max(map(len, lines)), 6000)
        self.assertEqual(json.loads(lines[-1])["detail"], {"args": [22, "tcp", "allow"]})

    def test_the_log_is_turned_over(self):
        conf = ROOT / "packaging/desktop/misc/ashref-logrotate"
        self.assertRegex(conf.read_text(), r"(?m)^/var/log/ashref/audit\.log \{$")
        if tool := shutil.which("logrotate", path="/usr/sbin:/usr/bin"):
            log = self.dir / "audit.log"
            log.write_text("{}\n" * 10)
            os.chmod(self.dir, 0o750)
            mine = self.dir / "conf"
            mine.write_text(re.sub(r"root root", f"{os.getuid()} {os.getgid()}", conf.read_text().replace("/var/log/ashref/audit.log", str(log))))
            mine.chmod(0o644)
            r = subprocess.run([tool, "--force", "--state", str(self.dir / "state"), str(mine)], capture_output=True, text=True, timeout=10)
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            self.assertEqual((log.read_text(), log.stat().st_mode & 0o777), ("", 0o640))
            self.assertTrue(list(self.dir.glob("audit.log.1*")))


class Postinst(Temp):
    def test_the_service_does_not_end_its_own_repair(self):
        line = next(l for l in (ROOT / "packaging/desktop.postinst").read_text().splitlines() if "try-restart ashrefd" in l)
        for group, restarts in (("0::/system.slice/ashrefd.service\n", False), ("0::/user.slice/user-1000.slice/session-2.scope\n", True), ("0::/system.slice/apt-daily-upgrade.service\n", True)):
            (self.dir / "cgroup").write_text(group)
            script = "systemctl() { echo restart; }\n" + line.replace("/proc/self/cgroup", str(self.dir / "cgroup"))
            self.assertEqual(subprocess.run(["sh", "-ec", script], capture_output=True, text=True).stdout, "restart\n" if restarts else "", group)


class Leases(unittest.TestCase):
    def test_what_could_not_be_taken_back_is_tried_again(self):
        from ashref.core import shield
        from ashref.core.config import Settings
        with tempfile.TemporaryDirectory() as d:
            s = Settings(Path(d) / "settings.json")
            s.update({"privacy.apps": {}, "privacy.leases": [{"app": "x.desktop", "what": "internet", "back": False, "until": 10}]})
            with mock.patch.object(guard, "apply", side_effect=OSError("no")):
                self.assertEqual(shield.due(s, 20), [])
            self.assertTrue(guard.rules_of(s, "x.desktop")["internet"])           # shown as it is
            with mock.patch.object(guard, "apply") as apply:
                self.assertEqual([x["app"] for x in shield.due(s, 30)], ["x.desktop"])
            apply.assert_called_once()
            self.assertFalse(guard.rules_of(s, "x.desktop")["internet"])
            self.assertEqual(s.get("privacy.leases"), [])


if __name__ == "__main__":
    unittest.main()
