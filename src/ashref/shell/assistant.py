"""The assistant's panel (ashref.assist). Signed in with one press; from then on it is a conversation with somebody who also has hands.

What it did stands in the conversation with its Undo. What it wants to do to files, or to see of the person's, it asks for on a card that says
exactly what. While the person follows its steps the panel stays beside their work, and lets clicks and keys through to it."""
from __future__ import annotations

import re
import subprocess
import threading
from pathlib import Path

import cairo

from ..assist import account, cloud, files, hands, instant, talk
from ..core import markdown, ui
from ..core.ui import Gdk, Gio, GLib, Gtk, Pango, box, label
from .layer import Layer, Overlay

IDEAS = [  # sign, what is shown, what it means, what is asked
    ("folder-symbolic", "Organise my Downloads", "You see the plan before anything moves", "Look at my Downloads folder and organise it into a few clear folders."),
    ("video-display-symbolic", "Help me with what's on my screen", "It asks before it looks", "Look at my screen and help me with what I'm doing there."),
    ("dialog-question-symbolic", "Why is my computer slow?", "It measures and says what helps", "Why is my computer slow? Check it and tell me simply what I can do."),
    ("printer-symbolic", "Show me how to connect a printer", "Step by step, with buttons that lead there", "Show me step by step how to connect a printer."),
    ("document-edit-symbolic", "Write a letter with me", "You say what it is about", "I want to write a letter. Ask me the two or three things you need, then write it and save it in Documents."),
]
WITH_TEXT = [("Explain", "Explain this in simple words."), ("Translate", "Translate this: into Arabic if it is in another language, otherwise into English."), ("Improve", "Improve this text: keep its language and meaning, make it clear and correct. Give only the new text."),
             ("Shorten", "Tell me what matters in this, in a few lines.")]
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
WIDE = 430


def button(*args, **more) -> Gtk.Button:
    """The keyboard stays in the line one writes in, whatever is pressed."""
    b = ui.button(*args, **more)
    b.set_focus_on_click(False)
    return b


class Assistant(Overlay):
    kind = "assistant"

    def __init__(self, shell):
        super().__init__(shell)
        s = shell.settings
        self.table = hands.make(shell)
        self.store, self.key, self.asked_key = talk.Store(), None, False
        self.beside, self.running, self.signing, self.waiting, self.after = False, False, None, None, None
        self.given, self.selected, self.used = None, "", ""        # a file that was put to the question; the text chosen in a window
        self.talk = talk.Talk(shell, self, self.table, None)
        self.bubble, self.parts, self.due = None, [], 0
        self.log = box(vertical=True, spacing=10, css=("pad", "talk"), valign=Gtk.Align.END, vexpand=True)
        self.scroll = Gtk.ScrolledWindow(child=self.log, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        # The new position is set after the layout pass that reported the new height: set during it, the list keeps showing the old one.
        self.scroll.get_vadjustment().connect("changed", lambda a: GLib.idle_add(lambda: a.set_value(a.get_upper() - a.get_page_size()) and False))
        self.aside_key = button("ashref-window-symbolic", tip="Keep it beside my work", click=lambda: self.stay(not self.beside), css=("flat", "circular"))
        head = box(Gtk.Image(icon_name="ashref-spark-symbolic", pixel_size=22, css_classes=["spark"], valign=Gtk.Align.CENTER), label("Assistant", "h2", hexpand=True),
                   button("document-edit-symbolic", tip="New conversation", click=self.reset, css=("flat", "circular")), self.aside_key,
                   button("emblem-system-symbolic", tip="Assistant settings", click=lambda: (self.close_panel(), shell.settings_page("assistant")), css=("flat", "circular")), css=("nx-foot",), spacing=4)
        self.extra = box(vertical=True, spacing=6, css=("talk-extra",), visible=False)
        self.entry = Gtk.Entry(placeholder_text="Ask, or say what to do", hexpand=True, css_classes=["nx-search"])
        self.entry.connect("activate", lambda *_: self.send())
        self.go = button("go-up-symbolic", tip="Send", click=self.pressed, css=("circular", "suggested-action", "talk-go"))
        self.go.set_valign(Gtk.Align.CENTER)
        self.add = button("list-add-symbolic", tip="Add a file", click=self.choose_file, css=("flat", "circular"))
        self.add.set_valign(Gtk.Align.CENTER)
        self.card.append(head)
        self.card.append(self.scroll)
        self.card.append(self.extra)
        self.card.append(box(self.add, self.entry, self.go, spacing=6, css=("nx-searchbar",)))
        self.card.set_size_request(WIDE, -1)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", lambda _t, got, _x, _y: self.give(Path(got.get_files()[0].get_path())) if got.get_files() and got.get_files()[0].get_path() else False)
        self.card.add_controller(drop)
        s.on_change(self.on_setting)
        if s.get("assistant.remember"):
            self.talk.recall(self.store.load()[-60:])
        self.show_all()

    def on_setting(self, key, value):
        if key == "assistant.remember" and not value:
            self.store.clear()

    # -- opening, and staying beside
    def refresh(self):
        self.place("side")
        self.entry.grab_focus()
        if not self.asked_key:
            self.look_for_key()
        self.look_for_text()

    def look_for_key(self):
        def there(key):
            self.asked_key, changed = True, (key is None) != (self.key is None)
            self.key = self.talk.key = key
            if changed and not self.talk.said:
                self.show_all()
        ui.run_async(account.permission, there)

    def signed(self, key: str | None):
        """Signed in or out, here or in Settings."""
        self.asked_key, self.key, self.talk.key = True, key, key
        after, self.after = self.after, None
        self.show_all()
        if key and after:
            if not self.talk.said:
                ui.clear(self.log)
                self.log.set_valign(Gtk.Align.END)
            self.say("me", after[0] + (f"\n📎 {after[3].name}" if after[3] else ""))
            self.question(*after)

    def look_for_text(self):
        """The words that are chosen in the window underneath. They stay here unless one of the keys under them is pressed."""
        def read():
            got = subprocess.run(["wl-paste", "--primary", "--no-newline", "--type", "text"], capture_output=True, timeout=1.5).stdout[:80_000].decode("utf-8", "ignore").strip()
            return got if 12 <= len(got) and "\x00" not in got else ""

        def there(got):
            self.selected = got if got != self.used else ""
            self.show_extra()
        ui.run_async(read, there, lambda _e: None)

    def stay(self, on: bool):
        """Beside the work: only the card itself takes the pointer, and the keyboard goes where the person clicks."""
        self.beside = on
        (self.aside_key.add_css_class if on else self.aside_key.remove_css_class)("on")
        self.aside_key.set_tooltip_text("Close it when I click elsewhere" if on else "Keep it beside my work")
        if self.is_open():
            Layer.set_keyboard_mode(self, Layer.KeyboardMode.ON_DEMAND if on else Layer.KeyboardMode.EXCLUSIVE)
            self.feel()

    def feel(self, *_):
        if surface := self.get_surface():
            area = cairo.RectangleInt(0, 0, 32767, 32767)
            if self.beside:
                ok, r = self.card.compute_bounds(self)
                if ok:
                    area = cairo.RectangleInt(int(r.origin.x), int(r.origin.y), int(r.size.width) + 1, int(r.size.height) + 1)
            surface.set_input_region(cairo.Region(area))
        return False

    def open_panel(self, monitor=None):
        super().open_panel(monitor)
        if self.beside:
            Layer.set_keyboard_mode(self, Layer.KeyboardMode.ON_DEMAND)
            GLib.timeout_add(500, self.feel)

    def close_panel(self):
        if self.beside and not self.leaving:
            self.beside = False
            self.aside_key.remove_css_class("on")
        super().close_panel()

    def vanish(self) -> bool:
        """Out of the picture that is taken of the screen."""
        if self.is_open():
            self.root.set_opacity(0.005)            # not to be seen; with nothing at all to draw, GTK leaves the last picture on the screen
            return True
        return False

    def reappear(self):
        self.root.set_opacity(1)

    # -- what stands in the panel
    def show_all(self):
        ui.clear(self.log)
        self.bubble = None
        if self.talk.said:
            for who, words in self.talk.said[-40:]:
                self.say(who, words)
        elif self.key:
            self.log.append(self.ideas())
        else:
            self.log.append(self.welcome())
        self.log.set_valign(Gtk.Align.END if self.talk.said else Gtk.Align.CENTER)

    def welcome(self) -> Gtk.Widget:
        self.sign_key = button(label="Sign in", css=("suggested-action", "pill", "talk-sign"), click=self.sign_key_pressed)
        self.sign_key.set_halign(Gtk.Align.CENTER)
        self.sign_words = label("", ("dim", "small"), wrap=True, xalign=0.5, justify=Gtk.Justification.CENTER, max_width_chars=40, visible=False)
        can = box(vertical=True, spacing=12, css=("talk-can",))
        for sign, words in (("folder-symbolic", "Put your files in order"), ("dialog-question-symbolic", "Answer and explain, in your own words"), ("preferences-system-symbolic", "Change settings and find what is slow"),
                            ("ashref-star-symbolic", "Show you the way, step by step")):
            can.append(box(Gtk.Image(icon_name=sign, css_classes=["spark"]), label(words, wrap=True, hexpand=True), spacing=12))
        return box(label("An assistant that gets things done", "h1", wrap=True, xalign=0.5, justify=Gtk.Justification.CENTER), can, self.sign_key, self.sign_words,
                   label("Your browser opens once. Sign in or make a free account at OpenRouter, press Authorize, and it is ready. What you ask is sent to that service; your files and your screen only when you allow it.",
                         ("dim", "small"), wrap=True, xalign=0.5, justify=Gtk.Justification.CENTER, max_width_chars=44), vertical=True, spacing=18, css=("talk-hello",))

    def ideas(self) -> Gtk.Widget:
        rows = box(vertical=True, spacing=6)
        for sign, title, about, ask in IDEAS:
            b = Gtk.Button(child=box(Gtk.Image(icon_name=sign, pixel_size=18, css_classes=["spark"]), box(label(title, "section", wrap=True), label(about, ("dim", "small"), wrap=True), vertical=True, hexpand=True), spacing=13), css_classes=["talk-idea"], focus_on_click=False)
            b.connect("clicked", lambda _b, ask=ask, title=title: self.send(title, ask))
            rows.append(b)
        return box(label("What shall we do?", "h1"), rows, vertical=True, spacing=14, css=("talk-hello",))

    def show_extra(self):
        """Over the line one writes in: the file that goes along, or the words chosen in a window."""
        ui.clear(self.extra)
        if self.given:
            self.extra.append(box(Gtk.Image(icon_name="text-x-generic-symbolic"), label(self.given.name, ellipsize=Pango.EllipsizeMode.MIDDLE, hexpand=True, max_width_chars=30), button("window-close-symbolic", tip="Leave it out", click=lambda: self.give(None), css=("flat", "circular", "small")),
                                  spacing=9, css=("talk-given",)))
        elif self.selected:
            first = " ".join(self.selected.split())
            keys = box(spacing=6)
            for title, ask in WITH_TEXT:
                keys.append(button(label=title, css=("chip",), click=lambda title=title, ask=ask: self.with_text(title, ask)))
            self.extra.append(box(box(label(f"“{first[:200]}”", ("dim", "small"), ellipsize=Pango.EllipsizeMode.END, hexpand=True, max_width_chars=30), button("window-close-symbolic", tip="Not this", click=self.not_text, css=("flat", "circular", "small")), spacing=6), keys, vertical=True, spacing=6, css=("talk-given",)))
        self.extra.set_visible(self.extra.get_first_child() is not None and bool(self.key))

    def not_text(self):
        self.used, self.selected = self.selected, ""
        self.show_extra()

    def with_text(self, title: str, ask: str):
        text = self.selected
        self.not_text()
        self.send(title, ask, text)

    def give(self, path: Path | None) -> bool:
        self.given = path if path and path.is_file() else None
        self.show_extra()
        if self.given:
            self.entry.grab_focus()
        return bool(self.given)

    def choose_file(self):
        from ..apps import picker
        monitor = self.monitor
        self.close_panel()

        def got(paths):
            self.open_panel(monitor)
            if paths:
                self.give(Path(paths[0]))
        picker.Picker(self.shell, got, picker.OPEN, "Add a file")

    # -- signing in
    def sign_key_pressed(self):
        """The key under the words about signing in: while the browser is waited for, it cancels."""
        if self.signing:
            self.signing.stop()
        else:
            self.sign_in()

    def sign_in(self):
        if self.signing:                         # asked for again, maybe after the browser was closed: a new attempt takes its place
            self.signing.stop()
        attempt = self.signing = account.SignIn()
        try:
            at = attempt.begin()
            Gio.AppInfo.launch_default_for_uri(at, None)
        except (OSError, GLib.Error) as e:
            self.shell.log.warning("sign-in: %s", e)
            attempt.stop()
            self.signing = None
            self.tell_sign("The browser could not be opened.")
            return
        self.tell_sign("Go on in the browser. This page waits for you.", "Cancel")
        self.close_panel()

        def there(key):
            if attempt is not self.signing:
                return
            self.signing = None
            self.signed(key)
            if not self.is_open():
                self.open_panel(self.shell.focused_monitor())

        def failed(e):
            if attempt is not self.signing:
                return
            self.signing = None
            self.tell_sign("" if isinstance(e, account.Cancelled) else str(e) if isinstance(e, account.SignInError) else "The sign-in could not be kept: your keyring is not open.")
            if not isinstance(e, account.SignInError):
                self.shell.log.error("sign-in: %s", type(e).__name__)
            if not isinstance(e, account.Cancelled) and not self.is_open():
                self.open_panel(self.shell.focused_monitor())

        def work():
            key = attempt.finish()
            account.keep(key)
            return key
        ui.run_async(work, there, failed)

    def tell_sign(self, words: str, key: str = "Sign in"):
        if card := getattr(self, "sign_card", None):
            if card.get_parent() is self.log:
                self.log.remove(card)
            self.sign_card = None
        if (at := getattr(self, "sign_words", None)) and at.is_ancestor(self.log):
            at.set_label(words)
            at.set_visible(bool(words))
            self.sign_key.set_label(key)
        elif words:                              # the welcome page is not up: said in the conversation
            press = button(label=key, css=("suggested-action", "small"), click=self.sign_key_pressed)
            press.set_halign(Gtk.Align.START)
            self.sign_card = box(label(words, wrap=True, max_width_chars=42), press, vertical=True, spacing=9, css=("bubble", "ask"))
            self.log.append(self.sign_card)

    # -- asking
    def reset(self):
        self.talk.stop()
        if self.waiting:
            self.waiting(False)
        self.talk = talk.Talk(self.shell, self, self.table, self.key)
        self.store.clear()
        self.after = None
        self.settled()
        self.show_all()

    def pressed(self):
        if self.running:
            self.talk.stop()
            if self.waiting:
                self.waiting(False)
        else:
            self.send()

    def send(self, shown: str | None = None, ask: str | None = None, extra: str = ""):
        """`shown`: what stands in the bubble when it isn't what was typed; `ask`: what is really asked."""
        if self.running:
            return
        words = (shown if shown is not None else self.entry.get_text()).strip()
        if not words and not self.given:
            return
        if shown is None:
            self.entry.set_text("")
        if not self.talk.said and not (first := self.log.get_first_child()) or not self.talk.said and first.has_css_class("talk-hello"):
            ui.clear(self.log)
            self.log.set_valign(Gtk.Align.END)
        given, self.given = self.given, None
        self.show_extra()
        words = words or "What is in this file?"
        self.say("me", words + (f"\n📎 {given.name}" if given else ""))
        if not given and not extra and (found := instant.understand(words, self.installed)):
            self.at_once(words, *found)
            return
        if not self.key:
            self.after = words, ask, extra, given             # it is asked as soon as they are signed in
            self.trouble(cloud.CloudError("Sign in once, and I'll answer this right away. It is free.", "signed-out"))
            return
        self.question(words, ask, extra, given)

    def question(self, words: str, ask: str | None, extra: str, given: Path | None):
        self.running = True
        self.go.set_icon_name("media-playback-stop-symbolic")
        self.go.set_tooltip_text("Stop")
        conversation, used = self.talk, self.key

        def work():
            picture = b""
            text = extra
            if given:                                    # the person has put it to the question themselves: that is the permission
                if given.suffix.lower() in PICTURES:
                    picture = small_picture(given)
                else:
                    text = f"[{given.name}]\n{files.read(given)}"
            return conversation.ask(ask or words, text, picture)

        def over(answer=None, error=None):
            if conversation is not self.talk:            # a new conversation has begun meanwhile
                return
            self.settled()
            if getattr(error, "kind", "") == "signed-out":
                self.after = words, ask, extra, given
                if self.key == used:             # the service refuses it: forgotten, so that no place says "signed in"
                    self.key = conversation.key = None
                    ui.run_async(account.sign_out, None, lambda e: self.shell.log.warning("keyring: %s", type(e).__name__))
            if error is None and self.shell.settings.get("assistant.remember"):
                self.store.add(("me", words), ("bot", answer))
            if error is not None:
                self.trouble(error)
        ui.run_async(work, over, lambda e: over(error=e))

    def installed(self, name: str) -> bool:
        from ..core import search
        return any(search.score(name, a.get_display_name(), "") >= 75 for a in Gio.AppInfo.get_all() if a.should_show())

    def at_once(self, words: str, name: str, args: dict, said: str):
        def done(got):
            if name == "undo_last":
                self.say("bot", got.text)
            elif name == "open_app" and got.text.startswith("No "):
                self.say("bot", got.text)
            else:
                self.say("bot", said)
            answer = got.text if name == "undo_last" else said
            self.talk.said += [("me", words), ("bot", answer)]
            if self.shell.settings.get("assistant.remember"):
                self.store.add(("me", words), ("bot", answer))
        ui.run_async(lambda: self.talk.carry_out(self.table[name], self.table[name].check(args)), done, lambda e: self.say("error", str(e)))

    def settled(self):
        self.running, self.waiting = False, None
        self.go.set_icon_name("go-up-symbolic")
        self.go.set_tooltip_text("Send")
        self.write()
        if self.bubble is not None:
            self.bubble.remove_css_class("thinking")
            if not "".join(self.parts).strip():
                self.log.remove(self.bubble)
        self.bubble = None

    def trouble(self, error: Exception):
        kind = getattr(error, "kind", "")
        if kind == "stopped":
            self.add_line("Stopped")
            return
        if not isinstance(error, (cloud.CloudError, ValueError)):
            self.shell.log.error("assistant", exc_info=error)
        words = str(error) if isinstance(error, (cloud.CloudError, ValueError)) else "Something went wrong. Try again."
        card = box(label(words[:1].upper() + words[1:], wrap=True, max_width_chars=42), vertical=True, spacing=9, css=("bubble", "ask" if kind == "signed-out" else "error"))
        if kind == "signed-out":
            card.append(button(label="Sign in", css=("suggested-action", "small"), click=self.sign_in))
        elif kind == "consent":
            card.append(button(label="Open the privacy page", css=("small",), click=lambda: (self.close_panel(), Gio.AppInfo.launch_default_for_uri(account.TRAINING, None))))
        if last := card.get_last_child():
            last.set_halign(Gtk.Align.START)
        self.log.append(card)

    # -- what the conversation tells the panel; it comes from another thread
    def begin(self):
        GLib.idle_add(self._begin)

    def _begin(self):
        self.write()
        if self.bubble is not None and not "".join(self.parts).strip():
            self.log.remove(self.bubble)
        elif self.bubble is not None:
            self.bubble.remove_css_class("thinking")
        self.parts = []
        self.bubble = self.say("bot", "…")
        self.bubble.add_css_class("thinking")
        return False

    def said(self, piece: str):
        def on():
            self.parts.append(piece)
            if not self.due:                             # many small pieces a second: the words are set anew some twenty times
                self.due = GLib.timeout_add(45, self.write)
            return False
        GLib.idle_add(on)

    def write(self):
        if self.due:
            GLib.source_remove(self.due)
            self.due = 0
        if self.bubble is not None and (words := "".join(self.parts).strip()):
            self.bubble.remove_css_class("thinking")
            self.words(self.bubble, words)
        return False

    def did(self, text: str, undo: int | None):
        GLib.idle_add(lambda: self.add_line(text, undo) and False)

    def add_line(self, text: str, undo: int | None = None):
        row = box(Gtk.Image(icon_name="object-select-symbolic", css_classes=["spark"], valign=Gtk.Align.START), label(text, ("dim", "small"), wrap=True, max_width_chars=40, hexpand=True), spacing=8, css=("bubble", "did"))
        if undo:
            def back(b):
                try:
                    said = self.shell.acts.undo(undo)
                except ValueError as e:
                    said = str(e)
                row.remove(b)
                row.append(label(said, ("dim", "small")))
            key = button(label="Undo", css=("flat", "small"))
            key.connect("clicked", back)
            row.append(key)
        self.put(row)
        return False

    def put(self, widget):
        """Before the answer that is still being written."""
        if self.bubble is not None and self.bubble.get_parent() is self.log and not "".join(self.parts).strip():
            self.log.insert_child_after(widget, self.bubble.get_prev_sibling())
        else:
            self.log.append(widget)

    def ask(self, hand: hands.Hand, args: dict, detail: list[str]) -> bool:
        """Waits on the worker thread for the answer to a card."""
        done, answer = threading.Event(), [False]
        conversation, card_reply = self.talk, []          # a new conversation may replace self.talk while the card waits

        def show():
            share = hand.level == hands.SHARE
            words = hand.words(args)
            card = box(vertical=True, spacing=9, css=("bubble", "ask"))
            card.append(label(f"May I see {words}?" if share else words, "section", wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=38))
            if share:
                card.append(label("It is sent to the service that answers." if hand.each else "Sent to the service that answers, for this conversation.", ("dim", "small"), wrap=True, max_width_chars=42))
            if detail:
                lines = box(vertical=True, spacing=4)
                for line in detail:
                    lines.append(label(line, "small", wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, max_width_chars=44))
                card.append(lines if len(detail) <= 8 else Gtk.ScrolledWindow(child=lines, min_content_height=190, max_content_height=190, hscrollbar_policy=Gtk.PolicyType.NEVER))
                if hand.level == hands.CHANGE and hand.name != "move_to_trash":
                    card.append(label("Nothing is deleted, and you can undo it.", ("dim", "small"), wrap=True))

            def reply(yes: bool):
                if done.is_set():
                    return
                answer[0], self.waiting = yes, None
                if card.get_parent():
                    self.log.remove(card)
                if not yes:
                    self.add_line(f"Not done: {words}" if not share else f"Not shared: {words}")
                done.set()
            self.waiting = reply
            card_reply.append(reply)
            yes = button(label="Allow" if share else "Do it", css=("suggested-action", "small"), click=lambda: reply(True))
            card.append(box(yes, button(label="No", css=("small",), click=lambda: reply(False)), spacing=7))
            self.put(card)
            if not self.is_open():
                self.shell.notifications.post("The assistant asks", f"May I see {words}?" if share else words, "ashref-spark-symbolic", 1, actions=(("Show", lambda: self.is_open() or self.open_panel(self.shell.focused_monitor())),))
            return False
        GLib.idle_add(show)
        while not done.wait(0.25):
            if conversation.stopped:
                GLib.idle_add(lambda: card_reply and card_reply[0](False) and False)
                done.wait(2)
                return False
        return answer[0]

    def show(self, what: tuple):
        GLib.idle_add(lambda: self._show(what) and False)

    def _show(self, what: tuple):
        if what[0] == "files":
            rows = box(vertical=True, spacing=2, css=("bubble", "talk-files"))
            for p in what[1][:8]:
                icon = Gio.content_type_get_icon("inode/directory" if p.is_dir() else Gio.content_type_guess(p.name, None)[0])
                b = Gtk.Button(child=box(Gtk.Image(gicon=icon, pixel_size=24), box(label(p.name, ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=34), label(files.called(p.parent, Path.home()).replace(".", "Home", 1) if p.parent == Path.home() else files.called(p.parent, Path.home()), ("dim", "small"), ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=34), vertical=True, hexpand=True), spacing=10),
                               css_classes=["flat", "talk-file"], focus_on_click=False)
                b.connect("clicked", lambda _b, p=p: self.open_path(p))
                rows.append(b)
            self.put(rows)
        elif what[0] == "steps":
            _k, title, steps = what
            card = box(label(title, "section", wrap=True, max_width_chars=38), vertical=True, spacing=12, css=("bubble", "talk-steps"))
            for n, step in enumerate(steps, 1):
                side = box(label(step["do"], wrap=True, max_width_chars=36), vertical=True, spacing=6, hexpand=True)
                if step["page"] or step["app"]:
                    where = f"Open {hands.PAGES[step['page']]}" if step["page"] else f"Open {step['app']}"
                    b = button(label=where, css=("small",), click=lambda step=step: self.lead(step))
                    b.set_halign(Gtk.Align.START)
                    side.append(b)
                card.append(box(label(str(n), "talk-number", xalign=0.5, valign=Gtk.Align.START), side, spacing=11))
            self.put(card)

    def lead(self, step: dict):
        """There, and the steps stay beside it. The window that opens is not left under them."""
        self.stay(True)

        def beside():
            ok, r = self.card.compute_bounds(self)
            if self.beside and ok:
                self.shell.windows.clear_of(int(r.origin.x) - 12)
            return False
        for wait in (900, 2200):                         # an application that takes its time
            GLib.timeout_add(wait, beside)
        if step["page"]:
            self.shell.settings_page(step["page"])
        else:
            ui.run_async(lambda: self.table["open_app"].run(name=step["app"]))

    def open_path(self, p: Path):
        self.close_panel()
        if p.is_dir():
            self.shell.spawn(["ashref-app", "files", str(p)])
            return
        try:
            Gio.AppInfo.launch_default_for_uri(p.as_uri(), None)
        except GLib.Error as e:
            self.shell.notifications.post(f"Couldn't open {p.name}", e.message, "dialog-warning-symbolic")

    # -- words
    def say(self, who: str, text: str) -> Gtk.Label:
        l = label("", ("bubble", who), wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True, max_width_chars=44, xalign=0, halign=Gtk.Align.END if who == "me" else Gtk.Align.START)
        l.set_focusable(False)
        self.words(l, text, who == "bot")
        self.log.append(l)
        return l

    @staticmethod
    def words(bubble: Gtk.Label, text: str, rich: bool = True):
        """Light Markdown; what would not parse is shown as it is. Arabic begins at the right."""
        first = re.search(r"[^\W\d_]", text)
        bubble.set_xalign(1.0 if first and "\u0590" <= first[0] <= "\u08ff" else 0.0)
        if rich:
            marked = markdown.markup(text)
            try:
                Pango.parse_markup(markdown.without_links(marked), -1, "\0")
                bubble.set_markup(marked)
                return
            except GLib.Error:
                pass
        bubble.set_text(text)


def small_picture(path: Path) -> bytes:
    from gi.repository import GdkPixbuf
    try:
        w, h = GdkPixbuf.Pixbuf.get_file_info(str(path))[1:]
        k = min(1.0, 1568 / max(w, h, 1))
        p = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), max(1, round(w * k)), max(1, round(h * k)), True).apply_embedded_orientation()
        if p.get_has_alpha():
            flat = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, p.get_width(), p.get_height())
            flat.fill(0xFFFFFFFF)
            p.composite(flat, 0, 0, p.get_width(), p.get_height(), 0, 0, 1, 1, GdkPixbuf.InterpType.NEAREST, 255)
            p = flat
        ok, data = p.save_to_bufferv("jpeg", ["quality"], ["85"])
    except GLib.Error as e:
        raise ValueError(f"{path.name} can't be read as a picture") from e
    if not ok:
        raise ValueError(f"{path.name} can't be read as a picture")
    return bytes(data)
