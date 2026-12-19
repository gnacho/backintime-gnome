"""Switching profile must not leave the previous profile's mount behind.

setCurrentProfile() changes a process-wide singleton, but _mount_manager
still pointed at the old profile's mount, so ensure_mounted() returned early
and mounted() answered the wrong path. SID freezes its path at construction
from that path while _construct_path_workaround uses the new profile, so the
SIDs mix an old root with a new subpath.

Nothing exploded because the only caller chained on_change(reload=True) ->
_prepare_profile(), which releases and mounts again. That is the caller
holding an invariant that belongs to the backend, which is exactly what the
second caller will forget.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home  # noqa: E402

OLD_MOUNT = '/montaje/del/perfil/viejo'


class FakeManager:
    """Stands in for a core MountManager already holding a mount."""

    def __init__(self, path=OLD_MOUNT):
        self.path = path
        self.umounted = 0

    def umount(self):
        self.umounted += 1


class ProfileSwitchMountTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.addCleanup(self.backend.release_mount)
        self.manager = FakeManager()
        self.backend._mount_manager = self.manager
        # A second profile to switch to. setCurrentProfile() does nothing
        # at all when the profile does not exist.
        self.second = self.backend.cfg.addProfile('segundo')

    def test_the_old_mount_is_dropped(self):
        self.backend.set_current_profile(self.second)
        self.assertEqual(
            self.manager.umounted, 1,
            'the previous profile stayed mounted after the switch')

    def test_the_new_profile_is_not_told_the_old_path(self):
        self.backend.set_current_profile(self.second)
        with self.backend.mounted() as path:
            self.assertNotEqual(
                path, OLD_MOUNT,
                'the backend still reports the previous profile\'s mount, '
                'so the SIDs would mix an old root with a new subpath')

    def test_switching_with_nothing_mounted_is_harmless(self):
        self.backend._mount_manager = None
        self.backend.set_current_profile(self.second)
        self.assertEqual(str(self.backend.cfg.currentProfile()),
                         str(self.second))

    def test_the_switch_still_happens(self):
        self.backend.set_current_profile(self.second)
        self.assertEqual(str(self.backend.cfg.currentProfile()),
                         str(self.second))
        self.assertIsNone(self.backend._snapshots,
                          'the cached Snapshots object is the old profile\'s')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PROFILE_SWITCH_MOUNT_TESTS_PASSED')
    else:
        raise SystemExit(1)
