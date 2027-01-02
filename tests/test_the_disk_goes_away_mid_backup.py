"""A destination that disappears while the backup runs (#587), and links
restored on their own (#588).

Measured with a disk that dropped off the USB bus: the engine raised, its lock
stayed with our own PID in it, and every later backup was refused until the
app was restarted. The window showed a raw errno, or the previous message.
"""
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend  # noqa: E402

from helpers import isolated_home  # noqa: E402


class LostDiskTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = _backend.Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.root = Path(self.home.name)
        self.disk = self.root / 'disco'
        self.disk.mkdir()
        self.addCleanup(shutil.rmtree, self.disk, True)
        self.backend.set_destination_path(str(self.disk))
        self.lock = Path(self.backend.cfg.takeSnapshotInstanceFile())
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: self.lock.unlink(missing_ok=True))

    def run_with(self, backup):
        engine = mock.Mock()
        engine.backup.side_effect = backup
        engine.takeSnapshotMessage.return_value = (1, 'código 11')
        with mock.patch.object(_backend.snapshots, 'Snapshots',
                               return_value=engine):
            return self.backend.take_snapshot()

    def leave_lock(self, pid=None):
        self.lock.write_text(f'{pid or os.getpid()}\npython3')

    def test_the_disk_is_named(self):
        def backup(**_kw):
            self.leave_lock()
            shutil.rmtree(self.disk)
            raise OSError(5, 'Input/output error')

        self.assertIn('se desconectó', self.run_with(backup))
        self.assertFalse(self.lock.exists(),
                         'the next backup would be refused as running')

    def test_an_empty_mount_point_left_behind_counts_too(self):
        devices = iter([10, 11])
        with mock.patch.object(self.backend, '_destination_device',
                               side_effect=lambda: next(devices)):
            self.assertIn('se desconectó', self.run_with(lambda **_kw: True))

    def test_another_failure_keeps_its_own_words(self):
        said = self.run_with(lambda **_kw: True)
        self.assertIn('código 11', said)
        self.assertNotIn('se desconectó', said)

    def test_the_lock_goes_after_any_exception(self):
        def backup(**_kw):
            self.leave_lock()
            raise ValueError('roto')

        self.assertIn('roto', self.run_with(backup))
        self.assertFalse(self.lock.exists())

    def test_the_lock_of_another_process_stays(self):
        self.run_with(lambda **_kw: self.leave_lock(os.getppid()) or True)
        self.assertTrue(self.lock.exists())


class RestoredLinkTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.copy = Path(self.home.name) / 'copia'
        self.out = Path(self.home.name) / 'fuera'
        self.copy.mkdir()
        self.out.mkdir()
        (self.copy / 'enlace').symlink_to('no-restaurado')
        self.sid = mock.Mock()
        self.sid.pathBackup.return_value = str(self.copy)

    def misses(self):
        return _backend.Backend._restore_misses(
            self.sid, ['/enlace'], str(self.out))

    def test_a_link_that_came_back_is_not_missing(self):
        (self.out / 'enlace').symlink_to('no-restaurado')
        self.assertEqual(([], 1), self.misses())

    def test_a_link_that_did_not_is(self):
        self.assertEqual((['/enlace'], 1), self.misses())


if __name__ == '__main__':
    unittest.main()
