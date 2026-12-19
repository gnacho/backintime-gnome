"""The same folder or pattern must not be stored twice.

The four places that grew the include and exclude lists just appended, so
adding the same folder twice wrote it twice. The core passes each include
entry to rsync as its own --include, so the copy walked it twice, and the
retention report counted it twice. Worse, _remove_include() filters by
equality: removing one copy removed every copy at once, so the list could
not be reasoned about at all. The wizard already deduplicated, with its own
`seen` set.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import ui as ui_module  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class HelperTests(unittest.TestCase):
    """The rule itself, independent of any dialog."""

    def setUp(self):
        from bitgnome.backend import with_include, with_pattern
        self.include = with_include
        self.pattern = with_pattern

    def test_a_new_folder_is_added(self):
        entries, added = self.include([], '/casa/documentos')
        self.assertEqual(entries, [('/casa/documentos', 0)])
        self.assertTrue(added)

    def test_the_same_folder_is_not_added_twice(self):
        entries, added = self.include([('/casa/documentos', 0)],
                                      '/casa/documentos')
        self.assertEqual(entries, [('/casa/documentos', 0)])
        self.assertFalse(added)

    def test_the_same_path_as_a_file_is_a_different_entry(self):
        # ftype 1 is a file, 0 a folder: the core treats them differently.
        entries, added = self.include([('/casa/notas.txt', 0)],
                                      '/casa/notas.txt', 1)
        self.assertEqual(len(entries), 2)
        self.assertTrue(added)

    def test_lists_read_from_the_core_are_normalised(self):
        # The core hands back lists, not tuples.
        entries, added = self.include([['/casa/documentos', 0]],
                                      '/casa/documentos')
        self.assertFalse(added, 'a list and a tuple are the same entry')
        self.assertEqual(entries, [('/casa/documentos', 0)])

    def test_the_same_pattern_is_not_added_twice(self):
        patterns, added = self.pattern(['*.iso'], '*.iso')
        self.assertEqual(patterns, ['*.iso'])
        self.assertFalse(added)
        patterns, added = self.pattern(['*.iso'], '*.tmp')
        self.assertEqual(patterns, ['*.iso', '*.tmp'])
        self.assertTrue(added)


class SettingsSheetTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg
        self.sheet = SettingsSheet(self.app, on_change=lambda **_kw: None)
        self.addCleanup(self.sheet.destroy)

        self.folder = str(Path(self.home.name, 'documentos'))
        Path(self.folder).mkdir(parents=True, exist_ok=True)
        self.original_chooser = ui_module.choose_folder
        ui_module.choose_folder = (
            lambda _parent, _title, callback: callback(self.folder))
        self.addCleanup(self._restore)

    def _restore(self):
        ui_module.choose_folder = self.original_chooser

    def test_adding_the_same_folder_twice_stores_it_once(self):
        self.cfg.setInclude([])
        self.sheet._add_include(None)
        self.sheet._add_include(None)
        stored = [tuple(e) for e in self.cfg.include()]
        self.assertEqual(stored.count((self.folder, 0)), 1,
                         'the folder was stored twice')

    def test_the_second_attempt_says_why_nothing_happened(self):
        self.cfg.setInclude([])
        self.sheet._add_include(None)
        self.sheet._add_include(None)
        label = getattr(self.sheet, '_error_label', None)
        self.assertIsNotNone(label)
        self.assertIn('ya está', label.get_text())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('NO_DUPLICATE_TESTS_PASSED')
    else:
        raise SystemExit(1)
