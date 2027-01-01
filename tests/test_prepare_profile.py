"""Preparing a profile must not race another preparation over the mount.

The worker body is release_mount() followed by ensure_mounted(), with no
"preparation in flight" flag and no lock around Backend._mount_manager
(_automation_lock only covers apply_automation). Two overlapping calls
(switching profile twice, or a password accepted while startup is still
mounting) ran both halves against each other, and the three consumers of
done() -- reload_snapshots(), _schedule_retention() and apply_automation --
walked a tree that a new preparation was unmounting underneath them.
"""
import itertools
import sys
import threading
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


class CapturedWorker:
    """Keep fn/done instead of running them, so the test drives the race."""

    jobs = []

    def __init__(self, fn, done):
        CapturedWorker.jobs.append((fn, done))


class PrepareProfileTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomePrepare{next(self._ids)}',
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
        # Startup already queued one preparation; start from a clean slate.
        CapturedWorker.jobs = []
        self.window._preparing = False
        self.window._prepare_again = False
        self.window.reload_snapshots = lambda: None
        self.window._schedule_retention = lambda: None

    def _restore_worker(self):
        window_module.Worker = self.original_worker

    def test_a_second_preparation_waits_for_the_first(self):
        self.window._prepare_profile()
        self.assertEqual(len(CapturedWorker.jobs), 1)
        self.window._prepare_profile()
        self.assertEqual(len(CapturedWorker.jobs), 1,
                         'two preparations ran over the same mount')
        self.assertTrue(self.window._prepare_again)

    def test_the_queued_preparation_runs_when_the_first_finishes(self):
        self.window._prepare_profile()
        self.window._prepare_profile()
        _fn, done = CapturedWorker.jobs[0]
        done((True, None), None)
        self.assertEqual(len(CapturedWorker.jobs), 2,
                         'the queued preparation was dropped')
        self.assertFalse(self.window._prepare_again)

    def test_a_finished_preparation_allows_the_next_one(self):
        self.window._prepare_profile()
        _fn, done = CapturedWorker.jobs[0]
        done((True, None), None)
        self.assertFalse(self.window._preparing)
        CapturedWorker.jobs = []
        self.window._prepare_profile()
        self.assertEqual(len(CapturedWorker.jobs), 1)

    def test_the_mount_attribute_is_guarded_by_a_lock(self):
        backend = self.app.backend
        self.assertIsInstance(backend._mount_lock,
                              type(threading.RLock()))
        held = []

        def watcher():
            held.append(backend._mount_lock.acquire(timeout=0.3))
            if held[-1]:
                backend._mount_lock.release()

        with backend._mount_lock:
            thread = threading.Thread(target=watcher)
            thread.start()
            thread.join(2)
        self.assertEqual(held, [False],
                         'another thread entered while the mount was busy')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PREPARE_PROFILE_TESTS_PASSED')
    else:
        raise SystemExit(1)
