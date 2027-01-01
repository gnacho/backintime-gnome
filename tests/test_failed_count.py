"""The front page must not stat every snapshot on the main thread (#381).

`_update_hero()` counted the failed snapshots with a comprehension over
`self.chrono`. `SID.failed` is not a stored attribute: it is a property
that stats a marker file (`common/snapshots.py:3015`), so the one-line
counter was one filesystem call per snapshot, on the GTK main thread,
every time the page refreshed - and it refreshes on every snapshot
reload, every settings change and after every disk check.

Counted mechanically by wrapping `os.path.isfile` around one call:

    instantaneas  stats total stats "failed"  mediana 3 pasadas
           365          366            366               2 ms
          1000         1001           1001               5 ms
          8760         8761           8761              45 ms
         17520        17521          17521              76 ms

Exactly N+1: N from the comprehension, one from `_last_sid()`. The same
calls, against a local directory and through sshfs over loopback:

    destino local            8760 stats ->     8 ms  (  0.9 us/stat)
    destino por sshfs        8760 stats ->   360 ms  ( 41.1 us/stat)

Loopback has no round-trip, so 41 us is a floor for a remote
destination, not an estimate of one.

What this file also pins down is that the fix is not "stop counting".
The number is shown to the user, it has to be right, and the one stat
that drives the warning on this page - `failed` on the newest snapshot -
deliberately stays on this thread, because it is one call and the page
cannot be drawn without it.
"""
import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import window as window_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class CountingSid:
    """A snapshot that records every read of `failed`, like the real one.

    The real property stats a file. Here it only counts, so the test
    measures how many times the destination *would* be touched without
    depending on a filesystem being slow.
    """

    reads = []

    def __init__(self, name, failed=False):
        self.sid = name
        self.name = name
        self._failed = failed

    @property
    def failed(self):
        CountingSid.reads.append(self.sid)
        return self._failed

    def path(self, *_args, **_kwargs):
        return f'/destino/{self.sid}/backup'


class CapturedWorker:
    jobs = []

    def __init__(self, fn, done):
        CapturedWorker.jobs.append((fn, done))


class FailedCountTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeFailed{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.original_worker = window_module.Worker
        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore_worker)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)
        CapturedWorker.jobs = []
        CountingSid.reads = []
        # The front page also measures the destination's free space in a
        # worker, and that job would otherwise be the one these tests pick
        # up. `_refresh_disk_usage` returns early while one is in flight,
        # which is the same guard it uses in production.
        self.window._disk_worker = True
        self.window.sids = []
        self.window.chrono = [CountingSid('2026010%d-000000' % (i + 1),
                                          failed=(i in (2, 5)))
                              for i in range(8)]
        self.window.index = None

    def _restore_worker(self):
        window_module.Worker = self.original_worker

    def _hero(self):
        """Refresh the front page and hand back the count job it started."""
        CapturedWorker.jobs = []
        CountingSid.reads = []
        self.window._update_hero()
        # The count job, and only it: the page hands a thread more than one
        # question since #527, and every assertion below reads jobs[0] as
        # the count - true only while it was the single worker. Filtered by
        # name rather than by running the jobs, because running them is
        # what this file counts.
        return [job for job in CapturedWorker.jobs
                if job[0].__name__ != 'look_for_missing']

    def test_the_front_page_does_not_stat_every_snapshot(self):
        self._hero()
        extra = [sid for sid in CountingSid.reads
                 if sid != self.window.chrono[-1].sid]
        self.assertEqual(
            extra, [],
            'the front page read `failed` on snapshots other than the '
            'newest one, which is a stat each on the destination and runs '
            'on the thread that draws the window: 8761 of them for a year '
            'of hourly backups, at 41 us apiece over sshfs')

    def test_the_newest_snapshot_is_still_read_here(self):
        """That one stat is load-bearing: it drives the warning shown."""
        self._hero()
        self.assertEqual(
            CountingSid.reads, [self.window.chrono[-1].sid],
            'the newest snapshot was not checked, so a failed last backup '
            'would be reported as "Todo protegido"')

    def test_the_count_is_computed_in_a_worker(self):
        jobs = self._hero()
        self.assertEqual(len(jobs), 1,
                         'no count was scheduled, so the number on the page '
                         'would never be filled in')
        work, _done = jobs[0]
        self.assertEqual(
            work(), 2,
            'the worker did not count the two snapshots marked failed')

    def test_the_count_reaches_the_page(self):
        jobs = self._hero()
        repaints = []
        original = self.window._update_hero
        self.window._update_hero = lambda: repaints.append(1)
        jobs[0][1](2, None)
        self.window._update_hero = original
        self.assertEqual(self.window._failed_count, 2,
                         'the counted number was thrown away')
        self.assertEqual(
            repaints, [1],
            'the page was not redrawn, so "2 con errores" never appears '
            'until something else happens to refresh it')

    def test_an_unchanged_count_does_not_repaint(self):
        """Same lesson as #377: a repaint for identical pixels is waste."""
        jobs = self._hero()
        repaints = []
        original = self.window._update_hero
        self.window._update_hero = lambda: repaints.append(1)
        jobs[0][1](0, None)
        self.window._update_hero = original
        self.assertEqual(
            repaints, [],
            'the front page was rewritten to show the same number it was '
            'already showing')

    def test_the_same_list_is_not_counted_twice(self):
        jobs = self._hero()
        jobs[0][1](2, None)
        self.assertEqual(
            self._hero(), [],
            'the same snapshot list was walked again; _update_hero runs on '
            'every settings change and after every disk check, so this is '
            'the repeat that makes the cost add up')

    def test_a_count_in_flight_is_not_started_again(self):
        self._hero()
        self.assertEqual(
            self._hero(), [],
            'a second walk was started while the first was still running')

    def test_a_new_snapshot_is_counted_again(self):
        jobs = self._hero()
        jobs[0][1](2, None)
        self.window.chrono = self.window.chrono + [
            CountingSid('20260301-000000', failed=True)]
        self.assertEqual(
            len(self._hero()), 1,
            'a new snapshot arrived and the count was not redone, so a '
            'backup that failed since the last count is not reported')

    def test_a_removed_snapshot_is_counted_again(self):
        """Retention deletes from the old end; the key must notice."""
        jobs = self._hero()
        jobs[0][1](2, None)
        self.window.chrono = self.window.chrono[1:]
        self.assertEqual(
            len(self._hero()), 1,
            'retention removed a snapshot and the count was kept as it was')

    def test_a_rolled_over_list_is_counted_again(self):
        """The ordinary case for hourly backups: one in, one out.

        A key made of `len(chrono)` would pass every other test in this
        file and miss this, which is what happens on every single backup
        once retention is deleting as fast as the schedule creates.
        """
        jobs = self._hero()
        jobs[0][1](2, None)
        self.window.chrono = self.window.chrono[1:] + [
            CountingSid('20260501-000000', failed=True)]
        self.assertEqual(
            len(self._hero()), 1,
            'the list rolled over - same number of snapshots, different '
            'snapshots - and the count was not redone')

    def test_the_callback_cannot_loop(self):
        """`done` redraws the page, and the page asks for a count."""
        jobs = self._hero()
        CapturedWorker.jobs = []
        jobs[0][1](2, None)
        self.assertEqual(
            CapturedWorker.jobs, [],
            'redrawing the page from the callback started another count, '
            'which would redraw the page again')

    def test_an_empty_list_is_free(self):
        self.window.chrono = []
        self.assertEqual(self._hero(), [],
                         'a profile with no snapshots scheduled a walk over '
                         'nothing')
        self.assertEqual(self.window._failed_count, 0)

    def test_a_failed_worker_leaves_the_last_number(self):
        jobs = self._hero()
        jobs[0][1](2, None)
        self.window.chrono = self.window.chrono + [
            CountingSid('20260401-000000')]
        self._hero()[0][1](None, OSError('destino inalcanzable'))
        self.assertEqual(
            self.window._failed_count, 2,
            'an unreachable destination reset the count to zero, which '
            'reads as "nothing has failed" (#358)')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('FAILED_COUNT_TESTS_PASSED')
    else:
        raise SystemExit(1)
