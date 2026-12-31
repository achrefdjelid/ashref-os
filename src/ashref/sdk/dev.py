"""ashref-dev: make, try, check and pack extensions."""
from __future__ import annotations

import argparse
import json
import select
import subprocess
import sys
import time
from pathlib import Path

from ..core import extensions as ext, paths

KEY = paths.CONFIG / "maker.key"
PROGRAM = '''"""{name}: an extension for Ashref OS."""
import json

import ashref_sdk as ashref

KEPT = ashref.DATA / "count.json"


def count():
    try:
        return json.loads(KEPT.read_text())
    except (OSError, ValueError):
        return 0


@ashref.widget(every=60)
def card():
    return {{"title": "{name}", "icon": "starred-symbolic", "value": str(count()), "text": "times pressed", "buttons": [{{"id": "more", "title": "Press"}}]}}


@ashref.press
def pressed(ident):
    KEPT.write_text(json.dumps(count() + 1))


@ashref.search
def answers(text):
    if text.lower().startswith("shout "):
        loud = text[6:].upper()
        return [{{"title": loud, "subtitle": "Copy it in capitals", "copy": loud}}]


ashref.run()
'''


def new(ident: str, name: str) -> Path:
    if not ext.ID.fullmatch(ident):
        raise ext.Bad("The id must look like org.example.name, in small letters.")
    folder = Path(ident)
    folder.mkdir()
    (folder / "manifest.json").write_text(json.dumps({"api": ext.API, "id": ident, "name": name, "about": "Counts how often it was pressed.", "version": "1.0", "maker": "Your name", "run": "main.py", "provides": ["widget", "search"], "may": []}, indent=2, ensure_ascii=False) + "\n", "utf-8")
    (folder / "main.py").write_text(PROGRAM.format(name=name.replace('"', "'").replace("\\", "")), "utf-8")
    return folder


def load(folder: str) -> ext.Extension:
    x = ext.check(ext.collect(Path(folder)))
    return ext.Extension(**{**x.__dict__, "folder": Path(folder).resolve()})


def run(x: ext.Extension, search: str, press: str, seconds: float) -> int:
    """In the same container as on the desktop, with its errors in the terminal."""
    if not x.run:
        print("A theme has no program to run.")
        return 0
    paths.ensure(ext.data_of(x.id))
    p = subprocess.Popen(ext.container(x), stdin=subprocess.PIPE, stdout=subprocess.PIPE, preexec_fn=ext.limits)
    shown, end, asks = 0, time.monotonic() + seconds, [q for q in ({"do": "search", "text": search, "n": 1} if search else None, {"do": "press", "id": press} if press else None) if q]
    for q in asks:
        p.stdin.write((json.dumps(q) + "\n").encode())
    p.stdin.flush()
    try:
        while time.monotonic() < end and p.poll() is None:
            if not select.select([p.stdout], [], [], 0.1)[0]:
                continue
            line = p.stdout.readline()
            if not line:
                break
            m = json.loads(line)
            for k, v in m.items():
                safe = {"widget": ext.card, "results": ext.results}.get(k, lambda v: v)(v)
                if k != "n":
                    print(f"{k}: {json.dumps(safe, ensure_ascii=False, indent=2)}")
                    shown += 1
    except KeyboardInterrupt:
        pass
    code = p.poll()
    if code is None:
        p.kill()
    p.wait()
    if code:
        print(f"It ended with an error ({code}).", file=sys.stderr)
    elif not shown:
        print("It said nothing.", file=sys.stderr)
    return 1 if code or not shown else 0


def main(argv: list[str]) -> int:
    a = argparse.ArgumentParser(prog="ashref-dev", description="Make, try, check and pack extensions for Ashref OS.")
    sub = a.add_subparsers(dest="do", required=True)
    s = sub.add_parser("new", help="a folder with an extension that works")
    s.add_argument("id")
    s.add_argument("--name", default="My extension")
    s = sub.add_parser("run", help="run it in its container and print what it says")
    s.add_argument("folder", nargs="?", default=".")
    s.add_argument("--search", default="", help="also type this into the launcher")
    s.add_argument("--press", default="", help="also press the button with this id")
    s.add_argument("--seconds", type=float, default=3)
    for name, words in (("check", "say whether it could be installed"), ("pack", "check, sign and pack it into one .ashx file")):
        sub.add_parser(name, help=words).add_argument("folder", nargs="?", default=".")
    sub.add_parser("key", help="the signature people see for what you make")
    o = a.parse_args(argv)
    try:
        if o.do == "new":
            print(f"Made {new(o.id, o.name)}/. Try it:  ashref-dev run {o.id} --search 'shout hello'")
        elif o.do == "check":
            x = load(o.folder)
            print(f"{x.name} {x.version} is all right. It adds {', '.join(ext.KINDS[p] for p in x.provides)}; permissions: {', '.join(ext.MAY[m] for m in x.may) or 'none'}.")
        elif o.do == "run":
            return run(load(o.folder), o.search, o.press, o.seconds)
        elif o.do == "pack":
            x = load(o.folder)
            target = Path(f"{x.id}-{x.version}{ext.ENDING}")
            ext.pack(Path(o.folder), target, ext.maker_key(KEY))
            print(f"{target} is ready. Install it in Settings, Apps, Plugins.")
        else:
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
            print(ext.fingerprint(ext.maker_key(KEY).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)))
            print(f"Keep {KEY} safe: updates of what you made must be signed with it.")
    except (ext.Bad, FileExistsError) as e:
        print(f"ashref-dev: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
