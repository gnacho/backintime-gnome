"""#531: excluding an included folder was listed as if it worked.

The engine writes the included folders before the exclusions and rsync
applies the first rule that matches, so everything was still copied.
"""
import itertools
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw, Gio  # noqa: E402

from bitgnome.backend import Backend, inert_excludes  # noqa: E402

from helpers import isolated_home  # noqa: E402

SAYS = 'No tiene efecto'


class ProfileTestCase(unittest.TestCase):
    def setUp(self):
        isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.backend.cfg
        self.cfg.setSnapshotsMode('local')
        self.root = Path(tempfile.mkdtemp(prefix='bitgnome-inert-'))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.docs = self.root / 'Documentos'
        for name in ('a.txt', 'Privado/clave.txt'):
            path = self.docs / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('x')


@unittest.skipUnless(shutil.which('rsync'), 'rsync is not installed')
class WhatRsyncDoesTests(ProfileTestCase):
    """The claim is checked against a copy with the engine's arguments."""

    def copied(self, includes, excludes):
        import snapshots
        out = tempfile.mkdtemp(prefix='bitgnome-inert-out-')
        self.addCleanup(shutil.rmtree, out, True)
        engine = snapshots.Snapshots(self.cfg)
        subprocess.run(
            ['rsync', '-a', *engine.rsyncSuffix(includes, excludes), out],
            check=True, capture_output=True)
        return sorted(p.name for p in Path(out).rglob('*') if p.is_file())

    def test_it_is_said_exactly_when_nothing_is_excluded(self):
        docs, note = str(self.docs), str(self.docs / 'a.txt')
        private = str(self.docs / 'Privado')
        folder, single = [(docs, 0)], [(note, 1)]
        cases = (
            (folder, docs, True), (folder, docs + '/', True),
            (folder, str(self.root), True),
            (folder, private, False), (folder, docs + '/*', False),
            (folder, docs + '/**', False), (folder, 'Privado', False),
            (single, note, False), (single, docs, True),
            (folder + [(private, 0)], private, True))
        for includes, pattern, inert in cases:
            with self.subTest(includes=includes, pattern=pattern):
                everything = self.copied(includes, [])
                self.assertTrue(everything, 'premise: something is copied')
                self.assertEqual(
                    self.copied(includes, [pattern]) == everything, inert,
                    'premise: this is not what rsync does')
                self.assertEqual(
                    inert_excludes([pattern], includes),
                    [pattern] if inert else [])


class WhatTheScreensSayTests(ProfileTestCase):
    _ids = itertools.count()

    def setUp(self):
        super().setUp()
        self.inert, self.works = str(self.docs), str(self.docs / 'Privado')
        self.cfg.setInclude([(self.inert, 0)])
        self.cfg.setExclude([self.inert, self.works])
        self.app = Adw.Application(
            application_id='org.test.BitGnomeInert%d' % next(self._ids),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = self.backend

    def rows(self, prefs):
        return {r.get_title(): r.get_subtitle() or ''
                for r in prefs._exclude_rows}

    def test_preferences(self):
        from bitgnome.prefs import PreferencesWindow
        prefs = PreferencesWindow(self.app)
        rows = self.rows(prefs)
        self.assertIn(SAYS, rows[self.inert])
        self.assertEqual(rows[self.works], '')
        prefs._remove_include(None, self.inert, 0)
        self.assertEqual(self.rows(prefs)[self.inert], '')
        prefs._add_include_path(self.inert, 0)
        self.assertIn(SAYS, self.rows(prefs)[self.inert])

    def test_the_settings_sheet(self):
        from bitgnome.settings_sheet import SettingsSheet
        sheet = SettingsSheet(self.app)
        self.addCleanup(sheet.destroy)
        note = sheet.excludes_note
        self.assertTrue(note.get_visible())
        self.assertIn(SAYS, note.get_text())
        self.assertNotIn(self.works, note.get_text())
        sheet._remove_include(self.inert, 0)
        self.assertFalse(note.get_visible())
        sheet._add_include_path(self.inert, 0)
        self.assertTrue(note.get_visible())


if __name__ == '__main__':
    unittest.main(verbosity=2)
