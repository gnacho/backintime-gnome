"""The schedule row of the preferences window, on an engine with no names.

#303 in the one window where it is worst. On 1.5.5 `scheduleMode()` answers
a bare int, and `bitbase` there has a `ScheduleMode` missing from it, so
`_schedule_modes()` falls back to the Config constants and hands out bare
ints too. Everything downstream compares names::

    modes the row lists: [0, 10, 20, 30, 40, 27, 25, 19]
    labels shown:        ['0', '10', '20', '30', '40', '27', '25', '19']
    selected index:      0

The selection is the part that destroys data rather than merely looking
bad. Index 0 is NONE, so a profile with a working daily schedule opened
this page parked on "no schedule at all", and the row writes the config on
every change: touching anything else on the page turned the schedule off.

And because `_selected_schedule_name()` read the name off the mode as well,
`_update_schedule_visibility()` compared '20' against 'DAY' and hid the
hour, weekday, day, custom-hour and repeat rows for every mode alike -
there was no way to set the time of a daily copy at all.

Reproduced by handing the window what 1.5.5 hands it, not by faking a
version number, the way #248 asks for.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw  # noqa: E402

from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome.settings_sheet import MODE_LABELS  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, first_child, isolated_home  # noqa: E402

# What the Debian engine's Config carries, as numbers, in the order
# prefs._schedule_modes() builds its fallback list in.
UNNAMED_MODES = [0, 10, 20, 30, 40, 27, 25, 19]
DAILY = 20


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


def the_schedule_row(window):
    return find_widget(
        window, lambda w: isinstance(w, Adw.ComboRow)
        and 'Programar' in (w.get_title() or ''))


def row_labels(row):
    model = row.get_model()
    return [model.get_string(i) for i in range(model.get_n_items())]


class ScheduleRowOnAnUnnamedEngineTests(unittest.TestCase):
    """The row as Debian draws it, which is as a column of numbers."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        # Both halves of what 1.5.5 does: the list of modes to offer and
        # the mode this profile is on are plain integers.
        original = PreferencesWindow._schedule_modes
        PreferencesWindow._schedule_modes = lambda _self: list(UNNAMED_MODES)
        self.addCleanup(
            setattr, PreferencesWindow, '_schedule_modes', original)
        self.app.backend.cfg.scheduleMode = lambda *_a, **_k: DAILY

    def window(self):
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    def test_the_row_is_not_a_column_of_numbers(self):
        labels = row_labels(the_schedule_row(self.window()))
        self.assertNotIn(
            str(DAILY), labels,
            'the schedule row offers raw mode numbers, so the user picks '
            'a schedule by guessing what 20 means')
        self.assertIn(MODE_LABELS['DAY'], labels)

    def test_a_daily_schedule_opens_on_daily_and_not_on_none(self):
        row = the_schedule_row(self.window())
        labels = row_labels(row)
        self.assertEqual(
            labels[row.get_selected()], MODE_LABELS['DAY'],
            'a profile with a daily schedule opened on another mode, and '
            'this row writes the config, so the schedule was about to be '
            'turned off by looking at the page')

    def test_the_time_of_a_daily_copy_can_be_set(self):
        window = self.window()
        self.assertTrue(
            window.schedule_time_row.get_visible(),
            'the hour of a daily schedule cannot be set on this engine, '
            'because the mode was compared by a name it does not have')

    def test_the_rows_of_other_modes_stay_hidden(self):
        # The fix must not answer by showing everything: the point of
        # naming the mode is that the window can tell them apart.
        window = self.window()
        self.assertFalse(window.schedule_weekday_row.get_visible())
        self.assertFalse(window.schedule_custom_row.get_visible())
        self.assertFalse(window.schedule_repeat_row.get_visible())


class ScheduleRowOnANamedEngineTests(unittest.TestCase):
    """The engine installed here, unpatched, still behaves."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')

    def test_the_row_lists_names_people_recognise(self):
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        labels = row_labels(the_schedule_row(window))
        self.assertIn(MODE_LABELS['DISABLED'], labels)
        for label in labels:
            self.assertFalse(
                label.isdigit(), 'a raw mode number reached the row')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SCHEDULE_ROW_TESTS_PASSED')
    else:
        raise SystemExit(1)
