"""Releasing the mount must be bounded in time and honest about failing.

The fallback `fusermount3 -u` ran with no timeout, and on a wedged FUSE
mount (sshfs with the server gone, gocryptfs over a yanked disk) it blocks
for as long as the daemon takes to answer. release_mount() is called from
the GTK thread while the window is closing, so the app hung on exit.

On top of that, `except Exception: pass` with `finally: _mount_manager =
None` left the FUSE mount alive while the backend believed there was none:
the decrypted view of the backups stayed readable after the app exited and
the next ensure_mounted() found a busy mount point. The core's
SSHBackend.umount() ignores the return code of its helper, so a failed
unmount did not even raise.
"""
import subprocess
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as backend_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home  # noqa: E402


class FakeManager:
    """A core mount manager, with the failure mode under test."""

    def __init__(self, behaviour='ok', path='/tmp/bitgnome-fake-mountpoint'):
        self.behaviour = behaviour
        self.path = path
        self.calls = 0
        self.released = threading.Event()

    def umount(self):
        self.calls += 1
        if self.behaviour == 'hang':
            self.released.wait(10)
        elif self.behaviour == 'raise':
            raise OSError(5, 'Input/output error')


def fake_completed(returncode=0):
    return types.SimpleNamespace(returncode=returncode, stdout='', stderr='')


def mounted(value):
    """Patch the mount check, which needs a real mount point otherwise."""
    return mock.patch.object(Backend, '_still_mounted',
                             staticmethod(lambda path: value))


class UnmountTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()

    def test_the_fallback_unmount_is_bounded_in_time(self):
        seen = {}

        def fake_run(args, **kwargs):
            seen['args'] = args
            seen['timeout'] = kwargs.get('timeout')
            return fake_completed()

        with mock.patch.object(backend_module.subprocess, 'run', fake_run), \
                mock.patch.object(backend_module.shutil, 'which',
                                  lambda name: '/usr/bin/fusermount3'):
            self.assertTrue(Backend._fusermount('/tmp/mp'))
        self.assertEqual(seen['timeout'], backend_module.UNMOUNT_TIMEOUT)
        self.assertIn('-u', seen['args'])

    def test_a_timed_out_unmount_falls_back_to_a_lazy_detach(self):
        attempts = []

        def fake_run(args, **kwargs):
            attempts.append(args[1])
            if args[1] == '-u':
                raise subprocess.TimeoutExpired(args, kwargs.get('timeout'))
            return fake_completed()

        with mock.patch.object(backend_module.subprocess, 'run', fake_run), \
                mock.patch.object(backend_module.shutil, 'which',
                                  lambda name: '/usr/bin/fusermount3'), \
                mounted(True):
            Backend.unmount_manager(FakeManager('raise'))
        self.assertEqual(attempts, ['-u', '-uz'])

    def test_a_wedged_unmount_does_not_block_the_caller(self):
        # Called without arguments on purpose: this is what the GTK thread
        # does while the window closes, and it used to wait for a FUSE
        # daemon that never answers.
        manager = FakeManager('hang')
        self.addCleanup(manager.released.set)
        self.backend._mount_manager = manager
        original = getattr(backend_module, 'RELEASE_TIMEOUT', None)
        backend_module.RELEASE_TIMEOUT = 0.2
        self.addCleanup(setattr, backend_module, 'RELEASE_TIMEOUT', original)
        start = time.monotonic()
        released = self.backend.release_mount()
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 5, 'release_mount() blocked the caller')
        self.assertFalse(released)
        self.assertIs(self.backend._mount_manager, manager,
                      'the backend claimed there was no mount')
        self.assertTrue(self.backend.last_unmount_error)

    def test_a_failed_unmount_keeps_the_mount(self):
        manager = FakeManager('raise')
        self.backend._mount_manager = manager
        with mock.patch.object(backend_module.shutil, 'which',
                               lambda name: None), mounted(True):
            self.assertFalse(self.backend.release_mount(timeout=5))
        self.assertIs(self.backend._mount_manager, manager)

    def test_a_silent_core_failure_is_detected(self):
        # SSHBackend.umount() ignores the return code of its helper, so the
        # call returns while the mount point is still mounted.
        with mock.patch.object(backend_module.shutil, 'which',
                               lambda name: None), mounted(True):
            with self.assertRaises(Exception):
                Backend.unmount_manager(FakeManager('ok'))

    def test_a_clean_unmount_clears_the_mount(self):
        manager = FakeManager('ok')
        self.backend._mount_manager = manager
        with mounted(False):
            self.assertTrue(self.backend.release_mount(timeout=5))
        self.assertIsNone(self.backend._mount_manager)
        self.assertIsNone(self.backend.last_unmount_error)
        self.assertEqual(manager.calls, 1)

    def test_releasing_without_a_mount_is_a_no_op(self):
        self.assertTrue(self.backend.release_mount())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('UNMOUNT_TESTS_PASSED')
    else:
        raise SystemExit(1)
