"""The first page only asks for folders: choose, continue (#577)."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import TestApp, find_widget_by_label, isolated_home  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.wizard import FirstRunWizard  # noqa: E402


class WizardFoldersTests(unittest.TestCase):

    def setUp(self):
        self.home = Path(isolated_home(self).name)
        (self.home / 'Documents').mkdir(exist_ok=True)
        self.app = TestApp()

    def wizard(self):
        wizard = FirstRunWizard(self.app)
        self.addCleanup(wizard.destroy)
        return wizard

    def test_nothing_is_chosen_for_the_user(self):
        wizard = self.wizard()
        self.assertEqual(wizard.folders, set())
        self.assertFalse(wizard.next_button.get_sensitive())
        self.assertIsNone(find_widget_by_label(wizard.card, 'Documents'))

    def test_choosing_one_lets_continue_and_removing_it_does_not(self):
        wizard = self.wizard()
        chosen = str(self.home / 'Documents')
        with mock.patch.object(ui, 'choose_folder',
                               lambda _p, _t, on_path: on_path(chosen)):
            find_widget_by_label(
                wizard.card, 'Elegir carpeta…').emit('clicked')
        self.assertEqual(wizard.folders, {chosen})
        self.assertTrue(wizard.next_button.get_sensitive())
        wizard._remove_folder(None, chosen)
        self.assertFalse(wizard.next_button.get_sensitive())

    def test_existing_folders_are_shown_and_files_are_kept(self):
        folder, single = str(self.home / 'Work'), str(self.home / 'notes.txt')
        self.app.backend.cfg.setInclude([(folder, 0), (single, 1)])
        wizard = self.wizard()
        self.assertEqual(wizard.folders, {folder})
        self.assertEqual(sorted(wizard._include_entries()),
                         sorted([(folder, 0), (single, 1)]))


if __name__ == '__main__':
    unittest.main(verbosity=2)
