"""An empty delta walk must not repaint the folder (#377).

Opening a folder inside a snapshot painted it twice. The first paint runs
with no badges, because `_deltas()` returns empty sets on a cache miss,
and the worker's callback then repainted everything to draw whatever the
walk found. When the walk found nothing - the normal answer for a folder
the user has not touched since the backup - the second paint rebuilt
every row, up to MAX_RENDERED_ENTRIES of them, to produce exactly the
same pixels.

Measured on a real folder of 2500 entries under a snapshot, timing until
the main loop comes back:

    vista grid   1) entrar  98 ms  2) deltas  116 ms   2 repintados
    vista lista  1) entrar 173 ms  2) deltas  137 ms   2 repintados

The walk itself is not the problem and is not touched here: it runs in a
worker and does not block, which was the fix for #80. Only the repaint
its result triggers is.

What this file does not allow is the lazy version of the fix: never
repainting. A walk that found changes has to repaint, because the badges
say something about the user's data and can drive a restore (#92), and a
cap on repaints that also drops real badges would be worse than the cost
it saves.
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


class DeltaRepaintTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeRepaint{next(self._ids)}',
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
        self.repaints = []
        self.window.render_files = lambda: self.repaints.append(1)
        self.window.chrono = [FakeSid('20260101-000000'),
                              FakeSid('20260202-000000')]
        self.window.index = 0
        self.window.rel = 'Documentos'

    def _restore_worker(self):
        self.window._delta_cache = {}
        self.window._delta_pending = set()
        window_module.Worker = self.original_worker

    def _walk(self):
        """Start a delta walk and hand back its callback."""
        self.window._schedule_deltas([{'name': 'uno'}])
        self.assertEqual(len(CapturedWorker.jobs), 1,
                         'no delta walk was scheduled, so this test is not '
                         'exercising anything')
        return CapturedWorker.jobs[0][1]

    def test_an_empty_walk_does_not_repaint(self):
        done = self._walk()
        done((set(), set()), None)
        self.assertEqual(
            self.repaints, [],
            'the folder was repainted to draw no badges at all, which is '
            'up to MAX_RENDERED_ENTRIES rows rebuilt for identical pixels')

    def test_an_empty_walk_is_still_cached(self):
        """Skipping the paint must not make it recompute forever."""
        key = self.window._delta_key()
        done = self._walk()
        done((set(), set()), None)
        self.assertIn(
            key, self.window._delta_cache,
            'the empty answer was not cached, so every navigation back '
            'into this folder starts the walk again')
        self.assertEqual(self.window._delta_cache[key], (set(), set()))

    def test_a_walk_that_found_changes_repaints(self):
        done = self._walk()
        done(({'cambiado.txt'}, set()), None)
        self.assertEqual(
            self.repaints, [1],
            'a changed-afterwards badge was found and never drawn; those '
            'badges can drive a restore decision (#92)')

    def test_a_walk_that_found_deletions_repaints(self):
        """`gone` alone is the half that an `if changed:` check would miss."""
        done = self._walk()
        done((set(), {'borrado.txt'}), None)
        self.assertEqual(
            self.repaints, [1],
            'a deleted-afterwards badge was found and never drawn')

    def test_a_stale_walk_still_repaints_nothing(self):
        """The token check comes first and is not weakened by any of this."""
        done = self._walk()
        self.window._delta_token += 1        # what reload_snapshots does
        done(({'cambiado.txt'}, {'borrado.txt'}), None)
        self.assertEqual(self.repaints, [],
                         'a stale walk repainted the folder it no longer '
                         'describes')
        self.assertEqual(self.window._delta_cache, {},
                         'a stale walk reached the cache')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DELTA_REPAINT_TESTS_PASSED')
    else:
        raise SystemExit(1)
