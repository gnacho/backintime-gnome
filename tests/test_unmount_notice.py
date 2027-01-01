"""A destination left mounted is said out loud (#213).

``last_unmount_error`` is documented as "why the mount is still there"
and written in three places: the release timeout, the release failure,
and the setups. It was read **nowhere** outside the tests::

    $ grep -rn 'last_unmount_error' bitgnome/ | grep -v backend.py
    (nothing)

So a destination that stayed mounted was recorded and then kept to
itself. For the user that is an encrypted folder still mounted with
nothing on screen saying so: the next run mounts on top, and on a
removable disk it is an eject that will not go through.

It is shown where there is still a window to show it on, which rules out
the two closing paths (``_close_now`` and ``_on_close_request`` have no
screen left, and keep logging):

- switching profile, which unmounts the one being left behind
- the end of a guided encrypted setup, which mounts to check and lets go

Handed out once and cleared, because both screens are reached more than
once and a mount that was already announced must not be announced again.
"""
import itertools
import sys
import unittest
from pathlib import Path
from unittest import mock

import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, Gio      # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend
from bitgnome.prefs import PreferencesWindow
from bitgnome.window import MainWindow
from bitgnome import ui as _ui

from helpers import TestApp, isolated_home, pump_until, widget_texts

REASON = 'El destino sigue montado en /mnt/copias'


class TakeTests(unittest.TestCase):
    """The backend hands the reason out once."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()

    def take(self):
        method = getattr(self.backend, 'take_unmount_error', None)
        if method is None:
            raise AssertionError(
                'there is no Backend.take_unmount_error(): '
                'last_unmount_error is written in three places and read '
                'nowhere outside the tests, so a destination left mounted '
                'is never shown to anybody')
        return method()

    def test_nothing_to_say_when_everything_let_go(self):
        self.assertIsNone(self.take())

    def test_the_reason_is_handed_out(self):
        self.backend.last_unmount_error = REASON
        self.assertEqual(self.take(), REASON)

    def test_it_is_only_handed_out_once(self):
        """Both screens are reached again and again."""
        self.backend.last_unmount_error = REASON
        self.take()
        self.assertIsNone(
            self.take(),
            'the same mount would be announced every time the screen is '
            'reached, long after it was dealt with')

    def test_taking_it_clears_the_field(self):
        self.backend.last_unmount_error = REASON
        self.take()
        self.assertIsNone(self.backend.last_unmount_error)


class WindowNoticeTests(unittest.TestCase):
    """Switching profile says what was left behind."""

    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeUnmountNotice{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)
        self.toasts = []
        patch = mock.patch.object(
            type(self.window), 'toast',
            lambda _self, message, *a, **k: self.toasts.append(message))
        patch.start()
        self.addCleanup(patch.stop)

    def prepare_with(self, error):
        """Run a profile preparation whose unmount left something behind."""
        def release(*_args, **_kwargs):
            self.window.backend.last_unmount_error = error
            return True

        with mock.patch.object(Backend, 'release_mount', release), \
             mock.patch.object(Backend, 'ensure_mounted',
                               lambda *a, **k: (True, None)), \
             mock.patch.object(Backend, 'password_available',
                               lambda *a, **k: True):
            self.window._prepare_profile()
            pump_until(lambda: not self.window._preparing, limit=10)

    def said(self):
        return ' '.join(self.toasts)

    def test_the_mount_that_stayed_is_announced(self):
        self.prepare_with(REASON)
        self.assertIn(
            'sigue montado', self.said(),
            'the previous destination stayed mounted and the window said '
            'nothing at all')

    def test_the_reason_is_part_of_what_is_said(self):
        self.prepare_with(REASON)
        self.assertIn('/mnt/copias', self.said())

    def test_a_clean_switch_says_nothing(self):
        self.prepare_with(None)
        self.assertEqual(
            [t for t in self.toasts if 'montado' in t], [],
            'an ordinary profile switch was interrupted with a warning')

    def test_it_is_not_repeated_on_the_next_switch(self):
        self.prepare_with(REASON)
        self.toasts.clear()
        self.prepare_with(None)
        self.assertEqual(self.toasts, [])


class PrefsNoticeTests(unittest.TestCase):
    """The guided setup says it too, where it ends."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)
        self.toasts = []
        patch = mock.patch.object(
            type(self.window), '_profile_toast',
            lambda _self, text: self.toasts.append(text))
        patch.start()
        self.addCleanup(patch.stop)

    def applied(self, error):
        self.window.backend.last_unmount_error = error
        self.window._encryption_applied(str(Path(self.home.name, 'destino')))

    def test_a_setup_that_could_not_let_go_says_so(self):
        self.applied(REASON)
        self.assertIn(
            'sigue montado', ' '.join(self.toasts),
            'the setup left the destination mounted and the only trace '
            'was a log line')

    def test_it_still_says_the_encryption_worked(self):
        """The setup did work: this is a warning, not a failure."""
        self.applied(REASON)
        said = ' '.join(self.toasts).lower()
        self.assertIn('cifrado', said)

    def test_a_setup_that_let_go_says_nothing(self):
        self.applied(None)
        self.assertEqual(self.toasts, [])

    def test_the_destination_is_still_written_to_the_field(self):
        """The notice must not get in the way of what the dialog did."""
        self.applied(REASON)
        self.assertIn(
            'destino', ' '.join(widget_texts(self.window)),
            'the destination the setup prepared never reached the screen')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('UNMOUNT_NOTICE_TESTS_PASSED')
    else:
        raise SystemExit(1)
