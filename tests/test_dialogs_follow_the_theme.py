"""Every window follows the desktop theme (#223).

``ui.apply_theme()`` adds the ``rw-dark`` class, which is what every dark
surface in the stylesheet hangs off. Its own docstring says what happens
without it: the window is "painted light over dark libadwaita widgets".

Every window called it except ``EncryptionSetupDialog``, added in 0.5.0,
so on a dark desktop libadwaita gave it a dark background while the
stylesheet kept handing it the light-desktop colours::

                       .rw-soft (Cancel)   has .rw-dark
    light desktop            5.15             False
    dark desktop             2.95             False

With the class, the same button gets #c3b6f5 instead of #6d54d8 and
lands at 8.55.

The wizard is the one window that does not need it: it paints its own
gradient on every desktop and the stylesheet has .rw-wizard rules for
the widgets inside it. That exception is written down here, so the next
window to forget the call is not waved through as another one.

The contrast helpers come from the suite that measured #220 rather than
being copied: one definition of what readable means.

What this does not cover: the handler apply_theme() connects is never
disconnected, because the closure holds the window and the window can
then never be finalised to emit 'destroy'. That is its own defect and
has its own issue, #224.
"""
import re
import sys
import unittest
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from test_wizard_text_contrast import (              # noqa: E402
    FLOOR, ContrastBase, colour_of, contrast, named_colour)

# Always dark by design, with its own .rw-wizard rules for every widget.
ALLOWED_WITHOUT_IT = {'FirstRunWizard'}

WINDOW_BASES = ('Adw.Window', 'Adw.ApplicationWindow',
                'Adw.PreferencesWindow', 'Gtk.Window')


def windows():
    """Every window class in the app, with whether it applies the theme."""
    found = []
    for path in sorted((ROOT / 'bitgnome').glob('*.py')):
        lines = path.read_text(errors='replace').splitlines()
        for number, line in enumerate(lines):
            match = re.match(r'class (\w+)\(([\w.]+)\)', line)
            if not match or match.group(2) not in WINDOW_BASES:
                continue
            end = len(lines)
            for ahead in range(number + 1, len(lines)):
                if lines[ahead].startswith('class '):
                    end = ahead
                    break
            body = '\n'.join(lines[number + 1:end])
            found.append((f'{path.name}:{number + 1}', match.group(1),
                          'apply_theme' in body))
    return found


class EveryWindowTests(unittest.TestCase):
    """The structural half: nobody else forgets the call."""

    def test_the_app_still_has_windows_to_check(self):
        """Without this the rest passes when the walk finds nothing."""
        self.assertGreaterEqual(
            len(windows()), 8,
            'the window walk found almost nothing, so it stopped measuring')

    def test_every_window_applies_the_theme(self):
        missing = [f'{where} {name}' for where, name, has in windows()
                   if not has and name not in ALLOWED_WITHOUT_IT]
        self.assertEqual(
            missing, [],
            'these windows never call ui.apply_theme(), so the stylesheet '
            'hands them the light-desktop colours on a dark desktop')

    def test_the_wizard_is_the_only_exception_and_it_is_still_dark(self):
        """It is excused because it paints its own gradient, not by habit."""
        css = (ROOT / 'bitgnome' / 'style.css').read_text(errors='replace')
        self.assertTrue(
            '.rw-wizard {' in css and 'linear-gradient' in css,
            'the wizard no longer paints its own background, so it needs '
            'apply_theme() like everything else')

    def test_the_exception_list_is_not_a_dumping_ground(self):
        names = {name for _where, name, _has in windows()}
        self.assertTrue(
            ALLOWED_WITHOUT_IT <= names,
            'the exception list names a window that no longer exists')
        self.assertEqual(
            len(ALLOWED_WITHOUT_IT), 1,
            'more windows were excused from following the desktop theme')


class EncryptionDialogThemeTests(ContrastBase):
    """The measured half, on the dialog that forgot it."""

    def buttons(self, dialog):
        found = []
        pending = [dialog.get_content()]
        while pending:
            widget = pending.pop()
            if 'rw-soft' in widget.get_css_classes():
                found.append(widget)
            child = widget.get_first_child()
            while child is not None:
                pending.append(child)
                child = child.get_next_sibling()
        return found

    def test_it_takes_the_dark_class_on_a_dark_desktop(self):
        self.scheme(dark=True)
        dialog = self.dialog()
        self.assertIn(
            'rw-dark', dialog.get_css_classes(),
            'the dialog does not follow the desktop theme, so the '
            'stylesheet gives it the light-desktop colours')

    def test_it_drops_the_dark_class_on_a_light_desktop(self):
        self.scheme(dark=False)
        dialog = self.dialog()
        self.assertNotIn('rw-dark', dialog.get_css_classes())

    def test_its_buttons_are_readable_on_a_dark_desktop(self):
        """Cancel was at 2.95 there, under the 4.5 for body text."""
        self.scheme(dark=True)
        dialog = self.dialog()
        behind = named_colour(dialog, 'window_bg_color', (34, 34, 38, 1.0))
        found = self.buttons(dialog)
        self.assertTrue(found, 'the dialog has no .rw-soft button any more')
        for index, button in enumerate(found):
            measured = contrast(colour_of(button), behind)
            self.assertGreaterEqual(
                measured, FLOOR,
                f'.rw-soft button {index} sits at {measured} on the dark '
                f'window, which is under {FLOOR}')

    def test_its_buttons_are_still_readable_on_a_light_desktop(self):
        """The fix must not trade one desktop for the other."""
        self.scheme(dark=False)
        dialog = self.dialog()
        behind = named_colour(dialog, 'window_bg_color')
        for index, button in enumerate(self.buttons(dialog)):
            measured = contrast(colour_of(button), behind)
            self.assertGreaterEqual(
                measured, FLOOR,
                f'.rw-soft button {index} sits at {measured} on the light '
                f'window')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DIALOG_THEME_TESTS_PASSED')
    else:
        raise SystemExit(1)
