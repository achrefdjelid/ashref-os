"""What the assistant may do, plans of several steps, and routines.

There are four kinds of acts. To look and to change, to open and to run a command: the person decides for each whether a model asks every
time, may do it, or never may. A command is always asked for. Nothing here has an administrator's rights, and no setting gives them."""
from __future__ import annotations

import re
import uuid
from pathlib import Path

from . import fileops

LOOK, OPEN, CHANGE, COMMAND = "look", "open", "change", "command"
KINDS = {LOOK: ("Look", "Read files you name, your notes and calendar, the screen and the state of the computer"),
         OPEN: ("Open", "Applications, pages of Settings, the Store, your spaces"),
         CHANGE: ("Change", "Settings, sound and light, notes, reminders, new files, tidying a folder"),
         COMMAND: ("Run commands", "With your rights, in your folder. Each one is shown and asked for")}
KIND = {"search_files": LOOK, "read_file": LOOK, "list_folder": LOOK, "find_notes": LOOK, "list_events": LOOK, "system_status": LOOK, "security_status": LOOK, "look_at_screen": LOOK, "find_cause": LOOK,
        "open_app": OPEN, "open_settings": OPEN, "find_software": OPEN, "open_space": OPEN, "switch_workspace": OPEN, "go_back": OPEN, "run_command": COMMAND}
STEPS = 12


def kind(tool: str) -> str:
    """A tool that isn't in the list counts as one that changes something."""
    return KIND.get(tool, CHANGE)


def rule(settings, tool: str) -> str:
    """"ask", "allow" or "never", for a model. What the person types is their own doing and isn't asked about."""
    k = kind(tool)
    chosen = settings.get(f"ai.may_{k}")
    return "ask" if k == COMMAND and chosen == "allow" else chosen


# -- several steps in one sentence
JOIN = re.compile(r"\s*(?:[;\n]|,(?!\d)|،|\bthen\b|\band then\b|\band\b|&|\bet\b|\bpuis\b|\bet puis\b|(?<=\s)(?:و ?من ?بعد|ومنبعد|ثم|بعدها|و)(?=\s))\s*", re.I)
VERB = re.compile(r"^(open|start|launch|ouvre|lance|افتح|حل|شغل)\s+", re.I)


def split(text: str) -> list[str]:
    return [p.strip() for p in JOIN.split(text) if p and p.strip()]


def plan(text: str, parse) -> list[tuple[str, dict]]:
    """The steps of a wish such as "dark mode, volume 30 and open files and notes", or nothing unless every part is a command."""
    parts, out, verb = split(text), [], ""
    if not 2 <= len(parts) <= STEPS:
        return []
    for part in parts:
        call = parse(part)
        if call is None and verb:
            call = parse(f"{verb} {part}")
        if call is None:
            return []
        if m := VERB.match(part):
            verb = m[1]
        elif call[0] != "open_app":
            verb = ""
        out.append(call)
    return out


# -- routines
def clean(raw, tools) -> list[dict]:
    """[{"id", "name", "steps": [[tool, arguments]], "at": "HH:MM" or ""}]; whatever no longer fits is left out."""
    out = []
    for r in raw if isinstance(raw, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("name"), str) or not r["name"].strip() or not isinstance(r.get("steps"), list):
            continue
        steps = []
        for s in r["steps"][:STEPS]:
            if isinstance(s, list) and len(s) == 2 and s[0] in tools and kind(s[0]) != COMMAND:
                try:
                    steps.append([s[0], tools[s[0]].validate(s[1])])
                except ValueError:
                    continue
        at = r.get("at") if isinstance(r.get("at"), str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", r["at"]) else ""
        if steps:
            out.append({"id": str(r.get("id") or uuid.uuid4().hex[:8]), "name": " ".join(r["name"].split())[:40], "steps": steps, "at": at})
    return out


def called(routines: list[dict], text: str) -> dict | None:
    want = " ".join(text.split()).casefold().rstrip(".!?")
    return next((r for r in routines if r["name"].casefold() == want), None)


# -- tidying a folder
SORTS = {"Pictures": "jpg jpeg png gif webp heic avif bmp tif tiff svg raw cr2 nef", "Videos": "mp4 mkv mov avi webm m4v mpg mpeg wmv", "Music": "mp3 flac ogg opus m4a wav aac wma",
         "Documents": "pdf doc docx odt rtf txt md xls xlsx ods csv ppt pptx odp epub tex", "Archives": "zip tar gz xz bz2 zst 7z rar tgz", "Programs": "deb appimage flatpakref run exe msi apk iso img"}
SORT = {ending: name for name, endings in SORTS.items() for ending in endings.split()}
UNFINISHED = {".part", ".crdownload", ".download", ".tmp", ".partial"}


def sorting(folder: Path) -> list[tuple[Path, str]]:
    """The loose files of a folder and where each belongs. Folders, hidden files, launchers, links and unfinished downloads stay."""
    names = {p.name for p in folder.iterdir()}
    out = []
    for p in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
        if p.name.startswith(".") or p.is_symlink() or not p.is_file() or p.suffix.lower() in UNFINISHED | {".desktop"} or any(p.name + u in names for u in UNFINISHED):
            continue
        out.append((p, SORT.get(p.suffix.lower().lstrip("."), "Other")))
    return out


def tidy(folder: Path) -> tuple[str, dict]:
    """Sort the loose files of a folder into folders by kind: (what was done, the recipe to undo it)."""
    moves, folders, count = [], [], {}
    found = sorting(folder)
    if len({name for _p, name in found}) < 2 and len(found) < 4:
        return "There is nothing to tidy: only a few loose files.", {}
    for p, name in found:
        target = folder / name
        if not target.exists():
            target.mkdir()
            folders.append(str(target))
        if not target.is_dir():
            continue
        to = fileops.unique(target / p.name)
        try:
            p.rename(to)
        except OSError:                                  # somebody else's file, or a disk that is full: it stays
            continue
        moves.append([str(p), str(to)])
        count[name] = count.get(name, 0) + 1
    if not moves:
        return "Nothing could be moved.", {}
    return f"Sorted {len(moves)} files in {folder.name}: " + ", ".join(f"{n} to {name}" for name, n in count.items()) + ".", {"moves": moves, "folders": folders}


# -- a new project
PROJECTS = {
    "python": {"main.py": 'def main() -> None:\n    print("Hello")\n\n\nif __name__ == "__main__":\n    main()\n', "requirements.txt": "", ".gitignore": "__pycache__/\n.venv/\n"},
    "web": {"index.html": '<!doctype html>\n<html lang="en">\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>{name}</title>\n<link rel="stylesheet" href="style.css">\n<h1>{name}</h1>\n<script src="script.js"></script>\n</html>\n',
            "style.css": "body { font-family: system-ui, sans-serif; margin: 3rem auto; max-width: 42rem; }\n", "script.js": ""},
    "c": {"main.c": '#include <stdio.h>\n\nint main(void)\n{\n    puts("Hello");\n    return 0;\n}\n', "Makefile": "CFLAGS = -Wall -Wextra -O2\n\nmain: main.c\n\nclean:\n\trm -f main\n", ".gitignore": "main\n*.o\n"},
    "empty": {"README.md": "# {name}\n"},
}


def project(kind_: str, name: str, home: Path) -> Path:
    """A folder with the first files of a project, in Projects. An existing one is never touched."""
    name = re.sub(r"[/\x00-\x1f]", "-", " ".join(name.split())).lstrip(".")[:60]
    if not name or kind_ not in PROJECTS:
        raise ValueError("a project needs a name")
    folder = home / "Projects" / name
    if folder.exists():
        raise ValueError(f"there is already a project called “{name}”")
    folder.mkdir(parents=True)
    for file, text in ({"README.md": "# {name}\n"} | PROJECTS[kind_]).items():
        (folder / file).write_text(text.replace("{name}", name), "utf-8")
    return folder
