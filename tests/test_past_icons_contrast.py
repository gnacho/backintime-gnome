"""The list keeps its icons visible while looking at the past.

Time mode paints a dark card whatever the desktop scheme is. It recoloured
the names but neither the list nor the breadcrumb separator, so on a light
desktop both kept the dark colour of the light theme: dark on dark.
"""
import unittest

import test_wizard_text_contrast as contrast_checks

from gi.repository import Gtk

# The flat colour of time mode, as in ``window.time``.
PAST = (22, 13, 44, 1.0)
# WCAG asks 3.0 for icons and other graphics.
FLOOR = 3.0


class ThePastTests(contrast_checks.ContrastBase):

    def _measure(self, dark):
        # First: this runs the main loop, and the first load of the window
        # leaves time mode and empties the breadcrumbs.
        self.scheme(dark)
        self.window.add_css_class('time')
        row = Gtk.ListBoxRow()
        icon = Gtk.Image(icon_name='folder-symbolic')
        row.set_child(icon)
        self.window.file_list.append(row)
        separator = Gtk.Label(label='›')
        separator.add_css_class('rw-crumb-sep')
        self.window.crumbs.append(separator)
        return {name: contrast_checks.contrast(
                    contrast_checks.colour_of(widget), PAST)
                for name, widget in (('icon', icon),
                                     ('separator', separator))}

    def test_light_desktop(self):
        for name, ratio in self._measure(dark=False).items():
            with self.subTest(name):
                self.assertGreaterEqual(ratio, FLOOR)

    def test_dark_desktop(self):
        for name, ratio in self._measure(dark=True).items():
            with self.subTest(name):
                self.assertGreaterEqual(ratio, FLOOR)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PAST_ICONS_CONTRAST_TESTS_PASSED')
