"""What the lists of files have in common: Files and the window that asks for one.

GTK sorts a list by asking for every pair of entries which comes first, a hundred thousand questions for a folder of ten thousand files, and
Python has to answer each. Here every entry is asked once for its place, as a text, and GTK compares those by itself."""
from __future__ import annotations

from .ui import Gio, Gtk

MOST = 10 ** 18


def place(info: Gio.FileInfo, by: str, last_first: bool = True) -> str:
    """A text that sorts as the entry should: folders first, then by size or date (the largest and the newest first) or type, then by name."""
    name = info.get_display_name().casefold()
    if by == "size":
        between = f"{MOST - min(MOST, max(0, info.get_size())):019}"
    elif by == "modified":
        between = f"{MOST - min(MOST, info.get_attribute_uint64('time::modified')):019}"
    elif by == "type":
        between = info.get_content_type() or ""
    else:
        between = ""
    return f"{'0' if info.get_file_type() == Gio.FileType.DIRECTORY else '1'}{between}\x01{name}"


class Order:
    """The sorter of a list; `by()` says what it goes by."""
    def __init__(self, by: str = "name"):
        self.key = by
        self.sorter = Gtk.StringSorter(ignore_case=False, collation=Gtk.Collation.NONE)
        self.by(by)

    def by(self, key: str) -> None:
        self.key = key
        self.sorter.set_expression(Gtk.ClosureExpression.new(str, lambda info, *_: place(info, key) if info is not None else "", None))
