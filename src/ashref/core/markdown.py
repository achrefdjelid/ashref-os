"""Light Markdown for labels."""
from __future__ import annotations

import html
import re


def markup(text: str) -> str:
    """Light Markdown as Pango markup: bold, italics, code, headings, bullets and links. Anything else stays as typed."""
    kept: list[str] = []

    def keep(fragment: str) -> str:
        kept.append(fragment)
        return f"\x00{len(kept) - 1}\x00"

    def link(m: re.Match) -> str:
        at = html.escape(html.unescape(m[2]), quote=True)
        return keep(f'<a href="{at}" title="{at}">{m[1]}</a>')            # where it leads is seen before it is pressed

    t = html.escape(text.replace("\x00", ""), quote=False)
    t = re.sub(r"```[^\n]*\n(.*?)(?:```|\Z)", lambda m: keep(f"<tt>{m[1].rstrip()}</tt>"), t, flags=re.S)
    t = re.sub(r"`([^`\n]+)`", lambda m: keep(f"<tt>{m[1]}</tt>"), t)
    t = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", link, t)
    t = re.sub(r"^(\s*)[-*]\s+", r"\1• ", t, flags=re.M)
    t = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"^\s{0,3}#{1,6}\s+(.+)$", lambda m: "<b>" + re.sub(r"</?b>", "", m[1]) + "</b>", t, flags=re.M)
    t = re.sub(r"(?<![\w*])\*(?=\S)([^*\n<>]+?)(?<=\S)\*(?![\w*])", r"<i>\1</i>", t)
    return re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m[1])], t)


def without_links(marked: str) -> str:
    """The markup minus its links. A label draws links itself; the text engine that checks markup does not know them."""
    return re.sub(r"</?a\b[^>]*>", "", marked)
