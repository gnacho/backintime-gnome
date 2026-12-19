"""Turning on encryption must not freeze the window.

The settings dialog called backend.setup_local_gocryptfs() straight from
the 'clicked' handler, so the GTK main loop performed a MountManager
creation and mount, an fsync on the destination, a password lookup that can
fall through to getpass with a 300 s alarm, `gocryptfs -init`, the gocryptfs
mount and the unmount in the finally. The wizard already did the same work
in a Worker (wizard.py:445), so the freeze was local to this dialog.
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
from gi.repository import Adw  # noqa: E402

from bitgnome.backend import Backend  # noqa: E402
from bitgnome.encryption import EncryptionSetupDialog  # noqa: E402

from helpers import isolated_home, pump_until  # noqa: E402


class Parent(Adw.Window):
    """A real window, because transient_for demands one."""

    def __init__(self, backend):
        super().__init__()
        self.backend = backend


class EncryptionAsyncTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        self.parent = Parent(self.backend)
        self.dialog = EncryptionSetupDialog(self.parent)
        self.dialog.destination = str(Path(self.home.name) / 'cifrado')
        self.dialog.password_entry.set_text('secreto')
        self.dialog.password_confirm.set_text('secreto')
        self.released = threading.Event()
        self.addCleanup(self.released.set)

    def tearDown(self):
        self.dialog.destroy()
        self.parent.destroy()

    def pump(self, predicate, limit=5):
        """Run the GTK loop until the worker's callback has landed."""
        return pump_until(predicate, limit)

    def slow_setup(self, error=None):
        calls = []

        def setup(destination, password, **kwargs):
            calls.append((destination, threading.current_thread()))
            self.released.wait(10)
            if error is not None:
                raise error
            return None

        self.backend.setup_local_gocryptfs = setup
        return calls

    def test_the_setup_does_not_run_on_the_main_loop(self):
        calls = self.slow_setup()
        start = time.monotonic()
        self.dialog._apply()
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 2, 'the setup blocked the main loop')
        self.assertTrue(self.pump(lambda: bool(calls)))
        self.assertIsNot(calls[0][1], threading.main_thread())
        self.released.set()

    def test_the_button_is_blocked_while_it_works(self):
        calls = self.slow_setup()
        self.dialog._apply()
        self.assertTrue(self.pump(lambda: bool(calls)))
        self.assertFalse(self.dialog.apply_button.get_sensitive())
        # A second click must not start a second gocryptfs -init.
        self.dialog._apply()
        self.released.set()
        self.assertTrue(self.pump(lambda: not self.dialog._working))
        self.assertEqual(len(calls), 1)

    def test_a_failure_is_shown_and_the_dialog_stays_open(self):
        self.slow_setup(error=RuntimeError('el destino no tiene permisos'))
        self.dialog._apply()
        self.released.set()
        self.assertTrue(self.pump(
            lambda: 'permisos' in self.dialog.error_label.get_text()))
        self.assertTrue(self.dialog.apply_button.get_sensitive())

    def test_a_successful_setup_reports_the_destination(self):
        done = []
        self.dialog.on_done = done.append
        self.slow_setup()
        self.dialog._apply()
        self.released.set()
        self.assertTrue(self.pump(lambda: bool(done)))
        self.assertEqual(done, [self.dialog.destination])

    def test_a_wrong_confirmation_never_reaches_the_worker(self):
        calls = self.slow_setup()
        self.dialog.password_confirm.set_text('otra')
        self.dialog._apply()
        self.assertEqual(calls, [])
        self.assertIn('no coinciden', self.dialog.error_label.get_text())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ENCRYPTION_ASYNC_TESTS_PASSED')
    else:
        raise SystemExit(1)
