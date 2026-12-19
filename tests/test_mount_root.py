"""The first mount in a fresh home works (#207).

Three facts in the installed core (2.0.0-rc2):

- ``config.py:144``: ``tools.makeDirs(self._LOCAL_MOUNT_ROOT)`` is
  commented out, so the core no longer creates the directory.
- ``mount/__init__.py:416``: ``_process_lock()`` writes
  ``<mount_root>/<pid>.lock`` without creating the parent.
- ``password.py:37``: the password cache does ``mkdir`` on a folder
  inside that same directory, and ``_ensure_password_cache()`` returns
  at once when ``passwordUseCache()`` is false.

So it worked by accident. With the cache off, and on a home that never
completed a backup, every mount died with ``[Errno 2]`` and a path
nobody recognises. The guided encrypted setup turns the cache off while
it runs, which is where that error is least welcome.

Measured in a fresh home, same code, only the password settings differ::

    nothing touched:    mnt before=False  mount=ok           after=True
    password cache OFF: mnt before=False  FileNotFoundError  after=False
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend

from helpers import isolated_home


class MountRootTests(unittest.TestCase):

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.root = Path(self.home.name, '.local/share/backintime/mnt')
        if self.root.exists():
            self.skipTest('this home already has a mount root')

    def cache_off(self):
        """What the guided setup does to the profile while it works."""
        mode = self.backend.profile_mode()
        self.backend.cfg.setPasswordSave(False, mode=mode)
        self.backend.cfg.setPasswordUseCache(False, mode=mode)

    def ensure(self):
        method = getattr(self.backend, 'ensure_mount_root', None)
        if method is None:
            raise AssertionError(
                'there is no Backend.ensure_mount_root(): nothing creates '
                'the directory the core writes its mount lock into, so the '
                'first mount of a fresh home fails with [Errno 2]')
        return method()

    def explain(self, what, call):
        """Run a mount and turn the raw OS error into a sentence.

        The defect surfaces as FileNotFoundError from deep inside the
        core, so without this the measurement reads as a broken test
        instead of as the bug it is.
        """
        try:
            return call()
        except FileNotFoundError as exc:
            raise AssertionError(
                f'{what} failed on a fresh home with the password cache '
                f'off: {exc}. Nobody created the directory the core '
                f'writes its mount lock into') from exc

    # -- the directory ---------------------------------------------------

    def test_the_mount_root_is_created(self):
        self.assertEqual(self.ensure(), self.root)
        self.assertTrue(self.root.is_dir())

    def test_it_is_the_path_the_core_locks_in(self):
        """Read from the core's own setting, not rebuilt from pieces."""
        self.ensure()
        self.assertEqual(
            Path(str(self.backend.cfg._LOCAL_MOUNT_ROOT)), self.root)

    def test_calling_it_twice_is_harmless(self):
        self.ensure()
        self.assertEqual(self.ensure(), self.root)

    def test_a_missing_parent_is_created_too(self):
        """A home that has never run backintime has none of the chain."""
        self.assertFalse(self.root.parent.exists())
        self.ensure()
        self.assertTrue(self.root.is_dir())

    # -- the mount that used to fail -------------------------------------

    def test_a_fresh_home_mounts_with_the_password_cache_off(self):
        self.cache_off()

        def mount():
            with self.backend.mounted() as path:
                return path

        self.assertIsNotNone(
            self.explain('the mount', mount),
            'the mount answered nothing, so the profile was never mounted '
            'and the measurement means nothing')
        self.assertTrue(self.root.is_dir())

    def test_the_strict_read_works_on_a_fresh_home(self):
        """list_snapshots_strict() is what the guided setups call first."""
        self.cache_off()
        self.assertEqual(
            self.explain('the strict read', self.backend.list_snapshots_strict),
            [])

    def test_the_held_mount_works_on_a_fresh_home(self):
        """ensure_mounted() is the long-lived mount the window keeps."""
        self.cache_off()
        ok, problem = self.backend.ensure_mounted()
        self.addCleanup(self.backend.release_mount)
        self.assertTrue(ok, f'a fresh home reported: {problem}')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('MOUNT_ROOT_TESTS_PASSED')
    else:
        raise SystemExit(1)
