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
        tool = shutil.which('desktop-file-validate')
        if tool is None:
            self.skipTest('desktop-file-validate is not installed')
        result = subprocess.run([tool, str(DESKTOP)], capture_output=True,
                                text=True, check=False)
        errors = [line for line in result.stdout.splitlines()
                  if ': error:' in line or ': warning:' in line]
        self.assertEqual(errors, [], result.stdout)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DESKTOP_ENTRY_TESTS_PASSED')
    else:
        raise SystemExit(1)
