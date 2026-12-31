"""Repairs in the Reader: links in a document, and no lines across a page while it is scrolled."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Fake
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))

try:
    import cairo
    from ashref.apps import reader, slides
    from ashref.core.ui import GLib, Gtk
except (ImportError, ValueError, OSError):
    reader = None

ACTIONS = ("/S/URI/URI(https://example.org/hidden)", "/S/URI/URI(MAILTO:someone@example.org)", "/S/GoTo/D[6 0 R/XYZ 0 400 0]", "/S/GoTo/D(place)", "/S/Named/N/NextPage", "/S/Named/N/LastPage",
           "/S/Launch/F(/usr/bin/true)", "/S/JavaScript/JS(app.alert\\(1\\))", "/S/URI/URI(file:///etc/passwd)", "/S/URI/URI(javascript:alert\\(1\\))", "/S/URI/URI(\\377\\376)", "/S/GoTo/D[6 0 R/Fit]")


def document(path: Path) -> None:
    """Three pages of 600 x 800. On the first is one link of each kind, 20 high, the topmost at 760 from the bottom and each 40 below the one before."""
    notes = "".join(f"<</Type/Annot/Subtype/Link/Rect[50 {760 - i * 40} 150 {780 - i * 40}]/A<<{a}>>>>" for i, a in enumerate(ACTIONS))
    parts = ["<</Type/Catalog/Pages 2 0 R/Names<</Dests<</Names[(place)[7 0 R/XYZ 0 600 0]]>>>>>>", "<</Type/Pages/Count 3/Kids[3 0 R 6 0 R 7 0 R]>>",
             f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Annots[{notes}]>>", "<<>>", "<<>>", "<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]>>", "<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]>>"]
    out, at = b"%PDF-1.5\n", []
    for n, p in enumerate(parts, 1):
        at.append(len(out))
        out += f"{n} 0 obj\n{p}\nendobj\n".encode("latin-1")
    table = "".join(f"{a:010} 00000 n \n" for a in at)
    path.write_bytes(out + f"xref\n0 {len(parts) + 1}\n0000000000 65535 f \n{table}trailer<</Size {len(parts) + 1}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF".encode())


class Window:
    """What the links need of the Reader, without a display."""
    for name in ("link_at", "leads", "place", "hint", "press", "jump", "back"):
        locals()[name] = getattr(reader and reader.Reader, name, None)

    def __init__(self, doc):
        self.doc, self.turn, self.zoom, self.painter, self.trail, self.said, self.shown = doc, 0, 2.0, Fake(links={}), [], [], []
        self.toast, self.error = self.said.append, lambda heading, e: self.said.append(heading)
        self.sheets = [self.sheet(i) for i in range(doc.get_n_pages())]
        self.adj = Fake(value=0)
        self.adj.get_value, self.adj.set_value = lambda: self.adj.value, lambda v: setattr(self.adj, "value", v)
        self.scroll = Fake(get_vadjustment=lambda: self.adj)

    def sheet(self, i):
        s = Fake(index=i, page=self.doc.get_page(i), w=600.0, h=800.0, width=600.0, height=800.0, app=self, chosen=None)
        s.shown_y = lambda x, y: reader.Sheet.shown_y(s, x, y)
        return s

    top = staticmethod(lambda index: index * 1614)
    current = lambda self: int(self.adj.value // 1614)
    stride = lambda self: 1

    def go(self, index, y=0):
        self.shown.append((index, y))
        self.adj.value = self.top(index) + y


@unittest.skipIf(reader is None, "needs GTK and Poppler")
class Links(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        document(self.folder / "a.pdf")
        self.app = Window(reader.Poppler.Document.new_from_file((self.folder / "a.pdf").as_uri(), None))
        started = mock.patch.object(reader.Gio.AppInfo, "launch_default_for_uri")
        self.opened = started.start()
        self.addCleanup(started.stop)

    def link(self, i):
        return self.app.link_at(0, 100, 800 - (770 - i * 40), 0, True)

    def press(self, i):
        self.app.press(self.link(i), 0, self.app.go)

    def test_addresses_open(self):
        self.press(0)
        self.press(1)
        self.assertEqual([c.args[0] for c in self.opened.call_args_list], ["https://example.org/hidden", "MAILTO:someone@example.org"])

    def test_a_click_on_the_page_opens_the_link_and_a_drag_does_not(self):
        sheet = self.app.sheets[0]
        reader.Sheet.follow(sheet, None, 1, 200, 60)                  # at 200 %
        self.assertEqual(self.opened.call_count, 1)
        sheet.chosen = object()
        reader.Sheet.follow(sheet, None, 1, 200, 60)
        sheet.chosen = None
        reader.Sheet.follow(sheet, None, 2, 200, 60)                  # the second half of a double click
        reader.Sheet.follow(sheet, None, 1, 200, 100)                 # beside it
        self.assertEqual(self.opened.call_count, 1)

    def test_places_in_the_document(self):
        for i in (2, 3, 4, 5, 11):
            self.press(i)
        self.assertEqual(self.app.shown, [(1, 800), (2, 400), (1, 0), (2, 0), (1, 0)])       # 400 and 200 points down, at 200 %
        self.opened.assert_not_called()

    def test_nothing_else_is_opened(self):
        for i in (6, 7, 8, 9, 10):
            self.press(i)
            self.assertEqual(self.app.hint(self.link(i), 0), reader.SHUT)
        self.opened.assert_not_called()
        self.assertEqual(self.app.said, [reader.SHUT] * 5)

    def test_no_application_for_an_address(self):
        self.opened.side_effect = GLib.Error("none")
        self.press(1)
        self.assertEqual(self.app.said, ["Couldn't open the link"])

    def test_said_where_it_leads(self):
        self.assertEqual([self.app.hint(self.link(i), 0) for i in (0, 2, 3)], ["https://example.org/hidden", "Page 2", "Page 3"])
        self.assertNotIn("\u202e", self.app.hint((0, 0, 0, 0, ("address", "https://a.example/\u202egro")), 0))

    def test_on_a_turned_page(self):
        for turn, x, y in ((1, 770, 100), (2, 500, 770), (3, 30, 500)):
            self.assertEqual(self.app.link_at(0, x, y, turn, True)[4], ("address", "https://example.org/hidden"), turn)

    def test_a_page_not_read_yet_is_not_read_for_a_moving_pointer(self):
        self.assertIsNone(self.app.link_at(0, 100, 30, 0))
        self.assertEqual(self.app.painter.links, {})

    def test_the_painter_finds_the_links(self):
        painter = reader.Painter((self.folder / "a.pdf").as_uri(), None)
        done = []
        painter.ask(0, (0.5, "white", 0), lambda: True, done.append)
        loop = GLib.MainContext.default()
        while not done:
            loop.iteration(True)
        painter.close()
        self.assertEqual(len(painter.links[0]), len(ACTIONS))

    def test_the_way_back(self):
        self.app.adj.value = 300
        self.app.press(self.link(3), 0, self.app.jump)
        self.assertEqual(self.app.current(), 2)
        self.app.back()
        self.assertAlmostEqual(self.app.adj.value, 300)
        self.app.adj.value = 2 * 1614
        self.app.back()                                              # no link was pressed: a page back
        self.assertEqual(self.app.current(), 1)

    def test_in_a_presentation(self):
        turned = []
        show = Fake(app=self.app, doc=self.app.doc, at=0, turn=0, cover=None, over=False, area=Fake(get_width=lambda: 1000, get_height=lambda: 800), step=turned.append, show=lambda n: turned.append(f"page {n}"))
        show.link_at = lambda x, y: slides.Slides.link_at(show, x, y)
        for x, y in ((300, 30), (300, 110), (300, 50), (50, 30)):    # an address, a place, between two links, beside the page
            slides.Slides.press(show, None, 1, x, y)
        self.assertEqual((self.opened.call_count, turned), (1, ["page 1", 1, 1]))


@unittest.skipIf(reader is None, "needs GTK and Poppler")
class Lines(unittest.TestCase):
    def test_no_line_where_two_strips_meet(self):
        """A white page over black, at places between two dots of the display."""
        for grey in (1.0, 0.5):
            page = cairo.ImageSurface(cairo.FORMAT_RGB24, 40, 3 * reader.STRIP + 2)
            cr = cairo.Context(page)
            cr.set_source_rgb(grey, grey, grey)
            cr.paint()
            snapshot = Gtk.Snapshot()
            reader.Picture(page).show(snapshot, 1.0)
            node = snapshot.to_node()
            for off in (0, 0.2, 0.5, 0.75):
                screen = cairo.ImageSurface(cairo.FORMAT_RGB24, 40, page.get_height() + 2)
                cr = cairo.Context(screen)
                cr.translate(0, off)
                node.draw(cr)
                screen.flush()
                data, stride = bytes(screen.get_data()), screen.get_stride()
                rows = {y: data[y * stride + 80] for y in range(2, page.get_height() - 2)}
                want = round(grey * 255)
                self.assertEqual({y: v for y, v in rows.items() if abs(v - want) > 1}, {}, f"{grey} moved by {off}")

    def test_the_picture_is_whole(self):
        for height in (1, reader.STRIP, reader.STRIP + 1, 2 * reader.STRIP + 3):
            p = reader.Picture(cairo.ImageSurface(cairo.FORMAT_RGB24, 2, height))
            self.assertEqual(sum(t.get_height() for t in p.strips), height)


if __name__ == "__main__":
    unittest.main()
