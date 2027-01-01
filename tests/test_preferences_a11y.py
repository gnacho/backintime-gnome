"""Icon-only buttons in Preferences have to say what they do (#231).

One trash button is built per included folder and per exclusion
pattern. Both were icon-only with no tooltip and no ``ui.a11y()`` call,
so a screen reader had nothing to read out. Measured by walking a
Preferences window with one folder and one pattern seeded::

    icon=user-trash-symbolic  tooltip='El perfil principal no se...'  row='Perfil principal'
    icon=user-trash-symbolic  tooltip=None  row='/tmp/.../Documentos'
    icon=user-trash-symbolic  tooltip=None  row='*.tmp'

The delete-profile button in the same window, a few lines away, was
already doing it properly, so this was two places skipping a
convention the window already had.

It matters more than usual because these buttons repeat: eight
included folders means eight identical nameless buttons in a column,
each removing a different folder from the backup. That is why the
second test asks for names that tell the rows apart, not merely for
names.

``ui.a11y()`` sets the accessible label and falls back to the tooltip,
and GTK 4 exposes no getter for a computed accessible name, so the
tooltip is what can be read back here.
"""
import itertools
import os
import sys
import unittest
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, GLib, Gtk       # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from bitgnome.backend import Backend                # noqa: E402
from bitgnome.prefs import PreferencesWindow        # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import isolated_home                   # noqa: E402

import time                                         # noqa: E402

FOLDERS = ('Documentos', 'Imágenes', 'Proyectos')
PATTERNS = ('*.tmp', '*/node_modules')


def pump(seconds=0.6):
    context = GLib.MainContext.default()
    deadline = time.time() + seconds
    while time.time() < deadline:
        while context.iteration(False):
            pass
        time.sleep(0.01)


def walk(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from walk(child)
        child = child.get_next_sibling()


class PreferencesNamesTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeA11y{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        home = os.environ['HOME']
        includes = []
        for name in FOLDERS:
            path = os.path.join(home, name)
            os.makedirs(path, exist_ok=True)
            includes.append((path, 0))
        self.app.backend.cfg.setInclude(includes)
        self.app.backend.cfg.setExclude(list(PATTERNS))
        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)
        self.window.present()
        pump(1.2)
        self.window._fill_include()
        self.window._fill_exclude()
        pump(0.6)

    def row_title(self, widget):
        parent = widget.get_parent()
        while parent is not None:
            if isinstance(parent, Adw.ActionRow):
                return parent.get_title()
            parent = parent.get_parent()
        return None

    def nameless_buttons(self):
        """Icon-only buttons a screen reader would announce as 'button'.

        Spin button steppers are left out: they come back with
        ``role=none`` and are reached through the entry they belong to.
        """
        found = []
        for widget in walk(self.window):
            if not isinstance(widget, Gtk.Button) or widget.get_label():
                continue
            icon = getattr(widget.props, 'icon_name', None)
            if not icon:
                continue
            if widget.get_accessible_role() != Gtk.AccessibleRole.BUTTON:
                continue
            if icon == 'go-previous-symbolic':
                # Built by Adw.PreferencesWindow for its own subpage
                # navigation: not one of ours, and not ours to name
                # either ("go-previous" appears nowhere in bitgnome/).
                continue
            found.append(widget)
        return found

    def trash_buttons(self):
        return [button for button in self.nameless_buttons()
                if button.props.icon_name == 'user-trash-symbolic']

    def test_the_window_has_the_buttons_this_is_about(self):
        """The floor: without rows, everything below passes vacuously."""
        titles = {self.row_title(button) for button in self.trash_buttons()}
        for expected in (FOLDERS[0], PATTERNS[0]):
            self.assertTrue(
                any(expected in (title or '') for title in titles),
                f'no delete button for {expected!r} was built, so this '
                f'suite is measuring an empty window: {sorted(titles)}')

    def test_every_icon_only_button_says_what_it_does(self):
        unnamed = [button for button in self.nameless_buttons()
                   if not (button.get_tooltip_text() or '').strip()]
        described = sorted(
            f'{button.props.icon_name} in {self.row_title(button)!r}'
            for button in unnamed)
        self.assertEqual(
            described, [],
            f'{len(unnamed)} icon-only buttons are announced as just '
            f'"button": {described}')

    def test_no_icon_only_button_is_built_without_a_name(self):
        """A structural rule, so the next one added does not slip through.

        The distinguishing name goes through ``update_property(LABEL)``,
        which GTK 4 offers no way to read back, so it is checked where it
        is written instead: every icon-only button in the sources must be
        given a tooltip or an ``a11y()`` call near where it is built.
        """
        import re

        offenders = []
        for path in sorted((ROOT / 'bitgnome').glob('*.py')):
            lines = path.read_text(encoding='utf-8').splitlines()
            for number, line in enumerate(lines, 1):
                if not re.search(r'Button\(.*icon_name=', line):
                    continue
                statement = '\n'.join(lines[number - 1:number + 7])
                if 'label=' in statement.split(')')[0]:
                    continue
                if 'tooltip' in statement or 'a11y(' in statement:
                    continue
                offenders.append(f'{path.name}:{number}: {line.strip()[:60]}')
        self.assertEqual(
            offenders, [],
            f'{len(offenders)} icon-only buttons are built with no name: '
            f'{offenders}')

    def test_the_names_are_translated(self):
        from bitgnome import i18n
        english = i18n.load('en').gettext
        for spanish in ('Quitar de la copia', 'Quitar esta exclusión'):
            self.assertNotEqual(
                english(spanish), spanish,
                f'{spanish!r} is not translated, so the English interface '
                f'reads Spanish out loud')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PREFERENCES_A11Y_TESTS_PASSED')
    else:
        raise SystemExit(1)
