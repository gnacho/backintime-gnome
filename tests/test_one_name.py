"""The application has one name, whichever way you come across it.

It used to be Rewind in its window and Back In Time in the launcher, so
whoever installed one found the other.
"""
import configparser
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bitgnome import APP_ID  # noqa: E402

NAME = 'Back In Time para GNOME'
LANG = '{http://www.w3.org/XML/1998/namespace}lang'
# The probe older versions may have left on a disk, its test, and the notes
# that tell about the change. The AUR recipe builds an earlier commit, so it
# follows when it is moved to one that has the new icon.
ALLOWED = {'packaging/aur/PKGBUILD',
           'bitgnome/encryption.py', 'tests/test_encryption_ui.py',
           'tests/test_one_name.py', APP_ID + '.metainfo.xml'}


def catalogue_names():
    names = {'es': NAME}
    for path in (ROOT / 'po').glob('*.po'):
        text = path.read_text(encoding='utf-8')
        names[path.stem] = text.split(
            f'msgid "{NAME}"\nmsgstr "')[1].split('"')[0]
    return names


class OneNameTest(unittest.TestCase):
    def test_launcher_and_store_say_what_the_window_says(self):
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str
        parser.read(ROOT / (APP_ID + '.desktop'), encoding='utf-8')
        entry = parser['Desktop Entry']
        store = {node.get(LANG): node.text for node in
                 ET.parse(ROOT / (APP_ID + '.metainfo.xml')).getroot()
                 .findall('name')}
        for language, name in catalogue_names().items():
            with self.subTest(language=language):
                self.assertEqual(
                    entry.get(f'Name[{language}]', entry['Name']), name)
                self.assertEqual(store.get(language, store[None]), name)

    def test_the_icon_is_the_one_the_launcher_asks_for(self):
        text = (ROOT / (APP_ID + '.desktop')).read_text(encoding='utf-8')
        self.assertIn(f'\nIcon={APP_ID}\n', text)
        self.assertTrue((ROOT / 'icons' / (APP_ID + '.svg')).is_file())
        for recipe in ('deb/build.sh', 'rpm/backintime-gnome.spec.in'):
            self.assertIn(f'scalable/apps/{APP_ID}.svg',
                          (ROOT / 'packaging' / recipe).read_text())

    def test_the_old_name_is_gone(self):
        if not (ROOT / '.git').exists():
            self.skipTest('needs the repository')
        found = subprocess.run(
            ['git', 'grep', '-liI', 'rewind'], cwd=ROOT,
            capture_output=True, text=True).stdout.split('\n')
        self.assertEqual({name for name in found if name} - ALLOWED, set())


if __name__ == '__main__':
    unittest.main()
