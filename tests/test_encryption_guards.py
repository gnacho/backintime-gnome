"""An unreachable destination must not become a new encrypted store.

With the destination disk unplugged, list_snapshots() answered [] for the
MountError the core raises, so the "this profile already has snapshots"
guard never fired and mkdir(parents=True) built the whole mount point on the
root filesystem, where gocryptfs then initialised a store. Plugging the disk
back in hid that store under the mount and orphaned the existing snapshots
from a profile that was now local_gocryptfs.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home  # noqa: E402


class EncryptionGuardTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        self.addCleanup(self.backend.release_mount)
        # A plain local profile pointing at a destination that is not there,
        # which is what an unmounted USB disk looks like.
        self.mount_point = Path(self.home.name, 'run-media', 'DISK')
        self.destination = self.mount_point / 'backups'
        self.backend.cfg.setSnapshotsMode('local')
        self.backend.set_destination_path(str(self.destination))

    def test_the_strict_listing_tells_unreadable_from_empty(self):
        self.assertEqual(self.backend.list_snapshots(), [])
        with self.assertRaises(Exception):
            self.backend.list_snapshots_strict()

    def test_setup_refuses_while_the_destination_is_unreachable(self):
        with self.assertRaises(RuntimeError):
            self.backend.setup_local_gocryptfs(
                str(self.destination), 'secret',
                save_in_keyring=False, use_ram_cache=False)

    def test_nothing_is_written_under_the_absent_mount_point(self):
        try:
            self.backend.setup_local_gocryptfs(
                str(self.destination), 'secret',
                save_in_keyring=False, use_ram_cache=False)
        except RuntimeError:
            pass
        self.assertFalse(self.mount_point.exists(),
                         'the mount point tree was created on the local disk')
        self.assertFalse((self.destination / 'gocryptfs.conf').exists())

    def test_the_profile_is_left_untouched(self):
        try:
            self.backend.setup_local_gocryptfs(
                str(self.destination), 'secret',
                save_in_keyring=False, use_ram_cache=False)
        except RuntimeError:
            pass
        self.assertEqual(self.backend.profile_mode(), 'local')

    def test_a_missing_parent_folder_is_reported(self):
        # Even with a readable profile, the setup must create the destination
        # folder and never the tree above it.
        readable = Path(self.home.name, 'plain-backups')
        readable.mkdir()
        self.backend.set_destination_path(str(readable))
        deep = Path(self.home.name, 'absent', 'disk', 'backups')
        with self.assertRaises(RuntimeError):
            self.backend.setup_local_gocryptfs(
                str(deep), 'secret',
                save_in_keyring=False, use_ram_cache=False)
        self.assertFalse(Path(self.home.name, 'absent').exists())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ENCRYPTION_GUARD_TESTS_PASSED')
    else:
        raise SystemExit(1)
