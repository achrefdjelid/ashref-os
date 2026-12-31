"""The NVIDIA driver that fails half way, the sources and firmware, the rescue of the settings and the order of the update."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, os.environ.get("ASHREF_CODE") or str(ROOT / "src"))
from ashref.core import sets  # noqa: E402


def status(*packages) -> str:
    return "\n\n".join(f"Package: {n}\nStatus: install ok {s}\nArchitecture: amd64\nDescription: x\n more: text" for n, s in packages) + "\n"


class Driver(unittest.TestCase):
    def work(self, names, before, after, fail=True):
        """`add` with apt, dpkg and the card faked; returns the commands that would have run."""
        ran, dpkg = [], {"now": before}
        simulate = "".join(f"Inst {n} (1.0 Debian [amd64])\n" for n in ("nvidia-driver", "nvidia-kernel-dkms", "dkms", "had-settings", "never-came"))

        def fake_ran(argv, timeout=900):
            ran.append(argv)
            return 0, simulate if "--simulate" in argv else ""

        def apt(_self, *args):
            if args[0] == "install":
                dpkg["now"] = after
                if fail:
                    raise sets.Trouble("broke")

        def read(path, *a, **k):
            return status(*dpkg["now"]) if path.name == "status" else ""

        with unittest.mock.patch.object(sets, "ran", fake_ran), unittest.mock.patch.object(sets, "write"), \
                unittest.mock.patch.object(sets.Work, "apt", apt), unittest.mock.patch.object(sets.Work, "nvidia_check", staticmethod(lambda: None)), \
                unittest.mock.patch.object(sets.Work, "nvidia_settle", lambda _s: None), unittest.mock.patch.object(sets.makers, "switch"), \
                unittest.mock.patch.object(Path, "read_text", read):
            w = sets.Work(names, True)
            if fail:
                with self.assertRaisesRegex(sets.Trouble, "broke"):
                    w.add(names)
            else:
                w.add(names)
        return [a for a in ran if a[0] in ("dpkg", "update-initramfs")]

    def test_a_failed_install_takes_away_only_what_it_brought(self):
        before = [("linux-image-amd64", "installed"), ("dkms", "installed"), ("had-settings", "config-files")]
        after = [("linux-image-amd64", "installed"), ("dkms", "installed"), ("had-settings", "unpacked"),
                 ("nvidia-driver", "unpacked"), ("nvidia-kernel-dkms", "half-configured")]
        self.assertEqual(self.work(["nvidia"], before, after), [
            ["dpkg", "--purge", "--force-remove-reinstreq", "nvidia-driver", "nvidia-kernel-dkms"],
            ["dpkg", "--remove", "--force-remove-reinstreq", "had-settings"],
            ["dpkg", "--configure", "-a"],
            ["update-initramfs", "-u", "-k", "all"]])

    def test_nothing_came_nothing_goes(self):
        self.assertEqual(self.work(["nvidia"], [("dkms", "installed")], [("dkms", "installed")]), [["dpkg", "--configure", "-a"]])

    def test_success_and_other_sets_are_left_alone(self):
        self.assertEqual(self.work(["nvidia"], [], [("nvidia-driver", "installed")], fail=False), [])
        self.assertEqual(self.work(["gimp"], [], [("gimp", "unpacked")]), [])

    def settle(self, kernels, missing):
        with tempfile.TemporaryDirectory() as tmp:
            for k in kernels:
                (Path(tmp) / "lib/modules" / k).mkdir(parents=True)
                (Path(tmp) / "lib/modules" / k / "modules.dep").touch()
                (Path(tmp) / "boot").mkdir(exist_ok=True)
                (Path(tmp) / "boot" / f"vmlinuz-{k}").touch()
            with unittest.mock.patch.object(sets, "Path", lambda p: Path(tmp) / str(p).lstrip("/")), \
                    unittest.mock.patch.object(sets, "ran", lambda argv, timeout=900: (int(argv[0] == "modinfo" and argv[2] in missing), "")), \
                    unittest.mock.patch.object(sets, "write"), unittest.mock.patch.object(sets, "secure_boot", lambda: False), \
                    unittest.mock.patch.object(sets.Work, "remove") as remove:
                try:
                    sets.Work(["nvidia"], True).nvidia_settle()
                except sets.Trouble:
                    pass
            return remove.called

    def test_the_kernel_that_starts_next_must_have_the_driver(self):
        kernels = ["6.12.9+deb13-amd64", "6.12.100+deb13-amd64"]              # by name alone the older one would come last
        self.assertTrue(self.settle(kernels, {"6.12.100+deb13-amd64"}))
        self.assertFalse(self.settle(kernels, {"6.12.9+deb13-amd64"}))

    def test_security_updates_of_the_driver(self):
        stanzas = sets.NV_SOURCE_TEXT.split("\n\n")
        security = [s for s in stanzas if "Suites: trixie-security" in s]
        self.assertEqual(len(security), 1)
        for line in ("URIs: http://security.debian.org/debian-security", "Components: non-free", "Signed-By: /usr/share/keyrings/"):
            self.assertIn(line, security[0])


class Image(unittest.TestCase):
    def test_cirrus_firmware_for_new_and_updated_computers(self):
        listed = re.sub(r"#.*", "", (ROOT / "build/packages.list").read_text()).split()
        self.assertIn("firmware-cirrus", listed)
        deps = re.search(r'^deps="(.*)"$', (ROOT / "build/02-packages.sh").read_text(), re.M)[1].split(", ")
        self.assertIn("firmware-cirrus", deps)
        self.assertIn("non-free-firmware", (ROOT / "build/configure-root.sh").read_text())


class Rescue(unittest.TestCase):
    def test_a_second_round_keeps_the_first_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "bin").mkdir()
            for name in ("ashref-session-alive", "systemctl", "ashref-session-end"):
                (home / "bin" / name).write_text("#!/bin/sh\nexit 0\n")
                (home / "bin" / name).chmod(0o755)
            at = home / "config/ashref"
            at.mkdir(parents=True)
            env = {"PATH": f"{home / 'bin'}:/usr/bin:/bin", "HOME": tmp, "XDG_CONFIG_HOME": str(home / "config"), "XDG_RUNTIME_DIR": str(home / "run")}
            for text in ("mine", "fresh"):
                (home / "run").mkdir(exist_ok=True)
                (at / "settings.json").write_text(text)
                subprocess.run(["sh", str(ROOT / "packaging/desktop/bin/ashref-rescue")], env=env, check=True)
                (home / "run/ashref-rescue").unlink()                      # signing out empties this folder
            self.assertEqual((at / "settings.json.broken").read_text(), "mine")
            self.assertEqual([p.read_text() for p in at.glob("settings.json.broken-*")], ["fresh"])
            self.assertFalse((at / "settings.json").exists())


class Update(unittest.TestCase):
    def test_the_list_is_read_after_the_repair(self):
        """The script as it is, with its folders moved aside and dpkg, apt and python faked."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "bin").mkdir()
            fakes = {"dpkg": f"touch {home}/repaired",
                     "dpkg-query": f"if [ -e {home}/repaired ]; then echo 'ii ashref-desktop'; else echo 'iF ashref-desktop'; fi",
                     "apt-get": f'echo "$@" >> {home}/apt', "python3": "cat > /dev/null"}
            for name, body in fakes.items():
                (home / "bin" / name).write_text(f"#!/bin/sh\n{body}\n")
                (home / "bin" / name).chmod(0o755)
            script = (ROOT / "packaging/desktop/misc/ashref-update").read_text()
            script = script.replace("/var/lib/ashref", tmp).replace("/usr/bin/ashref-snapshot", "true")
            subprocess.run(["sh", "-c", script], env={"PATH": f"{home / 'bin'}:/usr/bin:/bin", "TMPDIR": tmp}, check=True, capture_output=True, timeout=30)
            self.assertIn("install ashref-desktop", (home / "apt").read_text())


if __name__ == "__main__":
    unittest.main()
