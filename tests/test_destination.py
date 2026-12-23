"""An unreachable destination is not "no copies yet".

The window used to paint "Sin copias todavía" whenever the snapshot list came
back empty, which is what happens when the destination is on a disk that is
not plugged in. The core already writes a user facing message for that case
(MountError.gui_msg) and it was being dropped.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class DestinationTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = TestApp().backend

    def test_missing_local_destination_is_reported_not_swallowed(self):
        missing = Path(self.home.name) / 'no-existe'
        self.backend.set_destination_path(str(missing))
        ok, error = self.backend.ensure_mounted()
        self.assertFalse(ok)
        # The core translates this message: assert on the path, not the text.
        self.assertIn(str(missing), error)
        self.assertIsNotNone(self.backend.destination_problem)

    def test_existing_local_destination_is_fine(self):
        existing = Path(self.home.name) / 'destino'
        existing.mkdir()
        self.backend.set_destination_path(str(existing))
        ok, error = self.backend.ensure_mounted()
        self.assertTrue(ok)
        self.assertIsNone(error)
        self.assertIsNone(self.backend.destination_problem)

    def test_snapshot_log_does_not_need_a_mount(self):
        """The log is local: it has to survive an unplugged destination."""
        # The core decides the file name: takeSnapshotLogFile() returns
        # takesnapshot_.log for every profile in 2.0.
        log_path = Path(self.backend.cfg.takeSnapshotLogFile(None))
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text('ERROR algo fallo\n', encoding='utf-8')

        def boom(*_args, **_kwargs):
            raise AssertionError('snapshot_log must not mount anything')

        with mock.patch.object(self.backend, 'mounted', boom):
            lines = list(self.backend.snapshot_log())
        self.assertTrue(any('algo fallo' in line for line in lines))

    def prepare(self, path, mode=None):
        """Call the preparation, asserting it exists at all.

        Calling it straight makes a missing method an AttributeError,
        which reports "no attribute" instead of what is actually wrong.
        """
        self.assertTrue(
            hasattr(self.backend, 'prepare_destination_tree'),
            'nothing prepares the destination tree, so the first backup '
            'of any new profile fails on every 1.x engine with '
            '"Can\'t find backup directory."')
        return self.backend.prepare_destination_tree(path, mode)

    def test_the_tree_the_engine_demands_is_created(self):
        """The first backup of a new profile failed everywhere (#268).

        Setting a destination records the path and creates nothing, on
        every engine. ``canBackup()`` then requires
        ``<path>/backintime/<host>/<user>/<profile>`` to exist and
        refuses with "Can't find backup directory." On 1.x nothing in
        the engine builds it - the Qt frontend does - so Debian, Fedora
        and an AUR-engine Arch all failed. Only the 2.0 engine, the one
        on my machine, creates it while backing up.
        """
        destination = Path(self.home.name) / 'destino'
        destination.mkdir()
        self.backend.set_destination_path(str(destination))
        full = Path(self.backend.cfg.snapshotsFullPath())
        self.assertFalse(
            full.is_dir(),
            'the engine started creating the tree on its own, so this '
            'test no longer measures anything')

        ready, problem = self.prepare(str(destination))
        self.assertTrue(ready, problem)
        self.assertIsNone(problem)
        self.assertTrue(
            full.is_dir(),
            f'{full} was not created, so the engine will refuse to back '
            f'up into it')

    def test_an_unplugged_disk_gets_no_tree_written_where_it_should_be(self):
        """The restraint that has to survive the fix (#268).

        Creating the destination with parents, on a path like
        /run/media/user/DISK/backups with the disk absent, builds the
        whole mount point on the root filesystem and starts backing up
        into it. The engine checks is_dir() before creating anything;
        this asserts we rely on that rather than working around it.
        """
        missing = Path(self.home.name) / 'disco' / 'copias'
        ready, problem = self.prepare(str(missing))
        self.assertFalse(
            ready, 'a destination that does not exist was accepted')
        self.assertIsNotNone(problem, 'the refusal came with no reason')
        self.assertFalse(
            missing.exists(),
            f'{missing} was created where an absent mount point should be')
        self.assertFalse(
            missing.parent.exists(),
            f'{missing.parent} was created, which is the mount point '
            f'itself')

    def test_a_backup_prepares_the_tree_first(self):
        """Not only when the destination is chosen.

        A profile saved before this existed would otherwise fail on
        every backup it ever runs, and this is the single point every
        copy goes through.
        """
        destination = Path(self.home.name) / 'destino'
        destination.mkdir()
        self.backend.set_destination_path(str(destination))
        full = Path(self.backend.cfg.snapshotsFullPath())

        class FakeSnapshots:
            def __init__(self, _cfg):
                pass

            def backup(self, force=True):
                return False

            def takeSnapshotMessage(self):
                return None

        with mock.patch.object(_backend, 'snapshots',
                               mock.Mock(Snapshots=FakeSnapshots)):
            self.assertIsNone(self.backend.take_snapshot())
        self.assertTrue(
            full.is_dir(),
            f'the backup ran without preparing {full}')

    def test_both_engine_error_conventions_are_satisfied(self):
        """Named error_handler on 1.x, error_event on 2.0 (#270).

        And they are called differently: 1.x calls the thing, 2.0 calls
        .notify() on it. The old code passed it by keyword with the 2.0
        name, which is a TypeError on two engines out of three, measured
        against Fedora's 1.7.0.
        """
        seen = {}

        def engine_1x(path, host_user_profile, mode, copy_links,
                      error_handler):
            seen['name'] = 'error_handler'
            error_handler('no good')
            return False

        def engine_20(path, host_user_profile, mode, copy_links,
                      error_event):
            seen['name'] = 'error_event'
            error_event.notify('no good either')
            return False

        for engine, expected in ((engine_1x, 'no good'),
                                 (engine_20, 'no good either')):
            with self.subTest(engine=engine.__name__):
                seen.clear()
                with mock.patch.object(
                        _backend.tools,
                        'validate_and_prepare_snapshots_path', engine):
                    ready, problem = self.prepare(self.home.name)
                self.assertFalse(ready)
                self.assertEqual(
                    problem, expected,
                    f'the message the {seen.get("name")} convention '
                    f'produced was lost')

    def test_copy_uses_the_core_message_when_the_backup_fails(self):
        class FakeSnapshots:
            def __init__(self, _cfg):
                pass

            def backup(self, force=True):
                raise _BackupFailure()

        class _BackupFailure(Exception):
            gui_msg = 'Conecta el disco de copias, por favor.'

        with mock.patch.object(_backend, 'snapshots',
                              mock.Mock(Snapshots=FakeSnapshots)):
            self.assertEqual(self.backend.take_snapshot(),
                             'Conecta el disco de copias, por favor.')

    def test_copy_remounts_the_destination_afterwards(self):
        calls = []

        class FakeSnapshots:
            def __init__(self, _cfg):
                pass

            def backup(self, force=True):
                return False

            def takeSnapshotMessage(self):
                return None

        self.backend.profile_mode = lambda: 'ssh'
        # A server, a remote path and an sshfs to mount with, because the
        # copy now refuses an SSH profile it can see will fail before it
        # releases anything (#490). Pretending to be in SSH mode with none
        # of the three is the very state that guard exists for, and this
        # test is about the release/remount order on a profile that can
        # actually copy.
        self.backend.cfg.setSshHost('maquina')
        self.backend.cfg.setSshSnapshotsPath('/copias')
        which = _backend.shutil.which
        self.addCleanup(setattr, _backend.shutil, 'which', which)
        _backend.shutil.which = lambda name, *a, **k: '/usr/bin/' + str(name)
        self.backend.release_mount = lambda: calls.append('release')
        self.backend.ensure_mounted = lambda: (calls.append('mount'), (True, None))[1]
        with mock.patch.object(_backend, 'snapshots',
                              mock.Mock(Snapshots=FakeSnapshots)):
            self.assertIsNone(self.backend.take_snapshot())
        self.assertEqual(calls, ['release', 'mount'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
