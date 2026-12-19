"""A failed remote setup forgets the password it wrote (#198).

``setup_ssh_gocryptfs()`` writes the encryption password to ``pw_id=2``,
which is right for this mode: the core's first slot is the SSH key
passphrase and the second is the Gocryptfs one. The rollback called
``forget_password(mode=mode)``, and that signature defaults to
``pw_id=1``, so it cleared a slot nobody had written and left the one
that had been.

The keys are different, which is why nothing noticed::

    pw_id=1 -> backintime/ssh_gocryptfs
    pw_id=2 -> backintime/ssh_gocryptfs_2

Nothing reaches disk during the attempt (``passwordSave`` and
``passwordUseCache`` are both False), so this is a residue in memory,
which is exactly what ``forget_password`` exists to remove.

Measured with the remote probe answering "empty folder" and the mount
raising: the only path that writes the password and then fails, since
the probe runs before anything is written.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend
from bitgnome.backend import Backend

from helpers import isolated_home

MODE = 'ssh_gocryptfs'
PASSWORD = 'la-del-almacen'


def db_key(cfg, mode, pw_id):
    """Where the core keeps a password of this mode in memory."""
    pid = cfg.currentProfile()
    return (f'{cfg.keyringServiceName(pid, mode, pw_id)}/'
            f'{cfg.keyringUserName(pid)}')


class RemoteSlotTests(unittest.TestCase):

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        if MODE not in _backend.snapshot_modes()[0]:
            self.skipTest('this core has no ssh_gocryptfs mode')
        self.cfg = self.backend.cfg

    # -- the attempt, stopped where it starts failing --------------------

    def attempt(self):
        """Run a setup that fails after the password has been written.

        The remote probe is answered without touching a server and the
        SSH validator raises, which is the first step after the password
        is written. Failing the mount itself would be no different and
        failing earlier measures nothing: everything before the write is
        deliberately done before anything is written.
        """
        empty = getattr(_backend, 'CIPHER_EMPTY', 0)
        validator = getattr(_backend, 'sshsetupvalidator', None)
        if validator is None or not hasattr(validator, 'SSHSetupValidator'):
            self.skipTest('this core has no SSHSetupValidator to fail')

        class Failing:
            def __init__(self, _manager):
                pass

            def run(self):
                raise RuntimeError('mount refused')

        with mock.patch.object(Backend, 'remote_cipher_state',
                               lambda *a, **k: (empty, None)), \
             mock.patch.object(validator, 'SSHSetupValidator', Failing):
            try:
                self.backend.setup_ssh_gocryptfs(
                    'servidor', '22', 'nacho', '/copias', PASSWORD)
            except Exception as exc:          # noqa: BLE001
                return exc
        raise AssertionError(
            'the setup did not fail, so there is no rollback to measure')

    def slot(self, pw_id):
        """What the core holds in a slot of this mode, or None."""
        pw = getattr(self.cfg, 'pw', None)
        if pw is None or not isinstance(getattr(pw, 'db', None), dict):
            raise AssertionError(
                'the core has no in-memory password store to read, so this '
                'measurement cannot be made')
        return pw.db.get(db_key(self.cfg, MODE, pw_id))

    # -- the measurements ------------------------------------------------

    def test_the_premise_holds_the_password_is_written_to_slot_two(self):
        """Without this, the rest of the suite measures nothing."""
        with mock.patch.object(Backend, 'forget_password',
                               lambda *a, **k: False):
            self.attempt()
        self.assertEqual(
            self.slot(2), PASSWORD,
            'the setup no longer writes the encryption password to slot 2, '
            'so this suite is measuring the wrong slot')

    def test_a_failed_setup_leaves_no_password_behind(self):
        self.attempt()
        self.assertIsNone(
            self.slot(2),
            'the password typed for a setup that failed stayed in the '
            "core's store for the rest of the session")

    def test_the_key_passphrase_slot_is_cleared_too(self):
        """Slot 1 is the one the old rollback cleared; keep clearing it."""
        self.cfg.setPasswordSave(False, mode=MODE)
        self.cfg.setPasswordUseCache(False, mode=MODE)
        self.cfg.setPassword('frase-de-la-llave', mode=MODE, pw_id=1)
        if self.slot(1) is None:
            self.skipTest('this core does not keep slot 1 for this mode')
        self.attempt()
        self.assertIsNone(self.slot(1))

    def test_the_profile_is_still_rolled_back(self):
        """The fix is inside the rollback, so the rest of it must survive."""
        before = self.backend.profile_mode()
        self.attempt()
        self.assertEqual(self.backend.profile_mode(), before)
        self.assertEqual(self.cfg.sshHost(), '')

    def test_the_error_still_reaches_the_caller(self):
        error = self.attempt()
        self.assertIn('mount refused', str(error))

    def test_every_slot_the_mode_declares_is_covered(self):
        """The rollback sweeps the core's own table, not a fixed number."""
        ids = self.backend.required_password_ids(MODE)
        self.assertIn(2, ids,
                      'the core stopped declaring slot 2 for this mode')
        forgotten = []
        real = Backend.forget_password

        def record(instance, mode=None, pw_id=1):
            forgotten.append(pw_id)
            return real(instance, mode=mode, pw_id=pw_id)

        with mock.patch.object(Backend, 'forget_password', record):
            self.attempt()
        self.assertEqual(sorted(forgotten), sorted(ids),
                         'the rollback did not clear the slots this mode '
                         'declares')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('REMOTE_PASSWORD_SLOT_TESTS_PASSED')
    else:
        raise SystemExit(1)
