"""Remembering the encryption password has to be the user's decision.

Both call sites hardcoded save_in_keyring=KEYRING_SUPPORTED and
use_ram_cache=True. The RAM cache is not process memory: setPassword with
passwordUseCache writes the plaintext through a FIFO to a separate, long
lived `backintime pw-cache` daemon (common/password.py), so the password
outlived the GUI with nothing asked and nothing shown.

Default on is deliberate and is pinned here: Back In Time needs the password
for every snapshot, and a scheduled copy has nobody at the keyboard. The
point of the fix is that the choice exists, is visible, and says what
turning it off costs.

The residue the issue mentions is here too: nothing cleared Password.db, so
after a failed setup the password stayed in the core's in-memory store even
though the profile had been rolled back.
"""
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gtk  # noqa: E402

from bitgnome.encryption import EncryptionSetupDialog  # noqa: E402

from helpers import TestApp, isolated_home, pump_until  # noqa: E402


def find_widget(widget, predicate):
    if predicate(widget):
        return widget
    child = widget.get_first_child()
    while child is not None:
        found = find_widget(child, predicate)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def the_remember_check(root):
    """The checkbox, found by its label rather than by the new attribute."""
    return find_widget(
        root, lambda w: isinstance(w, Gtk.CheckButton)
        and 'Recordar la contraseña' in (w.get_label() or ''))


class EncryptionDialogTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        # The dialog reads parent.backend, so it needs a window that has
        # one, not the application object.
        self.parent = Adw.Window()
        self.parent.backend = self.app.backend
        self.addCleanup(self.parent.destroy)
        self.dialog = EncryptionSetupDialog(self.parent)
        self.addCleanup(self.dialog.destroy)
        self.calls = []
        self.app.backend.setup_local_gocryptfs = (
            lambda *args, **kwargs: self.calls.append(kwargs) or True)

    def test_the_choice_is_on_screen(self):
        self.assertIsNotNone(
            the_remember_check(self.dialog),
            'the dialog decides for the user with nothing shown')

    def test_it_says_what_turning_it_off_costs(self):
        note = find_widget(
            self.dialog, lambda w: isinstance(w, Gtk.Label)
            and 'programadas' in (w.get_label() or ''))
        self.assertIsNotNone(
            note, 'nothing warns that scheduled copies stop working')
        self.assertIn('llavero', note.get_label(),
                      'nothing says where the password ends up')

    def test_remembering_is_the_default(self):
        # A backup tool with no password at hand cannot run unattended.
        self.assertTrue(the_remember_check(self.dialog).get_active())

    def _apply(self):
        """Go through the button, not through _setup().

        _setup() runs on a worker thread, so the choice has to be read
        before that and handed over; calling it directly would not notice
        if it went back to touching the widget from the thread.
        """
        destination = Path(self.home.name, 'cifrado')
        destination.mkdir(parents=True, exist_ok=True)
        self.dialog.destination = str(destination)
        self.dialog.password_entry.set_text('secreta')
        self.dialog.password_confirm.set_text('secreta')
        find_widget(
            self.dialog, lambda w: isinstance(w, Gtk.Button)
            and w.get_label() == 'Activar cifrado').emit('clicked')
        self.assertTrue(pump_until(lambda: bool(self.calls)),
                        'the setup was never reached')

    def test_the_choice_is_read_on_the_main_thread(self):
        # GTK4 is not thread-safe, and _setup() runs on a Worker. Reading
        # the check from there happened to work, but it lost the race it
        # used to win: the backend call arrived after the click returned.
        check = the_remember_check(self.dialog)
        threads = []
        original = check.get_active

        def recording_get_active():
            threads.append(threading.current_thread())
            return original()

        check.get_active = recording_get_active
        self._apply()
        self.assertTrue(threads, 'the choice was never read at all')
        self.assertEqual(
            [t for t in threads if t is not threading.main_thread()], [],
            'a GTK widget was read from a worker thread')

    def test_the_default_still_asks_for_both_stores(self):
        self._apply()
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0]['use_ram_cache'])

    def test_declining_keeps_the_password_out_of_both_stores(self):
        the_remember_check(self.dialog).set_active(False)
        self._apply()
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(
            self.calls[0]['use_ram_cache'],
            'the plaintext still goes to the pw-cache daemon')
        self.assertFalse(
            self.calls[0]['save_in_keyring'],
            'the password still goes to the keyring')


class WizardTests(unittest.TestCase):
    def setUp(self):
        from bitgnome.wizard import FirstRunWizard
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.wizard = FirstRunWizard(self.app)
        self.addCleanup(self.wizard.destroy)
        self.wizard.encrypt = True
        self.wizard.step = 3            # the destination step
        self.wizard._render()

    def test_the_choice_is_on_screen_here_too(self):
        self.assertIsNotNone(
            the_remember_check(self.wizard),
            'the first run decides for the user with nothing shown')

    def test_the_choice_survives_going_back_and_forth(self):
        the_remember_check(self.wizard).set_active(False)
        self.wizard.step = 1
        self.wizard._render()
        self.assertFalse(self.wizard.remember_password)
        self.wizard.step = 3
        self.wizard._render()
        self.assertFalse(
            the_remember_check(self.wizard).get_active(),
            'the box came back ticked after walking through the wizard')


class ForgetPasswordTests(unittest.TestCase):
    """The residue: a failed setup left the password in memory."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = TestApp().backend
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')

    def _db_key(self, mode):
        cfg = self.backend.cfg
        pid = cfg.currentProfile()
        return (f'{cfg.keyringServiceName(pid, mode, 1)}/'
                f'{cfg.keyringUserName(pid)}')

    def test_a_password_in_the_store_is_dropped(self):
        cfg = self.backend.cfg
        # Password.setPassword() only stores anything when the mode needs a
        # password, and the default 'local' profile does not.
        mode = 'local_gocryptfs'
        cfg.setPasswordSave(False, mode=mode)
        cfg.setPasswordUseCache(False, mode=mode)
        cfg.setPassword('secreta', mode=mode, pw_id=1)
        key = self._db_key(mode)
        self.assertEqual(cfg.pw.db.get(key), 'secreta',
                         'the premise does not hold any more')
        self.assertTrue(self.backend.forget_password(mode=mode))
        self.assertIsNone(
            cfg.pw.db.get(key),
            'the password typed for a destination that failed stayed in '
            'memory for the rest of the session')

    def test_forgetting_twice_is_harmless(self):
        mode = 'local_gocryptfs'
        self.backend.forget_password(mode=mode)
        self.assertFalse(self.backend.forget_password(mode=mode))

    def test_a_failed_setup_does_not_keep_the_password(self):
        from bitgnome.backend import tools
        if not tools.checkCommand('gocryptfs'):
            self.skipTest('gocryptfs is not installed')
        cfg = self.backend.cfg
        destination = Path(self.home.name, 'cifrado')
        self.addCleanup(self.backend.release_mount)
        self.addCleanup(self._unmount_leftovers)

        # The failure has to land *after* setPassword, which is where the
        # residue comes from. Refusing the mount itself is no good: the
        # setup reads the current destination through the same module and
        # gives up before storing anything, which would make this test pass
        # for the wrong reason. So the real mount happens and the step right
        # after it, the destination validation, is the one that refuses.
        original = tools.validate_and_prepare_snapshots_path
        tools.validate_and_prepare_snapshots_path = (
            lambda *args, **kwargs: False)
        try:
            with self.assertRaises(RuntimeError):
                self.backend.setup_local_gocryptfs(
                    str(destination), 'secreta',
                    save_in_keyring=False, use_ram_cache=False)
        finally:
            tools.validate_and_prepare_snapshots_path = original
        store = getattr(cfg.pw, 'db', None)
        self.assertIsInstance(
            store, dict, 'the password was never stored: nothing is proven')
        self.assertNotIn(
            'secreta', list(store.values()),
            'the password typed for a destination that failed survived the '
            'rollback')

    def _unmount_leftovers(self):
        import subprocess

        # Backend._still_mounted rather than tools.is_mounted, which
        # exists only on the 2.0 engine: this cleanup used to raise
        # AttributeError on the engines distributions ship, so the test
        # errored instead of running (#288).
        from bitgnome.backend import Backend
        root = Path(self.home.name, '.local/share/backintime/mnt')
        for path in root.glob('*/mountpoint'):
            if Backend._still_mounted(path):
                subprocess.run(['fusermount3', '-u', str(path)], check=False)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('REMEMBER_PASSWORD_TESTS_PASSED')
    else:
        raise SystemExit(1)
