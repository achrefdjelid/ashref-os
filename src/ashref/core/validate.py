"""Input validation shared by the interface and the privileged daemon. The daemon never trusts its callers."""
import re

USERNAME = re.compile(r"[a-z_][a-z0-9_-]{0,30}")
HOSTNAME = re.compile(r"(?!-)[a-zA-Z0-9-]{1,63}(?<!-)")
RESERVED = {"root", "daemon", "bin", "sys", "sync", "mail", "www-data", "nobody", "greeter", "_greetd", "systemd",
            "messagebus", "polkitd", "sudo", "adm", "admin"}


def username(value: str) -> str:
    if not USERNAME.fullmatch(value or ""):
        raise ValueError("User names start with a lowercase letter and use only a–z, 0–9, '-' and '_'.")
    if value in RESERVED:
        raise ValueError(f"“{value}” is reserved by the system.")
    return value


def full_name(value: str) -> str:
    value = (value or "").strip()
    if len(value) > 100 or any(c in value for c in ":,\n\r\0") or not value.isprintable():
        raise ValueError("The full name contains characters that are not allowed.")
    return value


# What lists of stolen passwords have on top, without the digits and signs people put around them.
KNOWN = frozenset("""password passwort motdepasse passe azerty azertyuiop qwerty qwertyuiop qwertz qwertzuiop asdfgh asdfghjkl zxcvbn zxcvbnm wxcvbn qsdfgh qsdfghjklm qazwsx qazwsxedc
    letmein welcome bienvenue marhaba admin administrator administrateur root toor user guest login master secret changeme default test testtest temp computer laptop iloveyou jetaime
    sunshine princess princesse football baseball basketball superman batman pokemon dragon monkey shadow michael charlie jordan liverpool barcelona barcelone realmadrid juventus
    chelsea arsenal starwars freedom whatever trustno loveyou loulou doudou soleil chocolat nicolas algeria algerie dzair djazair bismillah allahakbar hamdoulillah mohamed mohammed muhammad
    samsung iphone android google facebook instagram youtube windows linux debian ashref ashrefos abcd abcde abcdef abcdefg abcdefgh abc aaa qwe asd zxc""".split())
LEET = str.maketrans("@401357$!", "aaoiestsi")


def easy(value: str, user: str = "") -> bool:
    """Whether it is a well-known password: a word of the list, the user name, a date or a run of keys, with digits and signs around it or not."""
    low = value.lower()
    if low.isdigit() and (len(low) <= 8 or low in "01234567890123456789" or low in "98765432109876543210"):
        return True
    words = {re.sub(r"^[\W\d_]+|[\W\d_]+$", "", t) for t in (low, low.translate(LEET))} | {re.sub(r"[\W\d_]+$", "", low).translate(LEET)}
    known = KNOWN | ({user.lower()} if len(user) > 2 else set())
    return any(w in known or len(w) % 2 == 0 and w and w[:len(w) // 2] == w[len(w) // 2:] and w[:len(w) // 2] in known for w in words)


def password(value: str, user: str = "") -> str:
    if len(value) < 8:
        raise ValueError("Use at least 8 characters.")
    if len(value) > 512 or any(c in value for c in "\n\r\0"):
        raise ValueError("The password contains characters that are not allowed.")
    if user and value.lower() == user.lower():
        raise ValueError("The password must differ from the user name.")
    if len(set(value)) < 4:
        raise ValueError("This password is too repetitive.")
    if easy(value, user):
        raise ValueError("This password is one of the first anybody would try. Choose another.")
    return value


def hostname(value: str) -> str:
    if not HOSTNAME.fullmatch(value or ""):
        raise ValueError("Device names use letters, digits and '-', up to 63 characters.")
    return value


def firewall_rule(port: int, proto: str, action: str) -> tuple[int, str, str]:
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Ports range from 1 to 65535.")
    if proto not in ("tcp", "udp"):
        raise ValueError("The protocol must be tcp or udp.")
    if action not in ("allow", "deny"):
        raise ValueError("The action must be allow or deny.")
    return port, proto, action


def filename(value: str) -> str:
    if not value or value in (".", "..") or "/" in value or "\0" in value or len(value.encode()) > 255:
        raise ValueError("This name can't be used for a file.")
    return value
