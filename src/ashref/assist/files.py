"""Files for the assistant: only in the person's own folders, never a hidden one, and nothing is ever deleted or replaced."""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from ..core import fileops

FOLDERS = {"DOWNLOAD": "downloads download téléchargements telechargements التحميلات تحميلات التنزيلات تنزيلات", "DOCUMENTS": "documents document المستندات مستندات الوثائق وثائق",
           "DESKTOP": "desktop bureau المكتب سطح-المكتب", "PICTURES": "pictures photos images الصور صور", "VIDEOS": "videos vidéos الفيديو الفيديوهات فيديوهات", "MUSIC": "music musique الموسيقى موسيقى الأغاني"}
KINDS = {"pictures": "jpg jpeg png gif webp svg heic bmp tif tiff", "videos": "mp4 mkv webm mov avi m4v", "music": "mp3 flac ogg opus m4a wav aac",
         "documents": "pdf doc docx odt rtf txt md xls xlsx ods csv ppt pptx odp epub", "archives": "zip tar gz xz bz2 zst 7z rar"}
LIMIT = 24_000                               # characters of a file that are sent


def special(name: str, dirs) -> Path | None:
    """A folder as a person calls it, in one of three languages. `dirs(KIND)` gives its path."""
    word = " ".join(name.split()).strip("/~").casefold().replace(" ", "-")
    for kind, words in FOLDERS.items():
        if word in words.split():
            return Path(p) if (p := dirs(kind)) else None
    return None


def within(raw: str, home: Path, dirs=lambda _k: None, there: bool = True) -> Path:
    """A path the assistant may use. Links are followed first, so that one which leads elsewhere is refused like its target."""
    home, raw = home.resolve(), str(raw).strip().strip("\"'")
    if not raw or "\x00" in raw:
        raise ValueError("no file was named")
    head, _, rest = raw.replace("\\", "/").partition("/")
    given = Path(raw).expanduser()
    tries = [given] if given.is_absolute() else []
    if not given.is_absolute():
        if place := special(head, dirs):
            tries.append(place / rest if rest else place)
        tries.append(home / given)
        if there and "/" not in raw:
            tries += [Path(p) / given for k in ("DESKTOP", "DOWNLOAD", "DOCUMENTS", "PICTURES") if (p := dirs(k))]
    for p in tries if there else tries[:1]:
        try:
            real = p.resolve(strict=there)
        except (OSError, RuntimeError):
            continue
        if real != home and home not in real.parents:
            raise ValueError("only files in your own folders can be used")
        if any(part.startswith(".") for part in real.relative_to(home).parts):
            raise ValueError("hidden files and folders are off limits")
        return real
    raise ValueError(f"“{raw}” was not found in your folders")


def called(path: Path, home: Path) -> str:
    """As it is told: from the home folder on."""
    try:
        return str(path.relative_to(home.resolve())) or "."
    except ValueError:
        return path.name


def read(path: Path) -> str:
    """The words in a file: text, PDF, Word, LibreOffice. A ValueError says why there are none."""
    if not path.is_file():
        raise ValueError(f"{path.name} is not a file")
    kind = path.suffix.lower()
    try:
        if kind == ".pdf":
            text = _pdf(path)
        elif kind in (".docx", ".odt", ".pptx", ".odp", ".ods", ".xlsx"):
            text = _packed(path, kind)
        else:
            with open(path, "rb") as f:
                raw = f.read(4 * LIMIT + 4)
            if b"\x00" in raw:
                raise ValueError(f"{path.name} holds no text that can be read")
            text = raw.decode("utf-8", "ignore") if len(raw) > 4 * LIMIT else _decoded(raw, path.name)
    except (OSError, zipfile.BadZipFile, ElementTree.ParseError, KeyError) as e:
        raise ValueError(f"{path.name} can't be read") from e
    text = text.strip()
    if not text:
        raise ValueError(f"{path.name} holds no text; it may be a scan or a picture")
    return text if len(text) <= LIMIT else text[:LIMIT] + "\n… (only the beginning of a longer file)"


def _decoded(raw: bytes, name: str) -> str:
    for code in ("utf-8", "cp1256" if any(b >= 0xC0 for b in raw) and name.isascii() is False else "latin-1"):
        try:
            return raw.decode(code)
        except UnicodeDecodeError:
            continue
    raise ValueError(f"{name} holds no text that can be read")


def _pdf(path: Path) -> str:
    import gi
    gi.require_version("Poppler", "0.18")
    from gi.repository import GLib, Poppler
    try:
        book = Poppler.Document.new_from_file(path.as_uri(), None)
    except GLib.Error as e:
        raise ValueError(f"{path.name} can't be opened: it may be locked with a password") from e
    out, long = [], 0
    for n in range(min(book.get_n_pages(), 200)):
        out.append(book.get_page(n).get_text() or "")
        long += len(out[-1])
        if long > LIMIT:
            break
    return "\n\n".join(out)


def _packed(path: Path, kind: str) -> str:
    """The words inside the package of an office document. A part that unpacks to something huge is left alone."""
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if {".docx": n == "word/document.xml", ".pptx": bool(re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), ".xlsx": n == "xl/sharedStrings.xml"}.get(kind, n == "content.xml")]
        out = []
        for name in sorted(names, key=lambda n: (len(n), n))[:60]:
            if z.getinfo(name).file_size > 40_000_000:
                raise ValueError(f"{path.name} is too large")
            raw = z.read(name)
            if b"<!DOCTYPE" in raw[:2000] or b"<!ENTITY" in raw[:2000]:
                raise ValueError(f"{path.name} can't be read")
            line = []
            for e in ElementTree.fromstring(raw).iter():
                tag = e.tag.rsplit("}", 1)[-1] if isinstance(e.tag, str) else ""
                if tag in ("p", "h", "si", "table-row"):
                    line.append("\n")
                elif tag in ("tab", "table-cell"):
                    line.append("\t")
                if e.text:
                    line.append(e.text)
                if e.tail and e.tail.strip():
                    line.append(e.tail)
            out.append("".join(line))
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(out))


def listing(folder: Path, most: int = 300) -> list[tuple[str, int, float, bool]]:
    """(name, bytes, changed at, whether it is a folder) of what is in it, the newest first; hidden things are not told."""
    if not folder.is_dir():
        raise ValueError(f"{folder.name} is not a folder")
    out = []
    for p in folder.iterdir():
        if p.name.startswith("."):
            continue
        try:
            s = p.stat()
        except OSError:
            continue
        out.append((p.name, s.st_size, s.st_mtime, p.is_dir()))
    return sorted(out, key=lambda x: -x[2])[:most]


def newest(home: Path, kind: str = "", most: int = 15, since: float = 0) -> list[Path]:
    """The files changed last, in the folders a person keeps things in."""
    ends, out, looked = set(KINDS.get(kind, "").split()), [], 0
    waiting = [p for p in home.iterdir() if p.is_dir() and not p.name.startswith(".") and not p.is_symlink()] + [home]
    deep = {p: 0 for p in waiting}
    while waiting and looked < 30_000:
        folder = waiting.pop(0)
        try:
            inside = list(folder.iterdir())
        except OSError:
            continue
        for p in inside:
            looked += 1
            if p.name.startswith(".") or p.is_symlink():
                continue
            if p.is_dir():
                if folder != home and deep[folder] < 4 and p.name not in ("node_modules", "__pycache__", "target", "build"):
                    waiting.append(p)
                    deep[p] = deep[folder] + 1
            elif not ends or p.suffix.lower().lstrip(".") in ends:
                try:
                    at = p.stat().st_mtime
                except OSError:
                    continue
                if at >= since:
                    out.append((at, p))
    return [p for _at, p in sorted(out, key=lambda x: -x[0])[:most]]


def planned(moves: list, home: Path, dirs) -> list[tuple[Path, Path]]:
    """Checks a list of {"file", "to"}: each file is there, each new place lies in the person's folders and is still free."""
    out, taken = [], set()
    if not isinstance(moves, list) or not 1 <= len(moves) <= 300:
        raise ValueError("a plan moves between 1 and 300 files")
    for m in moves:
        if not isinstance(m, dict) or not isinstance(m.get("file"), str) or not isinstance(m.get("to"), str):
            raise ValueError("each move needs a file and where it goes")
        old = within(m["file"], home, dirs)
        if old == home.resolve() or old in {Path(p).resolve() for k in FOLDERS if (p := dirs(k))}:
            raise ValueError("your main folders themselves stay where they are")
        new = within(m["to"], home, dirs, there=False)
        if m["to"].rstrip().endswith("/") or new.is_dir():
            new = new / old.name
        if any(p.startswith(".") for p in new.relative_to(home.resolve()).parts):
            raise ValueError("hidden files and folders are off limits")
        if old.is_file() and new.suffix.lower() != old.suffix.lower():
            new = new.with_name(new.name + old.suffix)     # a new name never changes what kind of file it is
        if new == old:
            continue
        if old in new.parents:
            raise ValueError(f"{old.name} can't go into itself")
        while new.exists() or new in taken:
            new = _next(new)
        taken.add(new)
        out.append((old, new))
    return out


def _next(p: Path) -> Path:
    m = re.fullmatch(r"(.*) \((\d+)\)", p.stem)
    return p.with_name(f"{m[1]} ({int(m[2]) + 1}){p.suffix}" if m else f"{p.stem} (2){p.suffix}")


def move(plan: list[tuple[Path, Path]]) -> tuple[int, dict]:
    """Carry it out: (how many, the recipe that takes it back). What can't be moved stays where it is."""
    moves, folders = [], []
    for old, new in plan:
        try:
            missing = [p for p in (new.parent, *new.parent.parents) if not p.exists()]
            for p in reversed(missing):
                p.mkdir()
                folders.append(str(p))
            if new.exists():
                continue
            old.rename(new)
            moves.append([str(old), str(new)])
        except OSError:
            continue
    return len(moves), {"moves": moves, "folders": folders} if moves or folders else {}


def write_new(path: Path, text: str) -> Path:
    """A new file. One that is there already is never written over: the new one gets a number."""
    if not path.suffix:
        path = path.with_name(path.name + ".txt")
    path.parent.mkdir(parents=True, exist_ok=True)
    while path.exists():
        path = _next(path)
    with open(path, "x", encoding="utf-8") as f:
        f.write(text)
    return path


def size(n: int) -> str:
    return fileops.human_size(n)
