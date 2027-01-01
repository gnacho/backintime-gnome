"""What can be checked about a translation without reading the language.

Twelve of the catalogues are machine translations nobody native has reviewed
(#558). A lost placeholder is a crash or a warning without its path, and a
plural form without its number says "1" when there are 21. A text that is
still missing is not a failure here: it reads in English until somebody
translates it.
"""
import ast
import datetime
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bitgnome import i18n, ui  # noqa: E402

PO = ROOT / 'po'
LANGUAGES = ['de', 'en', 'fr', 'it', 'ja', 'nl', 'pl', 'pt_BR', 'ru', 'sv',
             'tr', 'uk', 'zh_CN']
# Languages where the first form is not only used for exactly one.
FIRST_IS_NOT_ONE = {'fr', 'pt_BR', 'ru', 'uk', 'ja', 'zh_CN'}
MARKS = re.compile(r'\{[^{}]*\}|</?[a-z]+>|%[sd]')


def marks(text):
    return Counter(MARKS.findall(text))


def field(entry, name):
    found = re.search(r'^' + name + r' ((?:".*"(?:\n|$))+)', entry, re.M)
    if not found:
        return None
    return ''.join(ast.literal_eval(line)
                   for line in found.group(1).splitlines())


def entries(lang):
    text = (PO / f'{lang}.po').read_text(encoding='utf-8')
    for entry in text.strip().split('\n\n')[1:]:
        if re.search(r'^#~|^#, .*fuzzy', entry, re.M):
            continue
        plural = field(entry, 'msgid_plural')
        if plural is None:
            forms = [field(entry, 'msgstr')]
        else:
            forms = [field(entry, rf'msgstr\[{n}\]')
                     for n in range(entry.count('\nmsgstr['))]
        if all(forms):
            yield field(entry, 'msgid'), plural, forms


class TextTests(unittest.TestCase):
    def test_every_catalogue_is_known_here(self):
        self.assertEqual(sorted(p.stem for p in PO.glob('*.po')), LANGUAGES)

    def test_the_catalogues_are_read(self):
        # Premise: the parser sees the texts the other tests talk about.
        for lang in LANGUAGES:
            with self.subTest(lang):
                self.assertGreater(len(list(entries(lang))), 700)

    def test_placeholders_and_markup_survive(self):
        for lang in LANGUAGES:
            wrong = []
            for source, plural, forms in entries(lang):
                allowed = [marks(source)]
                if plural is not None:
                    allowed.append(marks(plural))
                wrong += [text for text in forms
                          if marks(text) not in allowed]
            with self.subTest(lang):
                self.assertEqual(wrong, [])

    def test_surrounding_space_survives(self):
        # Several texts are appended to another one.
        for lang in LANGUAGES:
            wrong = [text for source, _plural, forms in entries(lang)
                     for text in forms
                     if text[:1].isspace() != source[:1].isspace()
                     or text[-1:].isspace() != source[-1:].isspace()]
            with self.subTest(lang):
                self.assertEqual(wrong, [])

    def test_a_form_used_for_many_numbers_shows_the_number(self):
        for lang in sorted(FIRST_IS_NOT_ONE):
            wrong = [forms[0] for _source, plural, forms in entries(lang)
                     if plural is not None
                     and marks(forms[0]) != marks(plural)]
            with self.subTest(lang):
                self.assertEqual(wrong, [])


class CompiledTests(unittest.TestCase):
    def test_the_committed_catalogues_match_their_po(self):
        if shutil.which('msgfmt') is None:
            self.skipTest('msgfmt is not installed')
        for lang in LANGUAGES:
            built = (PO / 'locale' / lang / 'LC_MESSAGES'
                     / f'{i18n.DOMAIN}.mo')
            with self.subTest(lang), tempfile.TemporaryDirectory() as folder:
                fresh = Path(folder, 'fresh.mo')
                subprocess.run(['msgfmt', '--check', '-o', str(fresh),
                                str(PO / f'{lang}.po')], check=True)
                self.assertEqual(fresh.read_bytes(), built.read_bytes(),
                                 'run ./po/update-po.sh --build')

    def test_plural_rules(self):
        def form(lang, n):
            return i18n.load(lang).ngettext(
                'hace {n} semana', 'hace {n} semanas', n)
        for lang in ('pl', 'ru', 'uk'):
            with self.subTest(lang):
                self.assertEqual(len({form(lang, n) for n in (1, 2, 5)}), 3)
                self.assertEqual(form(lang, 12), form(lang, 5))
                self.assertEqual(form(lang, 22), form(lang, 2))
        self.assertEqual(form('ru', 21), form('ru', 1))
        self.assertEqual(form('pl', 21), form('pl', 5))
        self.assertEqual(form('fr', 0), form('fr', 1))


class DateTests(unittest.TestCase):
    def test_every_month_can_be_told_apart(self):
        # French cut to three letters read "jui" for both June and July.
        for lang in LANGUAGES:
            names = [i18n.load(lang).gettext(name) for name in (
                'ene', 'feb', 'mar', 'abr', 'may', 'jun',
                'jul', 'ago', 'sep', 'oct', 'nov', 'dic')]
            with self.subTest(lang):
                self.assertEqual(len(set(names)), 12, names)

    def test_the_short_date_uses_the_short_names(self):
        months = [f'm{n}' for n in range(1, 13)]
        with mock.patch.object(ui, 'SHORT_MONTHS', months):
            label = ui.short_label(datetime.datetime(2026, 7, 4, 9, 0))
        self.assertIn('m7', label)


class UpperTests(unittest.TestCase):
    def test_turkish_keeps_the_dot(self):
        with mock.patch.object(i18n, '_TRANSLATION', i18n.load('tr')):
            self.assertEqual(i18n.upper('profil ışık'), 'PROFİL IŞIK')

    def test_other_languages_do_not_gain_one(self):
        for lang in ('es', 'en', 'de'):
            with self.subTest(lang), mock.patch.object(
                    i18n, '_TRANSLATION', i18n.load(lang)):
                self.assertEqual(i18n.upper('profil'), 'PROFIL')


if __name__ == '__main__':
    unittest.main(verbosity=2)
