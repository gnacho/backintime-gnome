"""Emptying the private key field removes the key (#202).

``setup_ssh_gocryptfs()`` wrote the key only when there was one::

    if key_file:
        self.cfg.setSshPrivateKeyFile(str(key_file))

and the dialog passed ``values['key'] or None``. Since the dialog
prefills the saved key, clearing the field left the setting untouched:
the profile kept a key the user had just deleted.

``key_file`` now tells the two cases apart: None leaves it alone, an
empty string takes it out.

What is written is measured inside the attempt, from the step right
after the write, because the rollback restores the previous key on the
way out and a successful setup would need a real server.

Side question from the issue, measured and closed: the value is stored
unexpanded (the core keeps ``PosixPath('~/.ssh/...')`` and builds
``-o IdentityFile=~/.ssh/...``), and ssh expands the tilde itself::

    debug1: identity file /home/nacho/.ssh/no-existe-jamas type -1

So an unexpanded path is not a defect, for ssh or for sshfs, which hands
the same option over.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend
from bitgnome.backend import Backend
from bitgnome.prefs import PreferencesWindow
from bitgnome import ui as _ui

from helpers import TestApp, isolated_home

OLD_KEY = '/home/nacho/.ssh/la_de_antes'
NEW_KEY = '/home/nacho/.ssh/la_nueva'


class BackendKeyTests(unittest.TestCase):
    """What reaches the profile for each value of key_file."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        if 'ssh_gocryptfs' not in _backend.snapshot_modes()[0]:
            self.skipTest('this core has no ssh_gocryptfs mode')
        self.cfg = self.backend.cfg
        self.cfg.setSshPrivateKeyFile(OLD_KEY)

    def written_key(self, **kwargs):
        """Run a setup and report the key as of the step after the write.

        The validator is where the attempt is stopped: it runs right
        after the profile is written, and failing it sends the backend
        down the rollback, which puts the old key back. Reading the
        setting from inside is the only way to see what was written.
        """
        seen = {}
        validator = getattr(_backend, 'sshsetupvalidator', None)
        if validator is None or not hasattr(validator, 'SSHSetupValidator'):
            self.skipTest('this core has no SSHSetupValidator to stop at')
        cfg = self.cfg

        class Stop:
            def __init__(self, _manager):
                pass

            def run(self):
                seen['key'] = cfg.sshPrivateKeyFile()
                raise RuntimeError('stopped on purpose')

        empty = getattr(_backend, 'CIPHER_EMPTY', 0)
        with mock.patch.object(Backend, 'remote_cipher_state',
                               lambda *a, **k: (empty, None)), \
             mock.patch.object(validator, 'SSHSetupValidator', Stop):
            with self.assertRaises(Exception):
                self.backend.setup_ssh_gocryptfs(
                    'servidor', '22', 'nacho', '/copias', 'secreta',
                    **kwargs)
        if 'key' not in seen:
            raise AssertionError(
                'the setup never got as far as writing the profile, so '
                'there is nothing to measure')
        return str(seen['key'])

    def test_an_empty_string_removes_the_key(self):
        self.assertEqual(
            self.written_key(key_file=''), '',
            'the profile kept the private key the user had just cleared')

    def test_none_leaves_the_key_alone(self):
        self.assertEqual(self.written_key(key_file=None), OLD_KEY)

    def test_the_default_leaves_the_key_alone(self):
        """Callers that say nothing about the key must not change it."""
        self.assertEqual(self.written_key(), OLD_KEY)

    def test_a_new_key_replaces_the_old_one(self):
        self.assertEqual(self.written_key(key_file=NEW_KEY), NEW_KEY)

    def test_the_rollback_puts_the_old_key_back(self):
        """The attempt above failed, so the profile must be as it was.

        The core answers a PosixPath here, so the rollback's old
        isinstance(previous_key, str) was never true and the key it had
        written stayed behind (#210).
        """
        self.written_key(key_file='')
        self.assertEqual(str(self.cfg.sshPrivateKeyFile()), OLD_KEY,
                         'the rollback left the key the failed attempt '
                         'had written')

    def test_the_rollback_puts_a_replaced_key_back_too(self):
        self.written_key(key_file=NEW_KEY)
        self.assertEqual(str(self.cfg.sshPrivateKeyFile()), OLD_KEY)

    def test_the_core_answers_a_path_not_a_string(self):
        """The premise of #210, so a core that changes it is noticed."""
        self.assertNotIsInstance(
            self.cfg.sshPrivateKeyFile(), str,
            'the core now answers a string: the is-not-None tests this '
            'suite protects can go back to being simpler')
        self.cfg.setSshPrivateKeyFile('')
        self.assertIsNone(
            self.cfg.sshPrivateKeyFile() or None,
            'an empty key no longer reads as empty')


class DialogKeyTests(unittest.TestCase):
    """The dialog passes the field as it is, empty included."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.app.backend.cfg.setSnapshotsMode('ssh')
        self.app.backend.cfg.setSshHost('servidor')
        self.app.backend.cfg.setSshUser('nacho')
        self.app.backend.cfg.setSshSnapshotsPath('/copias')
        self.app.backend.cfg.setSshPrivateKeyFile(OLD_KEY)
        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)

    def open(self):
        from bitgnome.encryption import EncryptionSetupDialog
        dialog = EncryptionSetupDialog(self.window, remote=True)
        self.addCleanup(dialog.destroy)
        return dialog

    def key_passed(self, dialog):
        """What _setup_remote hands to the backend."""
        captured = {}

        def capture(*_args, **kwargs):
            captured.update(kwargs)
            return True

        with mock.patch.object(Backend, 'setup_ssh_gocryptfs', capture):
            dialog._setup_remote(dialog.ssh_values(), 'secreta')
        if 'key_file' not in captured:
            raise AssertionError(
                'the dialog said nothing about the private key, so the '
                'field cannot remove it either way')
        return captured['key_file']

    def test_the_saved_key_is_prefilled(self):
        """Without this the rest measures a field nobody filled in.

        And without it the fix for #202 would be a regression: a field
        that is always empty, passed as "remove the key", deletes the
        saved key on every remote setup (#210).
        """
        self.assertEqual(
            self.open().ssh_entries['key'].get_text(), OLD_KEY,
            'the dialog did not show the key the profile already uses, '
            'so the user cannot see it and clearing it means nothing')

    def test_an_emptied_field_is_passed_as_empty_not_as_nothing(self):
        dialog = self.open()
        dialog.ssh_entries['key'].set_text('')
        self.assertEqual(
            self.key_passed(dialog), '',
            'an emptied field was passed as None, which means "leave the '
            'key alone": the setting survived the deletion')

    def test_a_filled_field_is_passed_through(self):
        dialog = self.open()
        dialog.ssh_entries['key'].set_text(NEW_KEY)
        self.assertEqual(self.key_passed(dialog), NEW_KEY)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PRIVATE_KEY_FIELD_TESTS_PASSED')
    else:
        raise SystemExit(1)
