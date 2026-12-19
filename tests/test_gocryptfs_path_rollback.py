"""A failed encrypted setup must not keep the destination it failed on.

setup_local_gocryptfs() writes setSnapshotsMode('local_gocryptfs') and
setLocalGocryptfsPath(destination) before mounting. Its rollback restores
the mode first and then calls set_destination_path(previous_path), which
writes the setting of the mode just restored: for a 'local' profile that
is snapshots.path, so the gocryptfs path kept pointing at the destination
that failed.

Nothing is saved by the rollback itself, but Config.save() writes the whole
profile, so the next save from any other screen freezes it on disk.
Measured on the previous commit, after one failed setup and one later
save:

    profile1.snapshots.local_gocryptfs.path=/tmp/.../cifrado
    profile1.snapshots.mode=local

The profile then declares an encrypted store that was never initialised.

The configuration is read through cfg.localGocryptfsPath() rather than
through the helper this fix adds, so the assertions run against the old
code instead of dying with AttributeError.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as backend_module  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class Boom(RuntimeError):
    pass


class FakeManager:
    """A mount manager that fails at mount(), after the writes."""

    path = None

    def mount(self):
        raise Boom('the store could not be mounted')

    def umount(self):
        return None


class RollbackTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.backend = self.app.backend
        self.cfg = self.backend.cfg
        if self.cfg is None:
            self.skipTest('the Back In Time core is not available')
        if not hasattr(self.cfg, 'localGocryptfsPath'):
            self.skipTest('this core has no gocryptfs mode')
        self.profile = self.backend.current_profile()
        self.destination = str(Path(self.home.name, 'cifrado'))
        Path(self.destination).mkdir(parents=True, exist_ok=True)

        # The setup reads the current destination first, which builds a
        # mount manager too: without this the failure would land before
        # the writes and there would be nothing to roll back.
        self.backend.list_snapshots_strict = lambda *_a, **_k: []
        self.original_create = backend_module.mount.MountManager.create
        backend_module.mount.MountManager.create = staticmethod(
            lambda _cfg: FakeManager())
        self.addCleanup(self._restore)

    def _restore(self):
        backend_module.mount.MountManager.create = self.original_create

    def stored_path(self):
        return str(self.cfg.localGocryptfsPath(self.profile))

    def attempt(self):
        with self.assertRaises(Exception):
            self.backend.setup_local_gocryptfs(self.destination, 'secreta')

    def test_the_path_goes_back_to_what_it_was(self):
        before = self.stored_path()
        self.attempt()
        self.assertEqual(
            self.stored_path(), before,
            'the profile still points at the destination the setup failed on')

    def test_an_earlier_encrypted_path_is_not_replaced(self):
        # A profile that already carries a path from a previous attempt:
        # the failed destination must not overwrite it either.
        earlier = str(Path(self.home.name, 'anterior'))
        self.cfg.setLocalGocryptfsPath(earlier, self.profile)
        self.attempt()
        self.assertEqual(self.stored_path(), earlier)

    def test_the_mode_goes_back_too(self):
        self.attempt()
        self.assertEqual(self.backend.profile_mode(), 'local')

    def test_a_later_save_does_not_freeze_the_failed_destination(self):
        self.attempt()
        self.cfg.save()
        config = Path(self.home.name, '.config', 'backintime', 'config')
        self.assertTrue(config.is_file(), 'the configuration was not written')
        body = config.read_text(errors='replace')
        offenders = [line for line in body.splitlines()
                     if self.destination in line]
        self.assertEqual(
            offenders, [],
            'the destination the setup failed on was written to disk')

    def test_the_failure_is_still_reported(self):
        # The rollback must not swallow the error it is rolling back from.
        with self.assertRaises(Exception) as caught:
            self.backend.setup_local_gocryptfs(self.destination, 'secreta')
        self.assertIn('mount', str(caught.exception).lower())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('GOCRYPTFS_PATH_ROLLBACK_TESTS_PASSED')
    else:
        raise SystemExit(1)
