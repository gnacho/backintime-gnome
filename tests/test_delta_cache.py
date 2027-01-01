"""The delta badges must describe the folder they were asked about.

_compute_deltas() ran in a worker and read self._current_sid(), self.rel and
self._newer_sid() from there. Navigating elsewhere or moving the timeline
while a folder was being scanned made the worker compare folder A against
the "newer" directory of folder B, and it then wrote the result into
self._delta_cache under the key of whatever folder was current when the walk
ended, so the token check in done() came too late. False "changed
afterwards" and "deleted afterwards" badges are information about the user's
data, not decoration: they can drive a restore decision.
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


class FakeSid:
    def __init__(self, name):
        self.name = name

    def path(self, *_args, **_kwargs):
        return f'/destino/{self.name}/backup'


class CapturedWorker:
    jobs = []

    def __init__(self, fn, done):
        CapturedWorker.jobs.append((fn, done))


class DeltaCacheTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeDeltas{next(self._ids)}',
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
        self.window.render_files = lambda: None
        self.older = FakeSid('20260101-000000')
        self.newer = FakeSid('20260202-000000')
        self.window.chrono = [self.older, self.newer]
        self.window.index = 0
        self.window.rel = 'Documentos'
        self.seen = []
        self.window._sid_path = self._record

    def _record(self, sid, rel):
        self.seen.append((getattr(sid, 'name', sid), rel))
        return '/no/existe'     # scandir fails, the walk returns empty

    def _restore_worker(self):
        self.window._delta_cache = {}
        self.window._delta_pending = set()
        window_module.Worker = self.original_worker

    def test_the_walk_describes_the_folder_it_was_started_for(self):
        self.window._schedule_deltas([{'name': 'uno'}])
        fn, _done = CapturedWorker.jobs[0]
        # The user keeps moving while the folder is being scanned.
        self.window.index = 1
        self.window.rel = 'Imagenes'
        fn()
        self.assertEqual(self.seen[0], ('20260101-000000', 'Documentos'),
                         'the worker walked the folder the user moved to')

    def test_the_result_is_cached_under_the_key_it_was_asked_for(self):
        key = self.window._delta_key()
        self.window._schedule_deltas([{'name': 'uno'}])
        _fn, done = CapturedWorker.jobs[0]
        done(({'cambiado'}, {'borrado'}), None)
        self.assertEqual(self.window._delta_cache.get(key),
                         ({'cambiado'}, {'borrado'}))

    def test_a_timeline_move_discards_the_answer(self):
        self.window._schedule_deltas([{'name': 'uno'}])
        _fn, done = CapturedWorker.jobs[0]
        self.window._delta_token += 1    # what reload_snapshots does
        done(({'cambiado'}, set()), None)
        self.assertEqual(self.window._delta_cache, {},
                         'a stale walk still reached the cache')

    def test_the_walk_takes_its_subject_as_arguments(self):
        self.assertEqual(self.window._compute_deltas(None, None, 'Documentos'),
                         (set(), set()))
        self.assertEqual(self.window._compute_deltas(self.older, None, ''),
                         (set(), set()))

    def test_the_walk_does_not_touch_the_cache_itself(self):
        self.window._schedule_deltas([{'name': 'uno'}])
        fn, _done = CapturedWorker.jobs[0]
        fn()
        self.assertEqual(self.window._delta_cache, {},
                         'the worker wrote the cache from its own thread')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DELTA_CACHE_TESTS_PASSED')
    else:
        raise SystemExit(1)
