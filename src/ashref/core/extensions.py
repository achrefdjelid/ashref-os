"""Extensions: small programs of others that add a card, a switch, answers in the launcher, or a theme. Unlike plugins (core/plugins.py), which run
inside the desktop with everything the person may do, an extension runs in a container of its own: without files, without network, without the
desktop's bus, unless its manifest asks for some of it and the person has agreed. The desktop draws what it says (shell/extensions.py).

A package is a zip with the ending .ashx: manifest.json, the files, and SIGNATURE. The signature is Ed25519 over the hash of every file. It says that
the package is as its maker made it, and that an update comes from the same maker; it does not say that the maker is honest."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import resource
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

from . import fence, paths

API = 1
ENDING = ".ashx"
ID = re.compile(r"[a-z0-9_-]+(\.[a-z0-9_-]+){1,5}")
KINDS = {"widget": "a card on the desktop", "search": "answers in the launcher", "toggle": "a switch in the quick settings", "theme": "a theme"}
FOLDERS = {"documents": "Documents", "downloads": "Downloads", "pictures": "Pictures", "music": "Music", "videos": "Videos"}
MAY = {"internet": "Use the internet", "notifications": "Show notifications", "island": "Show progress at the top of the screen", **{f"read-{k}": f"Read the files in {v}" for k, v in FOLDERS.items()}}
WIDE = {"internet", *(f"read-{k}" for k in FOLDERS)}
FILES, LARGEST = 300, 30 * 2**20                         # what a package may hold
MEMORY, PROCESSES = 768 * 2**20, 256
SDK = Path(__file__).resolve().parent.parent / "sdk"


class Bad(ValueError):
    """Why a package isn't taken, in words for the person."""


@dataclass(frozen=True)
class Extension:
    id: str
    name: str
    about: str
    version: str
    maker: str
    run: str                                             # the program; "" for a theme alone
    provides: tuple
    may: tuple
    folder: Path | None = None
    key: str = ""                                        # who signed it: the fingerprint


def number(version: str) -> tuple:
    return tuple(int(x) for x in version.split("."))


def manifest(m) -> Extension:
    if not isinstance(m, dict):
        raise Bad("manifest.json isn't a list of properties.")
    text = {k: str(m.get(k, "")).strip() for k in ("id", "name", "about", "version", "maker", "run")}
    if m.get("api") != API:
        raise Bad(f"It was made for another version of the system (api {m.get('api')}, needed is {API}).")
    if not ID.fullmatch(text["id"]) or len(text["id"]) > 80:
        raise Bad("Its id must look like org.example.name, in small letters.")
    if not text["name"] or len(text["name"]) > 40 or len(text["about"]) > 200 or len(text["maker"]) > 60 or any(ord(c) < 32 for t in text.values() for c in t):
        raise Bad("It needs a name of at most 40 letters, and a description of at most 200.")
    if not re.fullmatch(r"\d{1,5}(\.\d{1,5}){0,3}", text["version"]):
        raise Bad("Its version must be numbers with dots, such as 1.2.")
    provides, may = m.get("provides"), m.get("may", [])
    if not isinstance(provides, list) or not provides or any(p not in KINDS for p in provides):
        raise Bad(f"“provides” must list some of: {', '.join(KINDS)}.")
    if not isinstance(may, list) or any(p not in MAY for p in may):
        raise Bad(f"“may” can only list: {', '.join(MAY)}.")
    code = set(provides) - {"theme"}
    if code and not (re.fullmatch(r"[\w-]+\.py", text["run"], re.A)):
        raise Bad("“run” must name a .py file beside the manifest.")
    if not code and (text["run"] or may):
        raise Bad("A theme alone has no program and no permissions.")
    return Extension(text["id"], text["name"], text["about"], text["version"], text["maker"] or "Unknown", text["run"], tuple(dict.fromkeys(provides)), tuple(dict.fromkeys(may)))


# -- packages
def good_name(name: str) -> bool:
    parts = name.split("/")
    return bool(name) and "\\" not in name and not name.startswith("/") and all(p not in ("", ".", "..") and not p.startswith(".") for p in parts) and all(ord(c) >= 32 for c in name)


def digest(files: dict[str, bytes]) -> bytes:
    """One hash for all of it: names and contents, in order."""
    h = hashlib.sha256(b"ashref-extension-1\n")
    for name in sorted(files):
        h.update(f"{hashlib.sha256(files[name]).hexdigest()} {name}\n".encode())
    return h.digest()


def fingerprint(public: bytes) -> str:
    text = base64.b32encode(hashlib.sha256(public).digest())[:20].decode()
    return "-".join(text[i:i + 5] for i in range(0, 20, 5))


def maker_key(file: Path) -> Ed25519PrivateKey:
    """The maker's own key, made at the first use. It never leaves their computer."""
    if file.exists():
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(file.read_text().strip(), validate=True))
    key = Ed25519PrivateKey.generate()
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(base64.b64encode(key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())))
    return key


def collect(folder: Path) -> dict[str, bytes]:
    files = {}
    for p in sorted(folder.rglob("*")):
        name = p.relative_to(folder).as_posix()
        if p.is_symlink():
            raise Bad(f"{name} is a link. A package holds only files.")
        if p.is_file() and "__pycache__" not in name and good_name(name) and name != "SIGNATURE":
            files[name] = p.read_bytes()
    return files


def check(files: dict[str, bytes]) -> Extension:
    try:
        x = manifest(json.loads(files["manifest.json"].decode("utf-8")))
    except KeyError:
        raise Bad("It has no manifest.json.") from None
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise Bad(f"manifest.json can't be read: {e}") from None
    if x.run:
        if x.run not in files:
            raise Bad(f"{x.run} is missing.")
        try:
            compile(files[x.run], x.run, "exec")
        except (SyntaxError, ValueError) as e:
            raise Bad(f"{x.run} isn't valid Python: {e}") from None
    if "theme" in x.provides:
        theme_of(files)
    return x


def pack(folder: Path, target: Path, key: Ed25519PrivateKey) -> Extension:
    files = collect(folder)
    x = check(files)
    public = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    files["SIGNATURE"] = json.dumps({"key": base64.b64encode(public).decode(), "signature": base64.b64encode(key.sign(digest(files))).decode()}).encode()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in sorted(files.items()):
            z.writestr(zipfile.ZipInfo(name), content)
    unpack(data.getvalue())                              # what can't be installed isn't handed out
    paths.atomic_write(target, data.getvalue(), 0o644)
    return x


def unpack(data: bytes) -> tuple[Extension, dict[str, bytes]]:
    """Everything is looked at in memory before anything is written."""
    if len(data) > LARGEST:
        raise Bad("It is too large for an extension.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            if len(infos) > FILES or sum(i.file_size for i in infos) > LARGEST:
                raise Bad("It is too large for an extension.")
            files = {}
            for i in infos:
                if not good_name(i.filename) or i.filename in files or (i.external_attr >> 16) & 0o170000 == 0o120000:
                    raise Bad(f"It holds a file with a name that isn't allowed: {i.filename[:60]!r}.")
                with z.open(i) as f:
                    files[i.filename] = f.read(i.file_size + 1)
                if len(files[i.filename]) != i.file_size:
                    raise Bad("It is damaged.")
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError, zipfile.zlib.error):
        raise Bad("It is damaged, or no extension.") from None
    try:
        s = json.loads(files.pop("SIGNATURE"))
        public = base64.b64decode(s["key"], validate=True)
        Ed25519PublicKey.from_public_bytes(public).verify(base64.b64decode(s["signature"], validate=True), digest(files))
    except KeyError:
        raise Bad("It isn't signed, so nobody can tell who made it.") from None
    except (InvalidSignature, ValueError, TypeError):
        raise Bad("Its signature doesn't match: it was changed after its maker signed it.") from None
    x = check(files)
    return Extension(**{**x.__dict__, "key": fingerprint(public)}), files


# -- installed ones
def home() -> Path:
    return paths.DATA / "extensions"


def data_of(ident: str) -> Path:
    return paths.DATA / "extension-data" / ident


def installed(base: Path | None = None) -> list[Extension]:
    out, base = [], base or home()
    for d in sorted(base.iterdir()) if base.is_dir() else ():
        try:
            if d.is_dir() and not d.name.startswith("."):
                x = manifest(json.loads((d / "manifest.json").read_text("utf-8")))
                if x.id == d.name:
                    out.append(Extension(**{**x.__dict__, "folder": d, "key": (d / ".signed-by").read_text().strip() if (d / ".signed-by").exists() else ""}))
        except (OSError, ValueError):
            continue
    return out


def install(data: bytes, base: Path | None = None) -> Extension:
    x, files = unpack(data)
    base = paths.ensure(base or home())
    old = next((o for o in installed(base) if o.id == x.id), None)
    if old and old.key != x.key:
        raise Bad(f"“{old.name}” is here already, from another maker. Remove it first if you want this one.")
    if old and number(x.version) < number(old.version):
        raise Bad(f"Version {old.version} is here already, and this one is older ({x.version}).")
    new = Path(tempfile.mkdtemp(prefix=".new-", dir=base))
    try:
        for name, content in files.items():
            (new / name).parent.mkdir(parents=True, exist_ok=True)
            (new / name).write_bytes(content)
        (new / ".signed-by").write_text(x.key)
        new.chmod(0o755)
        there = base / x.id
        if there.exists():
            away = base / f".old-{x.id}"
            shutil.rmtree(away, ignore_errors=True)
            there.rename(away)
            try:
                new.rename(there)
            except OSError:
                away.rename(there)
                raise
            shutil.rmtree(away, ignore_errors=True)
        else:
            new.rename(there)
    finally:
        shutil.rmtree(new, ignore_errors=True)
    return Extension(**{**x.__dict__, "folder": there})


def remove(settings, ident: str, base: Path | None = None) -> None:
    """The program, what it has kept, and what it has changed: nothing of it stays."""
    if not ID.fullmatch(ident):
        raise Bad("There is no such extension.")
    folder = (base or home()) / ident
    settings.set("extensions.on", [i for i in settings.get("extensions.on") if i != ident])
    if str(settings.get("appearance.wallpaper")).startswith(str(folder) + "/"):
        settings.reset("appearance.wallpaper")
    shutil.rmtree(folder, ignore_errors=True)
    shutil.rmtree(data_of(ident), ignore_errors=True)
    if folder.exists():
        raise Bad("Some of its files couldn't be deleted.")


# -- themes
def theme_of(files) -> dict:
    """{"scheme", "accent", "wallpaper"} as far as given. `files`: a mapping of names to contents."""
    from .config import SCHEMA
    try:
        t = json.loads(files["theme.json"])
    except KeyError:
        raise Bad("theme.json is missing.") from None
    except ValueError as e:
        raise Bad(f"theme.json can't be read: {e}") from None
    out = {}
    for k in ("scheme", "accent"):
        if isinstance(t, dict) and k in t:
            try:
                out[k] = SCHEMA[f"appearance.{k}"].check(t[k])
            except ValueError as e:
                raise Bad(f"theme.json: {e}") from None
    if isinstance(t, dict) and "wallpaper" in t:
        name = str(t["wallpaper"])
        if name not in files or not name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            raise Bad("theme.json: the wallpaper must be a picture inside the package.")
        out["wallpaper"] = name
    if not out:
        raise Bad("theme.json sets nothing. It may set scheme, accent and wallpaper.")
    return out


def wear(settings, x: Extension) -> None:
    t = theme_of({p.relative_to(x.folder).as_posix(): p.read_bytes() if p.name == "theme.json" else b"" for p in x.folder.rglob("*") if p.is_file()})
    settings.update({f"appearance.{k}": str(x.folder / v) if k == "wallpaper" else v for k, v in t.items()})


# -- the container
def container(x: Extension, home_: Path | None = None, root: Path = Path("/")) -> list[str]:
    """The command that runs it: a read-only system, its own folder to read, one folder to write, and nothing else that isn't asked for."""
    home_ = home_ or Path.home()
    args = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--ro-bind-try", "/etc/ld.so.cache", "/etc/ld.so.cache", "--ro-bind-try", "/etc/localtime", "/etc/localtime",
            "--ro-bind", str(x.folder), "/extension", "--ro-bind", str(SDK), "/sdk", "--bind", str(data_of(x.id)), "/data"]
    if "internet" in x.may:
        args += ["--share-net", *(a for f in ("/etc/resolv.conf", "/etc/ssl", "/etc/hosts", "/etc/nsswitch.conf") for a in ("--ro-bind-try", f, f))]
    for k in FOLDERS:
        if f"read-{k}" in x.may:
            args += ["--ro-bind-try", str(folder_of(k, home_)), f"/files/{k}"]
    for k, v in {"PATH": "/usr/bin", "HOME": "/data", "LANG": os.environ.get("LANG", "C.UTF-8"), "PYTHONPATH": "/sdk", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "ASHREF_DATA": "/data"}.items():
        args += ["--setenv", k, v]
    # The number of programs is limited inside: outside, everything this person runs would count.
    args += ["--chdir", "/extension", "--", "/usr/bin/prlimit", f"--nproc={PROCESSES}", "/usr/bin/python3", f"/extension/{x.run}"]
    return fence.scoped(args) if "internet" in x.may else args


def folder_of(name: str, home_: Path) -> Path:
    from gi.repository import GLib
    kind = {"documents": "DOCUMENTS", "downloads": "DOWNLOAD", "pictures": "PICTURES", "music": "MUSIC", "videos": "VIDEOS"}[name]
    return Path(GLib.get_user_special_dir(getattr(GLib.UserDirectory, f"DIRECTORY_{kind}")) or home_ / FOLDERS[name])


def limits() -> None:
    """Before it starts: as much as an extension needs, and not all there is."""
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (LARGEST * 4, LARGEST * 4))
    resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
    os.nice(5)


# -- what it says, made safe to show
def words(v, most: int = 80) -> str:
    return " ".join("".join(c if ord(c) >= 32 else " " for c in str(v)).split())[:most] if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ""


def symbol(v) -> str:
    return v if isinstance(v, str) and re.fullmatch(r"[a-z0-9-]{3,60}-symbolic", v) else "application-x-addon-symbolic"


def card(v) -> dict | None:
    if not isinstance(v, dict):
        return None
    lines = [(words(r[0]), words(r[1], 40)) for r in (v.get("lines") if isinstance(v.get("lines"), list) else [])[:6] if isinstance(r, (list, tuple)) and len(r) == 2]
    keys = [(words(b.get("id"), 60), words(b.get("title"), 24)) for b in (v.get("buttons") if isinstance(v.get("buttons"), list) else [])[:3] if isinstance(b, dict)]
    part = v.get("progress")
    out = {"title": words(v.get("title"), 40), "icon": symbol(v["icon"]) if v.get("icon") else "", "value": words(v.get("value"), 24), "text": words(v.get("text"), 160),
           "progress": max(0.0, min(1.0, float(part))) if isinstance(part, (int, float)) and not isinstance(part, bool) and part == part else None, "lines": lines, "buttons": [k for k in keys if all(k)]}
    return out if any(out.values()) else None


def results(v) -> list[dict]:
    """An extension never names a program to run: a result copies a text, opens a page on the web, or goes back to the extension."""
    out = []
    for r in v[:4] if isinstance(v, list) else ():
        if not isinstance(r, dict) or not words(r.get("title")):
            continue
        do = next(((k, r[k]) for k in ("copy", "open", "press") if isinstance(r.get(k), str) and r[k]), None)
        if do is None or do[0] == "open" and not re.fullmatch(r"https?://[^\s]{1,2000}", do[1]) or len(do[1]) > 20000:
            continue
        out.append({"title": words(r["title"]), "subtitle": words(r.get("subtitle"), 120), "icon": symbol(r.get("icon")), "do": do})
    return out
