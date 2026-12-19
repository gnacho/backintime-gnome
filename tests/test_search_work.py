"""Searching must not walk the destination once per animation frame.

_refresh_search() ran the search immediately and is reached from
set_snapshot(), which play calls every 650 ms and the timeline slider calls
on every flush. Each call starts a walk of up to 200 results and depth 8
over the destination in a worker, and the search token discards the
*painting*, never the work, so the walks piled up over a destination that
may be remote.

The other half is what the list shows: with a search active, render_files()
painted the crumbs and returned, so navigating or switching view left the
previous results on screen while the window claimed to be elsewhere, with
self.selected still pointing at those rows.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, GLib  # noqa: E402

import bitgnome.window as window_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home, pump_until  # noqa: E402


class SilentWorker:
    """Keeps the window from touching the disk during the test."""

    def __init__(self, work, done=None, *args, **kwargs):
        self.work = work
        self.done = done

    def start(self):
        return None


class SearchWorkTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.original_worker = window_module.Worker
        window_module.Worker = SilentWorker
        self.addCleanup(self._restore)

        SearchWorkTests.serial += 1
        self.app = Adw.Application(
            application_id=f'org.test.BitGnomeSearch{SearchWorkTests.serial}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        # One call to _run_search is one walk of the destination: counting
        # Worker instances would also catch the delta workers.
        self.searches = 0
        real_run = self.win._run_search

        def counted(text, token):
            self.searches += 1
            return real_run(text, token)
        self.win._run_search = counted

    def _restore(self):
        window_module.Worker = self.original_worker

    def _pump(self, seconds=0.6):
        context = GLib.MainContext.default()
        import time
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            context.iteration(False)
            time.sleep(0.01)

    def test_a_burst_of_snapshot_changes_ends_in_one_search(self):
        self.win.search.set_text('informe')
        self._pump()
        self.searches = 0
        for _i in range(8):
            self.win._refresh_search()
        self.assertEqual(
            self.searches, 0,
            'the search ran before the coalescing window closed')
        self._pump()
        self.assertEqual(
            self.searches, 1,
            'eight snapshot changes started more than one walk')

    def test_playback_does_not_search_at_all(self):
        self.win.search.set_text('informe')
        self._pump()
        self.searches = 0
        self.win._playing = True
        for _i in range(5):
            self.win._refresh_search()
        self._pump()
        self.assertEqual(self.searches, 0,
                         'playback kept walking the destination')

    def test_stopping_playback_brings_the_results_up_to_date(self):
        self.win.search.set_text('informe')
        self._pump()
        self.win._playing = True
        self.win._refresh_search()
        self.searches = 0
        self.win._stop_play()
        self._pump()
        self.assertEqual(self.searches, 1,
                         'the stale results were never refreshed')

    def test_navigating_with_a_search_active_drops_the_selection(self):
        self.win.search.set_text('informe')
        self._pump()
        self.win.selected = {'name': 'de-otra-ruta', 'path': '/x/y'}
        # Back to the root: a path that does not exist would short-circuit
        # into "folder unavailable", which clears the selection by itself and
        # would make this test pass for the wrong reason.
        self.win.rel = ''
        self.win.render_files()
        self.assertIsNone(
            self.win.selected,
            'Restore would have acted on a row from the previous path')

    def test_switching_view_with_a_search_active_drops_the_selection(self):
        self.win.search.set_text('informe')
        self._pump()
        self.win.selected = {'name': 'de-otra-vista', 'path': '/x/y'}
        self.win._on_view_toggled(_ActiveButton(), 'grid')
        self.assertIsNone(self.win.selected)


class _ActiveButton:
    @staticmethod
    def get_active():
        return True


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SEARCH_WORK_TESTS_PASSED')
    else:
        raise SystemExit(1)
