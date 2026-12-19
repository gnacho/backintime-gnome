"""Menu actions and shortcuts must reach the main window, not a dialog.

Every dialog in the app is an ``Adw.Window`` of its own, so while one has
focus ``get_active_window()`` returns the dialog. ``_win()`` resolved its
target that way and then called ``getattr(win, method)(*args)`` with no
guard, so Ctrl+S, Ctrl+R, Ctrl+comma and the menu entries raised
AttributeError inside the GAction handler, where nothing catches it.

Focus is not asserted through the window manager on purpose: under Xvfb
that would be flaky. The active window is shadowed on the instance, which
is exactly what the code reads.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
from gi.repository import Adw, Gio  # noqa: E402

from helpers import isolated_home  # noqa: E402


class FakeMainWindow(Adw.Window):
    """Stands in for MainWindow: only the methods the actions call."""

    def __init__(self, app):
        super().__init__(application=app)
        self.calls = []
        self.closed = False

    def take_snapshot(self):
        self.calls.append('take_snapshot')

    def open_wizard(self):
        self.calls.append('open_wizard')

    def restore_selection(self, alternative=False):
        self.calls.append(('restore_selection', alternative))

    def close(self):
        self.closed = True


class AppActionTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        import bitgnome.window as window_module
        from bitgnome.app import BackInTimeApp
        self.window_module = window_module
        self.original_main = window_module.MainWindow
        window_module.MainWindow = FakeMainWindow
        self.addCleanup(self._restore)

        self.app = BackInTimeApp()
        # Registering the real application id twice in one process collides
        # on the session bus ("an object is already exported for the
        # interface org.gtk.Application"), so each test gets its own id.
        AppActionTests.serial += 1
        self.app.set_application_id(
            f'org.test.BitGnomeActions{AppActionTests.serial}')
        self.app.set_flags(self.app.get_flags()
                           | Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.main = FakeMainWindow(self.app)
        # A dialog of the kind the app really opens: an Adw.Window with none
        # of the main window's methods.
        self.dialog = Adw.Window(application=self.app, transient_for=self.main,
                                 modal=True)
        self.addCleanup(self.dialog.destroy)
        self.addCleanup(self.main.destroy)

    def _restore(self):
        self.window_module.MainWindow = self.original_main

    def _focus(self, window):
        """Shadow the active window, the way a focused dialog shows up."""
        self.app.get_active_window = lambda: window

    def test_an_action_reaches_the_main_window_behind_a_dialog(self):
        self._focus(self.dialog)
        self.app._win('take_snapshot')
        self.assertEqual(self.main.calls, ['take_snapshot'],
                         'the action did not reach the main window')

    def test_arguments_are_passed_through(self):
        self._focus(self.dialog)
        self.app._win('restore_selection', True)
        self.assertEqual(self.main.calls, [('restore_selection', True)])

    def test_an_action_works_without_focus(self):
        self._focus(None)
        self.app._win('open_wizard')
        self.assertEqual(self.main.calls, ['open_wizard'])

    def test_a_method_the_window_does_not_have_is_not_a_crash(self):
        self._focus(self.dialog)
        self.app._win('method_that_does_not_exist')   # must not raise

    def test_quitting_closes_the_main_window_not_the_dialog(self):
        self._focus(self.dialog)
        self.app._quit()
        self.assertTrue(self.main.closed,
                        'Ctrl+Q closed the dialog instead of quitting')

    def test_the_main_window_is_found_when_it_has_the_focus(self):
        self._focus(self.main)
        self.assertIs(self.app.main_window(), self.main)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('APP_ACTION_TESTS_PASSED')
    else:
        raise SystemExit(1)
