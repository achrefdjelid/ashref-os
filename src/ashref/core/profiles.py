"""Profiles: several settings at once for a kind of work, and all of them back afterwards.

A profile notes what was there before. When it ends, each setting goes back, unless the person has changed it meanwhile: that change stays. No protection is
switched off by one, and nothing about the look changes."""
from __future__ import annotations

from dataclasses import dataclass

from . import focus


@dataclass(frozen=True)
class Profile:
    name: str
    icon: str
    power: str                               # the power mode, where this computer has several
    focus: str                               # the kind of focus, or ""
    settings: dict
    does: str


PROFILES = {
    "gaming": Profile("Gaming", "applications-games-symbolic", "performance", "play", {"power.quick": "always", "display.calm_on_battery": False},
                      "The performance mode, the full rate of the screen also on battery, and nothing pops up over the picture"),
    "development": Profile("Development", "ashref-code-symbolic", "balanced", "", {"power.quick": "always", "power.suspend_after": 0, "power.off_after": 0},
                           "Full speed also on battery, and a long build isn't cut off: the computer doesn't go to sleep by itself"),
}


def now(settings) -> str:
    found = settings.get("profile.now")
    return found if found in PROFILES else ""


def begin(settings, ident: str, mode: str, modes: list[str], choose) -> None:
    """`mode`: the power mode in use, `modes`: those there are, `choose`: sets one."""
    if ident not in PROFILES:
        raise ValueError("There is no such profile.")
    if now(settings):
        mode = end(settings, mode, modes, choose) or mode
    p = PROFILES[ident]
    before = {"settings": {k: settings.get(k) for k in p.settings}, "mode": mode if p.power in modes else "", "focus": bool(p.focus) and not settings.get("notifications.dnd")}
    settings.update({"profile.before": before, "profile.now": ident} | p.settings)       # noted together with the change: whatever ends in between can be taken back
    if before["mode"] and mode != p.power:
        choose(p.power)
    if before["focus"]:
        focus.begin(settings, p.focus)


def end(settings, mode: str, modes: list[str], choose) -> str:
    """Returns the power mode that was set, or ""."""
    ident = now(settings)
    if not ident:
        return ""
    p, before = PROFILES[ident], settings.get("profile.before")
    old = before.get("settings") if isinstance(before.get("settings"), dict) else {}
    back = {k: v for k, v in old.items() if k in p.settings and settings.get(k) == p.settings[k]}
    if before.get("focus") and settings.get("notifications.dnd") and settings.get("focus.mode") == p.focus:
        focus.end(settings)
    settings.update(back | {"profile.now": "", "profile.before": {}})
    target = before.get("mode") or ""
    if target in modes and mode == p.power and target != mode:
        choose(target)
        return target
    return ""
