"""A count of one must not read like a count of many.

Three strings in dialogs.py were built with gettext() and a hardcoded
plural noun, so the retention report said "1 instantáneas anteriores al ..."
and "Solo existen ahí: 1 archivos". The project has the machinery and uses
it elsewhere (window.py and retention.py both import ngettext, and the
catalogue declares nplurals=2), dialogs.py simply did not import it.

The texts are read off the real dialog rather than from the functions, so
the test fails for the same reason a person would notice: what the window
says.
"""
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome import i18n  # noqa: E402
from bitgnome.dialogs import RetentionDialog  # noqa: E402

from helpers import isolated_home, widget_texts  # noqa: E402


class FakeSid:
    def __init__(self, name='2026-01-01 00:00:00'):
        self.displayName = name


def report(doomed, lost, superseded=0):
    return {
        'label': '2 años',
        'cutoff': datetime.date(2026, 1, 1),
        'doomed': [FakeSid() for _ in range(doomed)],
        'lost': [f'home/nacho/f{i}' for i in range(lost)],
        'superseded': superseded,
        'complete': True,
    }


class SingularTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)

    def _texts(self, result):
        dialog = RetentionDialog(None, result)
        self.addCleanup(dialog.destroy)
        return ' '.join(widget_texts(dialog))

    def test_one_doomed_snapshot_is_one_snapshot(self):
        text = self._texts(report(doomed=1, lost=0))
        self.assertIn('1 instantánea anterior', text)
        self.assertNotIn('1 instantáneas anteriores', text)

    def test_several_doomed_snapshots_still_read_as_plural(self):
        text = self._texts(report(doomed=4, lost=0))
        self.assertIn('4 instantáneas anteriores', text)

    def test_one_lost_file_is_one_file(self):
        text = self._texts(report(doomed=2, lost=1))
        self.assertIn('Solo existe ahí: 1 archivo', text)
        self.assertNotIn('1 archivos', text)

    def test_several_lost_files_still_read_as_plural(self):
        text = self._texts(report(doomed=2, lost=3))
        self.assertIn('Solo existen ahí: 3 archivos', text)


class PathListTests(unittest.TestCase):
    """The truncation note at the end of a long list of files."""

    def setUp(self):
        self.home = isolated_home(self)

    def _note(self, total, limit):
        widget = RetentionDialog._path_list(
            [f'home/nacho/f{i}' for i in range(total)], limit=limit)
        # _text_view() hands back the ScrolledWindow, so walk down to the
        # TextView rather than assuming which one it is.
        while widget is not None and not hasattr(widget, 'get_buffer'):
            widget = widget.get_child()
        self.assertIsNotNone(widget, 'no TextView in the path list')
        buffer = widget.get_buffer()
        return buffer.get_text(buffer.get_start_iter(),
                               buffer.get_end_iter(), False)

    def test_one_extra_file_is_one_file(self):
        text = self._note(total=4, limit=3)
        self.assertIn('y 1 archivo más', text)
        self.assertNotIn('y 1 archivos', text)

    def test_several_extra_files_read_as_plural(self):
        self.assertIn('y 5 archivos más', self._note(total=8, limit=3))

    def test_nothing_is_said_when_the_list_fits(self):
        self.assertNotIn('más', self._note(total=3, limit=3))


class CatalogueTests(unittest.TestCase):
    """The English side, which is where a missing plural form shows.

    Spanish is the source language, so ngettext() alone already fixes
    Spanish; English needs msgid_plural entries in the catalogue, or an
    English session falls back to the Spanish source for these three.
    """

    def setUp(self):
        self.english = i18n.load('en')

    def _forms(self, singular, plural):
        return (self.english.ngettext(singular, plural, 1),
                self.english.ngettext(singular, plural, 5))

    def test_the_snapshot_count_is_translated_in_both_forms(self):
        one, many = self._forms(
            '{count} instantánea anterior al {cutoff:%d/%m/%Y} '
            '(retención: {label}) se eliminará en la próxima copia.',
            '{count} instantáneas anteriores al {cutoff:%d/%m/%Y} '
            '(retención: {label}) se eliminarán en la próxima copia.')
        self.assertIn('snapshot older than', one)
        self.assertIn('snapshots older than', many)

    def test_the_lost_file_count_is_translated_in_both_forms(self):
        one, many = self._forms('<b>Solo existe ahí: {n} archivo</b>',
                                '<b>Solo existen ahí: {n} archivos</b>')
        self.assertEqual(one, '<b>Only exists there: {n} file</b>')
        self.assertEqual(many, '<b>Only exist there: {n} files</b>')

    def test_the_truncation_note_is_translated_in_both_forms(self):
        one, many = self._forms('\n… y {n} archivo más',
                                '\n… y {n} archivos más')
        self.assertIn('more file', one)
        self.assertIn('more files', many)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PLURAL_TESTS_PASSED')
    else:
        raise SystemExit(1)
