"""The encrypted setup must not be started twice from the wizard.

In the encrypted branch _apply() starts a Worker and returns True, and _go()
then returns without advancing, so the summary screen stays up with its
button enabled. _applied was only set after success and there was no
reentrancy flag, so a second click passed every validation again and
started a second worker: two threads calling setSnapshotsMode/setPassword/
save(), two MountManager.mount() and two unmounts on the same path.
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

from helpers import TestApp, find_widget_by_label, isolated_home  # noqa: E402


def pump_until(predicate, limit=5):
    """Turn the GTK loop until the worker's callback has landed."""
    context = GLib.MainContext.default()
    deadline = time.monotonic() + limit
    while not predicate() and time.monotonic() < deadline:
        context.iteration(False)
        time.sleep(0.01)
    return predicate()


class WizardDoubleApplyTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.wizard = FirstRunWizard(self.app)
        self.addCleanup(self.wizard.destroy)
        # The destination step builds the password fields; the summary step
        # builds the button that used to stay clickable.
        self.wizard.step = 3
        self.wizard._render()
        find_widget_by_label(self.wizard.card, 'Cifrar la copia').set_active(
            True)
        # A real folder that does not contain the destination: '/tmp' did,
        # because the isolated home lives there, and the wizard now refuses
        # a destination inside a folder it is about to back up.
        source = Path(self.home.name) / 'datos'
        source.mkdir()
        self.wizard.folders = {str(source)}
        self.wizard.destination = str(Path(self.home.name) / 'cifrado')
        self.wizard.password_entry.set_text('secreto')
        self.wizard.password_confirm.set_text('secreto')
        self.wizard.step = 4
        self.wizard._render()
        self.assertTrue(self.wizard.encrypt)
        self.released = threading.Event()
        self.addCleanup(self.released.set)
        self.calls = []

        def setup(destination, password, **options):
            self.calls.append(destination)
            self.released.wait(10)

        self.app.backend.setup_local_gocryptfs = setup

    def test_a_second_click_does_not_start_a_second_setup(self):
        self.assertTrue(self.wizard._apply())
        self.assertTrue(pump_until(lambda: bool(self.calls)))
        self.assertFalse(self.wizard._apply(),
                         'the second click started another setup')
        self.released.set()
        self.assertTrue(pump_until(lambda: not self.wizard._applying))
        self.assertEqual(len(self.calls), 1)

    def test_the_button_says_no_while_it_works(self):
        self.wizard._apply()
        self.assertTrue(pump_until(lambda: bool(self.calls)))
        self.assertFalse(self.wizard.next_button.get_sensitive())

    def test_a_failure_lets_the_user_try_again(self):
        self.released.set()

        def failing(destination, password, **options):
            self.calls.append(destination)
            raise RuntimeError('gocryptfs no está instalado')

        self.app.backend.setup_local_gocryptfs = failing
        self.wizard._apply()
        self.assertTrue(pump_until(lambda: not self.wizard._applying))
        self.assertTrue(self.wizard.next_button.get_sensitive())
        self.wizard._apply()
        self.assertTrue(pump_until(lambda: len(self.calls) == 2))
        self.assertEqual(len(self.calls), 2)

    def test_an_applied_wizard_does_not_apply_again(self):
        self.wizard._applied = True
        self.assertFalse(self.wizard._apply())
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('WIZARD_DOUBLE_APPLY_TESTS_PASSED')
    else:
        raise SystemExit(1)
