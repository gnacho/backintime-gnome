"""Nothing that touches the destination may run on the GTK thread.

reload_snapshots() called backend.list_snapshots() directly, which enters
`with self.mounted()` and can spawn a gocryptfs or sshfs mount; it is
reached from _wizard_done, forget_selection, _undo_remove_include and both
the delete and the backup done() handlers, and the backup one paid for it
twice. _deltas() fell back to a synchronous _compute_deltas() for folders
under 600 entries (two os.scandir plus a stat per entry, possibly over
sshfs, on every navigation), and _update_hero ran os.statvfs on the
destination, which hangs indefinitely on a dead mount.

The freeze is measured here, not inferred: the fakes sleep, and a main
thread that waits for them fails the assertion.
"""
import itertools
import os
import sys
import time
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

SLOW = 0.6          # what a mount or a dead sshfs costs
TOLERANCE = 0.25    # anything above this means the UI thread waited


class FakeSid:
    """Enough of a snapshot id for _delta_key() to build a cache key."""

    def path(self, *_args, **_kwargs):
        return '/destino/20260101-000000/backup'


class StattingSid:
    """A snapshot whose `failed` hits the filesystem, like the real one.

    `SID.failed` is a property that stats a marker file, which is why a
    comprehension over the snapshot list is a call per snapshot on
    whatever thread reads it (#381).
    """

    def __init__(self, name, root):
        self.sid = name
        self._marker = os.path.join(root, name, 'failed')

    @property
    def failed(self):
        return os.path.isfile(self._marker)

    def path(self, *_args, **_kwargs):
        return os.path.join(os.path.dirname(self._marker), 'backup')


class CapturedWorker:
    """Keep fn/done instead of running them, so the test drives the flow."""

    jobs = []

    def __init__(self, fn, done):
        CapturedWorker.jobs.append((fn, done))


class MainThreadWorkTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeBlocking{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        CapturedWorker.jobs = []
        self.original_worker = window_module.Worker
        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore_worker)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)
        CapturedWorker.jobs = []

    def _restore_worker(self):
        window_module.Worker = self.original_worker

    def slow_list(self):
        """A destination that takes its time to answer, like a mount does."""
        calls = []

        def list_snapshots():
            calls.append(time.monotonic())
            time.sleep(SLOW)
            return []

        self.window.backend.list_snapshots = list_snapshots
        return calls

    def test_reloading_does_not_block_the_interface(self):
        calls = self.slow_list()
        start = time.monotonic()
        self.window.reload_snapshots()
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, TOLERANCE,
                        f'the GTK thread waited {elapsed:.2f}s for the '
                        f'destination')
        self.assertEqual(calls, [], 'the listing ran on the main thread')
        self.assertEqual(len(CapturedWorker.jobs), 1)

    def test_the_reload_lands_through_the_worker(self):
        self.window.reload_snapshots()
        fn, done = CapturedWorker.jobs[0]
        done(['uno', 'dos'], None)
        self.assertEqual(self.window.sids, ['uno', 'dos'])
        self.assertEqual(self.window.chrono, ['dos', 'uno'])

    def test_a_stale_reload_does_not_overwrite_a_newer_one(self):
        self.window.reload_snapshots()
        _fn, stale_done = CapturedWorker.jobs[0]
        self.window.reload_snapshots()
        _fn, fresh_done = CapturedWorker.jobs[1]
        fresh_done(['nuevo'], None)
        stale_done(['viejo'], None)
        self.assertEqual(self.window.sids, ['nuevo'],
                         'a late answer painted over the current one')

    def test_a_caller_with_a_list_does_not_pay_for_a_second_walk(self):
        calls = self.slow_list()
        self.window.reload_snapshots(['ya-leidas'])
        self.assertEqual(self.window.sids, ['ya-leidas'])
        self.assertEqual(calls, [], 'it walked the tree again anyway')

    def test_deltas_are_never_computed_on_the_main_thread(self):
        computed = []

        def compute():
            computed.append(True)
            time.sleep(SLOW)
            return set(), set()

        self.window._compute_deltas = compute
        self.window.index = 0
        self.window.chrono = [FakeSid()]
        self.window.rel = 'Documentos'
        start = time.monotonic()
        changed, gone = self.window._deltas(10)
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, TOLERANCE,
                        f'the GTK thread scanned for {elapsed:.2f}s')
        self.assertEqual(computed, [], 'a small folder was scanned inline')
        self.assertEqual((changed, gone), (set(), set()))

    def test_a_small_folder_is_still_scheduled(self):
        self.window.index = 0
        self.window.chrono = [FakeSid()]
        self.window.rel = 'Documentos'
        self.window._schedule_deltas([{'name': 'uno'}])
        self.assertEqual(len(CapturedWorker.jobs), 1,
                         'the small folder never got its badges')

    def test_the_disk_usage_is_measured_off_the_main_thread(self):
        probed = []

        def slow_path():
            probed.append(True)
            time.sleep(SLOW)
            return str(self.home)

        self.window.backend.destination_path = slow_path
        start = time.monotonic()
        free, total = self.window._disk_usage()
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, TOLERANCE,
                        f'the GTK thread stat-ed for {elapsed:.2f}s')
        self.assertIsNone(free)
        self.assertIsNone(total)
        self.assertEqual(len(CapturedWorker.jobs), 1)

    def test_the_measured_usage_reaches_the_hero(self):
        self.window._disk_usage()
        _fn, done = CapturedWorker.jobs[0]
        done((1024, 4096), None)
        self.assertEqual(self.window._disk_usage(), (1024, 4096))

    # The tests above measure delay: the fakes sleep and a main thread
    # that waits for them fails. That shape cannot see work that is cheap
    # per item and unbounded in count, which is what #381 was - a stat per
    # snapshot, 0.9 us each on a local disk and 41 us over sshfs, so 8760
    # of them never block long enough for a timing test to notice. The
    # ones below count instead of timing (#386).

    def _stat_calls_during_a_refresh(self, how_many):
        """Filesystem calls the front page makes for `how_many` snapshots.

        `Worker` is the captured one here, so nothing the window hands to
        a thread actually runs: every call counted is one the UI thread
        made itself.
        """
        root = os.path.join(self.home.name, 'instantaneas')
        self.window.chrono = [StattingSid('2026010%d-00000%d' % (i % 9 + 1,
                                                                 i % 9), root)
                              for i in range(how_many)]
        self.window.sids = list(reversed(self.window.chrono))
        self.window.index = None
        # A count already remembered would make the second size look free
        # for the wrong reason.
        self.window._failed_key = None
        self.window._failed_pending = None
        # And the free-space worker must be out of the way in both runs,
        # or its one-off job counts in whichever run goes first.
        self.window._disk_worker = True

        calls = []
        real_isfile = os.path.isfile

        def counting_isfile(path):
            calls.append(path)
            return real_isfile(path)

        CapturedWorker.jobs = []
        os.path.isfile = counting_isfile
        try:
            self.window._update_hero()
        finally:
            os.path.isfile = real_isfile
        # Only the count, which is what this file is about. The page asks
        # a thread more than one question since #527, and the other job is
        # named so it can be left out without being run - running it would
        # add to the very stat count measured here.
        return calls, [job for job in CapturedWorker.jobs
                       if job[0].__name__ != 'look_for_missing']

    def test_a_refresh_does_not_stat_once_per_snapshot(self):
        few, _jobs = self._stat_calls_during_a_refresh(10)
        many, _jobs = self._stat_calls_during_a_refresh(1000)
        self.assertEqual(
            len(few), len(many),
            'the front page made %d filesystem calls for 10 snapshots and '
            '%d for 1000, so the destination is touched once per snapshot '
            'on the thread that draws the window: 41 us apiece over sshfs, '
            'and the page refreshes on every reload, every settings change '
            'and after every disk check' % (len(few), len(many)))

    def test_a_refresh_still_checks_the_newest_snapshot(self):
        """The cheap repair - check nothing - would pass the test above."""
        few, _jobs = self._stat_calls_during_a_refresh(10)
        self.assertEqual(
            len(few), 1,
            'expected exactly the newest snapshot to be checked here, got '
            '%d calls: %s' % (len(few), few[:3]))

    def test_the_count_is_still_asked_for(self):
        """And the other cheap repair - stop counting - would pass both."""
        _few, jobs = self._stat_calls_during_a_refresh(10)
        self.assertEqual(
            len(jobs), 1,
            'no work was handed to a thread, so the number of failed '
            'snapshots on the page is never filled in')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('MAIN_THREAD_WORK_TESTS_PASSED')
    else:
        raise SystemExit(1)
