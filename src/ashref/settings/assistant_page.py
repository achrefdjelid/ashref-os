"""The assistant's page: the account, what it asks before, what is kept."""
from __future__ import annotations

import shutil
from pathlib import Path

from ..assist import account
from ..core.ui import Adw, Gio, GLib, Gtk, button
from .widgets import Page, action, note

DATA = Path(GLib.get_user_data_dir()) / "ashref"
OLD = (DATA / "ollama", DATA / "models")                 # the language models of the assistant that earlier versions had


def weight(folders) -> int:
    return sum(f.lstat().st_size for d in folders if d.is_dir() for f in d.rglob("*") if f.is_file() and not f.is_symlink())


class Assistant(Page):
    def build(self):
        self.waits = 0
        g = self.group("Assistant", "Super + Space opens it. It answers questions, puts files in order, changes settings, and shows you the way step by step.")
        self.who = Adw.ActionRow(title="Your account", subtitle="Looking…")
        self.who.add_prefix(Gtk.Image(icon_name="ashref-spark-symbolic"))
        self.go = button(label="Sign in", css=("suggested-action",), click=self.sign_in)
        self.out = button(label="Sign out", click=self.sign_out)
        for b in (self.go, self.out):
            b.set_valign(Gtk.Align.CENTER)
            b.set_visible(False)
            self.who.add_suffix(b)
        g.add(self.who)
        action(g, "Your account at OpenRouter", "See what you have allowed, and withdraw it", "Open", lambda: self.web(account.KEYS))
        g = self.group("Your say")
        self.choice(g, "assistant.ask", "Ask me before", [("important", "What matters"), ("always", "Everything")],
                    "What matters: moving or deleting files, reading them, and looking at the screen. Light, sound and opening things are done at once.")
        note(g, "What is sent", "What you ask goes to OpenRouter, which passes it to the maker of a free language model; some of them may learn from it. Files, the calendar, notes and the screen are sent only after you allow it.", "ashref-privacy-symbolic")
        note(g, "What it can't do", "It has no administrator's rights and runs no commands. Files go to the trash at most. Recent changes lists most of what it changes, with Undo; notes, events, reminders, brightness, power mode and the trash are taken back where they are.", "security-high-symbolic")
        g = self.group("Conversation")
        self.switch(g, "assistant.remember", "Remember the conversation", "Kept in a file only you can read, on this computer. Turning this off deletes it.")
        self.old = self.group("From the earlier assistant", "It ran a language model on this computer. The new one doesn't need it.")
        self.old_row, self.old_key = action(self.old, "Its language models", "", "Delete", self.drop)
        self.old.set_visible(False)

    def web(self, at: str):
        try:
            Gio.AppInfo.launch_default_for_uri(at, None)
        except GLib.Error as e:
            self.app.error("Couldn't open the browser", e.message)

    def shown(self):
        self.look()
        self.run(lambda: weight(OLD), self.show_old)

    def hidden(self):
        self.stop()

    def stop(self):
        if self.waits:
            GLib.source_remove(self.waits)
            self.waits = 0

    def look(self):
        def done(key):
            self.who.set_subtitle("Signed in. The assistant is ready." if key else "Not signed in. Your browser opens once, and it is free.")
            self.go.set_visible(not key)
            self.out.set_visible(bool(key))
            if key:
                self.stop()
        self.run(account.permission, done)

    def sign_in(self):
        self.tell_shell("assistant-sign-in")
        self.who.set_subtitle("Go on in the browser…")
        self.stop()
        left = [300]

        def again():
            left[0] -= 1
            self.look() if left[0] % 2 == 0 else None
            if left[0] <= 0:
                self.waits = 0
            return left[0] > 0
        self.waits = GLib.timeout_add_seconds(2, again)

    def sign_out(self):
        self.run(account.sign_out, lambda _r: (self.tell_shell("assistant-account"), self.look()), "Couldn't reach the keyring")

    def show_old(self, size: int):
        self.old.set_visible(size > 0)
        self.old_row.set_subtitle(f"{size / 1e9:.1f} GB on this computer")

    def drop(self):
        def go():
            self.run(lambda: [shutil.rmtree(d) for d in OLD if d.is_dir()], lambda _r: (self.app.toast("Deleted"), self.old.set_visible(False)), "Couldn't delete all of it")
        self.app.confirm("Delete the old language models?", f"This frees {self.old_row.get_subtitle().removesuffix(' on this computer')}. Nothing uses them any more.", "Delete", go)


__all__ = ["Assistant"]
