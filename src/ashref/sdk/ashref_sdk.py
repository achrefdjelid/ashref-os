"""What an extension of Ashref OS imports. It runs as a program of its own in a container (see docs/DEVELOPING.md) and draws nothing itself:
it says what is to be shown, and the desktop draws it in the look of the template in use.

    import ashref_sdk as ashref

    @ashref.widget(every=60)
    def card():
        return {"title": "Hello", "value": "42", "text": "the answer"}

    ashref.run()
"""
import json
import os
import select
import sys
import time
import traceback
from pathlib import Path

DATA = Path(os.environ.get("ASHREF_DATA") or ".")       # the only folder that is written to; it goes when the extension is removed
_widget = _search = _toggle = _press = None
_every, _due = 60.0, 0.0


def _say(**what):
    sys.__stdout__.write(json.dumps(what, ensure_ascii=False) + "\n")
    sys.__stdout__.flush()


def widget(every=60):
    """A card on the desktop, asked for again after so many seconds (at least 1). Return a dict: title, value, text, icon, progress (0 to 1),
    lines ([[left, right], ...]), buttons ([{"id", "title"}, ...]). None hides it."""
    def keep(fn):
        global _widget, _every
        _widget, _every = fn, max(1.0, float(every))
        return fn
    return keep


def search(fn):
    """fn(text) returns results for what was typed in the launcher: [{"title", "subtitle", "icon", and one of "copy", "open", "press"}]"""
    global _search
    _search = fn
    return fn


def toggle(title, icon="application-x-addon-symbolic", on=False):
    """A switch in the quick settings; the function gets True or False when it is pressed. Return False to refuse."""
    def keep(fn):
        global _toggle
        _toggle = {"title": title, "icon": icon, "on": bool(on), "fn": fn}
        return fn
    return keep


def press(fn):
    """fn(id): a button of the card, or a result with "press", was chosen."""
    global _press
    _press = fn
    return fn


def notify(title, text=""):
    """Needs the permission "notifications"."""
    _say(notify={"title": str(title), "text": str(text)})


def island(title=None, text="", progress=None):
    """Something that takes a while, at the top of the screen; without a title it ends. Needs the permission "island"."""
    _say(island=None if title is None else {"title": str(title), "text": str(text), "progress": progress})


def refresh():
    """Ask for the card again at once."""
    global _due
    _due = 0.0


def _card():
    global _due
    _due = time.monotonic() + _every
    if _widget:
        _say(widget=_widget())


def _switch():
    _say(toggle={k: _toggle[k] for k in ("title", "icon", "on")})


def _handle(m):
    do = m.get("do")
    if do == "search" and _search:
        _say(results=list(_search(str(m.get("text", ""))) or []), n=m.get("n"))
    elif do == "set" and _toggle:
        if _toggle["fn"](bool(m.get("on"))) is not False:
            _toggle["on"] = bool(m.get("on"))
        _switch()
        refresh()
    elif do == "press" and _press:
        _press(str(m.get("id", "")))
        refresh()


def run():
    """Hand over to the desktop. Doesn't return before the desktop ends the extension."""
    sys.stdout = sys.stderr                              # print() is for the developer, not for the desktop
    if _toggle:
        _switch()
    rest = b""
    while True:
        if _widget and time.monotonic() >= _due:
            _card()
        ready, _, _ = select.select([0], [], [], max(0.0, _due - time.monotonic()) if _widget else None)
        if ready:
            data = os.read(0, 65536)
            if not data:
                return
            *lines, rest = (rest + data).split(b"\n")
            for line in lines:
                try:
                    _handle(json.loads(line))
                except Exception:                        # one bad answer is written down, and the extension goes on
                    traceback.print_exc()
