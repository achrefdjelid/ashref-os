"""Printing from the system's own applications: a picture or a text through the Print window, or into a PDF."""
from __future__ import annotations

from pathlib import Path

from .ui import Gdk, GLib, Gtk


def _start(op: Gtk.PrintOperation, app, name: str, target: Path | None) -> None:
    op.set_job_name(name)
    op.set_embed_page_setup(True)
    try:
        if target is not None:
            op.set_export_filename(str(target))
            op.run(Gtk.PrintOperationAction.EXPORT, None)
        else:
            op.set_show_progress(True)
            op.run(Gtk.PrintOperationAction.PRINT_DIALOG, app.get_active_window())
    except GLib.Error as e:
        if app is None:
            raise
        app.error("It wasn't printed", e)


def picture(app, pixbuf, name: str, target: Path | None = None) -> None:
    """On one page, as large as the margins allow, along the long side of the paper."""
    setup = Gtk.PageSetup()
    if pixbuf.get_width() > pixbuf.get_height():
        setup.set_orientation(Gtk.PageOrientation.LANDSCAPE)
    op = Gtk.PrintOperation(n_pages=1, unit=Gtk.Unit.POINTS, default_page_setup=setup)

    def page(_op, ctx, _n):
        cr, w, h = ctx.get_cairo_context(), ctx.get_width(), ctx.get_height()
        k = min(w / pixbuf.get_width(), h / pixbuf.get_height(), 72 / 100)            # a small one is not blown up
        cr.translate((w - pixbuf.get_width() * k) / 2, (h - pixbuf.get_height() * k) / 2)
        cr.scale(k, k)
        Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
        cr.paint()
    op.connect("draw-page", page)
    _start(op, app, name, target)


def text(app, buffer, name: str, target: Path | None = None) -> None:
    """Dark on white, whatever the window looks like, with the name and the number on every page."""
    import gi
    gi.require_version("GtkSource", "5")
    from gi.repository import GtkSource
    copy = GtkSource.Buffer(style_scheme=GtkSource.StyleSchemeManager.get_default().get_scheme("Adwaita"))
    copy.set_language(buffer.get_language())
    copy.set_highlight_syntax(buffer.get_highlight_syntax())
    copy.set_text(buffer.get_text(*buffer.get_bounds(), True))
    paper = GtkSource.PrintCompositor(buffer=copy, wrap_mode=Gtk.WrapMode.WORD_CHAR, highlight_syntax=buffer.get_highlight_syntax(), print_header=True, print_footer=True,
                                      body_font_name="JetBrains Mono 9", header_font_name="Inter 8", footer_font_name="Inter 8")
    paper.set_header_format(True, name.replace("%", "%%"), None, None)
    paper.set_footer_format(False, None, "%N of %Q", None)
    for side in ("left", "right", "top", "bottom"):
        getattr(paper, f"set_{side}_margin")(14, Gtk.Unit.MM)
    op = Gtk.PrintOperation()

    def paginate(op, ctx):
        done = paper.paginate(ctx)
        if done:
            op.set_n_pages(paper.get_n_pages())
        return done
    op.connect("paginate", paginate)
    op.connect("draw-page", lambda _op, ctx, n: paper.draw_page(ctx, n))
    _start(op, app, name, target)
