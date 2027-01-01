"""A restore has to show what it is doing and let the user stop it.

Taking a snapshot had a dialog with the current rsync line, a stop button
with a SIGTERM/SIGKILL escalation and a "keep going in the background".
Restoring had a toast saying "Restauración iniciada…" and nothing else, on
the one operation that *writes over the user's own files*: once started, the
only way out was closing the window and choosing "stop and quit", which
SIGKILLs rsync after six seconds and leaves the data half restored.

Two measurements behind the fix, both asserted below:

- the core accepts ``callback=`` in ``Snapshots.restore()`` and calls it
  with every rsync line, but ``backend.restore()`` never passed it, so the
  progress was not even collected;
- ``rsyncPrefix()`` adds ``--info=progress2``, and the core parses those
  lines into ``worker<N>.progress``, so a real percentage exists on disk.
"""
import itertools
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import backend as backend_module  # noqa: E402
from bitgnome import window as window_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home, pump_until  # noqa: E402


def progress_of(backend):
    """backend.rsync_progress(), or a sentence saying there is none."""
    reader = getattr(backend, 'rsync_progress', None)
    if reader is None:
        raise AssertionError(
            'there is no backend.rsync_progress(): a restore cannot show '
            'a percentage even though the core writes one')
    return reader()


def clear_progress(backend):
    clearer = getattr(backend, 'clear_rsync_progress', None)
    if clearer is None:
        raise AssertionError(
            'there is no backend.clear_rsync_progress(): the first poll '
            'of a restore shows the percentage of the previous one')
    return clearer()


class ProgressFileTests(unittest.TestCase):
    """What the core leaves on disk, read back."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        self.path = Path(self.backend.cfg.takeSnapshotProgressFile())
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, text):
        self.path.write_text(text, encoding='utf-8')

    def test_nothing_to_report_before_rsync_writes_anything(self):
        if self.path.exists():
            self.path.unlink()
        self.assertIsNone(progress_of(self.backend))

    def test_an_empty_file_is_not_zero_percent(self):
        # The core empties the file instead of removing it (see #2260 of
        # Back In Time), and a restore stuck at 0% is a worse answer than
        # no number at all.
        self.write('')
        self.assertIsNone(progress_of(self.backend))

    def test_the_percentage_is_read_back(self):
        self.write(json.dumps({'status': 50, 'sent': '1.2M', 'percent': 42,
                               'speed': '3.4MB/s', 'eta': '0:00:12'}))
        reported = progress_of(self.backend)
        self.assertEqual(reported['percent'], 42)
        self.assertEqual(reported['speed'], '3.4MB/s')
        self.assertEqual(reported['eta'], '0:00:12')

    def test_another_format_is_not_guessed_at(self):
        """1.6.x stores the same thing another way.

        A number read out of the wrong format would be shown as if it were
        true, and this frontend supports both cores.
        """
        self.write('[main]\npercent = 42\n')
        self.assertIsNone(progress_of(self.backend))

    def test_a_percentage_that_is_not_one_is_refused(self):
        for value in ('"42"', '420', '-1', 'null'):
            self.write('{"percent": %s}' % value)
            self.assertIsNone(progress_of(self.backend),
                              f'percent={value} was taken as a percentage')

    def test_clearing_it_forgets_the_previous_restore(self):
        self.write(json.dumps({'percent': 87}))
        self.assertEqual(progress_of(self.backend)['percent'], 87)
        clear_progress(self.backend)
        self.assertIsNone(progress_of(self.backend),
                          'the next restore would start at 87%')


class CallbackTests(unittest.TestCase):
    """The core's own progress channel has to be plugged in."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()

    def test_restore_hands_the_callback_to_the_core(self):
        seen = {}

        class FakeSnapshots:
            def __init__(self, cfg):
                # The core's plugin manager reads .config off whatever
                # Snapshots instance it is handed while mounting.
                self.config = cfg

            def restore(self, *args, **kwargs):
                seen['args'] = args
                seen['kwargs'] = kwargs
                reporter = kwargs.get('callback')
                if reporter is not None:
                    reporter('importante.txt')

        said = []
        with mock.patch.object(backend_module.snapshots, 'Snapshots',
                               FakeSnapshots):
            try:
                self.backend.restore('20260101-000000-000', '/etc/hosts',
                                     callback=said.append)
            except TypeError as exc:
                raise AssertionError(
                    'backend.restore() does not take a callback, so a '
                    f'restore cannot report anything: {exc}') from None

        self.assertIn('kwargs', seen, 'the core was never asked to restore')
        self.assertIsNotNone(
            seen['kwargs'].get('callback'),
            'backend.restore() dropped the callback, so the core reports '
            'every rsync line to nobody')
        # Measured through what arrives rather than by identity: the lines
        # also go into the restore's own log now (#448), so restore()
        # wraps the callback instead of handing it over untouched.
        self.assertEqual(
            ['importante.txt'], said,
            'the lines the core reported never reached the caller')

    def test_the_core_still_takes_a_callback(self):
        """The premise, measured against the installed core."""
        import inspect

        parameters = inspect.signature(
            backend_module.snapshots.Snapshots.restore).parameters
        self.assertIn('callback', parameters,
                      'the core no longer reports restore progress')


class RestoreDialogTests(unittest.TestCase):
    """Driven through the window, with the timers and the worker captured."""

    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeRestore{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)

        self.timers = FakeTimers()
        self.signals = []
        self.toasts = []
        self.captured = {}

        def stop_restore(sig=None):
            self.signals.append(sig)
            return []            # no pid: forces the retry path

        # Installed whether or not the attribute exists yet, so a missing
        # stop is reported by the assertions and not by an AttributeError.
        self.window.backend.stop_restore = stop_restore
        self.window.backend.stop_snapshot = stop_restore
        self.window.toast = lambda *args, **kw: self.toasts.append(args[0])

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
        self.addCleanup(lambda: [patch.stop() for patch in self.patches])

    def start(self):
        self.window._on_restore_confirmed(
            '20260101-000000-000', '/etc/hosts', '', False, True, False)
        self.assertIsNotNone(self.captured.get('done'),
                             'the restore worker was never started')
        dialog = getattr(self.window, '_restore_dialog', None)
        self.assertIsNotNone(
            dialog,
            'the restore showed no progress dialog: there is no stage, no '
            'percentage and no way to stop it')
        return dialog

    def test_the_restore_shows_a_stage_and_a_way_to_stop(self):
        dialog = self.start()
        self.assertTrue(dialog.stop_btn.get_sensitive())
        self.assertTrue(dialog.background_btn.get_sensitive())

    def test_it_says_what_stopping_leaves_behind_before_it_is_pressed(self):
        dialog = self.start()
        self.assertIsNotNone(
            getattr(dialog, 'note', None),
            'nothing warns that a stopped restore keeps the files it '
            'already wrote')

    def test_stopping_signals_rsync_and_arms_the_escalation(self):
        dialog = self.start()
        before = set(self.timers.pending)
        dialog.stop_btn.emit('clicked')
        armed = [s for s in self.timers.pending if s not in before]
        self.assertEqual(self.signals, [None],
                         'stopping did not signal the rsync of the restore')
        # Two: a SIGTERM retry, because the fake reports no pid, and the
        # SIGKILL escalation six seconds later.
        self.assertEqual(len(armed), 2,
                         'the stop armed no retry and no escalation')
        self.assertFalse(dialog.stop_btn.get_sensitive())

    def test_finishing_cancels_every_timer_of_that_restore(self):
        dialog = self.start()
        dialog.stop_btn.emit('clicked')
        armed = list(self.timers.pending)
        self.captured['done'](None, None)
        for source in armed:
            self.assertIn(source, self.timers.removed,
                          'a timer of this restore outlived it and can '
                          'reach the next rsync')

    def test_a_stopped_restore_does_not_claim_to_have_restored(self):
        dialog = self.start()
        dialog.stop_btn.emit('clicked')
        self.captured['done'](None, None)
        self.assertTrue(self.toasts, 'nothing was said at the end')
        said = self.toasts[-1].lower()
        self.assertNotEqual(said, 'restaurado')
        self.assertIn('detenida', said)

    def test_a_finished_restore_still_reports_success(self):
        self.start()
        self.captured['done'](None, None)
        self.assertEqual(self.toasts[-1], 'Restaurado')

    def test_a_failure_is_still_reported(self):
        self.start()
        self.captured['done'](None, RuntimeError('se rompió'))
        self.assertIn('se rompió', self.toasts[-1])

    def test_an_rsync_line_reaches_the_dialog(self):
        # The core calls the callback from the worker thread, so it has to
        # marshal to the GTK loop: the text only lands while it turns.
        dialog = self.start()
        report = self.report_of(dialog)
        report('documentos/informe.odt')
        self.assertTrue(
            pump_until(lambda: 'informe.odt' in dialog.stage.get_text()),
            f'the stage still says {dialog.stage.get_text()!r}')

    def test_the_rsync_command_line_is_not_shown_as_progress(self):
        dialog = self.start()
        report = self.report_of(dialog)
        before = dialog.stage.get_text()
        report('rsync --recursive --times --info=progress2 /very/long/…')
        pump_until(lambda: False, limit=0.2)
        self.assertEqual(dialog.stage.get_text(), before,
                         'the whole rsync command line was shown as the '
                         'current file')

    def test_the_percentage_reaches_the_bar(self):
        dialog = self.start()
        self.window.backend.rsync_progress = lambda: {
            'percent': 42, 'speed': '3.4MB/s', 'eta': '0:00:12', 'sent': ''}
        for source, callback in list(self.timers.pending.items()):
            callback()
            del source
        self.assertTrue(dialog.bar.get_visible(),
                        'the progress bar never appeared')
        self.assertAlmostEqual(dialog.bar.get_fraction(), 0.42, places=2)

    def report_of(self, _dialog):
        """The callback the window handed to backend.restore().

        It is a closure, so it is recovered by running the worker function
        with a backend.restore() that only records its arguments.
        """
        seen = {}

        def fake_restore(*_args, **kwargs):
            seen['callback'] = kwargs.get('callback')

        self.window.backend.restore = fake_restore
        self.captured['fn']()
        self.assertIsNotNone(
            seen.get('callback'),
            'the restore was started without a progress callback')
        return seen['callback']


class FakeTimers:
    """Record armed timers instead of running them on the main loop."""

    def __init__(self):
        self.pending = {}
        self.removed = []
        self._ids = itertools.count(2000)

    def add(self, _interval, callback, *_a, **_kw):
        source = next(self._ids)
        self.pending[source] = callback
        return source

    def add_seconds(self, _interval, callback, *_a, **_kw):
        return self.add(_interval, callback)

    def remove(self, source):
        self.removed.append(source)
        self.pending.pop(source, None)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RESTORE_PROGRESS_TESTS_PASSED')
    else:
        raise SystemExit(1)
