"""Work on files the assistant can do as one act: tidying a folder by kind, and starting a project."""
from __future__ import annotations

import re
from pathlib import Path

from . import fileops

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
