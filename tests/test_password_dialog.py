"""Cancelling the password dialog must not lock the profile for the session.

_ask_password() returned early whenever _password_dialog was set, and that
attribute was only cleared when a password was accepted. Cancel just closed
the window, so after one cancel every later _prepare_profile() returned in
silence: no dialog, no toast and no snapshots until the app was restarted.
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

from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class PasswordDialogTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomePassword{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)

    def tearDown(self):
        dialog = self.window._password_dialog
        if dialog is not None:
            dialog.destroy()
        self.window.destroy()

    def test_asking_twice_reuses_the_visible_dialog(self):
        self.window._ask_password()
        first = self.window._password_dialog
        self.assertIsNotNone(first)
        self.window._ask_password()
        self.assertIs(self.window._password_dialog, first)

    def test_cancelling_clears_the_reference(self):
        self.window._ask_password()
        dialog = self.window._password_dialog
        dialog.close()
        self.assertIsNone(self.window._password_dialog)

    def test_the_password_can_be_asked_again_after_a_cancel(self):
        self.window._ask_password()
        self.window._password_dialog.close()
        self.window._ask_password()
        self.assertIsNotNone(self.window._password_dialog,
                             'the profile stayed locked after one cancel')
        self.assertTrue(self.window._password_dialog.get_visible())

    def test_accepting_does_not_fire_the_dismiss_callback(self):
        dismissed = []
        self.window._ask_password()
        dialog = self.window._password_dialog
        dialog.on_dismiss = lambda: dismissed.append(True)
        dialog.entry.set_text('secret')
        dialog._accept()
        self.assertEqual(dismissed, [])


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PASSWORD_DIALOG_TESTS_PASSED')
    else:
        raise SystemExit(1)
