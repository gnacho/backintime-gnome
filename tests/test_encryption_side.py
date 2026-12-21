"""An encrypted profile cannot change sides, and saying so (#200).

Picking "SSH encrypted" in the mode list of a profile already encrypted
locally used to open the local dialog: no switch, no explanation, and an
Apply button that redid the local setup and reported success. The user
asked for a server and was told it worked while the profile stayed where
it was.

The reverse is worse and reached the same way: a profile whose snapshots
live encrypted on a server, asked to encrypt locally, would have set up a
local store and left them behind.

Measured here through the dialog and through preferences, because the
mode list is a second door into the same flow and only the dialog had any
reasoning about sides.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend
from bitgnome.prefs import PreferencesWindow
from bitgnome import ui as _ui

from helpers import TestApp, isolated_home


def judge(current, wanted):
    """The backend's answer, or say the question cannot be asked."""
    method = getattr(Backend, 'encryption_side_problem', None)
    if method is None:
        raise AssertionError(
            'there is no Backend.encryption_side_problem(): nothing decides '
            'whether an encrypted profile may change sides, so asking for '
            'the other side opens a dialog that cannot do it')
    return method(current, wanted)


def side_problem(dialog):
    """What the dialog thinks of the side it was asked for.

    Read through a helper so a dialog without the attribute fails by
    assertion, with the reason, instead of an AttributeError.
    """
    if not hasattr(dialog, 'side_problem'):
        raise AssertionError(
            'the encryption dialog has no side_problem: it does not know '
            'which side it was asked for, so it falls through to the local '
            'setup whatever the caller wanted')
    return dialog.side_problem


class JudgeTests(unittest.TestCase):
    """Which changes of side are refused, and which are not a change."""

    def test_a_local_store_cannot_become_remote(self):
        self.assertTrue(judge('local_gocryptfs', 'ssh_gocryptfs'))

    def test_a_remote_store_cannot_become_local(self):
        self.assertTrue(judge('ssh_gocryptfs', 'local_gocryptfs'))

    def test_the_two_messages_are_not_the_same(self):
        """Each direction has its own reason, so each has its own words."""
        self.assertNotEqual(judge('local_gocryptfs', 'ssh_gocryptfs'),
                            judge('ssh_gocryptfs', 'local_gocryptfs'))

    def test_an_unencrypted_profile_is_free_to_go_either_way(self):
        self.assertIsNone(judge('local', 'ssh_gocryptfs'))
        self.assertIsNone(judge('local', 'local_gocryptfs'))

    def test_an_ssh_profile_can_be_encrypted_where_it_already_is(self):
        """Adding encryption to an SSH profile is not a change of side."""
        self.assertIsNone(judge('ssh', 'ssh_gocryptfs'))

    def test_the_same_side_is_never_a_problem(self):
        self.assertIsNone(judge('local_gocryptfs', 'local_gocryptfs'))
        self.assertIsNone(judge('ssh_gocryptfs', 'ssh_gocryptfs'))

    def test_a_legacy_encfs_profile_is_refused_too(self):
        """EncFS stores hold their snapshots the same way."""
        self.assertTrue(judge('local_encfs', 'ssh_gocryptfs'))


class DialogTests(unittest.TestCase):
    """The dialog refuses the side it cannot even show a switch for."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)
        self.calls = []

    def encrypted(self, mode):
        self.app.backend.cfg.setSnapshotsMode(mode)
        self.assertEqual(self.app.backend.profile_mode(), mode)

    def open(self, remote):
        from bitgnome.encryption import EncryptionSetupDialog
        dialog = EncryptionSetupDialog(self.window, remote=remote,
                                       on_done=self.calls.append)
        self.addCleanup(dialog.destroy)
        return dialog

    def apply_with_no_real_setup(self, dialog):
        """Press Apply with both setups stubbed out.

        What is measured is whether the dialog starts a setup at all, so
        neither of them has to really run: against the previous code the
        local one was called for a remote request, which is the defect.
        """
        with mock.patch.object(Backend, 'setup_local_gocryptfs',
                               create=True,
                               side_effect=lambda *a, **k:
                               self.calls.append('local')), \
             mock.patch.object(Backend, 'setup_ssh_gocryptfs',
                               create=True,
                               side_effect=lambda *a, **k:
                               self.calls.append('remote')):
            dialog._apply()

    def test_a_local_store_asked_to_go_remote_says_why(self):
        self.encrypted('local_gocryptfs')
        dialog = self.open(remote=True)
        self.apply_with_no_real_setup(dialog)
        self.assertTrue(dialog.error_label.get_text(),
                        'the dialog said nothing about the side it was '
                        'asked for and cannot provide')
        self.assertNotIn('local', self.calls,
                         'the dialog set up local encryption for a user who '
                         'asked for a server')
        self.assertEqual(self.app.backend.profile_mode(), 'local_gocryptfs')

    def test_a_remote_store_asked_to_go_local_says_why(self):
        self.encrypted('ssh_gocryptfs')
        dialog = self.open(remote=False)
        self.apply_with_no_real_setup(dialog)
        self.assertTrue(dialog.error_label.get_text())
        self.assertNotIn('local', self.calls,
                         'a local store would have been set up over a '
                         'profile whose snapshots live on a server')

    def test_nothing_is_reported_as_done(self):
        """Success closes the dialog and repaints preferences as applied.

        Measured on close(), not on get_visible(): a dialog that was never
        presented is not visible either way.
        """
        self.encrypted('local_gocryptfs')
        dialog = self.open(remote=True)
        closed = []
        with mock.patch.object(type(dialog), 'close',
                               side_effect=lambda *a: closed.append(True)):
            self.apply_with_no_real_setup(dialog)
        self.assertFalse([call for call in self.calls
                          if isinstance(call, str) and call.startswith('/')],
                         'a destination was reported as encrypted')
        self.assertFalse(closed,
                         'the dialog closed itself, which is what it does '
                         'when the setup worked')

    def test_a_profile_with_no_encryption_is_not_blocked(self):
        dialog = self.open(remote=True)
        self.assertFalse(side_problem(dialog))

    def test_an_ssh_profile_can_still_be_encrypted(self):
        self.app.backend.cfg.setSnapshotsMode('ssh')
        dialog = self.open(remote=True)
        self.assertFalse(side_problem(dialog))


class PreferencesTests(unittest.TestCase):
    """The mode list is the door this came in through."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)

    def choose(self, mode):
        if mode not in self.window._modes:
            self.skipTest(f'this core has no {mode} mode')
        self.window.mode_row.set_selected(self.window._modes.index(mode))
        self.window._on_mode_changed(self.window.mode_row)

    def test_no_guided_setup_is_opened_for_a_side_it_cannot_change(self):
        self.app.backend.cfg.setSnapshotsMode('local_gocryptfs')
        self.choose('ssh_gocryptfs')
        dialog = getattr(self.window, 'encryption_dialog', None)
        if dialog is not None:
            self.addCleanup(dialog.destroy)
            self.assertTrue(
                side_problem(dialog),
                'the guided setup opened for a change of side it cannot '
                'make, with nothing on screen to say so')

    def test_the_mode_in_the_list_goes_back_to_the_real_one(self):
        self.app.backend.cfg.setSnapshotsMode('local_gocryptfs')
        self.choose('ssh_gocryptfs')
        self.assertEqual(
            self.window._modes[self.window.mode_row.get_selected()],
            'local_gocryptfs')
        self.assertEqual(self.app.backend.profile_mode(), 'local_gocryptfs')

    def test_an_unencrypted_profile_still_reaches_the_guided_setup(self):
        self.choose('ssh_gocryptfs')
        dialog = getattr(self.window, 'encryption_dialog', None)
        self.assertIsNotNone(
            dialog, 'the guard also blocked the case it was not about')
        self.addCleanup(dialog.destroy)
        self.assertFalse(side_problem(dialog))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ENCRYPTION_SIDE_TESTS_PASSED')
    else:
        raise SystemExit(1)
