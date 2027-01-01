"""The stop timers of one snapshot must never reach the next one.

Pressing "stop" arms a SIGTERM retry every second and a SIGKILL escalation
six seconds later. Both used to gate on the window global
``_snap_worker_running`` and their source ids were never kept, so starting a
new copy inside those six seconds let the old escalation kill the **new**
rsync, and the user saw a backup fail without touching anything.

These tests replace the GLib timers with fakes so the callbacks can be fired
by hand, which is what the main loop would do.
"""
import itertools
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import window as window_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class FakeTimers:
    """Record armed timers instead of running them on the main loop."""

    def __init__(self):
        self.pending = {}        # id -> callback
        self.removed = []
        self._ids = itertools.count(1000)

    def add(self, _interval, callback, *_a, **_kw):
        source = next(self._ids)
        self.pending[source] = callback
        return source

    def add_seconds(self, _interval, callback, *_a, **_kw):
        return self.add(_interval, callback)

    def remove(self, source):
        self.removed.append(source)
        self.pending.pop(source, None)

    def fire(self, source):
        """Run a timer the way the main loop would, even after a removal."""
        callback = self.pending.get(source)
        if callback is None:
            return None
        return callback()


class StopTimerTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeStop{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.timers = FakeTimers()
        self.signals = []

        def stop_snapshot(sig=None):
            self.signals.append(sig)
            return []            # no pid: forces the retry path

        self.window.backend.stop_snapshot = stop_snapshot
        self.captured = {}

        class CapturingWorker:
            def __init__(worker, fn, done):   # noqa: N805
                self.captured['fn'] = fn
                self.captured['done'] = done

        self.patches = [
            mock.patch.object(window_module.GLib, 'timeout_add',
                              self.timers.add),
            mock.patch.object(window_module.GLib, 'timeout_add_seconds',
                              self.timers.add_seconds),
            mock.patch.object(window_module.GLib, 'source_remove',
                              self.timers.remove),
            mock.patch.object(window_module, 'Worker', CapturingWorker),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.window.destroy()

    def start_and_stop(self):
        """Start a snapshot and press stop, returning the armed timers."""
        self.window.take_snapshot()
        self.assertIsNotNone(self.captured.get('done'),
                             'the snapshot worker was never started')
        before = set(self.timers.pending)
        self.window._request_stop()
        return [s for s in self.timers.pending if s not in before]

    def test_stopping_arms_the_retry_and_the_escalation(self):
        armed = self.start_and_stop()
        # The first SIGTERM is sent straight away, then a retry is armed
        # together with the SIGKILL escalation.
        self.assertEqual(self.signals, [None])
        self.assertEqual(len(armed), 2)

    def test_finishing_cancels_every_timer_of_that_snapshot(self):
        armed = self.start_and_stop()
        self.captured['done'](None, None)
        for source in armed:
            self.assertIn(source, self.timers.removed)

    def test_a_late_escalation_does_not_kill_the_next_backup(self):
        armed = self.start_and_stop()
        self.captured['done'](None, None)
        # The user retries inside the six second window.
        self.window._snap_worker_running = True
        self.signals.clear()
        for source in armed:
            self.timers.fire(source)
        self.assertEqual(self.signals, [],
                         'a timer of the finished snapshot signalled the new one')
        self.window._snap_worker_running = False


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('STOP_TIMER_TESTS_PASSED')
    else:
        raise SystemExit(1)
