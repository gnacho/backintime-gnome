"""An entry we could not stat is still a file that is in the backup (#408).

`_iter_dir` dropped any entry whose `stat()` failed, with nothing said.
When that happened to every entry the list came back empty while
`readable` stayed True, so #355's guard waved it through and the folder
was reported as empty - the #355 sentence, reached through the one door
#355 did not close. Measured, before the fix:

    == la MISMA carpeta a 0644 (r sin x) ==
      [premisa] os.path.isdir -> True, scandir lista 3 nombres
      _iter_dir -> 0 entradas, readable=True
      la pantalla dice -> 'Carpeta vacía'

The premise is a directory with read permission and no execute
permission: `scandir` lists the names, and every `stat()` on a child
raises, because stat has to traverse the parent. The mode #355 catches is
the opposite one, `--x`, where `scandir` itself refuses.

The quieter shape needs no unusual mode at all: a per-entry `OSError`
(ENOTCONN when an sshfs destination drops mid-listing, EIO on a bad
sector) dropped that one entry, so the listing was simply short - four of
six files, with nothing saying so. On a backup tool, a file missing from
the listing is read as a file missing from the backup.

What is pinned here is the distinctions, not the wording.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402

NAMES = ('fstab', 'hosts', 'passwd')


class Broken:
    """A directory entry whose stat fails, the way a dropped sshfs does.

    Permissions cannot produce this for a single entry: measured, `chmod
    000` on a directory does not stop it being stat'd, and taking away the
    parent's execute bit breaks every child at once. So the one-entry case
    is simulated, and the all-entries case below is real.
    """

    def __init__(self, entry):
        self._entry = entry
        self.name = entry.name

    def stat(self, **_kwargs):
        raise OSError(107, 'Transport endpoint is not connected')

    def is_dir(self, **kwargs):
        return self._entry.is_dir(**kwargs)


class EntryStatTestCase(unittest.TestCase):
    serial = 0

    def setUp(self):
        if os.geteuid() == 0:
            self.skipTest('root can read what this test makes unreadable')
        self.home = isolated_home(self)
        EntryStatTestCase.serial += 1
        self.app = Adw.Application(
            application_id='org.test.BitGnomeEntryStat%d'
                           % EntryStatTestCase.serial,
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        # No snapshot, so _current_dir() resolves self.rel straight onto
        # the filesystem - the same arrangement test_unreadable_folder.py
        # uses for #355, one less layer between the test and os.scandir.
        self.win._current_sid = lambda: None
        self.base = Path(tempfile.mkdtemp(prefix='bitgnome-entry-stat-'))
        self.addCleanup(self._cleanup)
        # Through _include_roots_state(), which is now the single
        # read: _include_roots() delegates to it, so one stub covers
        # both and the search sees the same folders it used to.
        self.win._include_roots_state = lambda: ([(str(self.base), 0)], False)
        self.folder = self.base / 'etc'
        self.folder.mkdir()
        for name in NAMES:
            (self.folder / name).write_text('x\n')

    def _cleanup(self):
        for path in self.base.rglob('*'):
            if path.is_dir():
                os.chmod(path, 0o700)

    def unsearchable(self):
        """Read permission, no execute: scandir works, every stat fails."""
        os.chmod(self.folder, 0o644)
        self.addCleanup(os.chmod, self.folder, 0o755)
        try:
            os.stat(self.folder / NAMES[0])
        except OSError:
            return True
        return False

    def visit(self):
        self.win.rel = str(self.folder).lstrip('/')
        self.win.render_files()

    def rows(self):
        """The names the window is actually showing."""
        return [label.get_text()
                for label in _labels(self.win.stack.get_visible_child())
                if label.get_text() in NAMES]

    def badges(self):
        return [label.get_text()
                for label in _labels(self.win.stack.get_visible_child())
                if label.has_css_class('rw-badge')]


def _labels(widget, out=None):
    out = [] if out is None else out
    if isinstance(widget, Gtk.Label):
        out.append(widget)
    child = widget.get_first_child() \
        if hasattr(widget, 'get_first_child') else None
    while child is not None:
        _labels(child, out)
        child = child.get_next_sibling()
    return out


class AFolderWhoseEntriesCannotBeStattedTests(EntryStatTestCase):
    def test_it_is_not_reported_as_empty(self):
        """The defect, as the user met it: the #355 sentence again.

        Asked of the *visible* page, not of `empty_title`: that label
        keeps whatever it was last given and is still readable while its
        page is hidden, so asserting on it measures a widget nobody is
        looking at. The first version of this check did exactly that and
        failed against a window that was showing the three files.
        """
        if not self.unsearchable():
            self.skipTest('this user can stat through an unsearchable dir')
        self.visit()
        self.assertNotEqual(
            'empty', self.win.stack.get_visible_child_name(),
            'a folder with three files in it was shown as the empty state '
            'because their stat failed, which on a backup tool reads as '
            '"the backup does not have them": %r'
            % self.win.empty_title.get_text())

    def test_the_files_are_still_listed(self):
        if not self.unsearchable():
            self.skipTest('this user can stat through an unsearchable dir')
        self.visit()
        self.assertEqual(
            sorted(NAMES), sorted(self.rows()),
            'the files were dropped from the listing, so they cannot even '
            'be selected and Restore is not offered for them')

    def test_the_listing_does_not_look_complete(self):
        """Names with no size and no date, and nothing saying why, is its
        own quiet lie: the row looks like an ordinary row."""
        if not self.unsearchable():
            self.skipTest('this user can stat through an unsearchable dir')
        self.visit()
        said = ' '.join(self.badges()).lower()
        self.assertIn(
            'no se pudo leer', said,
            'the entries are listed with no size and no date and nothing '
            'marking them, so the listing reads as complete: %r'
            % self.badges())

    def test_a_readable_folder_is_not_marked(self):
        """The ordinary case has to survive the fix."""
        self.visit()
        self.assertEqual(
            sorted(NAMES), sorted(self.rows()),
            'an ordinary folder stopped being listed')
        self.assertNotIn(
            'no se pudo leer', ' '.join(self.badges()).lower(),
            'an ordinary folder was marked as unreadable')


class OneBrokenEntryTests(EntryStatTestCase):
    """The quiet shape: the rest of the folder is fine."""

    def _with_one_broken(self, target='hosts'):
        real = os.scandir

        class Ctx:
            def __enter__(_self):
                return [Broken(e) if e.name == target else e
                        for e in real(self.folder)]

            def __exit__(_self, *_args):
                return False

        with mock.patch('bitgnome.window.os.scandir',
                        side_effect=lambda _p: Ctx()):
            return self.win._iter_dir(str(self.folder))

    def test_the_entry_is_kept_rather_than_dropped(self):
        entries, readable = self._with_one_broken()
        self.assertTrue(readable)
        self.assertEqual(
            sorted(NAMES), sorted(e['name'] for e in entries),
            'an entry whose stat failed disappeared from a folder that '
            'was otherwise read perfectly well, and nothing said so')

    def test_the_entry_is_marked_and_the_others_are_not(self):
        entries, _readable = self._with_one_broken()
        marked = [e['name'] for e in entries if e.get('unreadable')]
        self.assertEqual(
            ['hosts'], marked,
            'the failed entry is indistinguishable from the ones that '
            'were read, or the healthy ones were marked too')

    def test_a_folder_is_still_a_folder(self):
        """The smaller version of the same lie.

        is_dir comes from the directory entry's own d_type, without a
        syscall, and measured it survives exactly the case that kills
        stat. Assuming False would turn a folder into a file.
        """
        (self.folder / 'sub').mkdir()
        entries, _readable = self._with_one_broken(target='sub')
        sub = next(e for e in entries if e['name'] == 'sub')
        self.assertTrue(
            sub['unreadable'], 'the test did not break the entry it meant to')
        self.assertTrue(
            sub['is_dir'],
            'a folder whose stat failed was listed as a file')


class ThePremiseTests(EntryStatTestCase):
    """The facts the rest of this file stands on."""

    def test_read_without_execute_lists_names_and_refuses_stat(self):
        if not self.unsearchable():
            self.skipTest('this user can stat through an unsearchable dir')
        with os.scandir(self.folder) as it:
            names = sorted(e.name for e in it)
        self.assertEqual(
            sorted(NAMES), names,
            'scandir no longer lists names without execute permission, so '
            'this defect is no longer reachable that way')
        for name in NAMES:
            with self.assertRaises(OSError):
                os.stat(self.folder / name)

    def test_the_355_door_is_a_different_one(self):
        """Why #355's guard cannot be the thing that catches this.

        It is only reached when scandir itself refuses, which needs the
        opposite mode.
        """
        closed = self.base / 'cerrada'
        closed.mkdir()
        (closed / 'algo.txt').write_text('x')
        os.chmod(closed, 0o000)
        self.addCleanup(os.chmod, closed, 0o700)
        _entries, readable = self.win._iter_dir(str(closed))
        self.assertFalse(readable, '#355 stopped detecting its own case')
        if not self.unsearchable():
            self.skipTest('this user can stat through an unsearchable dir')
        _entries, readable = self.win._iter_dir(str(self.folder))
        self.assertTrue(
            readable,
            'this case now reports as unreadable, which would mean the '
            'folder is hidden behind «Carpeta no disponible» rather than '
            'listed - a different fix from the one measured here')

    def test_chmod_000_does_not_stop_a_directory_being_statted(self):
        """Why the one-entry case is simulated instead of made with modes."""
        sub = self.folder / 'sub'
        sub.mkdir()
        os.chmod(sub, 0o000)
        self.addCleanup(os.chmod, sub, 0o700)
        self.assertTrue(os.stat(sub),
                        'permissions can now break a single entry, so the '
                        'simulation above could be a real folder instead')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ENTRY_STAT_TESTS_PASSED')
    else:
        raise SystemExit(1)
