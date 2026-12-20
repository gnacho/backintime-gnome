"""Knowing whether something is mounted, on every engine (#288).

`_still_mounted()` asked the engine `tools.is_mounted(path)`, a function
that exists only on the 2.0 engine. On 1.5.5 and 1.7.0 the call raised
AttributeError, a bare `except Exception` answered False, and every
caller read that as "nothing is mounted".

What that cost, measured in a Fedora 45 container with the 1.7.0 engine,
with the fusermount shim removed so the engine's own unmount fails:

    take_snapshot returned: "[Errno 2] ... 'fusermount'"
    snapshots: 1
    gocryptfs mounts after release_mount: 1
    cleartext still reachable: ['.../backup/tmp/rescue-source/secret.txt']

A backup that succeeded reported as an error, the store left mounted,
and its decrypted view readable by anything running as that user after
the app believed it had let go of the destination.

So these tests take the 2.0-only function away and insist the answer is
still right, because that is the state of every machine the packages
install on.
"""
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as backend_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402


def requires(test, name):
    """Fail by assertion, not by AttributeError, when a piece is absent.

    Run against a tree without the fix these tests have to say what is
    missing and why it matters. A test that dies with AttributeError
    reports that a name is gone, which is not the same as reporting that
    the app cannot tell a mounted destination from an unmounted one.
    """
    test.assertTrue(
        hasattr(Backend, name),
        f'Backend has no {name}(), so the app can only answer "is this '
        'mounted?" through a function that exists on one engine (#288)')


def without_is_mounted():
    """The engines distributions ship: no tools.is_mounted at all."""
    engine = backend_module.tools
    stripped = types.SimpleNamespace(
        **{name: getattr(engine, name) for name in dir(engine)
           if not name.startswith('__') and name != 'is_mounted'})
    return mock.patch.object(backend_module, 'tools', stripped)


class StillMountedTests(unittest.TestCase):
    """The question has to be answered without the engine's help."""

    def test_a_real_mount_point_is_reported_as_mounted(self):
        # / is a mount point on any machine that can run this.
        self.assertTrue(Backend._still_mounted('/'))

    def test_a_real_mount_point_is_still_found_without_the_engine(self):
        # The regression in one line: this returned False on 1.5.5 and
        # 1.7.0, so the unmount fallbacks found nothing to clear.
        with without_is_mounted():
            self.assertFalse(hasattr(backend_module.tools, 'is_mounted'))
            self.assertTrue(Backend._still_mounted('/'))

    def test_an_ordinary_directory_is_not_a_mount_point(self):
        with without_is_mounted():
            self.assertFalse(Backend._still_mounted(os.path.dirname(__file__)))

    def test_a_path_that_does_not_exist_is_not_mounted(self):
        with without_is_mounted():
            self.assertFalse(
                Backend._still_mounted('/nonexistent-mountpoint-288'))

    def test_the_kernel_list_is_what_decides(self):
        """Agreement with /proc/self/mountinfo, not just a stat.

        is_mount() is a false positive on btrfs subvolumes (upstream
        #2487), which is why the 2.0 engine checks the kernel's list
        too and why this does the same instead of trusting the stat.
        """
        requires(self, '_in_mountinfo')
        self.assertTrue(Backend._in_mountinfo(Path('/')))
        self.assertFalse(Backend._in_mountinfo(Path('/nonexistent-288')))

    def test_an_unreadable_kernel_list_falls_back_to_the_stat(self):
        requires(self, '_in_mountinfo')
        with mock.patch.object(Backend, '_in_mountinfo', return_value=None):
            self.assertTrue(Backend._still_mounted('/'))
            self.assertFalse(Backend._still_mounted('/nonexistent-288'))

    def test_a_wedged_mount_counts_as_mounted(self):
        """"Transport endpoint is not connected" is still in the way.

        The FUSE daemon is gone but the mount entry remains, and that is
        precisely something to unmount: answering False there leaves it
        forever.
        """
        requires(self, '_in_mountinfo')
        broken = mock.Mock()
        broken.is_mount.side_effect = OSError(107, 'Transport endpoint')
        broken.resolve.side_effect = OSError(107, 'Transport endpoint')
        with mock.patch.object(backend_module.pathlib, 'Path',
                               return_value=broken):
            with mock.patch.object(Backend, '_in_mountinfo',
                                   return_value=None):
                self.assertTrue(Backend._still_mounted('/whatever'))
            with mock.patch.object(Backend, '_in_mountinfo',
                                   return_value=False):
                self.assertTrue(Backend._still_mounted('/whatever'))


class ReleaseEngineMountTests(unittest.TestCase):
    """Letting go of the destination without asking the engine for it."""

    def test_the_backend_can_release_a_mount_it_did_not_create(self):
        self.assertTrue(hasattr(Backend, 'release_engine_mount'))

    def test_the_rescue_releases_the_mount_and_reports_the_backup_it_found(
            self):
        """The whole of #288 in one run, with the engine standing in.

        The rescue used to ask the engine for its manager::

            manager = getattr(sn, 'mount_manager', None)

        `Snapshots.mount_manager` exists only on the 2.0 engine, so on
        every engine a distribution ships that answered None, nothing
        was unmounted, and the backup that had just been written was
        reported as a failure. Note that the stand-in engine below has
        no `mount_manager` either: that is the point of it.
        """
        requires(self, 'release_engine_mount')
        backend = Backend.__new__(Backend)
        backend.cfg = object()
        backend._mount_manager = None
        backend._snapshots = None

        class LegacyEngineSnapshots:
            """1.x: no mount_manager, and an unmount that cannot run."""

            def __init__(self, cfg):
                pass

            def backup(self, force=False):
                raise FileNotFoundError(
                    2, 'No such file or directory', 'fusermount')

        listings = [[], ['/dest/20261220-170000-000']]
        with mock.patch.object(backend_module.snapshots, 'Snapshots',
                               LegacyEngineSnapshots):
            with mock.patch.object(Backend, 'profile_mode',
                                   return_value='local_gocryptfs'):
                with mock.patch.object(Backend, 'release_mount'), \
                        mock.patch.object(Backend, 'ensure_mounted',
                                          return_value=(True, None)):
                    with mock.patch.object(
                            Backend, 'list_snapshots',
                            side_effect=lambda: [
                                types.SimpleNamespace(path=lambda p=p: p)
                                for p in listings.pop(0)]):
                        with mock.patch.object(
                                Backend, 'release_engine_mount',
                                return_value=True) as release:
                            error = backend.take_snapshot()
        self.assertIsNone(error, 'a backup that is on disk is not an error')
        release.assert_called_once_with()

    def test_releasing_builds_a_manager_from_the_destination(self):
        requires(self, 'release_engine_mount')
        backend = Backend.__new__(Backend)
        backend.cfg = object()
        backend._mount_manager = 'something stale'
        backend._snapshots = 'a stale handle'
        manager = mock.Mock(path='/tmp/mountpoint-288')
        with mock.patch.object(backend_module, 'create_mount_manager',
                               return_value=manager) as create:
            with mock.patch.object(Backend, 'profile_mode',
                                   return_value='local_gocryptfs'):
                with mock.patch.object(Backend, 'manager_layers',
                                       return_value=[manager.path]):
                    with mock.patch.object(Backend, '_still_mounted',
                                           return_value=False):
                        released = backend.release_engine_mount()
        self.assertTrue(released)
        create.assert_called_once()
        manager.umount.assert_called_once()
        self.assertIsNone(backend._mount_manager)
        self.assertIsNone(backend._snapshots)

    def test_a_mount_that_will_not_go_is_reported_rather_than_claimed(self):
        requires(self, 'release_engine_mount')
        backend = Backend.__new__(Backend)
        backend.cfg = object()
        backend._mount_manager = None
        backend._snapshots = None
        manager = mock.Mock(path='/tmp/mountpoint-288')
        manager.umount.side_effect = FileNotFoundError(
            2, 'No such file or directory', 'fusermount')
        with mock.patch.object(backend_module, 'create_mount_manager',
                               return_value=manager):
            with mock.patch.object(Backend, 'profile_mode',
                                   return_value='local_gocryptfs'):
                with mock.patch.object(Backend, 'manager_layers',
                                       return_value=[manager.path]):
                    with mock.patch.object(Backend, '_still_mounted',
                                           return_value=True):
                        released = backend.release_engine_mount()
        self.assertFalse(released)


class MountedContextTests(unittest.TestCase):
    """Reading the destination must not break what it reads."""

    def _backend(self):
        backend = Backend.__new__(Backend)
        backend.cfg = object()
        backend._mount_manager = None
        backend._snapshots = None
        backend._mount_lock = mock.MagicMock()
        return backend

    def test_a_mount_somebody_else_holds_is_left_alone(self):
        """The engine owns a mount during a backup.

        Tearing it out from under the backup is wrong on any engine, and
        on one whose unmount cannot run it is not even possible: the
        attempt raised from the cleanup and took the result with it.
        """
        backend = self._backend()
        manager = mock.Mock(path='/tmp/mountpoint-288')
        with mock.patch.object(backend_module, 'create_mount_manager',
                               return_value=manager):
            with mock.patch.object(Backend, 'profile_mode',
                                   return_value='local_gocryptfs'):
                with mock.patch.object(Backend, '_still_mounted',
                                       return_value=True):
                    with backend.mounted() as path:
                        self.assertEqual(path, manager.path)
        manager.mount.assert_not_called()
        manager.umount.assert_not_called()

    def test_a_failing_unmount_does_not_destroy_a_reading_that_worked(self):
        backend = self._backend()
        manager = mock.Mock(path='/tmp/mountpoint-288')
        manager.umount.side_effect = FileNotFoundError(
            2, 'No such file or directory', 'fusermount')
        with mock.patch.object(backend_module, 'create_mount_manager',
                               return_value=manager):
            with mock.patch.object(Backend, 'profile_mode',
                                   return_value='local_gocryptfs'):
                with mock.patch.object(Backend, '_still_mounted',
                                       return_value=False):
                    with mock.patch.object(Backend, 'ensure_mount_root'):
                        try:
                            with backend.mounted() as path:
                                seen = path
                        except Exception as exc:  # noqa: BLE001
                            self.fail(
                                'the failure to unmount was thrown over a '
                                f'reading that had already worked: {exc!r}')
        self.assertEqual(seen, manager.path)
        self.assertIn('fusermount',
                      getattr(backend, 'last_unmount_error', '') or '')


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=1).result
    print('MOUNT_STATE_TESTS_PASSED' if result.wasSuccessful()
          else 'MOUNT_STATE_TESTS_FAILED')
    sys.exit(0 if result.wasSuccessful() else 1)
