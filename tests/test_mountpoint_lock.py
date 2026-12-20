"""A mount another process is using is left alone (#204).

The core keeps one lock file per PID next to the mount point and skips
the unmount while a foreign one is alive::

    if not self._mountpoint_locks_active():
        self.encryptor.umount()
        self.backend.umount()
    else:
        logger.info('Skipping unmount, because mountpoint ... in use')

(core ``mount/__init__.py``). That is how a running backup says "not
yet". It says it to the log only, so from the outside the layer that was
left behind looks exactly like a mount that refused to go, and
``unmount_manager()`` forced ``fusermount`` on it.

Measured before the fix, on a real local_gocryptfs mount with a live
``sleep`` PID written as a foreign lock::

    el core ve locks activos: True
    montadas antes:  ['.../mnt/e229fcfd6fb0/mountpoint']
    montadas despues: []
    VEREDICTO: FUERZA el desmontaje pese al lock

and after it::

    montadas despues: ['.../mnt/30ecb05efcad/mountpoint']
    VEREDICTO: respeta el lock

With a scheduled backup running, the first one is the mount pulled out
from under it.

These tests mount for real, because the thing being measured is what is
still mounted afterwards. The lock is a file named after a PID, so a
live ``sleep`` is enough to play the other process.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend

from helpers import isolated_home


class RealMountTests(unittest.TestCase):
    """What is left mounted, measured on a mount that exists."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        if not Path('/usr/bin/gocryptfs').exists() and \
                not Path('/bin/gocryptfs').exists():
            self.skipTest('gocryptfs is not installed')
        destination = Path(self.home.name, 'destino')
        destination.mkdir()
        try:
            self.backend.setup_local_gocryptfs(
                str(destination), 'secreta', use_ram_cache=True)
        except Exception as exc:          # noqa: BLE001
            self.skipTest(f'could not set an encrypted profile up: {exc}')
        ok, problem = self.backend.ensure_mounted()
        if not ok:
            self.skipTest(f'could not mount: {problem}')
        self.manager = self.backend._mount_manager
        self.layers = [str(path)
                       for path in Backend.manager_layers(self.manager)]
        self.addCleanup(self.force_unmount)

    def force_unmount(self):
        """Leave nothing mounted behind, whatever the test decided.

        Through the backend's own helper rather than a bare ``fusermount``.
        That name is the FUSE2 binary and FUSE3 ships ``fusermount3``, so
        the literal call only worked on a machine with ``fuse2`` installed
        for unrelated reasons and raised FileNotFoundError everywhere else,
        the runner included. ``_fusermount`` resolves either binary, which
        is what the app does when it unmounts for real, and it is bounded
        in time, which matters for a cleanup that runs after a test has
        already wedged the mount on purpose.
        """
        for layer in self.layers:
            if Backend._still_mounted(layer):
                Backend._fusermount(layer, lazy=True)

    def mounted(self):
        return [layer for layer in self.layers
                if Backend._still_mounted(layer)]

    def foreign_lock(self, alive=True):
        """A lock file owned by another process, like a running backup."""
        lock = getattr(self.manager, '_lock_mountpoint', None)
        if not lock:
            raise AssertionError(
                'this mount has no mountpoint lock, so there is nothing '
                'for another process to hold and the measurement means '
                'nothing')
        if alive:
            sleeper = subprocess.Popen(['sleep', '300'])
            self.addCleanup(sleeper.kill)
            pid = sleeper.pid
        else:
            # A PID that has already gone: the core calls this stale and
            # removes it, and we must not treat it as held.
            dead = subprocess.Popen(['true'])
            dead.wait()
            pid = dead.pid
        path = Path(lock).parent / f'{pid}.lock'
        path.write_text(str(pid))
        return path

    def unmount(self):
        try:
            Backend.unmount_manager(self.manager)
        except Exception as exc:          # noqa: BLE001
            raise AssertionError(
                f'unmounting a destination another process is using '
                f'reported a failure: {exc}') from exc

    # -- the premise -----------------------------------------------------

    def test_the_core_sees_the_foreign_lock(self):
        """Without this the rest measures a lock nobody noticed."""
        self.foreign_lock()
        self.assertTrue(
            self.manager._mountpoint_locks_active(),
            'the core did not see the foreign lock, so it would not skip '
            'the unmount and there is nothing to respect')

    def test_the_mount_is_really_there_to_begin_with(self):
        self.assertTrue(self.mounted())

    # -- held by someone else --------------------------------------------

    def test_a_held_mount_is_left_alone(self):
        self.foreign_lock()
        before = self.mounted()
        self.unmount()
        self.assertEqual(
            self.mounted(), before,
            'the mount was forced out from under the process that was '
            'using it')

    def test_a_held_mount_is_not_reported_as_a_failure(self):
        """It is still mounted on purpose, which is not an error."""
        self.foreign_lock()
        self.unmount()          # raises through the helper if it failed

    def test_the_question_is_asked_before_umount(self):
        """umount() releases our own lock and blanks _lock_mountpoint.

        Asked afterwards, the core's own check answers False no matter
        who else is in there, so the order is the whole fix.
        """
        self.foreign_lock()
        asked = []
        real_umount = self.manager.umount

        def umount():
            asked.append('umount')
            return real_umount()

        real_check = self.manager._mountpoint_locks_active

        def check():
            asked.append('check')
            return real_check()

        with mock.patch.object(self.manager, 'umount', umount), \
             mock.patch.object(self.manager, '_mountpoint_locks_active',
                               check):
            self.unmount()
        self.assertTrue(asked, 'neither the lock nor the unmount was used')
        self.assertEqual(
            asked[0], 'check',
            'the locks were read after umount(), where the core always '
            'answers False')

    # -- nobody else there ------------------------------------------------

    def test_an_unheld_mount_is_unmounted(self):
        """The ordinary case must not be sacrificed to the fix."""
        self.unmount()
        self.assertEqual(
            self.mounted(), [],
            'the destination stayed mounted with nobody holding it')

    def test_a_stale_lock_does_not_hold_the_mount(self):
        self.foreign_lock(alive=False)
        self.unmount()
        self.assertEqual(
            self.mounted(), [],
            'a lock left behind by a process that is gone kept the '
            'destination mounted for good')

    def test_our_own_lock_does_not_hold_the_mount(self):
        """The core ignores its own PID, and so must this."""
        lock = Path(self.manager._lock_mountpoint).parent \
            / f'{os.getpid()}.lock'
        lock.write_text(str(os.getpid()))
        self.unmount()
        self.assertEqual(self.mounted(), [])


class HeldByOthersTests(unittest.TestCase):
    """The helper answers safely for managers it does not understand."""

    def judge(self, manager):
        method = getattr(Backend, '_mountpoint_held_by_others', None)
        if method is None:
            raise AssertionError(
                'there is no Backend._mountpoint_held_by_others(): nothing '
                'asks whether another process is using the mount, so '
                'unmount_manager() forces fusermount on a layer the core '
                'skipped on purpose')
        return method(manager)

    def test_a_manager_without_the_check_is_not_held(self):
        class Old:
            pass

        self.assertFalse(self.judge(Old()))

    def test_a_check_that_raises_is_not_held(self):
        """A changed core must not stop us from unmounting at all."""
        class Broken:
            def _mountpoint_locks_active(self):
                raise RuntimeError('the core changed')

        self.assertFalse(self.judge(Broken()))

    def test_a_held_manager_is_reported(self):
        class Held:
            def _mountpoint_locks_active(self):
                return True

        self.assertTrue(self.judge(Held()))


class SetupUnmountTests(unittest.TestCase):
    """A setup that cannot let go of its destination records why."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')

    def test_the_backend_has_somewhere_to_record_it(self):
        self.assertIsNone(self.backend.last_unmount_error)

    def stuck_manager(self):
        """A manager that will not let go of its destination."""
        class Stuck:
            path = '/destino'

            def umount(self):
                raise RuntimeError('fusermount: no se soltó')

        return Stuck()

    def call(self, manager):
        method = getattr(self.backend, 'unmount_after_setup', None)
        if method is None:
            raise AssertionError(
                'there is no Backend.unmount_after_setup(): both setups '
                'swallow a destination they could not unmount in a bare '
                'logger.debug, where nothing but the log can see it')
        return method(manager)

    def test_a_failed_setup_unmount_is_recorded(self):
        """It used to be a logger.debug and nothing else."""
        self.assertFalse(self.call(self.stuck_manager()))
        self.assertEqual(
            self.backend.last_unmount_error, 'fusermount: no se soltó',
            'a destination the setup could not unmount was only written '
            'to a debug line')

    def test_it_does_not_raise_at_the_caller(self):
        """The setup already worked: this must not turn into a failure."""
        self.call(self.stuck_manager())      # an exception fails the test

    def test_a_clean_unmount_records_nothing(self):
        class Clean:
            path = '/destino'

            def umount(self):
                pass

        self.assertTrue(self.call(Clean()))
        self.assertIsNone(self.backend.last_unmount_error)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('MOUNTPOINT_LOCK_TESTS_PASSED')
    else:
        raise SystemExit(1)
