"""The wizard's first backup must not ask the destination anything on the
UI thread.

`list_snapshots()` goes through `list_snapshots_strict`, which enters
`with self.mounted()` - it can bring up an sshfs or gocryptfs mount - and
then scans the destination. The window has always asked it through a
`Worker` for that reason (`window.py:883`). The wizard asked it twice on
the UI thread: once before starting the backup, to record what was there,
and once in `_done`, to see what is there now.

Measured with a `list_snapshots` standing in for a destination that takes
600 ms to mount: one call on the main thread each time, holding the thread
for the whole of it, 601 ms and 600 ms. The first one is the worse of the
two, because `GLib.timeout_add(400, self._tick)` is installed *after* it,
so the window froze with a still progress bar on the step that starts a
user's first backup - against a destination this very wizard configured
seconds earlier, which is the slowest that mount will ever be.

The checks assert which thread the call arrives on, not how long it took.
A timing check passes on a fast local destination, and a fast local
destination is every machine the suite runs on.
"""
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import GLib  # noqa: E402

from bitgnome.wizard import FirstRunWizard  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class FakeSid:
    """`newest_snapshot_path` asks for `.path()` and swallows anything that
    raises, so a plain string reads as "no snapshots" and the check would
    pass for the wrong reason.
    """

    def __init__(self, path):
        self._path = path

    def path(self):
        return self._path


def pump_until(predicate, limit=5):
    context = GLib.MainContext.default()
    deadline = time.monotonic() + limit
    while not predicate() and time.monotonic() < deadline:
        context.iteration(False)
        time.sleep(0.01)
    return predicate()


class WizardFirstBackupTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.wizard = FirstRunWizard(self.app)
        self.addCleanup(self.wizard.destroy)

        source = Path(self.home.name) / 'datos'
        source.mkdir()
        self.wizard.folders = {str(source)}
        destination = Path(self.home.name) / 'destino'
        destination.mkdir()
        self.wizard.destination = str(destination)

        self.main_thread = threading.get_ident()
        self.listed_on = []
        self.snapshotted_on = []

        def list_snapshots():
            self.listed_on.append(threading.get_ident())
            return []

        def take_snapshot(*args, **kwargs):
            self.snapshotted_on.append(threading.get_ident())
            return None

        self.app.backend.list_snapshots = list_snapshots
        self.app.backend.take_snapshot = take_snapshot
        self.app.backend.busy_backup = False

    def _start(self):
        self.wizard.step = 5
        self.wizard._render()

    def test_starting_the_first_backup_does_not_list_on_the_ui_thread(self):
        self._start()
        self.assertTrue(pump_until(lambda: bool(self.listed_on)),
                        'the wizard never asked what was there')
        off_thread = [i for i in self.listed_on if i != self.main_thread]
        self.assertEqual(
            len(off_thread), len(self.listed_on),
            'the wizard mounts and scans the destination on the UI thread, '
            'before it even installs the progress pulse')

    def test_the_backup_itself_still_runs_off_the_ui_thread(self):
        """The guard above would also pass if nothing ran at all."""
        self._start()
        self.assertTrue(pump_until(lambda: bool(self.snapshotted_on)),
                        'the wizard never started the backup')
        self.assertNotIn(self.main_thread, self.snapshotted_on)

    def test_what_was_there_before_reaches_the_end(self):
        """Moving the question must not lose its answer: `_done` compares
        `_newest_before` against what is there now to decide whether a
        snapshot was created.
        """
        self.app.backend.list_snapshots = lambda: [FakeSid('/snapshots/older')]
        self._start()
        self.assertTrue(pump_until(lambda: self.wizard._newest_before
                                   is not None or not self.wizard._running))
        self.assertEqual(
            self.wizard._newest_before, '/snapshots/older',
            'the worker never recorded what the newest snapshot was')

    def test_finishing_does_not_list_on_the_ui_thread(self):
        """`_done` is the worker's callback, so it runs on the UI thread,
        and it used to ask the same expensive question all over again.
        """
        self._start()
        self.assertTrue(pump_until(lambda: bool(self.snapshotted_on)))
        self.listed_on.clear()
        self.wizard._done(None, None)
        self.assertEqual(
            [i for i in self.listed_on if i == self.main_thread], [],
            'finishing mounts and scans the destination on the UI thread')

    def test_a_backup_that_raises_still_answers_what_is_there(self):
        """Whether a snapshot was left behind anyway is exactly the question
        a failed backup needs answered, so the second listing cannot hang off
        the success path.
        """
        def exploding(*args, **kwargs):
            raise RuntimeError('rsync died')

        self.app.backend.take_snapshot = exploding
        self.app.backend.list_snapshots = lambda: [FakeSid('/snapshots/left')]
        self._start()
        self.assertTrue(pump_until(
            lambda: [s.path() for s in self.wizard._fresh_after]
            == ['/snapshots/left']),
            'a backup that raised left the wizard with no idea what is in '
            'the destination')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('WIZARD_FIRST_BACKUP_TESTS_PASSED')
    else:
        raise SystemExit(1)
