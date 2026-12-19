"""The unsuffixed .desktop keys are the untranslated English defaults.

Comment= carried the Spanish text and Comment[en]= the English one, the
opposite of the freedesktop convention, so a system in, say, French showed
the Spanish comment: the unsuffixed key is what every locale without its own
translation falls back to.
"""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DESKTOP = ROOT / 'com.github.bitteam.BackInTimeGNOME.desktop'
# Words that cannot be in an English string, so the check does not depend
# on the exact wording of the comment.
SPANISH_ONLY = ('seguridad', 'copias', 'interfaz')


def entries():
    found = {}
    for line in DESKTOP.read_text(encoding='utf-8').splitlines():
        if '=' in line and not line.startswith(('#', '[')):
            key, value = line.split('=', 1)
            found[key.strip()] = value.strip()
    return found


class DesktopEntryTests(unittest.TestCase):
    def setUp(self):
        if not DESKTOP.is_file():
            self.skipTest('no .desktop file in the tree')
        self.entries = entries()

    def test_the_default_comment_is_not_spanish(self):
        comment = self.entries.get('Comment', '').lower()
        self.assertTrue(comment, 'there is no Comment at all')
        for word in SPANISH_ONLY:
            self.assertNotIn(
                word, comment,
                'the unsuffixed Comment is Spanish, so every locale '
                'without its own translation gets Spanish')

    def test_spanish_is_offered_under_its_own_locale(self):
        self.assertIn(
            'Comment[es]', self.entries,
            'the Spanish comment was dropped instead of being moved')
        self.assertIn('seguridad', self.entries['Comment[es]'].lower())

    def test_there_is_no_redundant_english_suffix(self):
        # Comment[en] is what the unsuffixed key is for.
        self.assertNotIn('Comment[en]', self.entries)

    def test_the_file_still_validates(self):
        self.assertEqual(self._validate(), '')

    def test_there_are_no_hints_either(self):
        """A hint is the tool saying the entry is wrong but survivable.

        Categories= held System and Utility, both main categories, so some
        menu implementations list the app twice:

            hint: value "System;Utility;GTK;" for key "Categories" contains
            more than one main category; application might appear more than
            once in the application menu
        """
        self.assertEqual(self._hints(), '')

    def test_only_one_main_category(self):
        # Measured so the check does not depend on the current wording of
        # the hint: these are the main categories of the menu spec.
        main = {'AudioVideo', 'Audio', 'Video', 'Development', 'Education',
                'Game', 'Graphics', 'Network', 'Office', 'Science',
                'Settings', 'System', 'Utility'}
        listed = [item for item in
                  self.entries.get('Categories', '').split(';') if item]
        self.assertEqual(
            len([item for item in listed if item in main]), 1,
            f'Categories={listed} does not carry exactly one main category')

    def test_the_backup_category_is_declared(self):
        # Archiving is the one category of the spec that means "a tool to
        # archive or back up data", which is what this application is.
        listed = self.entries.get('Categories', '').split(';')
        self.assertIn('Archiving', listed)

    def _run(self):
        tool = shutil.which('desktop-file-validate')
        if tool is None:
            self.skipTest('desktop-file-validate is not installed')
        return subprocess.run([tool, str(DESKTOP)], capture_output=True,
                              text=True, check=False,
                              env={'LANG': 'C', 'PATH': '/usr/bin'})

    def _validate(self):
        result = self._run()
        return '\n'.join(line for line in result.stdout.splitlines()
                         if ': error:' in line or ': warning:' in line)

    def _hints(self):
        result = self._run()
        return '\n'.join(line for line in result.stdout.splitlines()
                         if ': hint:' in line)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DESKTOP_ENTRY_TESTS_PASSED')
    else:
        raise SystemExit(1)
