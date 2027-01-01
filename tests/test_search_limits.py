"""The search has to admit what it did not look at (#354).

_search_tree() stops at 8 directory levels and at 200 matches, and both
of those are deliberate: it runs on every keystroke after a 250 ms
debounce, over a FUSE mount when the backup is encrypted. What was wrong
is that it returned a plain list, so the caller could not tell "there is
nothing called that" from "I stopped looking", and the window stated the
first one:

    Nada llamado «X» en este punto.

Measured on a real home directory, that is a claim about roughly a third
of the files:

    find . -type f               ->  926779
    find . -mindepth 10 -type f  ->  342209

A backup tool answering "that file is not in this snapshot" when it has
not looked is getting wrong the one question it exists to answer. Same
shape as #342: certainty about something it could not check.

These tests drive the real _search_tree() over real directories and read
the real labels, rather than asserting on the limit constants - the
limits are allowed to change, the honesty is not.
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


class SearchLimitTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        SearchLimitTests.serial += 1
        self.app = Adw.Application(
            application_id=f'org.test.BitGnomeLimits{SearchLimitTests.serial}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        # No snapshot: the walk then runs over the include root itself,
        # which is the same code path with one less layer of mocking.
        self.win._current_sid = lambda: None

    def _tree(self, depth=0, flat=0, unreadable=False):
        """A directory to search, torn down afterwards."""
        base = tempfile.mkdtemp(prefix='bitgnome-search-limits-')
        self.addCleanup(self._cleanup, base)
        deep = Path(base)
        for level in range(depth):
            deep = deep / f'n{level}'
        if depth:
            deep.mkdir(parents=True)
            (deep / 'objetivo.txt').write_text('x')
        for index in range(flat):
            (Path(base) / f'objetivo{index:03d}.txt').write_text('x')
        if unreadable:
            closed = Path(base) / 'privado'
            closed.mkdir()
            (closed / 'objetivo.txt').write_text('x')
            os.chmod(closed, 0o000)
        # Through _include_roots_state(), which is now the single
        # read: _include_roots() delegates to it, so one stub covers
        # both and the search sees the same folders it used to.
        self.win._include_roots_state = lambda: ([(base, 0)], False)
        return base

    @staticmethod
    def _cleanup(base):
        for path in Path(base).rglob('*'):
            if path.is_dir():
                os.chmod(path, 0o700)

    def _search(self, query='objetivo'):
        payload = self.win._search_tree(query)
        self.assertIsInstance(
            payload, tuple,
            '_search_tree has to report what it skipped alongside the '
            'matches, or the window cannot tell "nothing is there" from '
            '"I stopped looking"')
        results, limits = payload
        self.win._show_results(results, query, limits)
        return results, limits

    def test_a_file_below_the_depth_limit_is_not_called_absent(self):
        """The defect, as the user met it.

        One file, nine directories down, matching the query exactly. The
        old code reported zero matches and the window said the file was
        not there.
        """
        self._tree(depth=9)
        results, limits = self._search()
        self.assertEqual(len(results), 0,
                         'the depth limit changed; this test assumes the '
                         'file at depth 9 is out of reach')
        self.assertTrue(
            limits['deeper'],
            'the walk skipped folders for being too deep and did not say '
            'so, which is what let the window claim the file was absent')
        hint = self.win.empty_hint.get_text()
        self.assertNotEqual(
            hint, 'Nada llamado «objetivo» en este punto.',
            'the window states the file is not in the snapshot when it '
            'simply stopped looking above it')
        self.assertIn(str(limits['max_depth']), hint,
                      'the message does not say how far the search went: '
                      '%s' % hint)

    def test_a_file_within_the_limit_is_found_and_nothing_is_hedged(self):
        """The other half: do not start hedging everywhere.

        A search that really did cover the tree should keep saying so,
        otherwise the honest message becomes noise that means nothing.
        """
        self._tree(depth=3)
        results, limits = self._search()
        self.assertEqual(len(results), 1, 'the file was not found at all')
        self.assertFalse(limits['deeper'],
                         'nothing was skipped, yet the walk reported it was')
        self.assertFalse(limits['capped'])
        self.assertEqual(limits['unreadable'], 0)
        self.assertEqual(self.win.section_hint.get_text(),
                         'Resultados en todo el perfil (1)',
                         'a complete search stopped saying it was complete')

    def test_the_result_cap_is_announced_as_a_cap(self):
        """300 matches on disk, 200 shown, and it used to say "the whole
        profile (200)" - a count the user would read as the total."""
        self._tree(flat=300)
        results, limits = self._search()
        self.assertEqual(len(results), limits['max_results'])
        self.assertTrue(limits['capped'],
                        'the walk stopped at the cap without recording it')
        label = self.win.section_hint.get_text()
        self.assertNotIn(
            'en todo el perfil', label,
            'the label claims the whole profile was searched while 100 '
            'matches were left behind: %s' % label)
        self.assertIn(str(len(results)), label)

    def test_a_folder_that_will_not_open_is_counted(self):
        """A folder we cannot read is also a folder we did not search.

        The OSError branch dropped it with a bare continue, which is the
        same silence as the depth limit.
        """
        if os.geteuid() == 0:
            self.skipTest('root can read a 0o000 directory')
        self._tree(unreadable=True)
        results, limits = self._search()
        self.assertEqual(len(results), 0)
        self.assertGreaterEqual(
            limits['unreadable'], 1,
            'an unreadable folder was skipped without being counted')
        self.assertIn(
            str(limits['unreadable']), self.win.empty_hint.get_text(),
            'the user is told the file is not there, when the folder '
            'holding it could not be opened: %s'
            % self.win.empty_hint.get_text())
        self.assertNotIn(
            'en todo el perfil', self.win.section_hint.get_text(),
            'the label still claims a complete search')

    def test_an_empty_tree_still_gets_the_plain_answer(self):
        """With nothing skipped, "it is not there" is true and stays."""
        self._tree(depth=2)
        results, limits = self._search('no-existe-nada-asi')
        self.assertEqual(len(results), 0)
        self.assertFalse(limits['deeper'])
        self.assertEqual(
            self.win.empty_hint.get_text(),
            'Nada llamado «no-existe-nada-asi» en este punto.',
            'a search that did cover the tree should give a straight '
            'answer instead of hedging')

    def test_show_results_survives_a_caller_with_no_limits(self):
        """_show_results keeps its old shape for anything still calling it
        with two arguments, rather than crashing the file list."""
        self.win._show_results([], 'objetivo')
        self.assertEqual(self.win.empty_hint.get_text(),
                         'Nada llamado «objetivo» en este punto.')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SEARCH_LIMITS_TESTS_PASSED')
    else:
        raise SystemExit(1)
