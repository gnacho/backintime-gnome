"""Start the real application and open the real dialogs (#329).

Every other suite here builds a dialog directly, with a stand-in
application, and checks the call sites by reading the source with ``ast``.
Nothing started ``BackInTimeApp`` and asked it to open anything, and that
gap had a measured cost: during #316 two things broke that no suite
noticed, both of them

    TypeError: argument parent: Expected Gtk.Window, but got
               bitgnome.prefs.PreferencesWindow

raised three or four frames below a call site that does not mention a
window - the destination chooser and the guided encryption setup, opened
from Preferences after Preferences stopped being a window. The suites
covering those buttons stub the chooser out *above* the line that raises.
They were found by an unrelated base class change making twenty suites
fail, which is luck, not coverage.

So this is deliberately thin: start the app, activate each action that
opens something, and check that what was asked to appear appeared and then
went away. Nothing about what is inside a dialog - that is already covered
by the suite that builds it, and duplicating it here would mean two places
to update.

Finding the dialog takes both shapes, because both genuinely ship in the
same install (measured on libadwaita 1.10):

    about                 -> Adw.AboutDialog        get_visible_dialog()
    advanced-preferences  -> Adw.PreferencesDialog   get_visible_dialog()
    preferences           -> SettingsSheet           a toplevel
    shortcuts             -> Gtk.ShortcutsWindow     a toplevel
    first-run             -> FirstRunWizard          a toplevel
    log-view              -> LogViewDialog           a toplevel

An ``Adw.Dialog`` is never a toplevel, so ``Gtk.Window.get_toplevels()``
alone would find four of the six and report the other two as never opened.
On libadwaita 1.2, which Debian 12 ships and #324 was about, all six are
windows. A test asserts that this run really exercised both branches, so
that the day one shape disappears it is said out loud instead of quietly
halving the check.

What is deliberately *not* here: whether an action reaches the main window
while a dialog holds the focus. There is no window manager under Xvfb and
nothing ever takes the focus, measured with a dialog open:

    active with nothing open:        MainWindow
    active with SettingsSheet open:  MainWindow
    toplevels:  ['MainWindow', 'SettingsSheet']

so a check written here would pass with ``main_window()`` reduced to
``get_active_window()``, which is the bug it would claim to cover. That
question stays in test_app_actions.py, which shadows the active window
instead of hoping for focus.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from helpers import isolated_home  # noqa: E402

# Actions that open something without a snapshot selected first. The rest
# (delete-snapshot, restore, diff, retention) need a timeline and belong to
# the suites that set one up.
DIALOG_ACTIONS = (
    'about',
    'advanced-preferences',
    'preferences',
    'shortcuts',
    'first-run',
    'log-view',
)


def pump(rounds=400):
    """Let the main loop do the work a running application would do.

    Bounded rather than ``while ctx.pending()``: a frame clock that keeps
    asking to draw would turn a failing assertion into a hung suite.
    """
    ctx = GLib.MainContext.default()
    for _ in range(rounds):
        if not ctx.pending():
            break
        ctx.iteration(False)


def toplevels():
    tops = Gtk.Window.get_toplevels()
    return [tops.get_item(i) for i in range(tops.get_n_items())]


class AppHarness:
    """One real application, started the way a launcher starts it.

    Not a TestCase: inheriting the cases as well would run every check
    twice and say nothing new the second time.
    """

    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        from bitgnome.app import BackInTimeApp
        from bitgnome.window import MainWindow

        self.MainWindow = MainWindow
        self.app = BackInTimeApp()
        # Registering the real application id twice in one process collides
        # on the session bus, so each test gets its own.
        AppHarness.serial += 1
        self.app.set_application_id(
            'org.test.BitGnomeSmoke%d' % AppHarness.serial)
        self.app.set_flags(self.app.get_flags()
                           | Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.addCleanup(self._close_everything)

        self.app.activate()
        pump()
        self.win = self.app.main_window()
        if self.win is None:
            self.skipTest('the real main window could not be built here')
        # An empty config opens the first-run wizard by itself (asserted in
        # its own test below); the action tests start from a clean screen.
        self._close_dialogs()

    def _close_dialogs(self):
        dialog = self._visible_dialog()
        if dialog is not None:
            dialog.force_close()
        for item in toplevels():
            if item is not self.win:
                item.destroy()
        pump()

    def _close_everything(self):
        try:
            self._close_dialogs()
            for item in toplevels():
                item.destroy()
            pump()
        except Exception:  # noqa: BLE001  - teardown must not mask a failure
            pass

    # ------------------------------------------------------------ locating
    def _visible_dialog(self, parent=None):
        """The ``Adw.Dialog`` shown inside a window, where that exists.

        libadwaita 1.2 has no ``Adw.Dialog`` and no such getter, which is
        the branch Debian 12 takes.
        """
        parent = parent if parent is not None else getattr(self, 'win', None)
        getter = getattr(parent, 'get_visible_dialog', None)
        return getter() if getter is not None else None

    def _opened(self, before):
        """Whatever appeared since ``before``, in either shape.

        Returns (object, 'toplevel'|'adw-dialog') so the caller can record
        which branch answered.
        """
        for item in toplevels():
            if item not in before:
                return item, 'toplevel'
        dialog = self._visible_dialog()
        if dialog is not None:
            return dialog, 'adw-dialog'
        return None, None


class AppSmokeTests(AppHarness, unittest.TestCase):
    # ------------------------------------------------------------ the app
    def test_the_real_application_builds_its_main_window(self):
        self.assertIsInstance(
            self.win, self.MainWindow,
            'activating the application did not produce a MainWindow')
        self.assertTrue(self.win.get_visible(),
                        'the main window was built but never presented')

    def test_a_second_activation_does_not_build_a_second_window(self):
        # What `rewind` launched twice does, and the reason main_window()
        # exists rather than get_active_window().
        self.app.activate()
        pump()
        windows = [w for w in toplevels() if isinstance(w, self.MainWindow)]
        self.assertEqual(len(windows), 1)
        self.assertIs(windows[0], self.win)

    def test_an_empty_config_opens_the_wizard_by_itself(self):
        # Measured on a fresh HOME: this is what setUp has to clear before
        # the action tests can tell what they opened.
        from bitgnome.wizard import FirstRunWizard
        app2 = type(self.app)()
        AppHarness.serial += 1
        app2.set_application_id(
            'org.test.BitGnomeSmoke%d' % AppHarness.serial)
        app2.set_flags(app2.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)
        app2.register(None)
        app2.activate()
        pump()
        opened = [w for w in toplevels() if isinstance(w, FirstRunWizard)]
        self.addCleanup(pump)
        for window in toplevels():
            self.addCleanup(window.destroy)
        self.assertTrue(
            opened,
            'a fresh configuration no longer offers the first-run wizard')

    # -------------------------------------------------------- the dialogs
    def _open_each(self):
        """Open every dialog action in turn; return action -> locator branch.

        Each test runs this itself rather than sharing a module global:
        whether a check means anything would otherwise depend on the order
        unittest happened to pick.
        """
        found = {}
        for action in DIALOG_ACTIONS:
            with self.subTest(action=action):
                before = toplevels()
                self.app.activate_action(action, None)
                pump()
                dialog, how = self._opened(before)
                self.assertIsNotNone(
                    dialog,
                    'app.%s opened nothing: neither a new toplevel nor a '
                    'dialog inside the window' % action)
                found[action] = how
                self.assertTrue(
                    dialog.get_visible(),
                    'app.%s built its dialog but never showed it' % action)
                self._close_dialogs()
                self.assertIsNone(
                    self._visible_dialog(),
                    'app.%s left a dialog behind' % action)
                self.assertEqual(
                    [type(w).__name__ for w in toplevels()],
                    [type(self.win).__name__],
                    'app.%s left a window behind' % action)
        return found

    def test_every_action_opens_a_dialog_and_closes_it_again(self):
        self.assertEqual(sorted(self._open_each()), sorted(DIALOG_ACTIONS))

    def test_both_dialog_shapes_are_exercised(self):
        # Without this the check could silently shrink to one branch the
        # day a class changes shape, and still report six green actions.
        found = self._open_each()
        shapes = set(found.values())
        self.assertIn('toplevel', shapes,
                      'no window-shaped dialog was opened: %s' % found)
        from gi.repository import Adw
        if hasattr(Adw, 'Dialog'):
            self.assertIn(
                'adw-dialog', shapes,
                'libadwaita has Adw.Dialog but nothing was found through '
                'get_visible_dialog(), so that branch went untested: %s'
                % found)


class NestedDialogTests(AppHarness, unittest.TestCase):
    """The two #316 failures, with nothing stubbed above the raising line.

    Both were a call site that hands ``self`` over as the parent, where
    ``self`` is Preferences, which is an ``Adw.Dialog`` since #316 and is
    therefore not a ``Gtk.Window``. The requirement lives inside GTK, so
    the only way to check it is to let the real call happen.
    """

    def _preferences(self):
        self.app.activate_action('advanced-preferences', None)
        pump()
        prefs = self._visible_dialog()
        if prefs is None:
            # libadwaita 1.2: Preferences is a window of its own there.
            prefs = next((w for w in toplevels() if w is not self.win), None)
        self.assertIsNotNone(prefs, 'advanced preferences did not open')
        return prefs

    def test_the_destination_chooser_opens_from_preferences(self):
        prefs = self._preferences()
        self.assertTrue(
            prefs._destination_editable(),
            'the chooser is guarded shut, so this test would pass without '
            'ever reaching the line that used to raise')
        before = toplevels()
        prefs._choose_snapshot_path()      # must not raise
        pump()
        chooser = [w for w in toplevels() if w not in before]
        self.assertTrue(
            chooser,
            'the destination chooser opened no window at all, so a '
            'TypeError further down would go unnoticed')

    def test_the_guided_encryption_setup_opens_from_preferences(self):
        from bitgnome.encryption import EncryptionSetupDialog
        prefs = self._preferences()
        dialog = EncryptionSetupDialog(prefs, on_done=lambda *_a: None,
                                       remote=False)
        self.addCleanup(dialog.destroy)
        dialog.present()
        pump()
        self.assertTrue(dialog.get_visible())
        self.assertIsInstance(
            dialog.get_transient_for(), Gtk.Window,
            'the dialog opened without a parent window, which is what '
            'passing an Adw.Dialog through used to turn into')

    def test_the_chooser_also_opens_from_a_window_shaped_parent(self):
        # The settings sheet is a Gtk.Window, so the same helper takes the
        # other branch of window_for(). Both parents really happen.
        self.app.activate_action('preferences', None)
        pump()
        sheet = next((w for w in toplevels() if w is not self.win), None)
        self.assertIsNotNone(sheet, 'the settings sheet did not open')
        self.assertIsInstance(sheet, Gtk.Window)
        before = toplevels()
        sheet._change_destination(None)    # must not raise
        pump()
        self.assertTrue([w for w in toplevels() if w not in before],
                        'the chooser opened nothing from the settings sheet')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('APP_SMOKE_TESTS_PASSED')
    else:
        raise SystemExit(1)
