"""A folder listing must not build a widget per file without a ceiling (#368).

`_render_list` builds a `Gtk.ListBoxRow` holding four or five widgets for
every entry and puts them in a `Gtk.ListBox`, which is not virtualised, so
every child is really constructed and really laid out. `_render_grid` does
the same with `FlowBoxChild`. Nothing capped how many.

Measured in #368 on the real window under xvfb, separating construction
from the layout that follows it:

     1000 entradas -> construir   48 ms | total   610 ms
     5000 entradas -> construir  210 ms | total   699 ms
    10000 entradas -> construir  543 ms | total  1512 ms
    20000 entradas -> construir 1102 ms | total  3069 ms

The layout is the larger half and it is easy to miss: timing
`_render_list` alone reports 1075 ms at 20 000 entries while the window
does not come back for 3069 ms.

Reading the folder is not the problem, which is what decided the fix:
`_iter_dir` over 20 000 real files takes 88 ms. A thread would buy
nothing, the same conclusion as #366.

Folders that big are real. On a home directory of 926 779 files, with
every hidden directory removed, 23 visible folders hold more than 2 000
entries, and the largest is 8 098. The clearest case is the kind of
folder people back up: a camera dump of 5 207 entries, about 700 ms of
dead window.

The cap is announced rather than applied quietly, which is what #354 and
#366 concluded: the problem with a limit is not that it exists, it is
that it is invisible. A notice that showed up on every folder would mean
nothing, so `test_a_small_folder_says_nothing_about_limits` guards the
sane case and `test_the_notice_does_not_survive_a_small_folder` guards
the walk out of a capped one.

Here the FIRST entries are the ones to keep, unlike a log where the end
is what matters: a listing is sorted by name and the user is looking for
something.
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
from bitgnome.window import MAX_RENDERED_ENTRIES, MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


def _children(container):
    out = []
    child = container.get_first_child()
    while child is not None:
        out.append(child)
        child = child.get_next_sibling()
    return out


def _row_name(row):
    """The name label of a list row: Box -> [Image, Label(name), ...]."""
    box = row.get_child()
    return box.get_first_child().get_next_sibling().get_label()


class FolderCapTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        FolderCapTests.serial += 1
        self.app = Adw.Application(
            application_id='org.test.BitGnomeFolderCap%d'
                           % FolderCapTests.serial,
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        # No snapshot, so _current_dir() resolves self.rel straight onto the
        # filesystem: the same code path with one less layer of mocking
        # between the test and os.scandir.
        self.win._current_sid = lambda: None
        # The window opens on the GRID (`self.view = 'grid'`), so the list
        # tests below have to ask for the other renderer rather than assume
        # the default, and `test_the_grid_is_capped_too` is the one that
        # covers the view the application actually starts in.
        self.win.view = 'list'
        self.base = Path(tempfile.mkdtemp(prefix='bitgnome-folder-cap-'))
        self.addCleanup(self._cleanup)
        # Through _include_roots_state(), which is now the single
        # read: _include_roots() delegates to it, so one stub covers
        # both and the search sees the same folders it used to.
        self.win._include_roots_state = lambda: ([(str(self.base), 0)], False)

    def _cleanup(self):
        for path in sorted(self.base.rglob('*'), reverse=True):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            os.rmdir(self.base)
        except OSError:
            pass

    def _folder(self, name, count):
        folder = self.base / name
        folder.mkdir()
        for i in range(count):
            (folder / ('f%05d.txt' % i)).write_text('x')
        return folder

    def _visit(self, folder):
        self.win.rel = str(folder).lstrip('/')
        self.win.render_files()

    # The cap itself -------------------------------------------------

    def test_a_folder_over_the_cap_builds_only_the_cap(self):
        over = MAX_RENDERED_ENTRIES + 500
        self._visit(self._folder('big', over))
        rows = _children(self.win.file_list)
        self.assertEqual(len(rows), MAX_RENDERED_ENTRIES,
                         'the listing built a widget per file: %d rows for '
                         '%d entries' % (len(rows), over))

    def test_the_grid_is_capped_too(self):
        """The other renderer is a second code path, not a view of the same one."""
        self.win.view = 'grid'
        over = MAX_RENDERED_ENTRIES + 500
        self._visit(self._folder('big-grid', over))
        tiles = _children(self.win.grid)
        self.assertEqual(len(tiles), MAX_RENDERED_ENTRIES,
                         'the grid built a child per file: %d tiles for %d '
                         'entries' % (len(tiles), over))

    def test_the_entries_kept_are_the_first_by_name(self):
        """Not an arbitrary slice: the listing is sorted and so is the cap."""
        self._visit(self._folder('first', MAX_RENDERED_ENTRIES + 500))
        rows = _children(self.win.file_list)
        self.assertEqual(_row_name(rows[0]), 'f00000.txt')
        self.assertEqual(_row_name(rows[-1]),
                         'f%05d.txt' % (MAX_RENDERED_ENTRIES - 1))

    # Saying so ------------------------------------------------------

    def test_the_cap_is_announced_with_the_real_total(self):
        over = MAX_RENDERED_ENTRIES + 500
        self._visit(self._folder('announced', over))
        hint = self.win.section_hint.get_text()
        self.assertIn(str(MAX_RENDERED_ENTRIES), hint,
                      'the notice does not say how many are shown: %r' % hint)
        self.assertIn(str(over), hint,
                      'the notice does not say how many there are: %r' % hint)

    def test_a_small_folder_says_nothing_about_limits(self):
        """A notice on every folder would mean nothing."""
        self._visit(self._folder('small', 10))
        self.assertEqual(len(_children(self.win.file_list)), 10)
        self.assertEqual(self.win.section_hint.get_text(),
                         self.win._browse_hint())

    def test_the_notice_does_not_survive_a_small_folder(self):
        big = self._folder('walk-big', MAX_RENDERED_ENTRIES + 500)
        small = self._folder('walk-small', 3)
        self._visit(big)
        self.assertIn(str(MAX_RENDERED_ENTRIES),
                      self.win.section_hint.get_text())
        self._visit(small)
        self.assertEqual(self.win.section_hint.get_text(),
                         self.win._browse_hint(),
                         'the previous folder\'s cap notice is still up over '
                         'a folder of 3 files')

    def test_the_notice_does_not_survive_an_empty_folder(self):
        """`_show_empty` returns before the renderers, so it needs its own reset."""
        big = self._folder('empty-big', MAX_RENDERED_ENTRIES + 500)
        empty = self._folder('empty-one', 0)
        self._visit(big)
        self.assertIn(str(MAX_RENDERED_ENTRIES),
                      self.win.section_hint.get_text())
        self._visit(empty)
        self.assertEqual(self.win.section_hint.get_text(),
                         self.win._browse_hint(),
                         'a folder with nothing in it still claims to be '
                         'showing the first %d' % MAX_RENDERED_ENTRIES)


if __name__ == '__main__':
    result = unittest.main(exit=False).result
    if result.wasSuccessful():
        print('FOLDER_CAP_TESTS_PASSED')
    sys.exit(0 if result.wasSuccessful() else 1)
