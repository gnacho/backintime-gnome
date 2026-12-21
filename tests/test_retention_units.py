"""Preferences must not rewrite a retention unit it cannot show.

The dropdown offered days, weeks and years and fell back to index 2 for
anything else, so a profile set to months or hours showed "years". Then any
control in that row writes the whole triple, so the first touch turned
"10 months", which the engine never acts on, into "10 years", which it does,
with nothing said.

The rest of the app already knows: settings_sheet marks these units as
unsupported and warns about them. The core is the reason:
config._remove_old_snapshots_date() handles DAY, WEEK and YEAR, and for
anything else logs critical and answers date(1, 1, 1).
"""
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gtk  # noqa: E402

from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, first_child, isolated_home  # noqa: E402

MONTH = 40
HOUR = 10
DAY = 20
WEEK = 30
YEAR = 80


def find_widget(widget, predicate):
    if predicate(widget):
        return widget
    child = first_child(widget)
    while child is not None:
        found = find_widget(child, predicate)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def find_all(widget, predicate, found=None):
    found = [] if found is None else found
    if predicate(widget):
        found.append(widget)
    child = first_child(widget)
    while child is not None:
        find_all(child, predicate, found)
        child = child.get_next_sibling()
    return found


class CoreBehaviourTests(unittest.TestCase):
    """The premise, measured against the installed core."""

    def setUp(self):
        sys.path.insert(0, '/usr/share/backintime/common')
        try:
            import bitbase
            import config
        except ImportError:
            self.skipTest('the Back In Time core is not installed')
        # setRemoveOldSnapshots() stores bitbase.TimeUnit(unit), and
        # removeOldSnapshots() hands that enum back, so this is exactly what
        # the engine is given. A raw int matches neither branch.
        self.unit = bitbase.TimeUnit
        self.date_for = config._remove_old_snapshots_date

    def test_the_engine_removes_nothing_with_months(self):
        self.assertEqual(self.date_for(10, self.unit.MONTH), datetime.date(1, 1, 1),
                         'the core now handles months after all')

    def test_the_engine_removes_nothing_with_hours(self):
        self.assertEqual(self.date_for(6, self.unit.HOUR), datetime.date(1, 1, 1))

    def test_the_engine_does_act_on_years(self):
        self.assertNotEqual(self.date_for(10, self.unit.YEAR), datetime.date(1, 1, 1),
                            'rewriting months as years is not harmless')


class RetentionUnitTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg

    def _open(self, enabled=True, value=10, unit=MONTH):
        self.cfg.setRemoveOldSnapshots(enabled, value, unit)
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    def _row(self, window):
        row = find_widget(
            window, lambda w: isinstance(w, Adw.ActionRow)
            and w.get_title() == 'Eliminar instantáneas más antiguas de')
        self.assertIsNotNone(row, 'the auto-remove row is not there')
        return row

    def _controls(self, window):
        row = self._row(window)
        switch = find_widget(row, lambda w: isinstance(w, Gtk.Switch))
        spin = find_widget(row, lambda w: isinstance(w, Gtk.SpinButton))
        drop = find_widget(row, lambda w: isinstance(w, Gtk.DropDown))
        return switch, spin, drop

    def _stored(self):
        enabled, value, unit = self.cfg.removeOldSnapshots()
        return enabled, value, int(getattr(unit, 'value', unit))

    def _labels(self, drop):
        model = drop.get_model()
        return [model.get_string(i) for i in range(model.get_n_items())]

    # ------------------------------------------------------- the rewrite
    def test_touching_the_row_does_not_turn_months_into_years(self):
        window = self._open(unit=MONTH)
        switch, _spin, _drop = self._controls(window)
        switch.set_active(not switch.get_active())
        _enabled, value, unit = self._stored()
        self.assertEqual(
            unit, MONTH,
            'the profile was rewritten to another unit by touching an '
            'unrelated control')
        self.assertEqual(value, 10)

    def test_touching_the_row_does_not_turn_hours_into_years(self):
        window = self._open(value=6, unit=HOUR)
        switch, _spin, _drop = self._controls(window)
        switch.set_active(not switch.get_active())
        _enabled, value, unit = self._stored()
        self.assertEqual(unit, HOUR)
        self.assertEqual(value, 6)

    def test_an_unsupported_unit_is_shown_as_what_it_is(self):
        window = self._open(unit=MONTH)
        _switch, _spin, drop = self._controls(window)
        labels = self._labels(drop)
        self.assertIn('meses', labels,
                      'the dropdown cannot even name the stored unit')
        self.assertEqual(labels[drop.get_selected()], 'meses',
                         'a profile set to months was displayed as years')

    def test_the_row_says_nothing_will_be_removed(self):
        window = self._open(unit=MONTH)
        subtitle = self._row(window).get_subtitle() or ''
        self.assertIn('no borra', subtitle,
                      'the user is not told the engine ignores this setting')

    def test_a_supported_unit_is_offered_without_any_warning(self):
        window = self._open(value=2, unit=WEEK)
        _switch, _spin, drop = self._controls(window)
        self.assertEqual(self._labels(drop),
                         ['días', 'semanas', 'años'])
        self.assertEqual(self._labels(drop)[drop.get_selected()], 'semanas')
        self.assertFalse(self._row(window).get_subtitle(),
                         'a perfectly good setting was flagged as broken')

    def test_choosing_a_supported_unit_on_purpose_does_write_it(self):
        window = self._open(unit=MONTH)
        _switch, _spin, drop = self._controls(window)
        drop.set_selected(self._labels(drop).index('días'))
        _enabled, _value, unit = self._stored()
        self.assertEqual(unit, DAY,
                         'a deliberate change was not saved')

    # --------------------------------------------------------- the zero
    def test_a_stored_zero_is_not_quietly_turned_into_one(self):
        window = self._open(value=0, unit=DAY)
        switch, spin, _drop = self._controls(window)
        self.assertEqual(int(spin.get_value()), 0,
                         'the spin button could not even show the 0')
        switch.set_active(not switch.get_active())
        _enabled, value, _unit = self._stored()
        self.assertEqual(value, 0, 'the stored 0 was rewritten as 1')


class SharedTableTests(unittest.TestCase):
    """The dedup must not have changed what the settings sheet believes."""

    def test_the_settings_sheet_still_knows_the_same_units(self):
        from bitgnome.settings_sheet import (RETENTION_UNSUPPORTED,
                                             UNIT_NAMES)
        self.assertEqual(
            UNIT_NAMES,
            {'HOUR': 'horas', 'DAY': 'días', 'WEEK': 'semanas',
             'MONTH': 'meses', 'YEAR': 'años'})
        self.assertEqual(set(RETENTION_UNSUPPORTED), {'MONTH', 'HOUR'})


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_UNIT_TESTS_PASSED')
    else:
        raise SystemExit(1)
