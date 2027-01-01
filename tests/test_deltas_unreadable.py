"""A folder we could not scan is not a folder whose files were deleted (#410).

`_compute_deltas` turned a failed scan of the newer side into an empty
directory, and the loop below then asked `new_entries.get(name)` once per
file and concluded every one of them was gone. Measured, before the fix,
on two trees holding the same three files:

    == un fichero REALMENTE borrado despues ==
      changed=[]  gone=['hosts']
    == la carpeta NUEVA ilegible (los 3 ficheros SIGUEN ahi) ==
      changed=[]  gone=['fstab', 'hosts', 'passwd']

The row for a file that was genuinely deleted and the row for a file
sitting right there were the same row. «Se borró después» is a claim
about what happened to the user's data after that backup, and on a backup
tool it is the badge that says "you lost these" - which is what Restore is
for.

The proof that it was a mistake rather than a decision was in the same
function: the *other* scan, of the older side, is handed the same kind of
failure and says nothing at all. One side refused to guess while the
other invented a deletion for every file.

Absence is told apart from failure the way #406 established: a folder that
is really gone raises FileNotFoundError (errno 2) and its files really are
gone, so that case still reports them. Anything else is a folder we could
not read.

What is pinned here is the distinctions, not the wording.
"""
import itertools
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402

NAMES = ('fstab', 'hosts', 'passwd')


class Snap:
    """Just enough SID: _sid_path only ever asks for pathBackup(rel)."""

    def __init__(self, root):
        self.root = str(root)

    def pathBackup(self, rel=''):  # noqa: N802
        return os.path.join(self.root, rel) if rel else self.root

    def path(self, *_args, **_kwargs):
        return self.root


class DeltaTestCase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        if os.geteuid() == 0:
            self.skipTest('root can read what this test makes unreadable')
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeDeltaRead{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.app.register(None)
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)

        self.tmp = Path(tempfile.mkdtemp(prefix='bitgnome-delta-read-'))
        self.addCleanup(self._cleanup)
        self.old_root = self.tmp / 'copia-vieja'
        self.new_root = self.tmp / 'copia-nueva'
        for root in (self.old_root, self.new_root):
            (root / 'etc').mkdir(parents=True)
            for name in NAMES:
                (root / 'etc' / name).write_text('x\n')
        self.old = Snap(self.old_root)
        self.new = Snap(self.new_root)

    def _cleanup(self):
        for path in self.tmp.rglob('*'):
            if path.is_dir():
                try:
                    os.chmod(path, 0o700)
                except OSError:
                    pass

    def close(self, folder):
        """Readable folder made unscannable. False if this user can still."""
        os.chmod(folder, 0o000)
        self.addCleanup(self._reopen, folder)
        try:
            list(os.scandir(folder))
        except OSError:
            return True
        return False

    def _reopen(self, folder):
        try:
            os.chmod(folder, 0o755)
        except OSError:
            pass

    def deltas(self):
        return self.win._compute_deltas(self.old, self.new, 'etc')


class AFolderWeCouldNotScanTests(DeltaTestCase):
    def test_its_files_are_not_reported_as_deleted(self):
        """The defect, as the user met it."""
        if not self.close(self.new_root / 'etc'):
            self.skipTest('chmod 000 does not stop this user scanning')
        _changed, gone = self.deltas()
        self.assertEqual(
            set(), gone,
            'every file in a folder that could only not be read was '
            'reported as deleted after this backup, which on a backup '
            'tool reads as "you lost these": %r' % sorted(gone))

    def test_it_does_not_answer_the_same_as_a_deleted_folder(self):
        """The distinction itself, which is the whole of #410.

        Both states used to produce the identical answer, so no wording
        in the listing could have told them apart.
        """
        shutil.rmtree(self.new_root / 'etc')
        _changed, really_gone = self.deltas()
        (self.new_root / 'etc').mkdir()
        for name in NAMES:
            (self.new_root / 'etc' / name).write_text('x\n')
        if not self.close(self.new_root / 'etc'):
            self.skipTest('chmod 000 does not stop this user scanning')
        _changed, unreadable = self.deltas()
        self.assertNotEqual(
            really_gone, unreadable,
            'a folder that was deleted and a folder that could not be '
            'read produced the same set of deletions')

    def test_it_refuses_the_same_way_the_older_side_does(self):
        """The older side was already right; this is the same refusal."""
        if not self.close(self.new_root / 'etc'):
            self.skipTest('chmod 000 does not stop this user scanning')
        newer_closed = self.deltas()
        self._reopen(self.new_root / 'etc')
        if not self.close(self.old_root / 'etc'):
            self.skipTest('chmod 000 does not stop this user scanning')
        older_closed = self.deltas()
        self.assertEqual(
            older_closed, newer_closed,
            'the same failure still gets two different answers depending '
            'on which side of the comparison it happens on')

    def test_a_folder_between_two_snapshots_is_refused_too(self):
        """The `else` branch, where the newer side is another snapshot.

        The live filesystem is only the newer side when looking at the
        most recent backup; comparing two points goes through
        `_sid_path(newer, rel)` and must refuse the same way.
        """
        if not self.close(self.new_root / 'etc'):
            self.skipTest('chmod 000 does not stop this user scanning')
        _changed, gone = self.win._compute_deltas(self.old, self.new, 'etc')
        self.assertEqual(
            set(), gone,
            'comparing two snapshots still invents deletions when the '
            'newer one cannot be read')


class TheHonestCasesTests(DeltaTestCase):
    """The fix cannot be "stop reporting deletions"."""

    def test_a_folder_that_really_was_deleted_still_reports_its_files(self):
        shutil.rmtree(self.new_root / 'etc')
        _changed, gone = self.deltas()
        self.assertEqual(
            set(NAMES), gone,
            'a folder that really is gone stopped reporting its files as '
            'deleted, so a real loss is now silent')

    def test_a_file_that_really_was_deleted_is_still_reported(self):
        (self.new_root / 'etc' / 'hosts').unlink()
        _changed, gone = self.deltas()
        self.assertEqual(
            {'hosts'}, gone,
            'a file deleted after the backup stopped being reported')

    def test_two_identical_folders_report_nothing(self):
        changed, gone = self.deltas()
        self.assertEqual((set(), set()), (changed, gone),
                         'identical folders produced badges')

    def test_a_changed_file_is_still_reported(self):
        target = self.new_root / 'etc' / 'fstab'
        target.write_text('x\nmucho mas largo que antes\n')
        changed, _gone = self.deltas()
        self.assertEqual(
            {'fstab'}, changed,
            'a file that changed after the backup stopped being reported')


class ThePremiseTests(DeltaTestCase):
    """The facts the rest of this file stands on."""

    def test_a_missing_folder_and_an_unreadable_one_raise_apart(self):
        """Why absence is asked with FileNotFoundError and nothing else."""
        missing = self.tmp / 'no-existe'
        with self.assertRaises(FileNotFoundError):
            list(os.scandir(missing))
        if not self.close(self.new_root / 'etc'):
            self.skipTest('chmod 000 does not stop this user scanning')
        with self.assertRaises(OSError) as caught:
            list(os.scandir(self.new_root / 'etc'))
        self.assertNotIsInstance(
            caught.exception, FileNotFoundError,
            'an unreadable folder now raises the same error as a missing '
            'one, so the two cannot be told apart this way any more')

    def test_the_files_really_are_there_when_the_scan_fails(self):
        """So none of this is a statement about an empty directory."""
        if not self.close(self.new_root / 'etc'):
            self.skipTest('chmod 000 does not stop this user scanning')
        self._reopen(self.new_root / 'etc')
        self.assertEqual(
            sorted(NAMES),
            sorted(p.name for p in (self.new_root / 'etc').iterdir()),
            'the folder this test calls unreadable is actually empty, '
            'which would make the whole file meaningless')

    def test_the_newest_point_compares_against_the_live_filesystem(self):
        """Why an ordinary system folder is the newer side in practice."""
        live = self.tmp / 'vivo'
        (live / 'etc').mkdir(parents=True)
        for name in NAMES:
            (live / 'etc' / name).write_text('x\n')
        rel = str(live / 'etc').lstrip('/')
        _changed, gone = self.win._compute_deltas(Snap(live), None, rel)
        self.assertEqual(
            set(), gone,
            'with no newer snapshot the comparison is against /%s, and it '
            'did not resolve there' % rel)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DELTAS_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
