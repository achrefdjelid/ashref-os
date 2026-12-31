"""Repairs in the applications: keys in text fields, Ctrl+Q, saving text, work behind a closed window, the trash, archives."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "src"))
from ashref.core import archive  # noqa: E402

try:
    from ashref.apps import archive as archive_app, backup, editor, files
    from ashref.core import ui
except (ImportError, ValueError, OSError):
    ui = None


class Keys:
    """The accelerators of an application, and nothing else of it."""
    def __init__(self, **accels):
        self.accels, self.lent = {k.replace("_", ".", 1): v for k, v in accels.items()}, {}

    def list_action_descriptions(self):
        return [k for k, v in self.accels.items() if v]

    def get_accels_for_action(self, name):
        return self.accels[name]

    def set_accels_for_action(self, name, accels):
        self.accels[name] = list(accels)


def window(focus=None, dialog=None):
    w = mock.Mock()
    w.get_focus.return_value, w.get_visible_dialog.return_value = focus, dialog
    return w


@unittest.skipUnless(ui, "needs GTK")
class TextKeys(unittest.TestCase):
    ALL = {"win_trash": ["Delete"], "win_up": ["<Alt>Up", "BackSpace"], "win_paste": ["<Control>v"], "win_select-all": ["<Control>a"],
           "win_rename": ["F2"], "app_fit": ["f"], "app_quit": ["<Control>q"], "app_take": ["Return"]}

    def keys(self, app, w):
        ui.AshrefApp.keys_for(app, w)
        return app.accels

    def test_a_text_field_keeps_its_keys(self):
        for widget in (ui.Gtk.Text, ui.Gtk.Entry, ui.Gtk.TextView):
            got = self.keys(Keys(**self.ALL), window(mock.Mock(spec=widget)))
            self.assertEqual(got, {"win.trash": [], "win.up": ["<Alt>Up"], "win.paste": [], "win.select-all": [],
                                   "win.rename": ["F2"], "app.fit": [], "app.quit": ["<Control>q"], "app.take": []})

    def test_a_dialog_keeps_them_from_what_lies_behind(self):
        self.assertEqual(self.keys(Keys(**self.ALL), window(mock.Mock(spec=ui.Gtk.Button), dialog=object()))["win.trash"], [])

    def test_keys_that_write_nothing_stay(self):
        for accel in ("Escape", "F5", "<Alt>Left", "<Control>q", "<Control>plus", "<Control><Shift>Delete"):
            self.assertFalse(ui.takes_text(accel), accel)

    def test_they_are_all_back_outside_a_field(self):
        app = Keys(**self.ALL)
        before = dict(app.accels)
        self.keys(app, window(mock.Mock(spec=ui.Gtk.Text)))
        self.keys(app, window(mock.Mock(spec=ui.Gtk.Text)))
        self.assertEqual(self.keys(app, window(mock.Mock(spec=ui.Gtk.Button))), before)


@unittest.skipUnless(ui, "needs GTK")
class CtrlQ(unittest.TestCase):
    def test_every_window_is_asked_to_close(self):
        app = mock.Mock()
        app.get_windows.return_value = [mock.Mock(), mock.Mock()]
        ui.AshrefApp.close_all(app)
        for w in app.get_windows():
            w.close.assert_called_once_with()
        app.quit.assert_not_called()


@unittest.skipUnless(ui, "needs GTK")
class Saving(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)

    def doc(self, text, encoding):
        d = mock.Mock(encoding=encoding)
        d.text.return_value = text
        return d

    def test_what_the_old_encoding_cannot_hold_is_not_lost(self):
        d, path = self.doc("café مرحبا €", "latin-1"), self.dir / "a.txt"
        self.assertTrue(editor.Document.write(d, path))
        self.assertEqual((path.read_text("utf-8"), d.encoding), ("café مرحبا €", "utf-8"))

    def test_what_fits_keeps_its_encoding(self):
        d, path = self.doc("café", "latin-1"), self.dir / "a.txt"
        self.assertFalse(editor.Document.write(d, path))
        self.assertEqual(path.read_bytes(), "café".encode("latin-1"))

    def closing_a_tab(self, save):
        app, view, page, doc = mock.Mock(), mock.Mock(), mock.Mock(), mock.Mock()
        doc.buffer.get_modified.return_value = True
        app.docs = {page: doc}
        app.save = save
        app.unsaved_dialog = lambda docs, finish: editor.Editor.unsaved_dialog(app, docs, finish)
        with mock.patch.object(editor.Adw, "AlertDialog") as dialog:
            editor.Editor.on_close_page(app, view, page)
        answered = dialog.return_value.connect.call_args[0][1]
        answered(None, "save")
        return view, page

    def test_a_tab_can_be_closed_again_when_saving_was_given_up(self):
        view, page = self.closing_a_tab(lambda doc, then, gave_up: gave_up())
        view.close_page_finish.assert_called_once_with(page, False)

    def test_a_cancelled_picker_and_a_failed_write_both_give_up(self):
        app, doc, gave_up = mock.Mock(), mock.Mock(path=None), mock.Mock()
        editor.Editor.save(app, doc, gave_up=gave_up)
        write, closed = app.pick_save.call_args[0][0], app.pick_save.call_args[1]["closed"]
        closed()
        doc.write.side_effect = OSError("full")
        write(self.dir / "a.txt")
        self.assertEqual(gave_up.call_count, 2)


@unittest.skipUnless(ui, "needs GTK")
class Behind(unittest.TestCase):
    """Work goes on when the window is closed."""
    def make(self, cls, **more):
        w = mock.Mock(**more)
        shown = [True]
        w.win.set_visible.side_effect = lambda on: shown.__setitem__(0, on)
        w.win.present.side_effect = lambda: shown.__setitem__(0, True)
        w.win.get_visible.side_effect = lambda: shown[0]
        return w

    def start(self, module, run):
        held = []
        with mock.patch.object(module, "run_async", lambda work, done, failed: held.append((done, failed))):
            run()
        return held[0]

    def files(self):
        w = self.make(files.FilesWindow, working=0)
        finish = mock.Mock()
        done, failed = self.start(files, lambda: files.FilesWindow.at_work(w, None, finish, lambda r: "ready"))
        return w, finish, done, failed

    def test_files_closing_during_work_only_hides(self):
        w, _finish, done, _failed = self.files()
        self.assertTrue(files.FilesWindow.closing(w))
        w.win.destroy.assert_not_called()
        done(["a"])
        w.win.destroy.assert_called_once_with()
        w.app.send_notification.assert_called_once()

    def test_files_comes_back_when_the_work_failed(self):
        w, finish, _done, failed = self.files()
        files.FilesWindow.closing(w)
        error = OSError("full")
        failed(error)
        finish.assert_called_once_with(error)
        w.win.present.assert_called_once_with()
        w.win.destroy.assert_not_called()

    def test_files_with_nothing_at_work_closes(self):
        w, _finish, done, _failed = self.files()
        done(["a"])
        self.assertFalse(files.FilesWindow.closing(w))
        w.win.destroy.assert_not_called()

    def backup(self):
        app = self.make(backup.BackupApp, jobs=0)
        done, failed = self.start(backup, lambda: backup.BackupApp.at_work(app, "…", None, mock.Mock(), mock.Mock(), lambda r: "done"))
        self.assertTrue(backup.BackupApp.closing(app))
        return app, done, failed

    def test_backup_goes_on_behind_a_closed_window(self):
        app, done, _failed = self.backup()
        done(None)
        app.send_notification.assert_called_once()
        app.win.destroy.assert_called_once_with()

    def test_backup_comes_back_to_say_why_it_failed(self):
        app, _done, failed = self.backup()
        failed(RuntimeError("A backup is already running"))
        app.win.present.assert_called_once_with()
        app.win.destroy.assert_not_called()


    def archive(self):
        app = self.make(archive_app.Archive, jobs=0)
        then = mock.Mock()
        done, failed = self.start(archive_app, lambda: archive_app.Archive.work(app, "…", None, then, lambda r: "done"))
        self.assertTrue(archive_app.Archive.closing(app))
        return app, then, done, failed

    def test_archive_goes_on_behind_a_closed_window(self):
        app, then, done, _failed = self.archive()
        done(Path("x.zip"))
        then.assert_not_called()                        # nothing is left to show it in
        app.send_notification.assert_called_once()
        app.win.destroy.assert_called_once_with()

    def test_archive_comes_back_to_say_why_it_failed(self):
        app, _then, _done, failed = self.archive()
        failed(OSError("full"))
        app.win.present.assert_called_once_with()
        app.error.assert_called_once()
        app.win.destroy.assert_not_called()


class Trashed:
    """A file in a pretend trash, which refuses like the real one what lies inside a trashed folder."""
    def __init__(self, gone, inside=False):
        self.gone, self.inside = gone, inside

    def get_uri_scheme(self):
        return "trash"

    def query_file_type(self, *_):
        return files.Gio.FileType.DIRECTORY

    def enumerate_children(self, *_):
        return [mock.Mock()]

    def get_child(self, _name):
        return Trashed(self.gone, inside=True)

    def delete(self, _cancellable):
        if self.inside:
            raise PermissionError("Items in the trash may not be modified")
        self.gone.append(self)


@unittest.skipUnless(ui, "needs GTK")
class Trash(unittest.TestCase):
    def test_a_folder_in_the_trash_is_deleted_as_a_whole(self):
        gone = []
        w = mock.Mock()
        w.delete_gio = lambda f: files.FilesWindow.delete_gio(w, f)
        w.delete_gio(Trashed(gone))
        self.assertEqual(len(gone), 1)


@unittest.skipUnless(shutil.which("bsdtar"), "needs bsdtar")
class Selected(unittest.TestCase):
    def test_names_with_brackets_and_stars_are_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "src", Path(tmp) / "out"
            src.mkdir(), out.mkdir()
            for name in ("photo[1].jpg", "photo1.jpg", "a*.txt", "ab.txt"):
                (src / name).write_text(name)
            made = archive.create(Path(tmp) / "x.zip", list(src.iterdir()))
            for name in ("photo[1].jpg", "a*.txt"):
                self.assertEqual(archive.extract(made, out, [name]).name, name)
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["a*.txt", "photo[1].jpg"])


if __name__ == "__main__":
    unittest.main()
