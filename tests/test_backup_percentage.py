"""The backup has to show the percentage rsync is already reporting.

#152 gave the restore a progress bar and left the backup with the one thing
it always had: ``takeSnapshotMessage()``, which carries a stage and never a
number, so the dialog said "Creating backup" for however long the copy took
while the number existed on disk the whole time.

Two measurements, both asserted below:

- ``tools.rsyncPrefix()`` adds ``--info=progress2`` to every rsync the core
  runs, backups included, and ``filterRsyncProgress()`` writes percent,
  speed and eta to ``worker<N>.progress``;
- a backup is a **single** rsync over all the included folders, one
  ``tools.Execute`` at ``snapshots.py:1500`` with the includes as
  ``--include`` patterns from ``rsyncSuffix()``. That was the open question
  in the issue: a percentage restarting once per included folder would walk
  the bar backwards. It does not restart. The restore is the one that loops
  over its paths (``snapshots.py:570``), and the app restores one selection
  at a time.

So the reader is ``rsync_progress()`` and not ``restore_progress()``: one
file, written by every rsync of the profile, and one rsync at a time.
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

from helpers import isolated_home  # noqa: E402


def read_progress(backend):
    """backend.rsync_progress(), or a sentence saying there is none."""
    reader = getattr(backend, 'rsync_progress', None)
    if reader is None:
        raise AssertionError(
            'there is no backend.rsync_progress(): the reader is still '
            'named after the restore although the progress file is written '
            'by every rsync of the profile, the backup included')
    return reader()


def clear_progress(backend):
    clearer = getattr(backend, 'clear_rsync_progress', None)
    if clearer is None:
        raise AssertionError('there is no backend.clear_rsync_progress()')
    return clearer()


class PremiseTests(unittest.TestCase):
    """What the core does, measured, because the fix rests on it."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()

    def test_every_rsync_of_the_core_reports_progress(self):
        prefix = backend_module.tools.rsyncPrefix(self.backend.cfg)
        self.assertTrue(
            any('progress2' in str(part) for part in prefix),
            'the core no longer asks rsync for progress, so neither the '
            'backup nor the restore can show a percentage: '
            f'{prefix}')

    def test_a_backup_is_a_single_rsync(self):
        """A percentage per included folder would walk the bar backwards.

        The backup passes the included folders to rsync as --include
        patterns and runs it once; it is the restore that loops. Measured
        on the source of the installed core, so it says so out loud if a
        future version splits the copy per folder.
        """
        import inspect
        snapshots = backend_module.snapshots.Snapshots
        suffix = inspect.getsource(snapshots.rsyncSuffix)
        self.assertIn('rsyncInclude(', suffix,
                      'the suffix no longer builds the include patterns')
        self.assertIn('--include', inspect.getsource(snapshots.rsyncInclude),
                      'the core no longer passes the included folders to '
                      'rsync as patterns')
        body = inspect.getsource(snapshots.takeSnapshot)
        self.assertEqual(
            body.count('tools.Execute('), 1,
            'the backup is no longer one rsync: a percentage that restarts '
            'per folder cannot be shown on a single bar')
        # And the restore is the one that loops, which is why only one
        # selection is restored at a time.
        self.assertGreaterEqual(
            inspect.getsource(snapshots.restore).count('for '), 1)


class ProgressReaderTests(unittest.TestCase):
    """The shared file, read back by the shared reader."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        self.path = Path(self.backend.cfg.takeSnapshotProgressFile())
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def test_the_reader_is_not_named_after_the_restore(self):
        self.assertIsNone(getattr(self.backend, 'restore_progress', None),
                          'two names for one reader is how the backup ended '
                          'up not using it')

    def test_the_backup_reads_the_same_file(self):
        self.path.write_text(json.dumps({'percent': 42, 'speed': '3.4MB/s',
                                         'eta': '0:00:12', 'sent': '1.2M'}),
                             encoding='utf-8')
        reported = read_progress(self.backend)
        self.assertEqual(reported['percent'], 42)

    def test_clearing_it_before_an_operation(self):
        self.path.write_text(json.dumps({'percent': 87}), encoding='utf-8')
        clear_progress(self.backend)
        self.assertIsNone(read_progress(self.backend))


class BackupDialogTests(unittest.TestCase):
    """Driven through take_snapshot(), with the timers captured."""

    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeBackupPct{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)

        self.timers = FakeTimers()
        self.captured = {}
        self.cleared = []

        class CapturingWorker:
            def __init__(worker, fn, done):   # noqa: N805
                self.captured['fn'] = fn
                self.captured['done'] = done

        real_clear = getattr(self.window.backend, 'clear_rsync_progress',
                             None)

        def clear():
            self.cleared.append(True)
            return real_clear() if real_clear else None

        self.window.backend.clear_rsync_progress = clear
        self.window.toast = lambda *a, **kw: None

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
        self.window.take_snapshot()
        dialog = getattr(self.window, '_snapshot_dialog', None)
        self.assertIsNotNone(dialog, 'the backup showed no dialog')
        return dialog

    def run_polls(self):
        for callback in list(self.timers.pending.values()):
            callback()

    def test_the_percentage_reaches_the_bar(self):
        dialog = self.start()
        self.window.backend.rsync_progress = lambda: {
            'percent': 42, 'speed': '3.4MB/s', 'eta': '0:00:12', 'sent': ''}
        self.run_polls()
        self.assertTrue(
            dialog.bar.get_visible(),
            'the backup still shows no percentage although rsync reports '
            'one')
        self.assertAlmostEqual(dialog.bar.get_fraction(), 0.42, places=2)

    def test_the_bar_says_the_percentage_and_the_eta(self):
        dialog = self.start()
        self.window.backend.rsync_progress = lambda: {
            'percent': 42, 'speed': '3.4MB/s', 'eta': '0:00:12', 'sent': ''}
        self.run_polls()
        text = dialog.bar.get_text()
        self.assertIsNotNone(
            text,
            'the bar carries no text: nothing told the user how far the '
            'copy has got')
        self.assertIn('42%', text)
        self.assertIn('0:00:12', text)

    def test_the_bar_stays_hidden_while_there_is_no_number(self):
        """An empty bar reads as a copy that is not advancing.

        Which is the normal state for the first seconds: rsync writes
        nothing until it starts transferring.
        """
        dialog = self.start()
        self.window.backend.rsync_progress = lambda: None
        self.run_polls()
        self.assertFalse(dialog.bar.get_visible())

    def test_the_stage_is_still_shown(self):
        dialog = self.start()
        self.window.backend.take_snapshot_message = lambda: (
            0, 'Creating backup')
        self.window.backend.rsync_progress = lambda: None
        self.run_polls()
        self.assertIn('Creating backup', dialog.stage.get_text())

    def test_the_previous_percentage_is_forgotten_at_the_start(self):
        self.start()
        self.assertTrue(
            self.cleared,
            'the first poll would show the percentage of the previous '
            'operation and the copy would look like it started at 87%')


class FakeTimers:
    """Record armed timers instead of running them on the main loop."""

    def __init__(self):
        self.pending = {}
        self.removed = []
        self._ids = itertools.count(3000)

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
        print('BACKUP_PERCENTAGE_TESTS_PASSED')
    else:
        raise SystemExit(1)
