"""The AppStream metainfo has to exist, validate and agree with the rest.

Without it the application does not appear in GNOME Software and cannot
publish a description, screenshots or a release history to software centres:
``git ls-files | grep metainfo`` was empty.

Beyond existing, the file has to stay in step with three things that are
edited elsewhere and drift in silence: the .desktop it launches, the
categories that file declares, and the version the application reports.
"""
import re
import shutil
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

APP_ID = 'com.github.bitteam.BackInTimeGNOME'
METAINFO = ROOT / f'{APP_ID}.metainfo.xml'
DESKTOP = ROOT / f'{APP_ID}.desktop'
PKGBUILD = ROOT / 'packaging' / 'aur' / 'PKGBUILD'


def desktop_entries():
    found = {}
    for line in DESKTOP.read_text(encoding='utf-8').splitlines():
        if '=' in line and not line.startswith(('#', '[')):
            key, value = line.split('=', 1)
            found[key.strip()] = value.strip()
    return found


class MetainfoTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(
            METAINFO.is_file(),
            f'there is no {METAINFO.name}: the application cannot appear in '
            'GNOME Software')
        self.root = ET.parse(METAINFO).getroot()

    def text(self, path):
        node = self.root.find(path)
        return (node.text or '').strip() if node is not None else ''

    def test_it_validates(self):
        tool = shutil.which('appstreamcli')
        if tool is None:
            self.skipTest('appstreamcli is not installed')
        result = subprocess.run(
            [tool, 'validate', '--no-net', str(METAINFO)],
            capture_output=True, text=True, check=False,
            env={'LANG': 'C', 'PATH': '/usr/bin'})
        # Pedantic notes are allowed: the component id carries uppercase
        # letters because the .desktop published in the AUR already does,
        # and renaming it would orphan the installed entry.
        self.assertEqual(result.returncode, 0,
                         result.stdout + result.stderr)
        self.assertNotIn('E:', result.stdout)
        self.assertNotIn('W:', result.stdout)

    def test_the_id_matches_the_desktop_file(self):
        self.assertEqual(self.text('id'), APP_ID)

    def test_it_launches_the_desktop_file(self):
        self.assertEqual(self.text("launchable[@type='desktop-id']"),
                         DESKTOP.name)

    def test_the_licences_are_the_real_ones(self):
        self.assertEqual(self.text('project_license'), 'GPL-2.0-or-later')
        self.assertTrue(self.text('metadata_license'))

    def test_the_summary_is_a_summary(self):
        summary = self.text('summary')
        self.assertTrue(summary, 'there is no summary')
        # AppStream rejects a trailing dot and a summary longer than this.
        self.assertLess(len(summary), 90)
        self.assertFalse(summary.endswith('.'))

    def test_the_categories_agree_with_the_desktop_file(self):
        """Two files, one answer: they drift apart in silence otherwise."""
        declared = {node.text.strip() for node in
                    self.root.findall('categories/category')}
        self.assertTrue(declared, 'no categories declared')
        listed = {item for item in
                  desktop_entries().get('Categories', '').split(';') if item}
        # GTK is a toolkit hint the .desktop carries and AppStream does not.
        self.assertEqual(declared, listed - {'GTK', 'Qt'})

    def test_there_is_a_release_history(self):
        releases = self.root.findall('releases/release')
        self.assertTrue(releases, 'no release history to publish')
        for release in releases:
            self.assertRegex(release.get('version', ''), r'^\d+\.\d+')
            self.assertRegex(release.get('date', ''), r'^\d{4}-\d{2}-\d{2}$')

    def test_the_newest_release_is_the_version_of_the_application(self):
        body = (ROOT / 'bitgnome' / '__init__.py').read_text(errors='replace')
        found = re.search(r'__version__\s*=\s*[\'"]([^\'"]+)', body)
        self.assertIsNotNone(found, 'the package declares no version')
        versions = [node.get('version') for node in
                    self.root.findall('releases/release')]
        self.assertIn(found.group(1), versions,
                      'the version the application reports is not in the '
                      'release history')

    def test_every_screenshot_file_is_in_the_tree(self):
        """A screenshot url has to point at a file that exists here.

        The urls are raw.githubusercontent paths into this repository, so a
        renamed capture turns into a broken image in every software centre
        without anything failing here.
        """
        for image in self.root.findall('screenshots/screenshot/image'):
            url = (image.text or '').strip()
            self.assertIn('/master/', url, f'{url} is not a master url')
            relative = url.split('/master/', 1)[1]
            self.assertTrue((ROOT / relative).is_file(),
                            f'{relative} is not in the tree')

    def test_the_package_installs_it(self):
        if not PKGBUILD.is_file():
            self.skipTest('no PKGBUILD in the tree')
        body = PKGBUILD.read_text(errors='replace')
        self.assertIn(METAINFO.name, body,
                      'the package does not install the metainfo')
        self.assertIn('/usr/share/metainfo/', body)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('METAINFO_TESTS_PASSED')
    else:
        raise SystemExit(1)
