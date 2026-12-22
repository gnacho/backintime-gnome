"""A file that could not be read is not a file that was not there (#406).

The diff viewer told someone a file was new when all that had happened is
that the older copy could not be opened. Measured on one pair of snapshot
trees, changing nothing but `chmod 000`:

    == existe en las dos y cambio (caso normal) ==
      el diff dice -> '--- anterior | +++ actual | -UUID=bbb | +UUID=aaa'
    == MISMO fichero, ahora ILEGIBLE en la anterior ==
      el diff dice -> 'El archivo no existía en la instantánea anterior
                       (es nuevo).'

`read()` answered None for a file that was absent and for a file that
could not be opened, and `(es nuevo)` is a statement about the previous
backup: it does not merely fail to show a diff, it tells the person their
backup lacked a file that is sitting in it.

The proof that this was a mistake and not a decision was in the same
block: the branch above it, for the file in the *current* snapshot, is
handed exactly the same None and says something honest, with no claim
about absence.

Reachable without anything unusual, and it is the scenario `_iter_dir`
already documents for #355: rsync -a keeps the original modes, so a
profile that backs up /etc as root and is browsed as a normal user meets
0600 files inside its own snapshots. Configuration files are what people
compare, which is what they keep snapshots for.

What is pinned here is the distinctions, not the wording: pinning a
sentence is how #342 came back in #396, #400, #402 and #404.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk  # noqa: E402

from bitgnome.dialogs import DiffDialog  # noqa: E402

REL = 'etc/fstab'
NEW_TEXT = 'UUID=aaa / ext4 defaults 0 1\n'
OLD_TEXT = 'UUID=bbb / ext4 defaults 0 1\n'


class Snap:
    """All DiffDialog asks of a snapshot: pathBackup(rel)."""

    def __init__(self, root, label):
        self.root = Path(root)
        self.label = label

    def pathBackup(self, rel=None):  # noqa: N802
        return str(self.root / rel) if rel else str(self.root)

    def __str__(self):
        return self.label


def _walk(widget):
    child = widget.get_first_child() \
        if hasattr(widget, 'get_first_child') else None
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


class DiffTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='bitgnome-diff-',
                                          ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.new_root = Path(tmp.name) / 'nueva'
        self.old_root = Path(tmp.name) / 'anterior'
        for root in (self.new_root, self.old_root):
            (root / 'etc').mkdir(parents=True)
        (self.new_root / REL).write_text(NEW_TEXT)

    def write_old(self, text=OLD_TEXT):
        (self.old_root / REL).write_text(text)

    def make_file_unreadable(self):
        target = self.old_root / REL
        os.chmod(target, 0o000)
        self.addCleanup(os.chmod, target, 0o644)
        try:
            target.read_text()
        except OSError:
            return True
        return False            # running as root: say so rather than lie

    def make_folder_unreadable(self):
        folder = self.old_root / 'etc'
        os.chmod(folder, 0o000)
        self.addCleanup(os.chmod, folder, 0o755)
        try:
            (self.old_root / REL).read_text()
        except OSError:
            return True
        return False

    def shown(self, prev=True, rel=REL):
        dialog = DiffDialog(None, Snap(self.new_root, 'nueva'), rel,
                            Snap(self.old_root, 'anterior') if prev else None)
        self.addCleanup(dialog.destroy)
        for child in _walk(dialog):
            if isinstance(child, Gtk.TextView):
                buf = child.get_buffer()
                return buf.get_text(buf.get_start_iter(),
                                    buf.get_end_iter(), False)
        raise AssertionError('the diff dialog has no text view')


class AnUnreadableOlderCopyTests(DiffTestCase):
    def test_it_is_not_reported_as_a_new_file(self):
        self.write_old()
        if not self.make_file_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        self.assertNotIn(
            'es nuevo', self.shown().lower(),
            'a file sitting in the previous snapshot was reported as new '
            'because it could not be opened, which tells the user their '
            'backup does not contain something it does contain')

    def test_it_does_not_look_like_a_file_that_was_absent(self):
        """The distinction, which is the whole point."""
        absent = self.shown()                 # nothing written to old_root
        self.write_old()
        if not self.make_file_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        self.assertNotEqual(
            absent.strip(), self.shown().strip(),
            'a file that was never in the previous snapshot and one that '
            'is in it but could not be read produce the same answer')

    def test_it_does_not_look_like_a_file_with_no_changes(self):
        """The other wrong answer, and silence is one of its shapes.

        Checking only that the two views differ was not enough: a branch
        that returns without writing anything differs from the "sin
        diferencias" view while reading exactly like it, because an empty
        diff window is read as "there is nothing to show". So the view has
        to say something, and something else.
        """
        self.write_old(NEW_TEXT)              # identical: no differences
        unchanged = self.shown()
        self.write_old()
        if not self.make_file_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        said = self.shown()
        self.assertTrue(
            said.strip(),
            'an older copy that could not be read left the diff window '
            'empty, which reads as "nothing changed"')
        self.assertNotEqual(
            unchanged.strip(), said.strip(),
            'an older copy that could not be read produced the same view '
            'as one with no differences in it')

    def test_an_unreadable_folder_is_not_a_new_file_either(self):
        """The variant that os.path.exists() would have got wrong.

        With the parent at 0000, `os.path.exists(child)` answers False for
        a file that is right there, so asking that way would have kept the
        bug for the #355 scenario it is most reachable through.
        """
        self.write_old()
        if not self.make_folder_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        self.assertNotIn(
            'es nuevo', self.shown().lower(),
            'a file whose folder could not be searched was reported as new')


class TheHonestCasesTests(DiffTestCase):
    def test_a_file_that_really_was_absent_is_still_new(self):
        """The true version of the claim has to survive the fix."""
        self.assertIn(
            'es nuevo', self.shown().lower(),
            'a file that genuinely was not in the previous snapshot '
            'stopped being reported as new')

    def test_a_normal_diff_is_still_shown(self):
        self.write_old()
        said = self.shown()
        self.assertIn('UUID=aaa', said)
        self.assertIn('UUID=bbb', said)

    def test_identical_files_still_say_there_are_no_differences(self):
        self.write_old(NEW_TEXT)
        self.assertIn('sin diferencias', self.shown().lower())

    def test_the_newer_side_still_refuses_without_claiming_absence(self):
        """The branch that was already right, kept right.

        It is handed the same signal and says only that it cannot read the
        file, which is what the older side now does too.
        """
        self.write_old()
        target = self.new_root / REL
        os.chmod(target, 0o000)
        self.addCleanup(os.chmod, target, 0o644)
        try:
            target.read_text()
        except OSError:
            pass
        else:
            self.skipTest('chmod 000 does not stop this user reading')
        said = self.shown().lower()
        self.assertIn('no se puede leer', said)
        self.assertNotIn('es nuevo', said)


class ThePremiseTests(DiffTestCase):
    """That the two states really are different on disk.

    Without this the checks above could pass over a file that simply was
    not there, proving nothing.
    """

    def test_the_unreadable_file_is_really_present(self):
        self.write_old()
        if not self.make_file_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        target = self.old_root / REL
        self.assertTrue(target.exists(),
                        'the file under test is not even there')
        with self.assertRaises(PermissionError):
            target.read_text()

    def test_exists_lies_when_the_folder_cannot_be_searched(self):
        """Why the fix asks for FileNotFoundError and not os.path.exists.

        If this ever stops being true, the simpler way of asking becomes
        available and the comment in `read()` is wrong.
        """
        self.write_old()
        if not self.make_folder_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        self.assertFalse(
            os.path.exists(self.old_root / REL),
            'os.path.exists() now sees through an unsearchable parent')
        with self.assertRaises(PermissionError):
            os.path.getsize(self.old_root / REL)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DIFF_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
