"""A schedule nobody could read is not Sunday the 1st.

Five readers in the schedule group and the log level collapsed a failed
read to a default and said nothing. The defaults are weekday 7 and day 1,
so an unreadable schedule was drawn as a perfectly ordinary one:

    con basura en disco:      {'weekday': ('domingo', False), 'day': (1, False)}
    de verdad domingo dia 1:  {'weekday': ('domingo', False), 'day': (1, False)}

Identical, which is the whole of it.

Premise measured against the real core, the same question as #412, #413,
#415, #420, #422 and #425 - does the write survive the failed read:

    weekday       LANZA ValueError   y la escritura sobrevive ('3' -> '5')
    day           LANZA ValueError   y la escritura sobrevive ('17' -> '9')
    custom_hours  NO LANZA -> 'x'  (premisa se autoanula)
    period        LANZA ValueError   y la escritura sobrevive ('6' -> '4')
    unit          LANZA ValueError   y la escritura sobrevive ('10' -> '30')
    log_level     LANZA ValueError   y la escritura sobrevive ('2' -> '1')

The custom hours field is the negative worth keeping: `customBackupTime()`
returns the string as stored, with no conversion, so nothing here applies
to it and it is deliberately untouched.

The second half is the coupling. `_save_schedule_repeat` was connected to
both the period spin and the unit combo, so either control wrote both
settings:

    sano: period='6' unit='10'
    en pantalla: period=1 unit_idx=0
    tras tocar SOLO la unidad: period='1' unit='30'

The user changed hours to weeks; the period they never touched went from
unreadable to 1, taken from a spin showing a fallback. So clearing a
warning has to be per value and not per row - a half-repaired schedule is
a reachable state.

What is pinned here is the distinction, not the wording.
"""
import itertools
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio, Gtk, GLib  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import isolated_home  # noqa: E402

CONFIG = '~/.config/backintime/config'
WEEKDAY = 'profile1.schedule.weekday'
DAY = 'profile1.schedule.day'
PERIOD = 'profile1.schedule.repeatedly.period'
UNIT = 'profile1.schedule.repeatedly.unit'
LOG = 'profile1.snapshots.log_level'
UNREADABLE = 'no se pudo leer esta opción'
# Stored values chosen so none of them is the fallback the screen used to
# draw: not 7, not 1, not 20, not 3.
STORED = {WEEKDAY: 3, DAY: 17, PERIOD: 6, UNIT: 10, LOG: 2}


def pump():
    ctx = GLib.MainContext.default()
    for _ in range(50):
        while ctx.pending():
            ctx.iteration(False)


def _collect(widget, kind, out):
    child = (widget.get_first_child()
             if hasattr(widget, 'get_first_child') else None)
    while child is not None:
        if isinstance(child, kind):
            out.append(child)
        _collect(child, kind, out)
        child = child.get_next_sibling()
    return out


def stored(key):
    path = Path(os.path.expanduser(CONFIG))
    if not path.exists():
        return None
    m = re.search(rf'^{re.escape(key)}=(.*)$', path.read_text(), re.M)
    return m.group(1) if m else None


def poison(key, value='x'):
    path = Path(os.path.expanduser(CONFIG))
    raw = path.read_text()
    if re.search(rf'^{re.escape(key)}=.*$', raw, re.M):
        raw = re.sub(rf'^{re.escape(key)}=.*$', f'{key}={value}', raw,
                     flags=re.M)
    else:
        raw = raw.rstrip('\n') + f'\n{key}={value}\n'
    path.write_text(raw)


def subtitle_of(row):
    if row is None:
        return ''
    if isinstance(row, (Adw.ActionRow, Adw.ComboRow)):
        return row.get_subtitle() or ''
    sub = getattr(row, 'subtitle', None)
    return (sub.get_label() if sub is not None else '') or ''


class ScheduleTestCase(unittest.TestCase):
    """A profile scheduled monthly, on the 17th, repeating every 6."""

    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeSched%d' % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        cfg = self.app.backend.cfg
        # 40 is monthly, which is what puts the day-of-month row on screen.
        cfg.setScheduleMode(40)
        cfg.setScheduleWeekday(STORED[WEEKDAY])
        cfg.setScheduleDay(STORED[DAY])
        cfg.setScheduleRepeatedPeriod(STORED[PERIOD])
        cfg.setScheduleRepeatedUnit(STORED[UNIT])
        cfg.setLogLevel(STORED[LOG])
        ui.save(cfg)

    def fresh_backend(self):
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        return self.app.backend

    def prefs(self, *broken):
        for key in broken:
            poison(key)
        self.fresh_backend()
        window = PreferencesWindow(self.app)
        pump()
        # The walk from the window does not hand over the rows of a page
        # that is not on screen (#420, #422, #425).
        window._general_page()
        pump()
        return window

    def sheet(self, *broken):
        for key in broken:
            poison(key)
        self.fresh_backend()
        sheet = SettingsSheet(self.app)
        self.addCleanup(sheet.destroy)
        pump()
        for expander in _collect(sheet, Gtk.Expander, []):
            expander.set_expanded(True)
        pump()
        return sheet

    def log_row(self, sheet):
        for box in _collect(sheet, Gtk.Box, []):
            label = getattr(box, 'title_label', None)
            if label is not None and (label.get_label() or '') == \
                    'Nivel de registro':
                return box
        self.fail('the log level row is not on the settings sheet')


class TheScheduleWeShowTests(ScheduleTestCase):
    def test_the_weekday_row_says_it(self):
        window = self.prefs(WEEKDAY)
        self.assertIn(
            UNREADABLE, subtitle_of(window.schedule_weekday_row).lower(),
            'an unreadable weekday was drawn as Sunday with no warning: %r'
            % subtitle_of(window.schedule_weekday_row))

    def test_it_does_not_look_like_a_profile_on_sunday(self):
        """The distinction, which is the whole of this issue."""
        broken = subtitle_of(self.prefs(WEEKDAY).schedule_weekday_row)
        honest = self.prefs()
        honest.cfg.setScheduleWeekday(7)
        ui.save(honest.cfg)
        real = subtitle_of(self.prefs().schedule_weekday_row)
        self.assertNotEqual(
            real, broken,
            'a weekday that could not be read and a profile really set to '
            'Sunday drew the same row')

    def test_the_day_row_says_it(self):
        window = self.prefs(DAY)
        self.assertIn(UNREADABLE, subtitle_of(window.schedule_day_row).lower(),
                      'an unreadable day of the month was drawn as the 1st '
                      'with no warning: %r'
                      % subtitle_of(window.schedule_day_row))

    def test_the_repeat_row_says_it_for_the_period(self):
        window = self.prefs(PERIOD)
        self.assertIn(UNREADABLE,
                      subtitle_of(window.schedule_repeat_row).lower())

    def test_the_repeat_row_says_it_for_the_unit(self):
        """Not in the issue: scheduleRepeatedUnit() converts twice."""
        window = self.prefs(UNIT)
        self.assertIn(UNREADABLE,
                      subtitle_of(window.schedule_repeat_row).lower())

    def test_the_log_level_row_says_it(self):
        sheet = self.sheet(LOG)
        self.assertIn(UNREADABLE, subtitle_of(self.log_row(sheet)).lower(),
                      'an unreadable log level was drawn as «Todo» with no '
                      'warning: %r' % subtitle_of(self.log_row(sheet)))

    def test_the_log_level_row_keeps_what_it_already_said(self):
        """The row has a subtitle of its own, which is not expendable."""
        sheet = self.sheet(LOG)
        self.assertIn('takesnapshot.log',
                      subtitle_of(self.log_row(sheet)).lower())


class TheNeighbourWeOverwroteTests(ScheduleTestCase):
    """One control, two settings: the coupling measured in the issue."""

    def test_touching_the_unit_does_not_write_the_period(self):
        window = self.prefs(PERIOD)
        combo = window.schedule_unit_combo
        combo.set_selected(0 if combo.get_selected() != 0 else 2)
        pump()
        self.assertEqual(
            'x', stored(PERIOD),
            'choosing a unit wrote a period the user never chose, taken '
            'from a spin that was showing a fallback')

    def test_touching_the_period_does_not_write_the_unit(self):
        window = self.prefs(UNIT)
        window.schedule_period_spin.set_value(STORED[PERIOD] + 1)
        pump()
        self.assertEqual('x', stored(UNIT),
                         'choosing a period wrote a unit the user never '
                         'chose')

    def test_each_one_still_writes_itself(self):
        """So the fix is not "stop writing"."""
        window = self.prefs()
        window.schedule_period_spin.set_value(9)
        pump()
        self.assertEqual('9', stored(PERIOD))
        combo = window.schedule_unit_combo
        combo.set_selected(0)
        pump()
        self.assertEqual(str(window._repeat_units[0]), stored(UNIT))


class TheRepairTests(ScheduleTestCase):
    """Follows #413, #420, #422 and #425: the repair stays possible."""

    def test_the_weekday_can_still_be_chosen(self):
        window = self.prefs(WEEKDAY)
        window.schedule_weekday_row.set_selected(2)
        pump()
        self.assertEqual('3', stored(WEEKDAY),
                         'with the stored weekday unparseable, choosing one '
                         'did not write it')

    def test_the_day_can_still_be_chosen(self):
        window = self.prefs(DAY)
        window.schedule_day_spin.set_value(12)
        pump()
        self.assertEqual('12', stored(DAY))

    def test_the_warning_goes_away_once_the_weekday_is_chosen(self):
        window = self.prefs(WEEKDAY)
        self.assertIn(UNREADABLE,
                      subtitle_of(window.schedule_weekday_row).lower(),
                      'the premise of this check does not hold')
        window.schedule_weekday_row.set_selected(2)
        pump()
        self.assertNotIn(
            UNREADABLE, subtitle_of(window.schedule_weekday_row).lower(),
            'the weekday on screen is the one the user just chose and the '
            'row still says it could not be read')

    def test_the_warning_stays_while_the_neighbour_is_unreadable(self):
        """Per value, not per row: a half-repaired schedule is reachable."""
        window = self.prefs(PERIOD, UNIT)
        window.schedule_period_spin.set_value(9)
        pump()
        self.assertEqual('9', stored(PERIOD),
                         'the premise of this check does not hold')
        self.assertIn(
            UNREADABLE, subtitle_of(window.schedule_repeat_row).lower(),
            'repairing the period cleared a warning that was also about '
            'the unit, which is still unreadable')

    def test_the_log_level_warning_goes_away_too(self):
        sheet = self.sheet(LOG)
        row = self.log_row(sheet)
        self.assertIn(UNREADABLE, subtitle_of(row).lower(),
                      'the premise of this check does not hold')
        sheet._set_log_level(1)
        pump()
        self.assertEqual('1', stored(LOG),
                         'choosing a log level did not store it')
        self.assertNotIn(UNREADABLE, subtitle_of(row).lower())
        self.assertIn('takesnapshot.log', subtitle_of(row).lower(),
                      'clearing the warning took the row\'s own subtitle '
                      'with it')

    def test_and_goes_away_when_both_are_repaired(self):
        window = self.prefs(PERIOD, UNIT)
        window.schedule_period_spin.set_value(9)
        pump()
        window.schedule_unit_combo.set_selected(0)
        pump()
        self.assertNotIn(UNREADABLE,
                         subtitle_of(window.schedule_repeat_row).lower())


class TheHonestCasesTests(ScheduleTestCase):
    """None of this may turn into "always warn"."""

    def test_a_readable_schedule_is_not_marked(self):
        window = self.prefs()
        for name, row in (('weekday', window.schedule_weekday_row),
                          ('day', window.schedule_day_row),
                          ('repeat', window.schedule_repeat_row)):
            with self.subTest(row=name):
                self.assertNotIn(UNREADABLE, subtitle_of(row).lower())

    def test_a_readable_log_level_is_not_marked(self):
        sheet = self.sheet()
        self.assertNotIn(UNREADABLE, subtitle_of(self.log_row(sheet)).lower())

    def test_the_stored_schedule_is_still_what_is_shown(self):
        window = self.prefs()
        self.assertEqual(STORED[WEEKDAY],
                         window.schedule_weekday_row.get_selected() + 1)
        self.assertEqual(STORED[DAY],
                         window.schedule_day_spin.get_value_as_int())
        self.assertEqual(STORED[PERIOD],
                         window.schedule_period_spin.get_value_as_int())
        self.assertEqual(
            STORED[UNIT],
            window._repeat_units[window.schedule_unit_combo.get_selected()])


class ThePremiseTests(ScheduleTestCase):
    """The facts this file stands on, against the real core."""

    def test_the_reads_raise_and_the_writes_survive(self):
        readers = (
            (WEEKDAY, 'scheduleWeekday', 'setScheduleWeekday', 5),
            (DAY, 'scheduleDay', 'setScheduleDay', 9),
            (PERIOD, 'scheduleRepeatedPeriod', 'setScheduleRepeatedPeriod', 4),
            (UNIT, 'scheduleRepeatedUnit', 'setScheduleRepeatedUnit', 30),
            (LOG, 'logLevel', 'setLogLevel', 1),
        )
        for key, reader, setter, value in readers:
            with self.subTest(setting=key):
                poison(key)
                cfg = self.fresh_backend().cfg
                with self.assertRaises(Exception):
                    getattr(cfg, reader)()
                getattr(cfg, setter)(value)
                ui.save(cfg)
                self.assertEqual(
                    str(value), stored(key),
                    'the write did not survive the failed read, so the '
                    'premise does not hold for %s' % key)

    def test_the_custom_hours_field_is_not_one_of_them(self):
        """What the measurement ruled out, kept so it is not re-guessed.

        `customBackupTime()` returns the string as stored, with no
        conversion, so there is nothing for a failed read to collapse.
        """
        poison('profile1.schedule.custom_time')
        cfg = self.fresh_backend().cfg
        self.assertEqual('x', str(cfg.customBackupTime()),
                         'the custom hours reader now converts, so it '
                         'belongs with the rest after all')

    def test_what_is_drawn_is_the_ordinary_schedule(self):
        """The defect in one line, before any wording is involved."""
        window = self.prefs(WEEKDAY, DAY)
        model = window.schedule_weekday_row.get_model()
        self.assertEqual(
            'domingo',
            model.get_string(window.schedule_weekday_row.get_selected()),
            'the weekday drawn for an unreadable value is no longer '
            'Sunday, so these checks are measuring something else')
        self.assertEqual(1, window.schedule_day_spin.get_value_as_int())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SCHEDULE_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
