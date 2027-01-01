"""Cancel does not quietly let the setup finish (#227).

``EncryptionSetupDialog`` kept Cancel enabled while the setup was
running and nothing intercepted the window's ``close-request``;
``_working`` only blocked a second press of Apply. Measured with the
backend call replaced by a slow stub, so the window could be closed
mid-flight::

    cancel sensitive while working: True
    dialog visible after cancel   : False
    backend wrote the profile     : True
    VERDICT: the setup kept going after the window was closed

So Apply, then Cancel, left a Gocryptfs store created on the
destination, the password in the keyring and the profile's mode
rewritten, with nothing on screen to say so: this dialog writes only to
``error_label``, and that window was gone.

The work cannot be torn in half, so the dialog does not pretend it can.
Closing is still allowed, because an sshfs mount can take a while and
trapping the user in a modal window would be worse, but not silently.
Same shape as ``FirstRunWizard._on_close_request`` (``wizard.py:744``),
which this dialog never got.
"""
import itertools
import sys
import threading
import time
import unittest
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, GLib, Gtk       # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from bitgnome.backend import Backend                # noqa: E402
from bitgnome.encryption import EncryptionSetupDialog  # noqa: E402
from bitgnome.window import MainWindow              # noqa: E402

from helpers import isolated_home                   # noqa: E402

VALUES = {'host': 'nas.casa', 'port': '22', 'user': 'nacho',
          'path': '/srv/copias/portatil', 'key': ''}


def pump(seconds=0.3):
    context = GLib.MainContext.default()
    deadline = time.time() + seconds
    while time.time() < deadline:
        while context.iteration(False):
            pass
        time.sleep(0.01)


class CancelTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeCancel{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)
        pump(0.3)

    def dialog(self):
        dialog = EncryptionSetupDialog(self.window, remote=True)
        self.addCleanup(dialog.destroy)
        dialog.present()
        pump(0.25)
        return dialog

    def working(self, seconds=3.0):
        """A dialog with a setup genuinely in flight on a worker thread.

        The backend call is replaced rather than mocked away entirely: the
        point is that a real worker is running and will finish on its own.
        It has to outlast the answering of the warning, or the dialog closes
        on its own mid-test and the measurement is of nothing.
        """
        dialog = self.dialog()
        finished = threading.Event()

        def slow(*_args, **_kwargs):
            time.sleep(seconds)
            finished.set()
            return True

        dialog._setup_remote = slow
        dialog._start_remote_setup(VALUES, 'hunter2', True)
        pump(0.2)
        if not dialog._working:
            raise AssertionError(
                'the dialog does not consider itself busy after Apply, so '
                'this suite can no longer tell a running setup from an '
                'idle one')
        return dialog, finished

    def warning(self, dialog):
        """The message dialog a close attempt put on screen, if any.

        Asked two ways because the answer lives in two places since #316.
        An Adw.AlertDialog is not a window, so it never appears among the
        toplevels; it is presented inside its parent and Adw.Window knows
        it as its visible dialog, a method that arrived in libadwaita 1.5
        alongside the class itself. On Debian 12 the old Adw.MessageDialog
        is still a toplevel with a transient parent, which is the second
        branch.
        """
        visible = getattr(dialog, 'get_visible_dialog', None)
        if visible is not None:
            return visible()
        for window in Gtk.Window.get_toplevels():
            if isinstance(window, Adw.MessageDialog) and \
                    window.get_transient_for() is dialog:
                return window
        return None

    @staticmethod
    def answer(warning, response):
        """Press one of the warning's buttons, as the user would.

        Adw.MessageDialog.response() is the old class's emitter and
        Adw.AlertDialog does not have it, so each class is driven the way
        it can be. Measured rather than guessed, because the two differ in
        more than the method name:

            MessageDialog.response('ok')   emits, dialog stays visible
            AlertDialog.force_close()      emits the close response,
                                           dialog is already gone when
                                           the handler runs

        Emitting the signal by hand on the new class is not equivalent and
        made these tests fail: a presented Adw.Dialog keeps its parent
        window from closing, so the setup window stayed open after the
        warning had been answered - which is a fact about the toolkit, not
        about the code under test. The old dialog is a separate toplevel
        and never blocked anything, which is why nobody had to know this.
        """
        if hasattr(warning, 'force_close'):
            warning.set_close_response(response)
            warning.force_close()
        else:
            warning.response(response)

    def test_an_idle_dialog_closes_with_no_fuss(self):
        """The floor: the guard must not get in the way of Cancel."""
        dialog = self.dialog()
        dialog.close()
        pump(0.3)
        self.assertFalse(dialog.get_visible(),
                         'the dialog refuses to close when nothing is '
                         'running')
        self.assertIsNone(
            self.warning(dialog),
            'closing an idle dialog asks the user something, which is one '
            'confirmation too many')

    def test_closing_a_running_setup_says_what_it_will_do(self):
        dialog, _finished = self.working()
        dialog.close()
        pump(0.4)
        warning = self.warning(dialog)
        self.assertIsNotNone(
            warning,
            'the window closed while the setup was writing the profile, so '
            'Cancel cancelled nothing and said nothing')
        self.assertTrue(dialog.get_visible(),
                        'the dialog went away behind the warning')

    def test_the_warning_offers_only_what_can_be_done(self):
        """Offering to abort something that cannot be aborted is worse.

        Measured on the responses rather than on the wording: whatever the
        body says, the buttons must be wait and close, and nothing that
        sounds like stopping a store that is already being created.
        """
        dialog, _finished = self.working()
        dialog.close()
        pump(0.4)
        warning = self.warning(dialog)
        self.assertIsNotNone(warning, 'no warning to read')
        self.assertTrue(
            warning.has_response('wait') and warning.has_response('close'),
            'the warning does not offer both waiting and closing')
        for stopping in ('stop', 'abort', 'cancel', 'detener', 'abortar'):
            self.assertFalse(
                warning.has_response(stopping),
                f'the warning offers to {stopping} a setup that cannot be '
                f'stopped once the store is being created')
        self.assertTrue(
            (warning.get_body() or '').strip(),
            'the warning has no body, so it explains nothing')

    def test_keep_waiting_leaves_the_setup_alone(self):
        dialog, finished = self.working()
        dialog.close()
        pump(0.4)
        warning = self.warning(dialog)
        self.assertIsNotNone(warning, 'no warning to answer')
        self.answer(warning, 'wait')
        pump(0.3)
        self.assertTrue(
            dialog._working,
            'the setup finished before the warning was answered, so this '
            'measures nothing: give the stub longer')
        self.assertTrue(dialog.get_visible(),
                        'keeping on waiting closed the dialog anyway')
        self.assertTrue(
            finished.wait(15),
            'the worker never finished, so this says nothing about what '
            'happens when it does')
        pump(0.8)
        self.assertFalse(
            dialog.get_visible(),
            'the dialog stayed open after the setup it was waiting for '
            'finished, so the user has to close it by hand')

    def test_closing_anyway_is_still_allowed(self):
        """A hung sshfs mount must not trap the user in a modal window."""
        dialog, finished = self.working()
        dialog.close()
        pump(0.4)
        warning = self.warning(dialog)
        self.assertIsNotNone(warning, 'no warning to answer')
        self.answer(warning, 'close')
        pump(0.5)
        self.assertFalse(
            dialog.get_visible(),
            'the dialog refuses to close even after the user insisted')
        finished.wait(15)

    def test_the_strings_are_translated(self):
        """New strings, so the English build has to have them."""
        from bitgnome import i18n
        english = i18n.load('en').gettext
        for spanish in ('El cifrado ya se está preparando',
                        'Seguir esperando', 'Cerrar igualmente'):
            self.assertNotEqual(
                english(spanish), spanish,
                f'{spanish!r} is not translated, so the English interface '
                f'shows Spanish')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('CANCEL_DURING_SETUP_TESTS_PASSED')
    else:
        raise SystemExit(1)
