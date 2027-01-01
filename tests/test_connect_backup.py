"""Taking over backups that another computer, or another user, made (#575)."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import isolated_home  # noqa: E402

from bitgnome import connect  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402

CONFIG = '''config.version=6
profiles=1:2
profile1.snapshots.include.1.value=/somewhere/else
profile2.name=Work
profile2.schedule.mode=20
profile2.snapshots.exclude.1.value=*.tmp
profile2.snapshots.exclude.size=1
profile2.snapshots.include.1.type=0
profile2.snapshots.include.1.value=/home/ana/Papers
profile2.snapshots.include.size=1
profile2.snapshots.mode=ssh
profile2.snapshots.path=/mnt/old
profile2.snapshots.path.host=laptop
profile2.snapshots.path.profile=2
profile2.snapshots.ssh.host=old.example.com
'''


class ConnectTests(unittest.TestCase):

    def setUp(self):
        self.home = Path(isolated_home(self).name)
        self.disk = self.home / 'disk'
        self.disk.mkdir()

    def backup(self, host='laptop', user='ana', profile='2', config=CONFIG,
               sids=('20260101-100000-123', '20260301-100000-123')):
        base = self.disk / 'backintime' / host / user / profile
        for sid in sids:
            (base / sid / 'backup').mkdir(parents=True)
            if config:
                (base / sid / 'config').write_text(config)
        # Cut short before anything was copied: the engine skips it too.
        (base / '20270101-100000-123').mkdir()
        (base / 'last_snapshot').symlink_to(sids[-1])
        return base

    def test_it_is_found_from_any_folder_of_the_tree(self):
        base = self.backup()
        for folder in (self.disk, self.disk / 'backintime', base,
                       base / '20260301-100000-123'):
            with self.subTest(folder=folder):
                found, = connect.find_backups(str(folder))
                self.assertEqual(found['root'], str(self.disk))
                self.assertEqual((found['host'], found['user'],
                                  found['profile'], found['count']),
                                 ('laptop', 'ana', '2', 2))

    def test_the_most_recent_goes_first(self):
        self.backup()
        self.backup(host='desktop', sids=('20260601-100000-123',))
        found = connect.find_backups(str(self.disk))
        self.assertEqual([b['host'] for b in found], ['desktop', 'laptop'])

    def test_an_empty_folder_an_encrypted_one_and_an_unreadable_one(self):
        self.assertEqual(connect.find_backups(str(self.disk)), [])
        (self.disk / 'gocryptfs.conf').write_text('{}')
        with self.assertRaises(connect.EncryptedBackup):
            connect.find_backups(str(self.disk))
        with self.assertRaises(OSError):
            connect.find_backups(str(self.home / 'missing'))

    def test_connecting_shows_the_snapshots_and_brings_the_settings(self):
        self.backup()
        backend = Backend()
        self.assertIsNone(backend.error)
        found, = connect.find_backups(str(self.disk))
        connect.adopt(backend, found)

        again = Backend()       # what the next start reads
        self.assertEqual(len(again.list_snapshots()), 2)
        self.assertEqual([path for path, _t in again.cfg.include()],
                         ['/home/ana/Papers'])
        self.assertIn('*.tmp', again.cfg.exclude())
        self.assertEqual(again.profile_mode(), 'local')
        self.assertEqual(again.destination_path(), str(self.disk))
        # Two computers must not write there without being asked.
        self.assertEqual(again.schedule_mode_name(), 'DISABLED')

    def test_a_backup_without_settings_can_be_browsed(self):
        self.backup(config=None)
        backend = Backend()
        connect.adopt(backend, connect.find_backups(str(self.disk))[0])
        self.assertEqual(len(backend.list_snapshots()), 2)

    def test_a_refused_save_is_reported(self):
        self.backup()
        backend = Backend()
        found, = connect.find_backups(str(self.disk))
        with mock.patch.object(backend.cfg, 'save', return_value=False):
            with self.assertRaises(Exception):
                connect.adopt(backend, found)


if __name__ == '__main__':
    unittest.main(verbosity=2)
