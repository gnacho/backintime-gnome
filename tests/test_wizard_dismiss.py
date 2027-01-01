"""Leaving the first-run wizard has to be possible from any setup page.

The close button of its header bar is the way out, on every page (#579).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from helpers import TestApp, find_widget_by_label, isolated_home

from gi.repository import Adw

from bitgnome import backend as _backend
from bitgnome.wizard import FirstRunWizard

SETUP_STEPS = (1, 2, 3, 4)


class WizardDismissTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.wizard = FirstRunWizard(self.app)

    def config_path(self):
        return Path(str(_backend.bitbase.DEFAULT_CONFIG_FILE_PATH))

    def test_every_setup_page_has_one_row_and_the_close_button(self):
        header = self.wizard.get_content().get_first_child()
        self.assertIsInstance(header, Adw.HeaderBar)
        self.assertTrue(header.get_show_end_title_buttons())
        for step in SETUP_STEPS:
            with self.subTest(step=step):
                self.wizard.step = step
                self.wizard._render()
                self.assertIsNone(
                    find_widget_by_label(self.wizard.card, 'Ahora no'))
                first = find_widget_by_label(
                    self.wizard.card,
                    'Elegir carpeta…' if step == 1 else 'Atrás')
                self.assertIs(first.get_parent(),
                              self.wizard.next_button.get_parent())

    def test_dismissing_after_the_first_page_writes_no_config(self):
        self.assertFalse(self.config_path().exists())
        self.wizard.step = 2
        self.wizard._render()
        self.wizard.close()
        self.assertFalse(self.config_path().exists())
        self.assertEqual(list(self.wizard.cfg.include()), [])
        self.assertFalse(self.wizard._applied)
        self.assertFalse(self.wizard.get_visible())

    def test_dismissing_a_later_page_saves_nothing(self):
        from unittest import mock

        saved = mock.Mock()
        self.wizard.cfg.save = saved
        self.wizard.step = 3
        self.wizard._render()
        self.wizard.close()
        saved.assert_not_called()

    def test_dismiss_does_not_bypass_the_running_backup_guard(self):
        self.wizard._running = True
        self.assertTrue(self.wizard._on_close_request())
        self.assertFalse(self.wizard._closing)


if __name__ == '__main__':
    unittest.main(verbosity=2)
