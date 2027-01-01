"""Neither form may invent a retention policy it could not read (#402).

#400 fixed the card on the front page. The two forms that let someone
*change* the policy read `removeOldSnapshots()` for themselves as well,
and when that read failed they filled a value in and presented it as the
profile's configuration. They did not even agree on what to invent.
Measured in real windows, with the engine raising for real:

    == config con unit=99 (ValueError real) ==
      removeOldSnapshots() -> ValueError: 99 is not a valid TimeUnit
      HOJA marcada         -> 'forever'          <- keeps everything, forever
      PREFS interruptores  -> [True, ...]        <- deletes over 10 years old

The sheet is the worse of the two, because it is a control rather than a
label: someone who wants "Siempre" sees it already selected and correctly
concludes there is nothing to do. And in Preferences the invented values
were armed - `save_old` hangs off all three widgets, so one touch wrote a
ten-year deletion rule nobody had chosen.

What is pinned here is the distinctions, not the wording: pinning a
sentence is how #342 came back in #396, in #400 and here.
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from bitgnome.backend import Backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import isolated_home, pump  # noqa: E402

UNIT_KEY = 'profile1.snapshots.remove_old_snapshots.unit'




def _collect(widget, kind, out):
    if isinstance(widget, kind):
        out.append(widget)
    child = widget.get_first_child() \
        if hasattr(widget, 'get_first_child') else None
    while child is not None:
        _collect(child, kind, out)
        child = child.get_next_sibling()
    return out


def labels(widget):
    return [w.get_text() for w in _collect(widget, Gtk.Label, []) if w.get_text()]


class Wrapped:
    """A cfg with one answer replaced, everything else the real thing."""

    def __init__(self, wrapped):
        self._wrapped = wrapped

    def __getattr__(self, name):
        return getattr(self._wrapped, name)


class Unreadable(Wrapped):
    def removeOldSnapshots(self):
        raise RuntimeError('el motor no contesta')


class KeepsForever(Wrapped):
    """A profile that really is set to keep everything."""

    def removeOldSnapshots(self):
        return (False, 10, 80)


class FormsTestCase(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        FormsTestCase.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeRetentionForms%d'
                            % FormsTestCase.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.real = self.app.backend.cfg

    def _sheet(self, wrapper=None):
        self.app.backend.cfg = self.real if wrapper is None \
            else wrapper(self.real)
        try:
            sheet = SettingsSheet(self.app)
            self.addCleanup(sheet.destroy)
            pump()
            return sheet
        finally:
            self.app.backend.cfg = self.real

    def _age_row(self, wrapper=None):
        """The Antigüedad page of Preferences, built as the app builds it."""
        self.app.backend.cfg = self.real if wrapper is None \
            else wrapper(self.real)
        try:
            prefs = PreferencesWindow(self.app)
            page = prefs._autoremove_page()
            pump()
            return page
        finally:
            self.app.backend.cfg = self.real


class TheCustomRetentionTests(FormsTestCase):
    """A number and a separate plural noun read "1 semanas" (#561)."""

    def _texts(self, value, unit):
        class Stored(Wrapped):
            def removeOldSnapshots(self):
                return (True, value, unit)
        return labels(self._sheet(Stored))

    def test_one_is_singular(self):
        for unit, text in ((20, 'Ahora: 1 día'), (30, 'Ahora: 1 semana')):
            with self.subTest(text):
                self.assertIn(text, self._texts(1, unit))

    def test_several_are_plural(self):
        self.assertIn('Ahora: 5 semanas', self._texts(5, 30))

    def test_a_unit_the_core_does_not_remove_by_is_named_too(self):
        text = ' '.join(self._texts(1, 40))
        self.assertIn('Ahora: 1 mes (', text)

    def test_an_unknown_unit_shows_the_number(self):
        self.assertIn('Ahora: 3', self._texts(3, 77))


class TheSettingsSheetTests(FormsTestCase):
    def _selected(self, sheet):
        control = sheet._retention_control
        return [b.get_label() for b in _collect(control, Gtk.ToggleButton, [])
                if b.get_active()]

    def test_an_unreadable_policy_does_not_select_keep_forever(self):
        sheet = self._sheet(Unreadable)
        self.assertNotIn(
            'Siempre', self._selected(sheet),
            'a retention policy nobody could read was shown as the choice '
            '"keep everything forever", which is a promise about the '
            "user's data made from no evidence")

    def test_nothing_at_all_is_presented_as_the_current_choice(self):
        """No option selected is the only honest state for no answer."""
        sheet = self._sheet(Unreadable)
        self.assertEqual(
            [], self._selected(sheet),
            'an unreadable policy still presented one of the options as '
            'the profile\'s current setting')

    def test_unreadable_and_keep_forever_do_not_look_the_same(self):
        """The distinction, which is the thing that keeps being lost."""
        self.assertNotEqual(
            self._selected(self._sheet(Unreadable)),
            self._selected(self._sheet(KeepsForever)),
            'a policy that could not be read and a profile that really '
            'keeps everything select the same option, which is #342 again')

    def test_the_sheet_says_why_nothing_is_selected(self):
        """An empty control with no explanation is its own puzzle."""
        sheet = self._sheet(Unreadable)
        said = ' '.join(labels(sheet))
        self.assertIn(
            'no se pudo leer', said.lower(),
            'the sheet left every option unselected without saying that '
            'the stored policy could not be read')

    def test_a_profile_that_really_keeps_forever_still_says_so(self):
        """The honest version of the message has to survive the fix."""
        self.assertEqual(
            ['Siempre'], self._selected(self._sheet(KeepsForever)),
            'a profile set to keep everything stopped being shown as such')


class ThePreferencesRowTests(FormsTestCase):
    def test_an_unreadable_policy_does_not_show_an_armed_age_rule(self):
        """The switch is wired to a setter: on means armed, not unknown."""
        page = self._age_row(Unreadable)
        switches = _collect(page, Gtk.Switch, [])
        self.assertTrue(switches, 'no switch found on the Antigüedad page')
        self.assertFalse(
            switches[0].get_active(),
            'a policy that could not be read was drawn as an age rule that '
            'is switched on, and one touch of any control on that row '
            'writes what is on screen')

    def test_the_row_says_the_values_are_not_the_stored_ones(self):
        page = self._age_row(Unreadable)
        said = ' '.join(labels(page))
        self.assertIn(
            'no se pudo leer', said.lower(),
            'Preferences showed a value for a policy it could not read, '
            'with nothing saying so: %r' % said[:200])

    def test_a_real_policy_is_still_shown_as_itself(self):
        """The common case: the row keeps showing the stored rule."""
        try:
            enabled, _value, _unit = self.real.removeOldSnapshots()
        except Exception:  # noqa: BLE001
            self.skipTest('this engine will not answer on a clean config')
        page = self._age_row()
        switches = _collect(page, Gtk.Switch, [])
        self.assertEqual(
            enabled, switches[0].get_active(),
            'the row stopped showing the age rule the profile really has')


class TheEngineReallyRefusesTests(unittest.TestCase):
    """The premise, measured rather than assumed.

    Without this the checks above only prove something about a stub. The
    installed engine reads the unit as
    ``TimeUnit(int(self['snapshots.remove_old_snapshots.unit']))``, so a
    value outside the enum raises for real.
    """

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')

    def test_a_unit_outside_the_enum_makes_the_read_raise(self):
        self.backend.cfg.save()
        path = Path(os.environ['HOME']) / '.config/backintime/config'
        if not path.exists():
            self.skipTest('this engine does not keep its config there')
        lines = [ln for ln in path.read_text().splitlines()
                 if not ln.startswith(UNIT_KEY + '=')]
        path.write_text('\n'.join(lines + [f'{UNIT_KEY}=99']) + '\n')
        again = Backend()
        if again.cfg is None:
            return          # refused even earlier, which is also a failure
        with self.assertRaises(Exception):
            again.cfg.removeOldSnapshots()


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_FORMS_TESTS_PASSED')
    else:
        raise SystemExit(1)
