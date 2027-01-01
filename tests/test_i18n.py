"""The catalogue has to resolve, fall back and never lie about coverage.

Spanish is the source language and English the fallback for everything else.
A wrong ``localedir`` or a stale ``.mo`` would silently leave an English
session reading Spanish, which is the bug this file exists to catch.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import i18n

ROOT = Path(__file__).resolve().parents[1]
MO = ROOT / 'po' / 'locale' / 'en' / 'LC_MESSAGES' / 'backintime-gnome.mo'


class LanguageTests(unittest.TestCase):
    def session(self, override='', names=()):
        from gi.repository import GLib
        for patcher in (
                mock.patch.dict(os.environ, {i18n.LANGUAGE_VAR: override}),
                mock.patch.object(GLib, 'get_language_names',
                                  return_value=list(names))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_override_wins_over_the_session(self):
        self.session('en_GB.UTF-8', ['es_ES', 'es', 'C'])
        self.assertEqual(i18n.languages(), ['en_GB', 'en'])

    def test_the_region_is_tried_before_the_language(self):
        self.session(names=['pt_BR.UTF-8', 'pt_BR', 'pt', 'C'])
        self.assertEqual(i18n.languages(), ['pt_BR', 'pt'])

    def test_a_session_without_a_catalogue_reads_english(self):
        self.session(names=['xx_XX', 'xx', 'C'])
        self.assertEqual(i18n.load().gettext('Ajustes'), 'Settings')

    def test_a_session_that_lists_spanish_second_reads_spanish(self):
        self.session(names=['xx', 'es_ES', 'es', 'en', 'C'])
        self.assertEqual(i18n.load().gettext('Ajustes'), 'Ajustes')

    def test_no_language_at_all_reads_english(self):
        self.session(names=['C'])
        self.assertEqual(i18n.load().gettext('Ajustes'), 'Settings')

    def test_a_string_missing_from_a_catalogue_reads_english(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, 'xx', 'LC_MESSAGES', i18n.DOMAIN + '.mo')
            target.parent.mkdir(parents=True)
            source = Path(folder, 'xx.po')
            source.write_text(
                'msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8'
                '\\n"\n\nmsgid "Ajustes"\nmsgstr "XX"\n', encoding='utf-8')
            subprocess.run(['msgfmt', '-o', str(target), str(source)],
                           check=True)
            with mock.patch.object(i18n, '_LOCALEDIRS',
                                   (folder, *i18n._LOCALEDIRS)):
                translation = i18n.load('xx')
        self.assertEqual(translation.gettext('Ajustes'), 'XX')
        self.assertEqual(translation.gettext('Borrar'), 'Delete')

    def test_english_catalogue_translates(self):
        translation = i18n.load('en')
        self.assertEqual(translation.gettext('Ajustes'), 'Settings')

    def test_unknown_language_falls_back_to_english(self):
        translation = i18n.load('xx')
        self.assertEqual(translation.gettext('Ajustes'), 'Settings')

    def test_spanish_uses_the_source_strings(self):
        translation = i18n.load('es')
        self.assertEqual(translation.gettext('Ajustes'), 'Ajustes')

    def test_plurals_follow_the_catalogue(self):
        translation = i18n.load('en')
        self.assertEqual(translation.ngettext('{n} día', '{n} días', 1),
                         '{n} day')
        self.assertEqual(translation.ngettext('{n} día', '{n} días', 4),
                         '{n} days')


class CatalogueTests(unittest.TestCase):
    def test_the_compiled_catalogue_is_committed_next_to_the_po(self):
        self.assertTrue(MO.exists(),
                        'run ./po/update-po.sh --build after editing a .po')

    def test_the_committed_catalogue_matches_the_po(self):
        import shutil
        import subprocess
        import tempfile

        if shutil.which('msgfmt') is None:
            self.skipTest('msgfmt is not installed')
        with tempfile.TemporaryDirectory() as folder:
            fresh = Path(folder) / 'en.mo'
            subprocess.run(['msgfmt', '--output-file', str(fresh),
                            str(ROOT / 'po' / 'en.po')], check=True)
            self.assertEqual(fresh.read_bytes(), MO.read_bytes(),
                             'the committed catalog is stale, run '
                             './po/update-po.sh --build')

    def test_every_translated_entry_has_text(self):
        po = (ROOT / 'po' / 'en.po').read_text(encoding='utf-8')
        blocks = [block for block in po.split('\n\n')
                  if 'msgid "' in block and 'msgstr' in block]
        empty = [block for block in blocks
                 if 'msgstr ""\n\n' in block + '\n\n']
        self.assertEqual(empty, [], 'untranslated entries in po/en.po')

    def test_no_entry_is_marked_fuzzy(self):
        po = (ROOT / 'po' / 'en.po').read_text(encoding='utf-8')
        self.assertNotIn('#, fuzzy', po)


if __name__ == '__main__':
    unittest.main(verbosity=2)
