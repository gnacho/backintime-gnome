"""An existing remote store is announced, not adopted in silence (#201).

When ``remote_cipher_state()`` answered ``initialized``,
``setup_ssh_gocryptfs()`` logged "Reusing an existing remote gocryptfs
store" at debug level and carried on with whatever password was typed.
Two problems with that silence:

- Nobody told the user the folder already holds a store, so the password
  has to be *that* store's. When it is not, the failure arrives as a
  message about the mount and never mentions the password.
- The state is reachable after a failed attempt of your own:
  ``MountManager.mount()`` runs ``if not is_initialized(): initialize()``
  (core ``mount/__init__.py``), which writes ``gocryptfs.conf`` on the
  server. The rollback restores this machine and nothing on the far side,
  so the store stays there and the second attempt sees a different world
  than the first.

The app still does not delete anything on a remote host: initialising is
the user's own action, and removing a cipher directory is not something
a backup frontend should do behind an error message. What was missing is
words, and the words have to come from the GTK thread, since the setup
runs on a worker where no dialog can be opened.
"""
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend
from bitgnome.backend import Backend
from bitgnome.prefs import PreferencesWindow
from bitgnome import ui as _ui

from helpers import TestApp, isolated_home, pump_until


class NoticeTests(unittest.TestCase):
    """The dialog asks before reusing a store it did not create."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)
        self.running_before = set(threading.enumerate())
        self.asked = []
        self.setups = []

    def drain(self):
        pump_until(lambda: not [thread for thread in threading.enumerate()
                                if thread not in self.running_before
                                and thread.is_alive()], limit=10)

    def patch_backend(self, cipher):
        """A reachable, already trusted host with this folder state."""
        patches = [
            mock.patch.object(Backend, 'ssh_host_is_known',
                              lambda *a, **k: True),
            mock.patch.object(Backend, 'remote_cipher_state',
                              lambda *a, **k: (cipher, None)),
            mock.patch.object(Backend, 'setup_ssh_gocryptfs',
                              lambda *a, **k: self.setups.append(True)),
            mock.patch('bitgnome.ui.confirm',
                       lambda *a, **k: self.asked.append(a)),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.drain)

    def open(self):
        from bitgnome.encryption import EncryptionSetupDialog
        dialog = EncryptionSetupDialog(self.window, remote=True)
        self.addCleanup(dialog.destroy)
        dialog.ssh_entries['host'].set_text('servidor')
        dialog.ssh_entries['user'].set_text('nacho')
        dialog.ssh_entries['path'].set_text('/copias')
        dialog.password_entry.set_text('secreta')
        dialog.password_confirm.set_text('secreta')
        return dialog

    def apply_and_settle(self, dialog):
        dialog._apply_remote()
        pump_until(lambda: bool(self.asked) or bool(self.setups), limit=10)

    def confirmation(self):
        """The arguments ui.confirm was called with."""
        if not self.asked:
            raise AssertionError(
                'nothing was said about the store already in the folder: '
                'the setup reused it with whatever password was typed')
        return self.asked[0]

    # -- an initialised folder -------------------------------------------

    def test_an_existing_store_is_announced(self):
        self.patch_backend(_backend.CIPHER_INITIALIZED)
        self.apply_and_settle(self.open())
        self.assertTrue(self.confirmation())

    def test_the_notice_names_the_folder(self):
        self.patch_backend(_backend.CIPHER_INITIALIZED)
        self.apply_and_settle(self.open())
        self.assertIn('/copias', ' '.join(
            str(part) for part in self.confirmation()))

    def test_the_notice_talks_about_the_password(self):
        """The whole point: which password the user has to type."""
        self.patch_backend(_backend.CIPHER_INITIALIZED)
        self.apply_and_settle(self.open())
        words = ' '.join(str(part) for part in self.confirmation()).lower()
        self.assertIn('contraseña', words)

    def test_nothing_is_set_up_until_the_user_agrees(self):
        self.patch_backend(_backend.CIPHER_INITIALIZED)
        self.apply_and_settle(self.open())
        self.assertFalse(
            self.setups,
            'the store was adopted before the user had been told it was '
            'there')

    def test_agreeing_starts_the_setup(self):
        self.patch_backend(_backend.CIPHER_INITIALIZED)
        dialog = self.open()
        self.apply_and_settle(dialog)
        # ui.confirm(parent, heading, body, label, on_confirm)
        self.confirmation()[4]()
        self.assertTrue(pump_until(lambda: bool(self.setups), limit=10),
                        'saying yes did not start the setup')

    def test_the_button_is_live_while_the_question_is_open(self):
        self.patch_backend(_backend.CIPHER_INITIALIZED)
        dialog = self.open()
        self.apply_and_settle(dialog)
        self.assertFalse(dialog._working)
        self.assertTrue(dialog.apply_button.get_sensitive())

    # -- the cases that must not be interrupted --------------------------

    def test_an_empty_folder_is_not_questioned(self):
        self.patch_backend(_backend.CIPHER_EMPTY)
        self.apply_and_settle(self.open())
        self.assertFalse(self.asked,
                         'an empty folder was questioned, which is the '
                         'ordinary case')
        self.assertTrue(self.setups)

    def test_a_missing_folder_is_not_questioned(self):
        self.patch_backend('missing')
        self.apply_and_settle(self.open())
        self.assertFalse(self.asked)
        self.assertTrue(self.setups)

    def test_a_profile_already_on_that_store_is_not_questioned(self):
        """Re-applying an ssh_gocryptfs profile reuses its own store."""
        self.app.backend.cfg.setSnapshotsMode('ssh_gocryptfs')
        self.patch_backend(_backend.CIPHER_INITIALIZED)
        self.apply_and_settle(self.open())
        self.assertFalse(
            self.asked,
            'the profile was asked about the store it already uses')


class RollbackMessageTests(unittest.TestCase):
    """A rollback says the remote folder was initialised."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        if 'ssh_gocryptfs' not in _backend.snapshot_modes()[0]:
            self.skipTest('this core has no ssh_gocryptfs mode')

    def failed_setup(self, state, fail_at_mount=False):
        """Run an attempt that fails, and return its message.

        ``fail_at_mount`` decides whether the mount ran first: that is
        the step that writes gocryptfs.conf on the server, so only after
        it is there anything to warn about.
        """
        validator = getattr(_backend, 'sshsetupvalidator', None)
        if validator is None or not hasattr(validator, 'SSHSetupValidator'):
            self.skipTest('this core has no SSHSetupValidator to stop at')

        class Pass:
            def __init__(self, _manager):
                pass

            def run(self):
                if not fail_at_mount:
                    raise RuntimeError('parado antes de montar')

        class Manager:
            path = '.'
            encryptor = None

            @classmethod
            def create(cls, _cfg):
                return cls()

            def mount(self):
                if fail_at_mount:
                    raise_after = RuntimeError('parado al montar')
                    self.mounted = True
                    raise raise_after

        with mock.patch.object(Backend, 'remote_cipher_state',
                               lambda *a, **k: (state, None)), \
             mock.patch.object(validator, 'SSHSetupValidator', Pass), \
             mock.patch.object(_backend.mount, 'MountManager', Manager), \
             mock.patch.object(Backend, 'unmount_manager',
                               lambda *a, **k: True):
            with self.assertRaises(Exception) as caught:
                self.backend.setup_ssh_gocryptfs(
                    'servidor', '22', 'nacho', '/copias', 'secreta')
        return str(caught.exception)

    def test_a_failure_before_the_mount_says_nothing_about_the_server(self):
        """Nothing was written there, so there is nothing to warn about."""
        message = self.failed_setup(_backend.CIPHER_EMPTY)
        self.assertNotIn('/copias', message)

    def test_a_folder_that_already_held_a_store_is_not_blamed_on_us(self):
        message = self.failed_setup(_backend.CIPHER_INITIALIZED,
                                    fail_at_mount=True)
        self.assertNotIn('quedó creado', message)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('REMOTE_STORE_NOTICE_TESTS_PASSED')
    else:
        raise SystemExit(1)
