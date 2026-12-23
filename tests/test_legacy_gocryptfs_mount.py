"""Encrypted backups on the engines distributions actually ship (#275).

The app was written against the 2.0 engine's ``mount.MountManager``. No
distribution packages that engine. Debian ships 1.5.5, Fedora and the AUR
ship 1.7.0, and what those have is ``mount.Mount`` with ``MountControl``
subclasses plus ``gocryptfstools.GocryptfsMount``. So encrypted backups
were available only to people running an engine nobody packages, which is
close to nobody.

Measured in a Fedora 45 container with the 1.7.0 engine, before and
after::

    before   the engine offers gocryptfs: True
             and we can drive it: False
             declined: this app cannot yet ...
    after    backup error: None
             read back: 'the encrypted file that has to come back'
             plaintext copies in the destination: []

The traps this suite guards, each one measured rather than imagined:

* ``path`` means the opposite thing in each engine. On 2.0 it is the
  cleartext mountpoint; on 1.7.0 it is ``localGocryptfsPath()``, the
  ciphertext directory. Reading the old one where the new one is meant
  does not raise - it writes the backup tree in cleartext inside the
  destination, next to the encrypted data, which is the one failure mode
  encryption exists to prevent.
* ``listSnapshots`` takes ``mounted_path`` only on the newer engine,
  where it is required. Passing it to the older one raises TypeError.
  That was unreachable while nothing mounted on those engines, so the
  detector written for it sat unused until this change made it reachable.
* Every engine unmounts FUSE by calling the binary ``fusermount``, which
  belongs to FUSE2. Fedora and Arch install ``fusermount3`` and not that
  name, so the unmount at the end of every encrypted backup failed.
"""
import os
import shutil
import tempfile
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from bitgnome import backend as _backend            # noqa: E402

from helpers import isolated_home                   # noqa: E402


def temporary_home(test):
    """The isolated HOME as a path.

    ``isolated_home`` hands back the TemporaryDirectory it has to keep
    alive, not a path, so every caller that wants to put a file somewhere
    has to go through the environment it just set.
    """
    isolated_home(test)
    return Path(os.getenv('HOME'))


class FakeGocryptfsBackend:
    """Stands in for ``gocryptfstools.GocryptfsMount``.

    Named after the two ends of the mount on purpose: a test that calls
    them both ``path`` cannot catch the thing that goes wrong.
    """

    def __init__(self, cipher_dir, mountpoint):
        self.path = str(cipher_dir)                # ciphertext, 1.x meaning
        self.currentMountpoint = str(mountpoint)   # cleartext
        self.configured = False
        self.mounted = False

    def isConfigured(self):
        return self.configured

    def init_backend(self):
        self.configured = True
        return True

    def mount(self, check=True):
        self.mounted = True
        return 'HASHID'


class FakeMountController:
    def __init__(self, backend):
        self._backend = backend
        self.initialised = False
        self.checked = False
        self.umounted = None
        # Counted as well as recorded: the hash can legitimately be None,
        # so "umounted is None" cannot tell a call that happened from one
        # that did not. Cost a test failure to notice.
        self.umount_calls = 0

    def get_backend(self, mode, **kwargs):
        return self._backend

    def init_backend(self, mode=None, **kwargs):
        self.initialised = True
        self._backend.init_backend()

    def preMountCheck(self, mode=None, first_run=False, **kwargs):
        self.checked = True
        return True

    def umount(self, hash_id=None):
        self.umounted = hash_id
        self.umount_calls += 1


def fake_old_engine(test, cipher_dir, mountpoint):
    """Install a 1.x-shaped mount API and return the fake backend.

    Patched as module attributes rather than by faking a version, for the
    reason #248 exists: what decides the answer is whether the pieces are
    there.
    """
    original_mount = _backend.mount
    test.addCleanup(lambda: setattr(_backend, 'mount', original_mount))
    backend_obj = FakeGocryptfsBackend(cipher_dir, mountpoint)
    controller = FakeMountController(backend_obj)

    module = types.SimpleNamespace()

    def Mount(cfg=None, profile_id=None, parent=None, **kwargs):
        return controller

    module.Mount = Mount
    _backend.mount = module

    # The adapter asks for the gocryptfs backend by importing it, because
    # Config.SNAPSHOT_MODES is an instance attribute and reading it off
    # the class answers None - the same trap documented above
    # supports_gocryptfs(), and it still cost a container run to notice.
    tools_module = types.ModuleType('gocryptfstools')
    tools_module.GocryptfsMount = FakeGocryptfsBackend
    had = sys.modules.get('gocryptfstools')
    sys.modules['gocryptfstools'] = tools_module

    def restore():
        if had is None:
            sys.modules.pop('gocryptfstools', None)
        else:
            sys.modules['gocryptfstools'] = had

    test.addCleanup(restore)
    return backend_obj, controller


class EngineWeCanDriveTests(unittest.TestCase):
    """The headline of #275: the offer on an engine someone can install."""

    def setUp(self):
        if _backend.config is None:
            self.skipTest('the Back In Time core is not available')
        self.home = temporary_home(self)

    def test_an_engine_with_the_older_mount_api_is_offered_encryption(self):
        """Fedora and the AUR both ship it, and both were refused.

        ``supports_gocryptfs()`` already answered True there - the engine
        implements it. What said no was the second half of the question,
        which only knew about ``MountManager``.
        """
        self.assertTrue(
            _backend.supports_gocryptfs(),
            'this machine runs a core without gocryptfs, so the question '
            'this test asks cannot be measured here')
        fake_old_engine(self, self.home / 'cipher', self.home / 'mnt')
        self.assertTrue(
            _backend.can_set_up_gocryptfs(),
            'encryption is still refused on an engine whose gocryptfs mounts '
            'this app can drive, which is every engine a distribution '
            'packages')

    def test_nothing_mountable_is_still_refused(self):
        """The guard has to keep saying no where it should.

        A True that is always True is not a fix, it is the #274 defect
        with a different owner.
        """
        original_mount = _backend.mount
        self.addCleanup(lambda: setattr(_backend, 'mount', original_mount))
        _backend.mount = types.SimpleNamespace()
        self.assertFalse(
            _backend.can_set_up_gocryptfs(),
            'encryption is considered available with no mount API at all')

    def test_the_refusal_is_about_the_engine_when_the_engine_lacks_it(self):
        """Two reasons, two owners (the mirror of #274).

        Telling someone whose core has no gocryptfs that the app cannot do
        it yet leaves them waiting for a release that will not help.
        """
        self.assertTrue(
            hasattr(_backend, 'gocryptfs_refusal_text'),
            'the refusal is written at each call site, so the two reasons '
            'cannot be told apart and one of them is always wrong')
        config_class = _backend.config.Config
        marker = 'localGocryptfsPath'
        original = getattr(config_class, marker, None)
        self.addCleanup(
            lambda: setattr(config_class, marker, original)
            if original is not None else None)
        if hasattr(config_class, marker):
            delattr(config_class, marker)
        said = _backend.gocryptfs_refusal_text()
        self.assertIn(
            'no incluye', said,
            f'a core with no gocryptfs is described as the app not being '
            f'ready yet, which points the reader at the wrong fix: {said}')


class WhichEndOfTheMountTests(unittest.TestCase):
    """The plaintext leak, which does not raise and so needs a test."""

    def setUp(self):
        if _backend.config is None:
            self.skipTest('the Back In Time core is not available')
        self.home = temporary_home(self)
        self.cipher = self.home / 'cipher'
        self.mountpoint = self.home / 'mnt'
        self.cipher.mkdir(parents=True, exist_ok=True)
        self.mountpoint.mkdir(parents=True, exist_ok=True)

    def manager(self):
        self.assertTrue(
            hasattr(_backend, 'create_mount_manager'),
            'nothing builds a mount manager for the engines distributions '
            'ship, so encrypted backups are available only on an engine '
            'nobody packages')
        fake_old_engine(self, self.cipher, self.mountpoint)
        manager = _backend.create_mount_manager(
            _backend.config.Config(), 'local_gocryptfs', password='irrelevant')
        self.assertIsNotNone(
            manager,
            'the older mount API is present and no manager was built for it')
        return manager

    def test_path_is_the_cleartext_side(self):
        """Not ``MountControl.path``, which is the destination itself.

        The backup tree is created under ``manager.path``. Pointed at the
        ciphertext directory, that writes cleartext directory names into
        the encrypted store - no exception, no warning, and the only
        symptom is the thing encryption was for.
        """
        manager = self.manager()
        self.assertEqual(
            str(manager.path), str(self.mountpoint),
            'the manager reports the ciphertext directory as the path to '
            'work with, so the backup tree would be written in cleartext '
            'inside the destination')

    def test_the_ciphertext_side_is_still_reachable_and_named(self):
        manager = self.manager()
        self.assertEqual(str(manager.cipher_path), str(self.cipher))

    def test_mounting_initialises_the_store_first(self):
        """The engine does not do this; its own Qt interface does.

        ``MountControl.mount()`` mounts without initialising, so a caller
        that only mounts mounts nothing useful and finds out much later,
        as a backup that cannot find its own tree.
        """
        manager = self.manager()
        self.assertFalse(manager.is_initialized())
        manager.mount()
        self.assertTrue(
            manager.is_initialized(),
            'the destination was mounted without ever running gocryptfs '
            '-init on it')

    def test_a_local_store_is_one_layer(self):
        """``manager_layers()`` walks ``backend``; there is no second layer.

        Left to find out for itself it would invent one out of whatever
        attribute happens to exist, and then refuse to set anything up
        because the destination looks mounted (#276).
        """
        manager = self.manager()
        self.assertIsNone(manager.backend)
        self.assertEqual(
            [str(layer)
             for layer in _backend.Backend.manager_layers(manager)],
            [str(self.mountpoint)],
            'the layers of a local encrypted store are not just its '
            'mountpoint, so unmounting walks something that was never '
            'mounted')

    def test_only_the_mode_it_can_actually_do(self):
        """SSH encrypted profiles are a different problem on these engines.

        1.7.0 has no ``ssh_gocryptfs`` at all, so answering with a manager
        here would mean offering a mode the engine does not list.
        """
        self.assertTrue(hasattr(_backend, 'create_mount_manager'))
        fake_old_engine(self, self.cipher, self.mountpoint)
        self.assertIsNone(
            _backend.create_mount_manager(
                _backend.config.Config(), 'ssh_gocryptfs'),
            'an SSH encrypted profile is answered with a manager that only '
            'knows how to drive a local store')


class SnapshotListingTests(unittest.TestCase):
    """The regression this change made reachable, caught by the gate.

    ``mounted_path`` exists only on the newer engine. The detector for it
    was written and then never called, which was harmless only because
    nothing mounted on the older engines: no mount manager meant no path
    to pass. Mounting on them turned dead code into a TypeError swallowed
    by ``list_snapshots()``, so a backup that had just been written came
    back as "no snapshots".
    """

    def setUp(self):
        if _backend.snapshots is None:
            self.skipTest('the Back In Time core is not available')
        self.home = temporary_home(self)

    def test_the_older_signature_is_not_handed_a_mounted_path(self):
        seen = {}

        def listSnapshots(cfg, includeNewSnapshot=False, reverse=True):
            seen.update(includeNewSnapshot=includeNewSnapshot,
                        reverse=reverse)
            return []

        original = _backend.snapshots.listSnapshots
        self.addCleanup(
            lambda: setattr(_backend.snapshots, 'listSnapshots', original))
        _backend.snapshots.listSnapshots = listSnapshots

        store = _backend.Backend()
        if store.cfg is None:
            self.skipTest('the core is not available')

        import contextlib

        @contextlib.contextmanager
        def mounted():
            yield Path(self.home / 'mnt')

        store.mounted = mounted
        try:
            store.list_snapshots_strict()
        except TypeError as exc:
            self.fail(
                f'the snapshot listing handed mounted_path to an engine '
                f'whose signature has no such parameter, so a backup that '
                f'was just written reads back as no snapshots: {exc}')
        self.assertEqual(
            seen, {'includeNewSnapshot': False, 'reverse': True},
            'the listing called the older engine with arguments it does not '
            'have')


class FusermountShimTests(unittest.TestCase):
    """Every engine unmounts with the FUSE2 binary name.

        subprocess.check_call(['fusermount', '-u', self.currentMountpoint])

    Fedora and Arch install ``fusermount3``. The app used to catch the
    resulting FileNotFoundError and check whether a snapshot appeared
    anyway, which is a plaster over an unmount that did not happen: the
    store stayed mounted.
    """

    def setUp(self):
        if not shutil.which('fusermount3'):
            self.skipTest('this machine has no fusermount3 to point at')
        self.home = temporary_home(self)

    def shim_module(self):
        try:
            from bitgnome import legacy_mount
        except ImportError as exc:
            self.fail(
                f'there is no adapter for the engines distributions ship, so '
                f'the FUSE2 binary name is never provided and every '
                f'encrypted unmount fails: {exc}')
        return legacy_mount

    def test_the_name_the_engine_asks_for_is_on_the_path(self):
        legacy_mount = self.shim_module()

        original_path = os.environ.get('PATH', '')
        self.addCleanup(lambda: os.environ.__setitem__('PATH', original_path))
        # A directory with fusermount3 and without fusermount, which is
        # what Fedora and Arch look like.
        fake_bin = self.home / 'bin'
        fake_bin.mkdir(parents=True, exist_ok=True)
        (fake_bin / 'fusermount3').symlink_to(shutil.which('fusermount3'))
        os.environ['PATH'] = str(fake_bin)
        legacy_mount._SHIM_READY = False
        self.addCleanup(lambda: setattr(legacy_mount, '_SHIM_READY', False))

        link = legacy_mount.ensure_fusermount_shim()
        self.assertIsNotNone(
            link,
            'nothing provided the fusermount name, so the engine unmount at '
            'the end of every encrypted backup fails and the store stays '
            'mounted')
        self.assertTrue(
            shutil.which('fusermount'),
            'the shim was created and the engine still cannot find it on '
            'PATH, which is the only place it looks')

    def test_a_stale_link_is_repaired_rather_than_trusted(self):
        """Found on the second run of the test above, not by thinking.

        The shim directory outlives the process, so a link pointing at a
        path that has since gone is a state that happens. ``exists()``
        answers False for a broken symlink, so the create was attempted,
        FileExistsError came back, and the shim was disabled for good -
        on a machine where it had worked once.
        """
        legacy_mount = self.shim_module()

        shim_dir = Path(tempfile.gettempdir()) / f'bitgnome-fuse-{os.getuid()}'
        shim_dir.mkdir(parents=True, exist_ok=True)
        link = shim_dir / 'fusermount'
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(self.home / 'gone' / 'fusermount3')
        self.assertFalse(link.exists(), 'the broken link is not broken')

        fake_bin = self.home / 'bin3'
        fake_bin.mkdir(parents=True, exist_ok=True)
        (fake_bin / 'fusermount3').symlink_to(shutil.which('fusermount3'))
        original_path = os.getenv('PATH', '')
        self.addCleanup(lambda: os.putenv('PATH', original_path))
        self.addCleanup(
            lambda: os.environ.update(PATH=original_path))
        os.environ['PATH'] = str(fake_bin)
        legacy_mount._SHIM_READY = False
        self.addCleanup(lambda: setattr(legacy_mount, '_SHIM_READY', False))

        self.assertIsNotNone(
            legacy_mount.ensure_fusermount_shim(),
            'a link left over from a previous run disables the shim instead '
            'of being replaced, so the engine unmount fails on a machine '
            'where this already worked once')
        self.assertTrue(
            shutil.which('fusermount'),
            'the stale link was left in place and still points nowhere')

    def only_fuse3_on_path(self):
        """A PATH where ``fusermount3`` exists and ``fusermount`` does not.

        Without this the function returns on its first line on any
        machine with FUSE2 installed - this one, for instance - and the
        test passes without exercising anything.
        """
        fake_bin = self.home / 'only-fuse3'
        fake_bin.mkdir(parents=True, exist_ok=True)
        link = fake_bin / 'fusermount3'
        if not link.is_symlink():
            link.symlink_to(shutil.which('fusermount3'))
        original_path = os.environ.get('PATH', '')
        self.addCleanup(lambda: os.environ.__setitem__('PATH', original_path))
        os.environ['PATH'] = str(fake_bin)
        shim_link = (Path(tempfile.gettempdir())
                     / f'bitgnome-fuse-{os.getuid()}' / 'fusermount')
        self.addCleanup(
            lambda: shim_link.unlink() if shim_link.is_symlink() else None)
        return fake_bin

    def test_a_momentary_failure_lets_the_next_backup_try_again(self):
        """The flag used to be set before the attempt, not after it (#295).

        Two different states shared it. "Does not apply" is a property of
        the system and caching it forever is right. "Could not" is a
        property of a moment: the way out this catches is a temp
        directory that cannot be written, and on distributions where
        ``/tmp`` is a tmpfs in RAM the ordinary version of that is a
        tmpfs that is briefly full. This is a desktop application that
        stays open for days.

        The OSError is injected where the code says it handles it, rather
        than by inventing a read-only filesystem.
        """
        legacy_mount = self.shim_module()
        self.only_fuse3_on_path()
        legacy_mount._SHIM_READY = False
        self.addCleanup(lambda: setattr(legacy_mount, '_SHIM_READY', False))

        # Both ways of creating it, because there are two since #468: the
        # directory inside XDG_RUNTIME_DIR and the private mkdtemp() used
        # when there is no usable one. A full tmpfs fails both, and
        # injecting into only Path.mkdir left the fallback succeeding -
        # which measures a tmpfs that is full for one of the two, a state
        # that does not exist.
        with mock.patch.object(
                Path, 'mkdir',
                side_effect=OSError(28, 'No space left on device')), \
                mock.patch.object(
                    tempfile, 'mkdtemp',
                    side_effect=OSError(28, 'No space left on device')):
            self.assertIsNone(
                legacy_mount.ensure_fusermount_shim(),
                'a temp directory that cannot be written has to be survived, '
                'not raised out of: the fallback path in take_snapshot is '
                'what handles the unmount then (#287)')

        self.assertFalse(
            legacy_mount._SHIM_READY,
            'the attempt that failed was recorded as the answer, so the '
            'question is never asked again in this process')
        self.assertIsNotNone(
            legacy_mount.ensure_fusermount_shim(),
            'the temp directory is usable again and the shim still will not '
            'be created, so every encrypted backup for the rest of the '
            'session takes the degraded path with nothing saying so')
        self.assertTrue(
            shutil.which('fusermount'),
            'the second attempt reported success and the engine still cannot '
            'find the name on PATH, which is the only place it looks')

    def test_a_machine_that_needs_no_shim_is_only_asked_once(self):
        """The half of the caching that is correct, and must stay.

        Where ``fusermount`` already exists the answer cannot change
        under us, and asking once per backup would be pointless work.
        """
        legacy_mount = self.shim_module()
        fake_bin = self.home / 'bin2-cached'
        fake_bin.mkdir(parents=True, exist_ok=True)
        (fake_bin / 'fusermount').write_text('#!/bin/sh\n')
        (fake_bin / 'fusermount').chmod(0o755)
        original_path = os.environ.get('PATH', '')
        self.addCleanup(lambda: os.environ.__setitem__('PATH', original_path))
        os.environ['PATH'] = str(fake_bin)
        legacy_mount._SHIM_READY = False
        self.addCleanup(lambda: setattr(legacy_mount, '_SHIM_READY', False))

        self.assertIsNone(legacy_mount.ensure_fusermount_shim())
        self.assertTrue(
            legacy_mount._SHIM_READY,
            'a system that will never need the shim is asked again on every '
            'backup')

    def test_a_machine_with_no_fuse3_to_point_at_is_only_asked_once(self):
        """Also a property of the system: there is nothing to link to."""
        legacy_mount = self.shim_module()
        empty_bin = self.home / 'no-fuse-at-all'
        empty_bin.mkdir(parents=True, exist_ok=True)
        original_path = os.environ.get('PATH', '')
        self.addCleanup(lambda: os.environ.__setitem__('PATH', original_path))
        os.environ['PATH'] = str(empty_bin)
        legacy_mount._SHIM_READY = False
        self.addCleanup(lambda: setattr(legacy_mount, '_SHIM_READY', False))

        self.assertIsNone(legacy_mount.ensure_fusermount_shim())
        self.assertTrue(
            legacy_mount._SHIM_READY,
            'there is no fusermount3 on this machine and the shim keeps '
            'looking for one on every backup')

    def test_it_does_not_shadow_a_real_fusermount(self):
        """Where FUSE2 is installed, the engine's own binary is the right one."""
        legacy_mount = self.shim_module()

        original_path = os.environ.get('PATH', '')
        self.addCleanup(lambda: os.environ.__setitem__('PATH', original_path))
        fake_bin = self.home / 'bin2'
        fake_bin.mkdir(parents=True, exist_ok=True)
        (fake_bin / 'fusermount').write_text('#!/bin/sh\n')
        (fake_bin / 'fusermount').chmod(0o755)
        os.environ['PATH'] = str(fake_bin)
        legacy_mount._SHIM_READY = False
        self.addCleanup(lambda: setattr(legacy_mount, '_SHIM_READY', False))
        self.assertIsNone(
            legacy_mount.ensure_fusermount_shim(),
            'a machine that already has fusermount got a symlink in front of '
            'it anyway')


class UnmountGoesThroughTheEngineTests(unittest.TestCase):
    """What makes a False from the locks guard harmless (#299).

    ``Backend._mountpoint_held_by_others()`` asks the manager
    ``_mountpoint_locks_active``, which only the 2.0 engine has, so on
    1.5.5 and 1.7.0 the answer is False every time: nothing in this app
    knows that a backup is still using the mount. Same shape as
    ``tools.is_mounted`` in #288, sitting inside the fix for it.

    Nothing breaks, and not because of anything here.
    ``MountControl.umount()`` checks its own locks and logs ``still in
    use. Keep mounted.`` rather than unmounting. The protection is real
    on those engines and it belongs to the engine.

    Which makes delegation the load-bearing part: an adapter that
    unmounted by calling the binary itself would walk straight past a
    backup in progress, with the only guard that could have stopped it
    answering False. So that is what is pinned here.
    """

    def setUp(self):
        if _backend.config is None:
            self.skipTest('the Back In Time core is not available')
        self.home = temporary_home(self)
        self.cipher = self.home / 'cipher'
        self.mountpoint = self.home / 'mnt'
        self.cipher.mkdir(parents=True, exist_ok=True)
        self.mountpoint.mkdir(parents=True, exist_ok=True)

    def manager_and_controller(self):
        fake_old_engine(self, self.cipher, self.mountpoint)
        manager = _backend.create_mount_manager(
            _backend.config.Config(), 'local_gocryptfs',
            password='irrelevant')
        self.assertIsNotNone(manager, 'no manager was built for the old API')
        # Mount() hands back the same controller every time, by closure.
        return manager, _backend.mount.Mount()

    def test_the_unmount_is_handed_to_the_engine(self):
        manager, controller = self.manager_and_controller()
        manager.umount()
        self.assertEqual(
            controller.umount_calls, 1,
            'the adapter unmounted without going through the engine '
            'controller, which is the only thing on 1.x that declines to '
            'unmount a mount a backup is still using')

    def test_it_does_not_unmount_by_calling_the_binary(self):
        """The shortcut that would make the guard matter, and it is absent.

        Checked against the source rather than by patching subprocess:
        the point is that no path through this method can reach the
        binary, not that one particular path did not this time.
        """
        import inspect

        from bitgnome import legacy_mount

        source = inspect.getsource(legacy_mount.LegacyGocryptfsManager.umount)
        self.assertIn(
            '_controller.umount', source,
            'the adapter no longer delegates the unmount to the engine')
        for shortcut in ('fusermount', 'subprocess', 'os.system'):
            with self.subTest(shortcut=shortcut):
                self.assertNotIn(
                    shortcut, source,
                    f'the adapter unmounts with {shortcut} directly, so a '
                    f'backup still using the mount is torn down underneath '
                    f'it - the lock check that would have refused lives in '
                    f'MountControl.umount(), and the app\'s own guard '
                    f'answers False on this engine')

    def test_the_locks_guard_really_does_answer_false_here(self):
        """The measurement the other two tests exist because of.

        If a future engine or adapter grows the method, the delegation
        tests stop being the only thing holding this up, and the comment
        in docs/engines.md needs rewriting rather than quietly ageing.
        """
        manager, _controller = self.manager_and_controller()
        self.assertFalse(
            hasattr(manager, '_mountpoint_locks_active'),
            'the adapter now answers the locks question itself, so '
            'docs/engines.md is out of date and the guard is no longer '
            'dead weight on this engine')
        self.assertFalse(
            _backend.Backend._mountpoint_held_by_others(manager),
            'a manager without the check has to be treated as free, or '
            'nothing on 1.x could ever be unmounted')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('LEGACY_GOCRYPTFS_MOUNT_TESTS_PASSED')
    else:
        raise SystemExit(1)
