"""Security Center: what protects this computer, what has happened, and what is left to do. The first page is a menu for everybody: one
sentence on the whole (ashref.core.plain), what there is to do, and six tiles; what needs knowledge lies behind "For experts". Every line is
read from the running system when its section is opened. Changes go through ashrefd, which asks for the rights; the protection itself is the system's and stays when
this window is closed or breaks."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from ..core import guardian, motion, paths, plain, security, sensors, shield, system
from ..core.backup import Backup
from ..core.frame import Reel, Strip
from ..core.ui import Adw, Gio, GLib, Gtk, AshrefApp, Pango, box, button, clear, find_app, label, run_async
from ..settings import privacy_pages, system_pages
from ..settings.widgets import Page, Rows, action, info, note

# ident, name, a sentence for somebody who has never heard of it
SECTIONS = {
    "firewall": ("Who may come in", "The firewall is the door of this computer. While it is on, nobody in the network comes in unless you open a door yourself."),
    "traffic": ("Who goes out", "The programs of yours that are talking to the internet now."),
    "privacy": ("Camera, microphone, files", "Who may see you, hear you, read your files or go online. Off means off."),
    "permissions": ("Apps from the Store", "Each of them lives in a box of its own. Here you see what it may reach outside."),
    "updates": ("Updates", "They repair faults that others could use. Leave them on, and you have nothing to do."),
    "holes": ("What waits", "Faults that are known, and that an update closes."),
    "watch": ("Watching now", "If a program suddenly spoils many of your documents, it is halted, and you are asked."),
    "events": ("What happened", "Wrong passwords, USB devices, and what ran as administrator."),
    "entry": ("Password and lock", "What stands between a stranger and what is yours."),
    "recovery": ("Ways back", "If something goes wrong, you can go back to how it was."),
    "checks": ("Protections", "Every protection, and whether it is on. Read from the running system."),
    "encryption": ("Encryption", "An encrypted drive can't be read by whoever takes it out of the computer."),
    "boot": ("Secure Boot", "How this computer started, and who checked it."),
    "apparmor": ("AppArmor", "Limits for programs, which hold even when somebody has broken into one."),
    "kernel": ("Kernel", "Protections in the innermost part of the system."),
    "integrity": ("System files", "Whether the files of the system are still as they were delivered."),
    "audit": ("Audit", "Many questions about this computer, each with an answer and a report to keep."),
}
# The menu on the first page: the sections of a tile, its name, symbol and colour
AREAS = [(("firewall", "traffic"), "Internet", "network-wireless-symbolic", "sky"),
         (("privacy", "permissions"), "Camera and apps", "camera-web-symbolic", "mint"),
         (("updates", "holes"), "Updates", "software-update-available-symbolic", "lilac"),
         (("watch", "events"), "Unusual activity", "ashref-pulse-symbolic", "lilac"),
         (("entry",), "Password and lock", "ashref-key-symbolic", "mint"),
         (("recovery",), "Backup", "document-revert-symbolic", "lilac")]
EXPERT = [(("checks", "audit"), "All checks", "object-select-symbolic", "Every question, answered"), (("encryption",), "Encryption", "drive-harddisk-symbolic", "The drive"),
          (("boot",), "Secure Boot", "media-playback-start-symbolic", "How it started"), (("apparmor",), "AppArmor", "view-list-symbolic", "Limits for programs"),
          (("kernel",), "Kernel", "ashref-chip-symbolic", "The innermost part"), (("integrity",), "System files", "folder-documents-symbolic", "Are they unchanged?")]
MARK = {"CRITICAL": ("!!", "attention"), "HIGH": ("!", "attention"), "MEDIUM": ("!", "attention"), "LOW": ("i", "info"), "INFORMATIONAL": ("i", "info")}
KINDS = {"sign-in": "Signing in", "administrator": "Run as administrator", "accounts": "Accounts", "confined": "Confined programs", "firewall": "Firewall", "usb": "USB devices", "updates": "Updates"}


def mark(text: str, state: str) -> Gtk.Label:
    return Gtk.Label(label=text, css_classes=["nx-state", state], valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)


def line(title: str, text: str, sign: str = "", state: str = "info") -> Adw.ActionRow:
    row = Adw.ActionRow(title=GLib.markup_escape_text(title), subtitle=GLib.markup_escape_text(text), subtitle_selectable=True)
    if sign:
        row.add_prefix(mark(sign, state))
    return row


def check_line(c: security.Check) -> Adw.ActionRow:
    return line(c.title, c.text, system_pages.Security.MARKS[c.state], c.state)


def read_checks(settings) -> list[security.Check]:
    try:
        firewall = system.firewall()
    except Exception:                    # then the line says that the state isn't available
        firewall = None
    return security.checks(security.locks_after(settings), firewall)


def inspected() -> dict:
    return json.loads(system.ashrefd("InspectSystem"))


class Section(Page):
    """A page that says so while it reads, and when it couldn't."""

    def wait_for(self, *parts: Rows):
        """Headings with nothing under them yet stay away until there is an answer."""
        for rows in parts:
            rows.group.set_visible(False)

    def read(self, rows: Rows, work, done, waiting: str = "Reading…"):
        if not rows.rows:
            rows.set([note_row(waiting)])

        def failed(e):
            rows.set([line("This couldn't be read", str(e), "i")])
        run_async(work, done, failed)


def note_row(text: str) -> Adw.ActionRow:
    return Adw.ActionRow(title=text)


class Entry(Section):
    def build(self):
        self.rows = Rows(self.group("Now"))
        g = self.group("Change it")
        for title, text, page in (("Password and lock", "Your password, the fingerprint, and what the locked screen shows", "lock"), ("Screen and sleep", "How long the screen stays on when nobody is there", "sleep"), ("Accounts", "Who may sign in here", "users")):
            action(g, title, text, "Open", lambda page=page: self.app.open_page(page))
        action(g, "Your saved passwords", "The vault keeps them encrypted with a password only you know", "Open the vault", lambda: subprocess.Popen(["ashref-app", "vault"]))

    def shown(self):
        self.read(self.rows, lambda: read_checks(self.settings), lambda found: self.rows.set([check_line(c) for k in ("lock", "account", "lockout", "ask") for c in found if c.key == k]))


class Checks(Section):
    def build(self):
        g = self.group("This computer", "Read from the running system each time this page opens")
        self.head = Adw.ActionRow(title="Checking…")
        g.add(self.head)
        self.open_ = Rows(self.group("Needs attention"))
        self.good = Rows(self.group("In place"))
        self.rest = Rows(self.group("Good to know"))
        self.wait_for(self.open_, self.good, self.rest)

    def shown(self):
        def got(found):
            by = {s: [c for c in found if c.state == s] for s in (security.GOOD, security.ATTENTION, security.INFO)}
            n = len(by[security.ATTENTION])
            self.head.set_title("Nothing needs attention" if not n else f"{n} thing{'' if n == 1 else 's'} need{'s' if n == 1 else ''} attention")
            self.head.set_subtitle(f"{len(by[security.GOOD])} protections in place. The audit asks more, and says how bad each finding is.")
            for rows, state in ((self.open_, security.ATTENTION), (self.good, security.GOOD), (self.rest, security.INFO)):
                rows.set([check_line(c) for c in by[state]])
                rows.group.set_visible(bool(by[state]))
        run_async(lambda: read_checks(self.settings), got, lambda e: self.head.set_title(f"The state couldn't be read: {e}"))


class Firewall(Section):
    toggle, add_rule = system_pages.Security.toggle, system_pages.Security.add_rule

    def build(self):
        self.loading = False
        self.fw = Adw.SwitchRow(title="Firewall", subtitle="Blocks incoming connections except the ones allowed below. Outgoing connections are not limited.")
        self.fw.connect("notify::active", self.toggle)
        g = self.group("Incoming connections", suffix=button("list-add-symbolic", label="Add rule", click=self.add_rule, css=("flat",)))
        g.add(self.fw)
        self.rules = Rows(g)
        self.ports = Rows(self.group("Programs that wait for connections", "What a program offers to the network is reached only when a rule above lets it through"))

    def shown(self):
        def got(both):
            fw, _seen = both
            self.found = fw
            system_pages.Security.show_rules(self, fw)
        run_async(lambda: (system.firewall(), None), got, lambda e: self.rules.set([line("The firewall state isn't available", str(e), "i")]))

        def ports(seen):
            rows = [line(f"{e['program'] or 'A program'} · {e['proto'].upper()} {e['port']}", "Only from this computer" if e["reach"] == "this computer" else f"From the network, at {e['address']}",
                         "i" if e["reach"] == "this computer" else "·") for e in seen["listening"]]
            self.ports.set(rows or [note_row("No program waits for connections")])
        self.read(self.ports, inspected, ports)


class Permissions(Section):
    def build(self):
        g = self.group("Hardware and files")
        action(g, "Camera, microphone and location", "Who uses them now, and switches for the whole computer", "Privacy", lambda: self.app.open_page("privacy"))
        self.apps = Rows(self.group("Applications from Flathub", "They run in a sandbox. This is what each may reach outside it."))
        note(self.group("Applications from Debian"), "These may do what you may do", "They come signed from Debian's archive and are not limited by default; those with an AppArmor profile are, see AppArmor.")

    def shown(self):
        def look():
            out = []
            for l in guardian.run(["flatpak", "list", "--app", "--columns=application,name"], 20).splitlines():
                ident, _, name = l.partition("\t")
                if ident:
                    out.append((name or ident, parse_permissions(guardian.run(["flatpak", "info", "--show-permissions", ident.strip()], 10))))
            return out

        def got(apps):
            self.apps.set([line(name, "; ".join(may) or "Nothing outside its sandbox", "!" if any(w in may for w in WIDE) else "✓", security.ATTENTION if any(w in may for w in WIDE) else security.GOOD) for name, may in apps]
                          or [note_row("None is installed")])
        self.read(self.apps, look, got)


WIDE = ("all your files", "every device", "the whole system's files")


def parse_permissions(text: str) -> list[str]:
    """What a Flatpak application may reach, in words, from `flatpak info --show-permissions`."""
    may = []
    for l in text.splitlines():
        key, _, value = l.partition("=")
        parts = [v for v in value.split(";") if v]
        if key == "shared" and "network" in parts:
            may.append("the network")
        elif key == "devices" and "all" in parts:
            may.append("every device")
        elif key == "sockets" and "pulseaudio" in parts:
            may.append("sound and microphone")
        elif key == "filesystems":
            for p in parts:
                name, _, how = p.partition(":")
                words = {"host": "the whole system's files", "home": "all your files"}.get(name)
                if not name.startswith("!"):
                    may.append((words or f"the folder {name}") + (" (read only)" if how == "ro" else ""))
    return may


class AppArmor(Section):
    def build(self):
        self.head = Rows(self.group("Confinement", "A confined program can reach only what its profile lists, even after somebody has broken into it"))
        self.held = Rows(self.group("Enforced"))
        self.told = Rows(self.group("Only watched", "These profiles write down what they would refuse"))
        self.free = Rows(self.group("Named, but not limited", "Profiles that give a program a name and a few rights, without holding it back"))
        self.wait_for(self.held, self.told, self.free)

    def shown(self):
        def got(seen):
            found = seen["profiles"]
            if found is None:
                return self.head.set([line("AppArmor", "The kernel offers no list of profiles: it isn't in use", "!", security.ATTENTION)])
            by = {m: [p["name"] for p in found if p["mode"] in modes] for m, modes in (("held", ("enforce", "kill")), ("told", ("complain", "prompt")), ("free", ("unconfined",)))}
            self.head.set([line("AppArmor is on" if found else "No profile is loaded", "The live system loads none; an installed one does" if not found and seen["live"] else f"{len(by['held'])} profiles enforced, {len(by['told'])} watched, {len(by['free'])} not limiting", "✓" if by["held"] else "!", security.GOOD if by["held"] else security.ATTENTION)])
            for m, rows in (("held", self.held), ("told", self.told), ("free", self.free)):
                rows.set([note_row(GLib.markup_escape_text(n)) for n in by[m]])
                rows.group.set_visible(bool(by[m]))
        self.read(self.head, inspected, got)


class Boot(Section):
    def build(self):
        self.rows = Rows(self.group("How this computer started", "Ashref OS only reads this. It never changes the firmware, its keys or the boot loader's place by itself."))

    def shown(self):
        def got(b):
            sb = b["secure_boot"]
            on = sb == "On"
            na = sb.startswith(("Not", "Unknown"))
            self.rows.set([
                line("Firmware", b["firmware"], "✓" if b["firmware"] == "UEFI" else "i", security.GOOD if b["firmware"] == "UEFI" else "info"),
                line("Secure Boot", sb, "✓" if on else "i" if na else "!", security.GOOD if on else "info" if na else security.ATTENTION),
                line("Kernel lockdown", {"none": "Off. Debian's kernel turns it on together with Secure Boot.", "integrity": "On: not even root can change the running kernel", "confidentiality": "On, at its strictest", "": "Not available"}[b["lockdown"]],
                     "✓" if b["lockdown"] in ("integrity", "confidentiality") else "i", security.GOOD if b["lockdown"] in ("integrity", "confidentiality") else "info"),
                line("Security chip (TPM)", f"Version {b['tpm']}. Ashref OS doesn't use it yet." if b["tpm"] else "None was found", "i"),
                line("Drivers without a signature", {True: "At least one is loaded, usually one built on this computer such as NVIDIA's", False: "None is loaded", None: "Not read"}[b["unsigned_modules"]], "i" if b["unsigned_modules"] is not False else "✓", "info" if b["unsigned_modules"] is not False else security.GOOD),
                line("Kernel", b["kernel"], "i")])
        self.read(self.rows, guardian.boot, got)


class Kernel(Section):
    WORDS = {"kernel.dmesg_restrict": "The kernel's log is for administrators", "kernel.kptr_restrict": "Kernel addresses are hidden", "kernel.yama.ptrace_scope": "A program can look only into programs it started",
             "kernel.kexec_load_disabled": "The running kernel can't be swapped", "kernel.unprivileged_bpf_disabled": "Only administrators load kernel filters", "kernel.perf_event_paranoid": "Measuring the kernel needs an administrator",
             "kernel.randomize_va_space": "Programs lie at another place in memory each time", "kernel.sysrq": "The emergency keys only save, unmount and restart", "vm.unprivileged_userfaultfd": "Page faults are not handed to programs",
             "kernel.core_pattern": "Crashed programs leave no memory dump", "fs.suid_dumpable": "Nor do programs with special rights", "dev.tty.legacy_tiocsti": "No program types into the terminal it was started from", "kernel.io_uring_disabled": "A way into the kernel that programs do without is closed",
             "vm.mmap_rnd_bits": "Programs have as many places in memory as the processor allows", "vm.mmap_rnd_compat_bits": "So have programs of the old kind", "dev.tty.ldisc_autoload": "Old line drivers aren't loaded for anybody",
             "net.core.bpf_jit_harden": "Compiled kernel filters are hardened", "net.ipv4.tcp_syncookies": "Floods of connections are survived"}

    def build(self):
        self.head = Rows(self.group("Protections of the kernel", "Set by /etc/sysctl.d/60-ashref.conf, compared with what is in force now"))
        self.rows = Rows(self.group())

    def shown(self):
        def got(found):
            good, read, differ = found
            self.head.set([line(f"{good} of {read} in force", "All as they should be" if good == read else "These differ: " + ", ".join(differ), "✓" if good == read else "!", security.GOOD if good == read else security.ATTENTION)])
            self.rows.set([line(self.WORDS.get(k, "Network: " + k.split(".", 1)[1] if k.startswith("net.") else k), k + (" is different" if k in differ else ""), "!" if k in differ else "✓", security.ATTENTION if k in differ else security.GOOD) for k in security.HARDENING])
        self.read(self.head, security.kernel, got)


class Encryption(Section):
    def build(self):
        self.rows = Rows(self.group("The drive of the system"))
        g = self.group("Good to know")
        note(g, "It can only be chosen while installing", "Encrypting a drive that is in use can lose everything on it, so Ashref OS doesn't offer it here. Make a backup, then install with “Encrypt”.")
        note(g, "Swap", "Ashref OS swaps into compressed memory, which is gone when the computer is off")
        action(self.group("Passwords"), "Your passwords", "The vault keeps them encrypted with a password only you know", "Open the vault", lambda: subprocess.Popen(["ashref-app", "vault"]))

    def shown(self):
        def got(text):
            state = security.GOOD if text.startswith("On") else security.INFO if text.startswith(("Not", "Unknown")) else security.ATTENTION
            self.rows.set([line("Encryption", text, system_pages.Security.MARKS[state], state)])
        self.read(self.rows, security.encryption, got)


class Holes(Section):
    def build(self):
        self.head = Rows(self.group("Known holes that an update closes", "Compared with the lists of Debian's security archive that were fetched last. Holes nobody has repaired yet aren't listed here."))
        self.rows = Rows(self.group("Waiting"))
        self.wait_for(self.rows)
        action(self.group(), "Install what waits", "Opens the updates of the Store", "Open Store", lambda: subprocess.Popen(["ashref-app", "store"]))

    def shown(self):
        def got(both):
            found, old = both
            urgent = [p for p in found if p["security"]]
            age = "The lists have never been fetched here" if old is None else f"The lists are {old:.0f} hours old" if old < 48 else f"The lists are {old / 24:.0f} days old: connect to the internet to see newer ones"
            self.head.set([line(f"{len(urgent)} security update{'' if len(urgent) == 1 else 's'} wait" if urgent else "No known hole waits for a repair" if old is not None else "Nothing is known yet", age,
                                "!" if urgent else "✓" if old is not None and old < 24 * 7 else "i", security.ATTENTION if urgent else security.GOOD if old is not None and old < 24 * 7 else "info")])
            self.rows.set([line(p["name"], f"{p['now']} → {p['new']}", "!", security.ATTENTION) for p in urgent])
            self.rows.group.set_visible(bool(urgent))
        self.read(self.head, lambda: (guardian.waiting(), guardian.lists_age()), got)


class Events(Section):
    def build(self):
        self.days = 7
        self.rows = Rows(self.group("The last seven days", "From the system's journal: wrong passwords, programs run as administrator, refused connections, USB devices, new accounts"))
        action(self.group("Changes made through Ashref OS"), "Audit log", "Who asked for it, and whether it was allowed", "Show", lambda: system_pages.Security.show_audit(self))

    def shown(self):
        def got(text):
            found = json.loads(text)
            rows = []
            for e in found[:80]:
                when = time.strftime("%a %d %b, %H:%M", time.localtime(e["time"]))
                rows.append(line(e["text"], f"{KINDS.get(e['kind'], e['kind'])} · {when}" + (f" · {e['count']} times" if e["count"] > 1 else ""), *MARK[e["severity"]]))
            self.rows.set(rows or [line("Nothing has happened", "No event of these kinds is in the journal", "✓", security.GOOD)])
        self.read(self.rows, lambda: system.ashrefd("GetSecurityEvents", "i", self.days), got)


class Watch(Section):
    """What the watcher of the desktop has reported (ashref.shell.shield), and what is asked about."""
    SIGNS = {"spoil": ("!!", "attention"), "keyboard": ("i", "info"), "start": ("i", "info"), "lease": ("i", "info")}
    STATES = {"halted": "Halted. It waits for you", "ended": "You ended it", "allowed": "You let it go on"}

    def build(self):
        self.log, self.timer, self.last = shield.Log(), 0, None
        self.waiting = Rows(self.group("Halted", "These programs do nothing until you decide."))
        g = self.group("Watching now", "It sees what happens, and is no virus scanner: it knows no harmful program by its name.")
        self.switch(g, "shield.brake", "Brake for spoiled documents", "Halts a program that turns many of your documents into something unreadable within seconds, and asks you. The first files are lost before it is noticed: a backup stays necessary")
        self.switch(g, "shield.starts", "What starts by itself", "Says when something is added to what runs when you sign in or open a terminal")
        self.switch(g, "shield.keyboards", "New keyboards", "Says when a keyboard is plugged in that this computer hasn't seen before")
        self.odd = Rows(self.group("Unusual places", "Programs that run now from folders where programs are rarely put. Often harmless, such as something you are building yourself."))
        self.rows = Rows(self.group("What was reported", "The last 30 days, kept only on this computer", button(label="Clear", tip="Clear the list", click=self.forget, css=("flat",))))

    def shown(self):
        self.look()
        self.timer = self.timer or GLib.timeout_add_seconds(3, self.look)

    def hidden(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def look(self) -> bool:
        def got(both):
            items, odd = both
            state = (both, [shield.still(e) for e in items if e["state"] == "halted"])
            if state == self.last:                       # rows that are replaced would lose the pointer and the keyboard
                return
            self.last = state
            halted = [e for e in items if e["state"] == "halted" and shield.still(e)]
            self.waiting.set([self.question(e) for e in halted])
            self.waiting.group.set_visible(bool(halted))
            self.odd.set([line(os.path.basename(o["path"]), f"{o['why']} · {o['path']}", "i") for o in odd] or [line("None", "Every program of your account runs from a usual place", "✓", security.GOOD)])
            rows = []
            for e in reversed(items):
                what = "It has ended" if e["state"] == "halted" and e not in halted else self.STATES.get(e["state"], "")
                rows.append(line(e["title"], " · ".join(x for x in (time.strftime("%a %d %b, %H:%M", time.localtime(e["at"])), what, e["text"]) if x), *self.SIGNS.get(e["kind"], ("i", "info"))))
            self.rows.set(rows[:60] or [line("Nothing was reported", "", "✓", security.GOOD)])
        run_async(lambda: (self.log.load(), shield.unusual()), got, lambda e: self.app.error("The list couldn't be read", e))
        return True

    def question(self, e: dict) -> Adw.ActionRow:
        row = line(e["title"], e["text"], "!!", "attention")
        for words, verb, css in (("Show files", None, ()), ("Let it go on", "allow", ()), ("End it", "end", ("destructive-action",))):
            b = button(label=words, css=css, click=lambda verb=verb: self.tell(e, verb) if verb else self.files(e))
            b.set_valign(Gtk.Align.CENTER)
            row.add_suffix(b)
        return row

    def tell(self, e: dict, verb: str):
        """The desktop decides it, as it also tells the watcher; without the desktop it is done here."""
        done = subprocess.run(["busctl", "--user", "call", "org.ashrefos.Shell", "/org/ashrefos/Shell", "org.ashrefos.Shell", "Do", "s", f"shield {verb} {e['id']}"], capture_output=True, timeout=5, check=False)
        if done.returncode:
            self.log.settle(e["id"], "ended" if verb == "end" else "allowed")
        GLib.timeout_add(300, lambda: self.look() and False)

    def files(self, e: dict):
        rows = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        for f in e["files"][:200]:
            rows.append(line(os.path.basename(f), os.path.dirname(f)))
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=box(rows, vertical=True, margin_top=6, margin_bottom=18, margin_start=18, margin_end=18), hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(Adw.HeaderBar())
        Adw.Dialog(title="Files that were changed", content_width=560, content_height=560, child=view).present(self.app.get_active_window())

    def forget(self):
        self.log.forget()
        self.look()


class Traffic(Section):
    def build(self):
        self.timer, self.last = 0, None
        action(self.group("Who may"), "Internet for each application", "Take it from an application that doesn't need it, or give it for a while", "Privacy", lambda: self.app.open_page("privacy"))
        self.rows = Rows(self.group("Connected now", "The applications of your account and how many connections each has. Programs of the system are not among them."))
        self.rows.set([note_row("Reading…")])

    def shown(self):
        self.look()
        self.timer = self.timer or GLib.timeout_add_seconds(3, self.look)

    def hidden(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def look(self) -> bool:
        def got(found):
            if found == self.last:
                return
            self.last, rows = found, []
            for x in found:
                info = (find_app(x["app"]) if x["app"] else None) or find_app(x["name"]) or find_app(x["name"] + "-browser")
                n = sum(x["to"].values())
                said = [f"{n} connection{'s' * (n != 1)} to {len(x['to'])} address{'es' * (len(x['to']) != 1)}"] if n else []
                if x["waits"]:
                    said.append(f"waits on port{'s' * (len(x['waits']) != 1)} {', '.join(x['waits'][:6])}")
                row = line(info.get_display_name() if info else x["name"], "; ".join(said))
                row.set_tooltip_text("\n".join(sorted(x["to"])[:20]) or None)
                if info and info.get_icon():
                    row.add_prefix(Gtk.Image(gicon=info.get_icon(), pixel_size=28))
                rows.append(row)
            self.rows.set(rows or [line("Nothing is connected", "", "✓", security.GOOD)])
        run_async(shield.network, got, lambda e: self.app.error("The connections couldn't be read", e))
        return True


class Integrity(Section):
    def build(self):
        g = self.group("The files of the system", "Compares every file that came with a package with the sum the package brought. It finds damage and changes; somebody who already is root could change the sums as well.")
        self.go = action(g, "Check all files", "Reads the whole system: a minute or more", "Check", self.check, css=("suggested-action",))
        self.rows = Rows(self.group("Result"))
        self.rows.group.set_visible(False)

    def check(self):
        row, b = self.go
        b.set_sensitive(False)
        row.set_subtitle("Checking… You can go on working")
        started = time.monotonic()

        def got(text):
            found = json.loads(text)
            odd = [f for f in found if not f["settings"]]
            row.set_subtitle(f"Checked just now, in {time.monotonic() - started:.0f} seconds")
            mine = len(found) - len(odd)
            self.rows.set([line(f"{len(odd)} files differ" if odd else "Every file is as it was delivered", f"{mine} settings file{'' if mine == 1 else 's'} changed, which is what they are for" if mine else "", "!" if odd else "✓", security.ATTENTION if odd else security.GOOD),
                           *(line(f["path"], f"{f['kind'].capitalize()}. Reinstalling its package brings it back.", "!", security.ATTENTION) for f in odd[:100])])
            self.rows.group.set_visible(True)
        self.run(lambda: system.ashrefd("CheckIntegrity"), got, "The files couldn't be checked", after=lambda: (b.set_sensitive(True), row.get_subtitle().startswith("Checking") and row.set_subtitle("Not finished")))


class Recovery(Section):
    def build(self):
        g = self.group("Ways back")
        for title, text, page in (("Snapshots of the system", "Before every update the system is kept as it was; you can go back to it", "snapshots"), ("Backup of your files", "Your home folder, on another drive", "backup")):
            action(g, title, text, "Open", lambda page=page: self.app.open_page(page))
        self.rows = Rows(self.group("Kept"))
        note(self.group("When the computer doesn't start"), "The start menu has “Ashref OS recovery”", "It repairs packages, goes back to a snapshot, and resets the desktop. It asks for an administrator's password.")

    def shown(self):
        def got(text):
            found = json.loads(text)
            found = found if isinstance(found, list) else found.get("snapshots", [])
            self.rows.set([line(f"{len(found)} snapshot{'' if len(found) == 1 else 's'} of the system" if found else "No snapshot yet", "The next update makes one" if not found else "Settings, Snapshots shows what each would change", "✓" if found else "i", security.GOOD if found else "info")])
        self.read(self.rows, lambda: system.ashrefd("ListSnapshots"), got)


class Audit(Section):
    def build(self):
        self.found: list[guardian.Finding] = []
        self.save = button("document-save-symbolic", label="Save the report", click=self.keep, css=("flat",))
        self.save.set_sensitive(False)
        self.head = Rows(self.group("Audit", "Questions about accounts, sources, files, the network, the start and the kernel. No computer is completely safe; this says what was looked at.", suffix=self.save))
        self.open_, self.chosen, self.passed = Rows(self.group("Open")), Rows(self.group("By your choice")), Rows(self.group("In order"))
        self.wait_for(self.open_, self.chosen, self.passed)

    def shown(self):
        def look():
            return guardian.audit(inspected(), read_checks(self.settings), guardian.boot(), guardian.waiting(), guardian.lists_age())

        def got(found):
            self.found = found
            self.save.set_sensitive(True)
            for rows, status in ((self.open_, guardian.OPEN), (self.chosen, guardian.ACCEPTED), (self.passed, guardian.PASSED)):
                part = [f for f in found if f.status == status]
                rows.set([line(f.title, f.evidence, "✓", security.GOOD) if status == guardian.PASSED else line(f"{f.title} · {f.severity.capitalize()}", f"{f.evidence}\n{f.impact} {f.remedy}", *MARK[f.severity]) for f in part])
                rows.group.set_visible(bool(part))
            n = sum(f.status == guardian.OPEN for f in found)
            self.head.set([line(f"{n} open finding{'' if n == 1 else 's'}" if n else "No open finding", f"{len(found)} questions asked", "!" if n else "✓", security.ATTENTION if n else security.GOOD)])
        self.read(self.head, look, got, "Asking…")

    def keep(self):
        def chosen(target):
            try:
                paths.atomic_write(target, guardian.report(self.found, time.strftime("%d %B %Y, %H:%M"), system_version()))
            except OSError as e:
                return self.app.error("The report wasn't saved", e)
            self.app.toast(f"Saved as {target.name}")
        self.app.pick_save(chosen, f"Security audit {time.strftime('%Y-%m-%d %H.%M')}.md", "Save the report")


def system_version() -> str:
    return GLib.get_os_info("VERSION_ID") or ""


def look_around(settings) -> dict:
    """What the first page needs and is read quickly."""
    log, names = shield.Log().load(), ("camera", "microphone")
    kept = None
    if target := settings.get("backup.target"):
        try:
            had = Backup(Path(target)).snapshots()
            kept = max(0.0, time.time() - had[-1].created) if had else None
        except Exception:                                # the drive isn't there: then nothing is known of it
            kept = None
    return {"checks": read_checks(settings), "halted": sum(e["state"] == "halted" and shield.still(e) for e in log), "reports": len(log),
            "off": tuple(n for n in names if not sensors.is_on(n)), "users": tuple(w["name"] for w in [*sensors.watching(), *sensors.listening()]),
            "backup": kept, "lock_after": security.locks_after(settings)}


class Tile(Gtk.Button):
    """A large key of the menu: a symbol, a name, and how it stands."""

    def __init__(self, title: str, icon: str, hue: str, words: str, click):
        self.title = title
        self.words = label(words, "hub-under", ellipsize=Pango.EllipsizeMode.END, xalign=0)
        self.state = Gtk.Label(css_classes=["nx-state"], valign=Gtk.Align.START, halign=Gtk.Align.END, hexpand=True, opacity=0)
        top = box(box(Gtk.Image(icon_name=icon, pixel_size=24), css=("hub-sign",), valign=Gtk.Align.CENTER), self.state)
        super().__init__(child=box(top, box(vexpand=True), label(title, "hub-title", ellipsize=Pango.EllipsizeMode.END, xalign=0), self.words, vertical=True, spacing=3),
                         css_classes=["raised", "hub-stat", "sec-tile", f"hue-{hue}"], hexpand=True)
        self.connect("clicked", lambda _b: click())
        self.say(words)

    def say(self, words: str, state: str = ""):
        self.words.set_label(words)
        self.state.set_opacity(1 if state in (security.GOOD, security.ATTENTION) else 0)          # its place stays, so that nothing moves
        self.state.set_label("!" if state == security.ATTENTION else "✓")
        self.state.set_css_classes(["nx-state", state] if state else ["nx-state"])
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"{self.title}. {words}"])


class Menu(Gtk.ScrolledWindow):
    """A page of tiles, as many side by side as there is room for."""

    def __init__(self, *above, tiles: list[Tile], below=()):
        self.tiles = tiles
        self.grid = Gtk.Grid(column_spacing=14, row_spacing=14, column_homogeneous=True, row_homogeneous=True)
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, child=box(*above, self.grid, *below, vertical=True, spacing=16, css=("hub", "sec-home")))
        self.columns(3)

    def columns(self, n: int):
        for t in self.tiles:
            if t.get_parent():
                self.grid.remove(t)
        for i, t in enumerate(self.tiles):
            self.grid.attach(t, i % n, i // n, 1, 1)


class Home:
    """The first page."""

    def __init__(self, app):
        self.app, self.busy, self.last, self.facts, self.late = app, False, 0.0, None, (None, None)
        self.emblem = Gtk.Image(icon_name="security-high-symbolic", pixel_size=46)
        self.round = box(self.emblem, css=("sec-emblem",), valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.emblem.set_hexpand(True)
        self.round.set_hexpand(False)                    # else the middle of the picture would widen the round, and push the words away
        self.title, self.text = label("Looking around…", "hub-hello", wrap=True, xalign=0), label("This takes a moment.", "hub-sub", wrap=True, xalign=0)
        self.again = button(label="Check again", click=self.shown, css=("hub-act",))
        self.again.set_valign(Gtk.Align.CENTER)
        head = box(self.round, box(self.title, self.text, vertical=True, spacing=4, valign=Gtk.Align.CENTER, hexpand=True), self.again, spacing=22, css=("raised", "hub-card", "sec-head"))
        self.todo, self.hints = box(vertical=True, spacing=10, visible=False), box(vertical=True, spacing=10, visible=False)
        self.tiles = {s[0]: Tile(name, icon, hue, "Looking…", lambda s=s: app.open_page(s[0])) for s, name, icon, hue in AREAS}
        more = Gtk.Button(css_classes=["raised", "hub-card", "sec-more"], child=box(Gtk.Image(icon_name="preferences-system-symbolic", pixel_size=20),
                          box(label("For experts", "hub-part", xalign=0), label("The drive, the start, the kernel, and an audit. You never have to go there.", "hub-under", xalign=0, wrap=True), vertical=True, spacing=2, hexpand=True),
                          Gtk.Image(icon_name="go-next-symbolic"), spacing=16))
        more.connect("clicked", lambda _b: app.open_page("expert"))
        self.view = Menu(head, self.todo, tiles=list(self.tiles.values()), below=(more, self.hints))

    def shown(self):
        if self.busy:
            return
        self.busy, self.last = True, time.monotonic()
        self.again.set_sensitive(False)

        def got(facts):
            self.facts = facts
            self.show()

            def later(both):                             # the lists of the updates take a second or two
                self.late = both
                self.show()
                done()
            run_async(lambda: (guardian.waiting(), guardian.lists_age()), later, lambda _e: done())

        def done():
            self.busy = False
            self.again.set_sensitive(True)

        def failed(e):
            self.app.log.warning("the first page: %s", e)
            self.title.set_label("This couldn't be read")
            self.text.set_label(str(e))
            done()
        run_async(lambda: look_around(self.app.settings), got, failed)

    def hidden(self):
        pass

    def show(self):
        f = plain.front(**self.facts, waiting=self.late[0], age=self.late[1])
        self.title.set_label(f.title)
        self.text.set_label(f.text)
        self.round.set_css_classes(["sec-emblem", f.state])
        self.emblem.set_from_icon_name({security.GOOD: "security-high-symbolic", security.ATTENTION: "dialog-warning-symbolic"}.get(f.state, "security-high-symbolic"))
        for ident, (words, state) in f.areas.items():
            self.tiles[ident].say(words, state)
        self.fill(self.todo, f.todos, "", "!", "attention")
        self.fill(self.hints, f.hints, "Could be stronger", "i", "info")

    def fill(self, place, items, title: str, sign: str, state: str):
        if getattr(place, "items", None) == items:       # rows that are replaced would lose the pointer and the keyboard
            return
        place.items = items
        clear(place)
        if title and items:
            place.append(label(title, "hub-title", xalign=0, margin_start=6, margin_top=6))
        for t in items:
            b = button(label=t.button, click=lambda t=t: self.go(t), css=("suggested-action",) if state == "attention" else ())
            b.set_valign(Gtk.Align.CENTER)
            place.append(box(mark(sign, state), box(label(t.title, "hub-part", xalign=0, wrap=True), label(t.text, "hub-under", xalign=0, wrap=True), vertical=True, spacing=2, hexpand=True), b, spacing=14, css=("raised", "hub-card")))
        place.set_visible(bool(items))

    def go(self, t: plain.Todo):
        calls = {"firewall-on": ("SetFirewallEnabled", "The firewall wasn't changed"), "updates-on": ("SetAutomaticUpdates", "The updates weren't changed")}
        if t.go in calls:
            method, what = calls[t.go]
            Page.run(self, lambda: system.ashrefd(method, "b", True), what=what, after=self.shown)
        elif t.go == "store":
            subprocess.Popen(["ashref-app", "store"])
        else:
            self.app.open_page(t.go)


class Place(Gtk.Box):
    """What lies behind a tile: a heading in plain words, and its sections side by side as keys if there is more than one."""

    def __init__(self, app, title: str, sections: tuple):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["sec-place"])
        self.app, self.sections, self.now = app, sections, None
        self.about = label("", "hub-sub", wrap=True, xalign=0, margin_start=12, margin_end=12)
        self.append(label(title, "set-title", xalign=0, wrap=True, margin_start=12))
        self.append(self.about)
        self.keys = None
        if len(sections) > 1:
            self.keys = Strip(app.open_page, "text", css=("chips",), spacing=8)
            self.keys.fill([(s, SECTIONS[s][0], "") for s in sections])
            self.append(box(Reel(self.keys), css=("chip-row",)))
        self.stack = Gtk.Stack(vexpand=True, hexpand=True)
        self.append(self.stack)

    def choose(self, ident: str):
        if self.stack.get_child_by_name(ident) is None:
            self.stack.add_named(self.app.section(ident), ident)
        if self.now and self.now != ident and motion.on(self.app.settings, "pages"):
            motion.travel(self.stack, "ahead" if self.sections.index(ident) > self.sections.index(self.now) else "back")
        self.now = ident
        self.stack.set_visible_child_name(ident)
        self.about.set_label(SECTIONS[ident][1])
        if self.keys:
            self.keys.choose(ident)


class SecurityApp(AshrefApp):
    name = "Security"
    size = (1020, 760)

    def __init__(self):
        super().__init__(flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.pages, self.places, self.current = {}, {}, None
        self.add_main_option("page", ord("p"), GLib.OptionFlags.NONE, GLib.OptionArg.STRING, "Open this section", "ID")

    def title(self):
        return "Security Center"

    def do_command_line(self, cl):
        page = cl.get_options_dict().lookup_value("page", GLib.VariantType("s"))
        self.activate()
        if page:
            self.open_page(page.get_string())
        return 0

    def build(self):
        self.classes = {"firewall": Firewall, "permissions": Permissions, "apparmor": AppArmor, "boot": Boot, "kernel": Kernel, "encryption": Encryption, "updates": system_pages.Updates, "holes": Holes, "watch": Watch,
                        "traffic": Traffic, "privacy": privacy_pages.Privacy, "events": Events, "integrity": Integrity, "recovery": Recovery, "audit": Audit, "entry": Entry, "checks": Checks}
        self.pages, self.places, self.current = {}, {}, None
        self.home = Home(self)
        self.experts = Menu(box(label("For experts", "hub-hello", xalign=0), label("Nothing here has to be done. It shows how the system protects itself, line by line.", "hub-sub", wrap=True, xalign=0), vertical=True, spacing=4, margin_start=6),
                            tiles=[Tile(name, icon, "mint", words, lambda s=s: self.open_page(s[0])) for s, name, icon, words in EXPERT])
        self.nav = Adw.NavigationView(animate_transitions=motion.on(self.settings, "pages"))
        self.nav.add(self.leaf("dashboard", "Security Center", self.home.view))
        self.nav.connect("notify::visible-page", lambda *_: self.moved())
        w = self.window(self.nav, None)
        for width, n in ((820, 2), (520, 1)):
            narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(f"max-width: {width}px"))
            narrow.connect("apply", lambda _b, n=n: self.columns(n))
            narrow.connect("unapply", lambda *_: self.columns(3))
            w.add_breakpoint(narrow)
        w.connect("notify::is-active", lambda w, _p: w.is_active() and self.current == "dashboard" and time.monotonic() - self.home.last > 5 and self.home.shown())
        self.moved()
        return w

    def columns(self, n: int):
        for menu in (self.home.view, self.experts):
            menu.columns(n)
        self.home.again.set_visible(n > 1)               # on a small window the words need the room; it looks by itself as well

    def leaf(self, tag: str, title: str, content: Gtk.Widget) -> Adw.NavigationPage:
        view = Adw.ToolbarView(content=content)
        view.add_top_bar(Adw.HeaderBar(show_title=False))
        return Adw.NavigationPage(child=view, title=title, tag=tag)

    def section(self, ident: str) -> Gtk.Widget:
        if ident not in self.pages:
            try:
                page = self.classes[ident](self)
            except Exception as e:                       # one section must never take the others down
                self.log.exception("section %s failed to build", ident)
                page = Adw.StatusPage(icon_name="dialog-error-symbolic", title="This section couldn't be opened", description=str(e))
                page.shown = page.hidden = lambda: None
            self.pages[ident] = page
        return self.pages[ident]

    def place(self, sections: tuple, title: str) -> Adw.NavigationPage:
        if sections not in self.places:
            self.places[sections] = self.leaf(sections[0], title, Place(self, title, sections))
        return self.places[sections]

    def open_page(self, ident: str):
        """A section of this window; any other name is a page of Settings."""
        path = [self.nav.find_page("dashboard")]
        if area := next(((s, name) for s, name, _icon, _hue in AREAS if ident in s), None):
            path.append(self.place(*area))
        elif ident == "expert" or ident in self.classes:
            self.deep = getattr(self, "deep", None) or self.leaf("expert", "For experts", self.experts)
            path += [self.deep, *(self.place(s, name) for s, name, _icon, _words in EXPERT if ident in s)]
        elif ident != "dashboard":
            subprocess.Popen(["ashref-app", "settings", "--page", ident])
            return
        if ident in self.classes:
            path[-1].get_child().get_content().choose(ident)
        now = list(self.nav.get_navigation_stack())
        if now == path[:-1]:
            self.nav.push(path[-1])
        elif now != path:
            self.nav.pop_to_page(path[-1]) if path[-1] in now else self.nav.replace(path)
        self.moved()

    def moved(self):
        """Another page is in front: what read there again and again stops, and the new one reads."""
        at = self.nav.get_visible_page()
        inside = at.get_child().get_content() if at else None
        ident = inside.now if isinstance(inside, Place) else at.get_tag() if at else None
        if ident == self.current:
            return
        parts = {**self.pages, "dashboard": self.home}
        if self.current in parts:
            parts[self.current].hidden()
        self.current = ident
        if ident in parts:
            parts[ident].shown()


def main() -> int:
    return SecurityApp().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
