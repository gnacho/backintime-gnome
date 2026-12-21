"""The schedule has to be configurable, not just selectable.

The engine has had setScheduleTime, setScheduleWeekday, setScheduleDay,
setCustomBackupTime and the two repeatedly setters all along, and none was
wired up: a daily copy ran at whatever hour the config happened to carry,
and CUSTOM_HOUR and REPEATEDLY were selectable in the dropdown with nothing
to set their values with.

The controls are found by their titles and types rather than by the
attributes this adds, so the assertions also run against the old code.
"""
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


def row_titled(root, title, kind=Adw.PreferencesRow):
    return find_widget(root, lambda w: isinstance(w, kind)
                       and w.get_title() == title)


def spins_in(widget, found=None):
    """Every spin button under ``widget``, in the order they are shown."""
    found = [] if found is None else found
    if isinstance(widget, Gtk.SpinButton):
        found.append(widget)
    child = first_child(widget)
    while child is not None:
        spins_in(child, found)
        child = child.get_next_sibling()
    return found


def custom_hours_are_valid(text):
    """Call the validator, if there is one.

    Imported here rather than at the top of the file so that its absence
    does not stop the UI assertions below from running against the old
    code: an ImportError would hide them all.
    """
    import bitgnome.backend as backend_module
    checker = getattr(backend_module, 'custom_hours_are_valid', None)
    if checker is None:
        raise AssertionError(
            'nothing checks the custom hours, so whatever is typed lands '
            'in the crontab verbatim')
    return checker(text)


class CustomHourValidationTests(unittest.TestCase):
    """schedule.create_cron_line() interpolates this into the hour field.

    It does no checking at all, so whatever is typed lands in the crontab
    verbatim and the copy stops running.
    """

    def test_a_list_of_hours_is_accepted(self):
        self.assertTrue(custom_hours_are_valid('8,12,18,23'))

    def test_a_step_is_accepted(self):
        self.assertTrue(custom_hours_are_valid('*/3'))

    def test_midnight_is_accepted(self):
        self.assertTrue(custom_hours_are_valid('0'))

    def test_an_hour_out_of_range_is_refused(self):
        self.assertFalse(custom_hours_are_valid('24'))

    def test_words_are_refused(self):
        self.assertFalse(custom_hours_are_valid('ocho'))

    def test_an_empty_field_is_refused(self):
        self.assertFalse(custom_hours_are_valid('   '))

    def test_a_repeated_hour_is_refused(self):
        self.assertFalse(custom_hours_are_valid('8,8'))

    def test_a_zero_step_is_refused(self):
        self.assertFalse(custom_hours_are_valid('*/0'))


class ScheduleControlTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg

    def _open(self, mode_name='DAY'):
        self.cfg.setScheduleMode(getattr(self.cfg, mode_name))
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    # ------------------------------------------------------------- hour
    def test_the_hour_can_be_set_for_a_daily_copy(self):
        window = self._open('DAY')
        row = row_titled(window, 'Hora')
        self.assertIsNotNone(
            row, 'a daily copy runs at whatever hour the config carried, '
                 'with no way to change it')
        spins = spins_in(row)
        self.assertEqual(len(spins), 2, 'expected an hour and a minute')
        hour, minute = spins[0], spins[1]
        hour.set_value(23)
        minute.set_value(45)
        self.assertEqual(int(self.cfg.scheduleTime()), 2345)
        self.assertEqual(tuple(self.cfg.scheduleHourMinute()), (23, 45))

    def test_the_stored_hour_is_shown(self):
        self.cfg.setScheduleTime(730)
        window = self._open('DAY')
        spins = spins_in(row_titled(window, 'Hora'))
        self.assertEqual(
            (int(spins[0].get_value()), int(spins[1].get_value())), (7, 30))

    def test_a_repeatedly_copy_has_no_hour_to_set(self):
        window = self._open('REPEATEDLY')
        row = row_titled(window, 'Hora')
        self.assertFalse(
            row is not None and row.get_visible(),
            'the hour is offered for a mode the core never reads it for')

    # ----------------------------------------------------------- weekday
    def test_the_weekday_can_be_set_for_a_weekly_copy(self):
        window = self._open('WEEK')
        row = row_titled(window, 'Día de la semana', Adw.ComboRow)
        self.assertIsNotNone(row, 'a weekly copy cannot choose its day')
        self.assertTrue(row.get_visible())
        model = row.get_model()
        labels = [model.get_string(i) for i in range(model.get_n_items())]
        self.assertEqual(labels[0], 'lunes', 'the core counts 1 as Monday')
        row.set_selected(labels.index('miércoles'))
        self.assertEqual(int(self.cfg.scheduleWeekday()), 3)

    def test_the_weekday_is_hidden_for_a_daily_copy(self):
        window = self._open('DAY')
        row = row_titled(window, 'Día de la semana', Adw.ComboRow)
        self.assertFalse(row is not None and row.get_visible())

    # --------------------------------------------------------- month day
    def test_the_day_of_month_can_be_set(self):
        window = self._open('MONTH')
        row = row_titled(window, 'Día del mes')
        self.assertIsNotNone(row, 'a monthly copy cannot choose its day')
        self.assertTrue(row.get_visible())
        spin = spins_in(row)[0]
        self.assertEqual(int(spin.get_adjustment().get_upper()), 28,
                         'the core caps the day at 28')
        spin.set_value(15)
        self.assertEqual(int(self.cfg.scheduleDay()), 15)

    # ------------------------------------------------------ custom hours
    def test_custom_hours_can_be_set(self):
        window = self._open('CUSTOM_HOUR')
        row = find_widget(window, lambda w: isinstance(w, Adw.EntryRow)
                          and 'Horas' in (w.get_title() or ''))
        self.assertIsNotNone(
            row, 'CUSTOM_HOUR was selectable with nothing to configure')
        self.assertTrue(row.get_visible())
        row.set_text('7,13,21')
        row.emit('apply')
        self.assertEqual(str(self.cfg.customBackupTime()), '7,13,21')

    def test_nonsense_custom_hours_are_not_written(self):
        self.cfg.setCustomBackupTime('8,12,18,23')
        window = self._open('CUSTOM_HOUR')
        row = find_widget(window, lambda w: isinstance(w, Adw.EntryRow)
                          and 'Horas' in (w.get_title() or ''))
        row.set_text('a las ocho')
        row.emit('apply')
        self.assertEqual(
            str(self.cfg.customBackupTime()), '8,12,18,23',
            'a crontab the core cannot build was written anyway')

    # -------------------------------------------------------- repeatedly
    def test_the_repeat_period_and_unit_can_be_set(self):
        window = self._open('REPEATEDLY')
        row = row_titled(window, 'Repetir cada')
        self.assertIsNotNone(
            row, 'REPEATEDLY was selectable with nothing to configure')
        self.assertTrue(row.get_visible())
        spins_in(row)[0].set_value(3)
        combo = find_widget(row, lambda w: isinstance(w, Gtk.DropDown))
        model = combo.get_model()
        labels = [model.get_string(i) for i in range(model.get_n_items())]
        combo.set_selected(labels.index('semanas'))
        self.assertEqual(int(self.cfg.scheduleRepeatedPeriod()), 3)
        unit = self.cfg.scheduleRepeatedUnit()
        self.assertEqual(int(getattr(unit, 'value', unit)), 30)

    # ------------------------------------------------------- the switch
    def test_the_controls_follow_the_chosen_mode(self):
        window = self._open('DAY')
        modes = [getattr(m, 'name', str(m))
                 for m in window._schedule_modes()]
        row = find_widget(window, lambda w: isinstance(w, Adw.ComboRow)
                          and w.get_title() == 'Programar instantáneas')
        self.assertIsNotNone(row)
        row.set_selected(modes.index('WEEK'))
        self.assertTrue(
            row_titled(window, 'Día de la semana', Adw.ComboRow).get_visible(),
            'picking a weekly copy did not bring up its day')
        row.set_selected(modes.index('CUSTOM_HOUR'))
        self.assertFalse(
            row_titled(window, 'Día de la semana', Adw.ComboRow).get_visible())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SCHEDULE_CONTROL_TESTS_PASSED')
    else:
        raise SystemExit(1)
