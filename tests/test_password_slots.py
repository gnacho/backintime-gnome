"""Every password the mode needs has to be at hand before mounting.

password_available() promises the core can never fall into getpass, but it
only looked at one pw_id: `2 if mode.startswith('ssh') else 1`. The core's
own SNAPSHOT_MODES table says ssh_gocryptfs needs two, pw_id 1 being the SSH
private key and pw_id 2 the encryption password. With the encryption
password in the keyring and the key passphrase not cached, the check said
True, ensure_mounted() went ahead and the core reached passwordFromUser():
there is no qt/ directory in a standard install, so it falls to getpass on
stdin with a 300 s alarm. From a worker thread tools.Alarm uses SIGALRM
outside the main thread and raises; from the main thread it freezes.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home  # noqa: E402


class FakePassword:
    """The core's password container, with only what the check reads."""

    def __init__(self, known):
        self.db = dict(known)

    def passwordFromCache(self, _service, _user):
        return None

    def passwordFromKeyring(self, _service, _user):
        return None


class PasswordSlotTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        self.cfg = self.backend.cfg
        self.pid = self.cfg.currentProfile()

    def key(self, mode, pw_id):
        service = self.cfg.keyringServiceName(self.pid, mode, pw_id)
        return f'{service}/{self.cfg.keyringUserName(self.pid)}'

    def with_passwords(self, mode, pw_ids):
        self.backend.profile_mode = lambda: mode
        self.cfg.pw = FakePassword(
            {self.key(mode, pw_id): 'secreto' for pw_id in pw_ids})

    def test_the_declared_slots_come_from_the_core(self):
        self.assertEqual(self.backend.required_password_ids('local'), [])
        self.assertEqual(
            self.backend.required_password_ids('local_gocryptfs'), [1])
        self.assertEqual(
            self.backend.required_password_ids('ssh_gocryptfs'), [1, 2])

    def test_an_ssh_key_passphrase_that_is_not_cached_blocks_the_mount(self):
        # Encryption password known, SSH private key passphrase missing.
        self.with_passwords('ssh_gocryptfs', [2])
        self.assertFalse(self.backend.password_available(),
                         'the mount would have reached getpass')
        self.assertEqual(self.backend.missing_password_ids(), [1])

    def test_both_passwords_at_hand_allow_the_mount(self):
        self.with_passwords('ssh_gocryptfs', [1, 2])
        self.assertTrue(self.backend.password_available())

    def test_a_local_encrypted_profile_needs_only_its_own(self):
        self.with_passwords('local_gocryptfs', [1])
        self.assertTrue(self.backend.password_available())
        self.with_passwords('local_gocryptfs', [])
        self.assertFalse(self.backend.password_available())

    def test_a_plain_profile_is_never_asked(self):
        self.with_passwords('local', [])
        self.assertTrue(self.backend.password_available())

    def test_the_password_fills_the_slot_that_is_missing(self):
        self.with_passwords('ssh_gocryptfs', [2])
        written = []
        self.cfg.setPassword = lambda password, **kwargs: written.append(
            (password, kwargs.get('pw_id')))
        self.cfg.save = lambda: True
        self.backend.set_profile_password('frase-de-la-clave')
        self.assertEqual(written, [('frase-de-la-clave', 1)])

    def test_an_explicit_slot_is_respected(self):
        self.with_passwords('ssh_gocryptfs', [])
        written = []
        self.cfg.setPassword = lambda password, **kwargs: written.append(
            kwargs.get('pw_id'))
        self.cfg.save = lambda: True
        self.backend.set_profile_password('secreto', pw_id=2)
        self.assertEqual(written, [2])


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PASSWORD_SLOT_TESTS_PASSED')
    else:
        raise SystemExit(1)
