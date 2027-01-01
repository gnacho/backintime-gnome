"""A folder we cannot open is not a folder with nothing in it (#355).

_iter_dir() returned [] both for an empty directory and for one that
raised OSError, and render_files() turned an empty list into:

    Nada por aquí - Carpeta vacía en este momento.

For a backup tool that is the worst available wording. The user opens a
folder inside a snapshot, is told it is empty, and concludes the backup
never covered it. Restore is not offered either, because there is
nothing to select. The files are there.

Reachable without anything unusual happening: rsync -a keeps the
original modes, so a profile that backs up /etc as root and is browsed
as a normal user meets 0700 directories inside its own snapshots.

    os.path.isdir(sub)  -> True   (the guard in render_files passes)
    os.scandir(sub)     -> PermissionError
    contents            -> 1 file, invisible

The honest message already existed - «Carpeta no disponible / No existe
o no hay permisos» - and was tied to a check that only stats the
directory, which succeeds on the parent's permissions. The failure is
one level further in.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class UnreadableFolderTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        if os.geteuid() == 0:
            self.skipTest('root can read a 0o000 directory')
        self.home = isolated_home(self)
        UnreadableFolderTests.serial += 1
        self.app = Adw.Application(
            application_id='org.test.BitGnomeUnreadable%d'
                           % UnreadableFolderTests.serial,
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        # No snapshot, so _current_dir() resolves self.rel straight onto
        # the filesystem: the same code path with one less layer of
        # mocking between the test and os.scandir.
        self.win._current_sid = lambda: None
        self.base = Path(tempfile.mkdtemp(prefix='bitgnome-unreadable-'))
        self.addCleanup(self._cleanup)
        # Through _include_roots_state(), which is now the single
        # read: _include_roots() delegates to it, so one stub covers
        # both and the search sees the same folders it used to.
        self.win._include_roots_state = lambda: ([(str(self.base), 0)], False)

    def _cleanup(self):
        for path in self.base.rglob('*'):
            if path.is_dir():
                os.chmod(path, 0o700)

    def _visit(self, folder):
        self.win.rel = str(folder).lstrip('/')
        self.win.render_files()

    def test_a_folder_that_will_not_open_is_not_reported_as_empty(self):
        """The defect, as the user met it."""
        closed = self.base / 'privado'
        closed.mkdir()
        (closed / 'declaracion-2019.pdf').write_text('x')
        os.chmod(closed, 0o000)
        # The premise, measured rather than assumed: the guard above lets
        # this through and the listing is what fails.
        self.assertTrue(os.path.isdir(closed),
                        'this test needs a folder that exists')
        with self.assertRaises(OSError):
            os.scandir(closed).__next__()

        self._visit(closed)
        self.assertNotEqual(
            self.win.empty_title.get_text(), 'Nada por aquí',
            'the window says the folder is empty when it could not be '
            'read, so the user concludes the backup missed it')
        self.assertEqual(self.win.empty_title.get_text(),
                         'Carpeta no disponible')
        self.assertIn('permisos', self.win.empty_hint.get_text())

    def test_a_folder_that_really_is_empty_still_says_so(self):
        """The other half: do not turn every empty folder into an alarm."""
        empty = self.base / 'vacia'
        empty.mkdir()
        self._visit(empty)
        self.assertEqual(
            self.win.empty_title.get_text(), 'Nada por aquí',
            'an empty folder now reads as a permissions problem')
        self.assertIn('vacía', self.win.empty_hint.get_text())

    def test_a_folder_with_contents_is_listed(self):
        """And the ordinary case keeps working."""
        full = self.base / 'con-cosas'
        full.mkdir()
        (full / 'informe.odt').write_text('x')
        self._visit(full)
        self.assertEqual(self.win.stack.get_visible_child_name(), self.win.view,
                         'a readable folder stopped being listed')

    def test_iter_dir_says_whether_it_could_read_at_all(self):
        """The distinction itself, which is what the caller needs.

        Returning [] for both is what made the message impossible to get
        right, no matter how render_files() worded it.
        """
        closed = self.base / 'cerrada'
        closed.mkdir()
        (closed / 'algo.txt').write_text('x')
        os.chmod(closed, 0o000)
        payload = self.win._iter_dir(str(closed))
        self.assertIsInstance(
            payload, tuple,
            '_iter_dir has to distinguish "no entries" from "could not '
            'read", or the caller cannot tell the user the truth')
        entries, readable = payload
        self.assertEqual(entries, [])
        self.assertFalse(readable, 'an unreadable folder reported as read')

        os.chmod(closed, 0o700)
        payload = self.win._iter_dir(str(closed))
        self.assertIsInstance(
            payload, tuple,
            'the success path has to report the same shape as the '
            'failure path, or the caller unpacks one of them wrongly')
        entries, readable = payload
        self.assertTrue(readable)
        self.assertEqual([e['name'] for e in entries], ['algo.txt'],
                         'the file was there the whole time')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('UNREADABLE_FOLDER_TESTS_PASSED')
    else:
        raise SystemExit(1)
