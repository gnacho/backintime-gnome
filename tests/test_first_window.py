"""The first window, the header bar and the accent colour (#575)."""
import re
import unittest
from pathlib import Path
from unittest import mock

import test_wizard_text_contrast as contrast_checks

from gi.repository import Gtk

from test_theme import menu_actions

STYLE = Path(__file__).resolve().parents[1] / 'bitgnome' / 'style.css'


def inside(widget, ancestor):
    return widget.is_ancestor(ancestor)


def header_of(window):
    return window.brand.get_ancestor(contrast_checks.Adw.HeaderBar)


class FirstWindowTests(contrast_checks.ContrastBase):

    def page(self):
        return self.window.pages.get_visible_child_name()

    def configure(self):
        backend = self.window.backend
        destination = Path(self.home.name) / 'copies'
        destination.mkdir()
        backend.set_destination_path(str(destination))
        backend.cfg.setInclude([(self.home.name, 0)])

    def test_without_a_backup_there_are_two_ways_to_start(self):
        self.assertEqual(self.page(), 'welcome')
        self.assertFalse(self.window.brand.get_visible())
        self.assertIsNone(getattr(self.window, '_wizard', None))
        shown = menu_actions(self.window.menu_btn.get_menu_model())
        self.assertNotIn('app.restore', shown)
        self.assertIn('app.about', shown)

    def test_the_buttons_do_what_they_say(self):
        with mock.patch.object(self.window, 'open_wizard') as wizard, \
                mock.patch.object(self.window, 'connect_backup') as connect:
            self.window.setup_btn.emit('clicked')
            self.window.connect_btn.emit('clicked')
        wizard.assert_called_once_with()
        connect.assert_called_once_with()

    def test_connecting_ends_in_the_backups(self):
        from bitgnome import connect, ui
        disk = Path(self.home.name) / 'disk'
        (disk / 'backintime/laptop/ana/1/20260101-100000-123/backup'
         ).mkdir(parents=True)
        shown = []
        with mock.patch.object(
                ui, 'choose_folder',
                lambda _parent, _title, chosen: chosen(str(disk))), \
                mock.patch.object(connect.ConnectDialog, 'present',
                                  lambda dialog: shown.append(dialog)):
            self.window.connect_btn.emit('clicked')
            contrast_checks.pump_until(lambda: shown, limit=5)
        shown[0].connect_btn.emit('clicked')
        contrast_checks.pump_until(lambda: self.window.chrono, limit=5)
        self.assertEqual(len(self.window.chrono), 1)
        self.assertEqual(self.page(), 'main')

    def test_a_folder_without_backups_says_so(self):
        from bitgnome import ui
        with mock.patch.object(
                ui, 'choose_folder',
                lambda _parent, _title, chosen: chosen(self.home.name)), \
                mock.patch.object(self.window, '_connect_problem') as said:
            self.window.connect_btn.emit('clicked')
            contrast_checks.pump_until(lambda: said.called, limit=5)
        said.assert_called_once()
        self.assertEqual(self.page(), 'welcome')
        self.assertTrue(self.window.connect_btn.get_sensitive())

    def test_a_configured_backup_replaces_it(self):
        self.configure()
        self.window._apply_snapshots([])
        self.assertEqual(self.page(), 'main')
        self.assertTrue(self.window.brand.get_visible())
        shown = menu_actions(self.window.menu_btn.get_menu_model())
        self.assertIn('app.restore', shown)

    def test_snapshots_without_folders_can_still_be_browsed(self):
        self.configure()
        self.window.backend.cfg.setInclude([])
        self.window.sids = []
        self.assertTrue(self.window._needs_setup(True))
        # Not read yet: «nothing» would be a guess.
        self.assertFalse(self.window._needs_setup(False))
        self.window.sids = [object()]
        self.assertFalse(self.window._needs_setup(True))

    def test_the_header_only_has_the_name_and_the_menu(self):
        header = header_of(self.window)
        self.assertIsNotNone(header)
        self.assertTrue(inside(self.window.menu_btn, header))
        for name in ('search', 'snap_btn', 'settings_btn'):
            self.assertFalse(inside(getattr(self.window, name), header), name)
            # Scrolling must not take them away.
            self.assertFalse(
                inside(getattr(self.window, name), self.window.scrolled), name)
        labels = []
        pending = [self.window.brand]
        while pending:
            widget = pending.pop()
            if isinstance(widget, Gtk.Label):
                labels.append(widget.get_text())
            child = widget.get_first_child()
            while child is not None:
                pending.append(child)
                child = child.get_next_sibling()
        self.assertEqual(labels, ['Back In Time'])


class AccentTests(unittest.TestCase):

    def test_the_stylesheet_has_no_accent_of_its_own(self):
        css = STYLE.read_text()
        self.assertIn('@accent_bg_color', css)
        for old in ('#6d54d8', '#7c64e3', '#f472b6', '109, 84, 216',
                    '124, 100, 227', '244, 114, 182'):
            self.assertNotIn(old, css)

    def test_every_named_colour_exists_in_libadwaita_1_2(self):
        known = {'accent_bg_color', 'accent_fg_color', 'accent_color',
                 'window_bg_color', 'window_fg_color', 'headerbar_bg_color',
                 'card_bg_color', 'popover_bg_color', 'error_color',
                 'error_bg_color', 'borders', 'past_bg', 'past_accent'}
        used = set(re.findall(r'@(\w+)', STYLE.read_text()))
        self.assertEqual(used - known - {'define'}, set())


if __name__ == '__main__':
    unittest.main(verbosity=2)
