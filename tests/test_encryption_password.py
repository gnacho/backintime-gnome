"""Keeping an encrypted profile's password on an engine without 2.0's wrapper.

The encryption dialog allows a blank password field for a profile that
is already encrypted - that is how someone says "keep the current one",
and the field is relabelled for it (``encryption.py``: ``self.existing =
'gocryptfs' in mode or 'encfs' in mode``, then ``if not password and not
self.existing``). That branch read the stored password with
``cfg.get_encryption_password()``, which 2.0 added and 1.7.0 does not
have.

Measured on ``fedora:45`` with the release rpm installed and the app
tree overlaid, a profile switched to ``local_gocryptfs`` and its
settings re-saved with the field blank::

    supports_gocryptfs: True
    can_set_up_gocryptfs: True
    has get_encryption_password: False
    has password(): True
    AttributeError: 'Config' object has no attribute
        'get_encryption_password'
    raised at: 1270 of /usr/share/backintime-gnome/bitgnome/backend.py

and after the change, on the same image::

    required_password_ids: [1]
    the helper reads back the stored password: True

That the mode is reachable at all on 1.7.0 is not an assumption either:
the engine declares ``local_gocryptfs`` in its ``SNAPSHOT_MODES``, and
since #275 ``can_set_up_gocryptfs()`` answers True there, which is what
the wizard gates its encryption offer on.

Which pw_id carries the encryption password differs between the two
encrypted modes - ``ssh_gocryptfs`` uses 1 for the SSH key and 2 for the
encryption password - so it is read off the core's own table rather than
written down here. That is what the last two tests are about.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def password_reader(test):
    """The method under test, or a failure that says what is missing.

    Looked up with getattr rather than called directly so that a tree
    without it fails by assertion: reporting that an attribute is absent
    is not the same as reporting that an engine without 2.0's wrapper
    cannot keep an encrypted profile's password.
    """
    from bitgnome.backend import Backend

    reader = getattr(Backend, 'encryption_password', None)
    test.assertIsNotNone(
        reader,
        'Backend has no encryption_password(), so the stored password is '
        'read with cfg.get_encryption_password() - a name 1.7.0 does not '
        'have, which is an AttributeError shown to the user as the reason '
        'encryption could not be prepared (#310)')
    return reader


# The shape of SNAPSHOT_MODES, from the engines: (mounttools, label,
# need_pw|lbl_pw_1, need_2_pw|lbl_pw_2). A local encrypted store declares
# one password, a remote one declares two.
MODES_170 = {
    'local': ('local', 'Local'),
    'local_gocryptfs': ('local_gocryptfs', 'Local encrypted', 'Password'),
    'ssh': ('ssh', 'SSH', 'Key passphrase'),
}
MODES_20 = {
    'local': ('local', 'Local'),
    'local_gocryptfs': ('local_gocryptfs', 'Local encrypted', 'Password'),
    'ssh': ('ssh', 'SSH', 'Key passphrase'),
    'ssh_gocryptfs': ('ssh_gocryptfs', 'SSH encrypted',
                      'Key passphrase', 'Encryption password'),
}


class Engine170:
    """Fedora's core: gocryptfs over local paths, no 2.0 wrapper."""

    def __init__(self, mode='local_gocryptfs', stored=None, modes=None):
        self.SNAPSHOT_MODES = dict(MODES_170 if modes is None else modes)
        self._mode = mode
        self._stored = stored or {}
        self.asked = []

    def snapshotsMode(self, profile_id=None):
        return self._mode

    def currentProfile(self):
        return '2'

    def password(self, parent=None, profile_id=None, mode=None, pw_id=1,
                 only_from_keyring=False):
        self.asked.append(
            {'profile_id': profile_id, 'mode': mode, 'pw_id': pw_id,
             'only_from_keyring': only_from_keyring})
        return self._stored.get((mode, pw_id))


class Engine20(Engine170):
    """This machine's core, which has the wrapper."""

    def __init__(self, mode='local_gocryptfs', stored=None, wrapped=None):
        super().__init__(mode=mode, stored=stored, modes=MODES_20)
        self._wrapped = wrapped
        self.wrapper_calls = 0

    def get_encryption_password(self):
        self.wrapper_calls += 1
        return self._wrapped


class EngineWithNeither:
    """Neither name, which no engine here is - and must not raise."""

    SNAPSHOT_MODES = dict(MODES_170)

    def snapshotsMode(self, profile_id=None):
        return 'local_gocryptfs'

    def currentProfile(self):
        return '2'


class ReadingTheStoredPasswordTests(unittest.TestCase):
    def setUp(self):
        from helpers import isolated_home
        from bitgnome.backend import Backend
        self.home = isolated_home(self)
        password_reader(self)
        self.backend = Backend()

    def read(self, engine, mode=None):
        self.backend.cfg = engine
        return self.backend.encryption_password(mode)

    def test_the_engine_without_the_wrapper_is_asked_through_password(self):
        engine = Engine170(
            stored={('local_gocryptfs', 1): 'canary-secret'})
        self.assertEqual(
            self.read(engine), 'canary-secret',
            'the stored password was not found on 1.7.0, so re-saving an '
            'encrypted profile with the field blank loses it')

    def test_the_wrapper_is_used_where_the_engine_has_one(self):
        engine = Engine20(wrapped='from-the-wrapper',
                          stored={('local_gocryptfs', 1): 'not-this-one'})
        self.assertEqual(self.read(engine), 'from-the-wrapper')
        self.assertEqual(engine.wrapper_calls, 1)
        self.assertEqual(
            engine.asked, [],
            'the engine has its own wrapper and it was bypassed, so 2.0 '
            'now takes a different path from the one it shipped with')

    def test_a_core_with_neither_name_answers_nothing(self):
        self.assertIsNone(
            self.read(EngineWithNeither()),
            'a core with neither name raised instead of answering None, '
            'and this runs inside a worker whose error text is shown')

    def test_no_config_at_all_answers_nothing(self):
        self.backend.cfg = None
        self.assertIsNone(self.backend.encryption_password())

    def test_the_password_is_not_restricted_to_the_keyring(self):
        """The cache counts too.

        2.0's wrapper asks with ``only_from_keyring=False`` and the
        dialog's blank field is backed by whatever store the password
        landed in - the in-memory db during a session, the RAM cache, or
        the keyring. Asking only the keyring would answer None for a
        profile set up minutes earlier.
        """
        engine = Engine170(stored={('local_gocryptfs', 1): 'secret'})
        self.read(engine)
        self.assertEqual(len(engine.asked), 1)
        self.assertFalse(engine.asked[0]['only_from_keyring'])

    def test_the_profile_is_named_rather_than_left_to_the_default(self):
        engine = Engine170(stored={('local_gocryptfs', 1): 'secret'})
        self.read(engine)
        self.assertEqual(engine.asked[0]['profile_id'], '2')


class PasswordSlotTests(unittest.TestCase):
    """Which pw_id is the encryption one, asked of the core's table."""

    def setUp(self):
        from helpers import isolated_home
        from bitgnome.backend import Backend
        self.home = isolated_home(self)
        password_reader(self)
        self.backend = Backend()

    def slot_asked_for(self, engine, mode=None):
        self.backend.cfg = engine
        self.backend.encryption_password(mode)
        self.assertTrue(engine.asked, 'the engine was never asked')
        return engine.asked[-1]['pw_id']

    def test_a_local_store_asks_for_the_first_slot(self):
        engine = Engine170(mode='local_gocryptfs')
        self.assertEqual(self.slot_asked_for(engine), 1)

    def test_a_remote_store_asks_for_the_second_slot(self):
        """Not the first, which is the SSH key passphrase.

        ``ssh_gocryptfs`` declares two passwords and numbers them the
        other way round from the local mode. Asking for slot 1 there
        would hand the SSH key passphrase over as the encryption
        password and re-initialize the store with it.
        """
        # Without the wrapper on purpose: 2.0 has both the mode and the
        # wrapper, so the slot choice only matters on the path that has
        # to make it. The table is 2.0's, read from the engine.
        engine = Engine170(mode='ssh_gocryptfs', modes=MODES_20,
                           stored={('ssh_gocryptfs', 2): 'encryption',
                                   ('ssh_gocryptfs', 1): 'ssh-key'})
        self.assertEqual(
            self.slot_asked_for(engine, 'ssh_gocryptfs'), 2,
            'the SSH key passphrase slot was asked for instead of the '
            'encryption one')

    def test_the_slot_comes_from_the_core_rather_than_from_here(self):
        """A core that declares them differently is followed, not corrected.

        The table is the core's own; hard-coding the numbers here is how
        a future renumbering becomes a store re-initialized with the
        wrong secret.
        """
        renumbered = dict(MODES_170)
        renumbered['local_gocryptfs'] = (
            'local_gocryptfs', 'Local encrypted', '', 'Password')
        engine = Engine170(mode='local_gocryptfs', modes=renumbered,
                           stored={('local_gocryptfs', 2): 'secret'})
        self.assertEqual(self.slot_asked_for(engine), 2)

    def test_a_mode_the_core_does_not_list_still_gets_a_slot(self):
        engine = Engine170(mode='local_gocryptfs', modes={},
                           stored={('local_gocryptfs', 1): 'secret'})
        self.assertEqual(self.slot_asked_for(engine), 1)


class CallSiteTests(unittest.TestCase):
    """The two places that read the password back must go through it.

    A helper nobody calls fixes nothing, and this bug was in the call
    rather than in the idea.
    """

    def setUp(self):
        self.source = (Path(__file__).resolve().parents[1]
                       / 'bitgnome' / 'backend.py').read_text()

    def test_nothing_calls_the_2_0_only_name_on_the_config(self):
        self.assertNotIn(
            'self.cfg.get_encryption_password(', self.source,
            'the engine is still asked directly for a name only 2.0 has, '
            'which is an AttributeError on Fedora (#310)')

    def test_both_setup_paths_read_the_password_through_the_helper(self):
        self.assertEqual(
            self.source.count('self.encryption_password(previous_mode)'), 2,
            'the local and the remote encrypted setup paths both keep an '
            'existing password when the field is left blank, and both have '
            'to read it the same way')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ENCRYPTION_PASSWORD_TESTS_PASSED')
    else:
        raise SystemExit(1)
