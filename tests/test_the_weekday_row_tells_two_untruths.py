"""The weekday row had two separate ways of being wrong about one value.

`min(max(weekday, 1), 7)` with nothing said about it, which produced two
different untruths depending on which side of the range the value fell:

  - A stored 0 is a perfectly good schedule. cron reads 0 as Sunday and
    accepts `0 3 * * 0`. Our list starts at Monday, so index 0 is Monday and
    the window reported a Monday backup that runs on Sunday. No warning fits
    that: the row simply has to show the day cron means.

  - A stored 8, 9, 99 or -1 is refused by cron - `crontab -T` answers «bad
    day-of-week» - and since crontab replaces the whole file, nothing gets
    scheduled for any profile. That one is the #505 shape and gets the #505
    treatment: name the stored value, say nothing will be scheduled, do not
    extend the list, do not rewrite the config by looking.

Measured end to end:

    weekday=0  -> 0 3 * * 0    exit=0 No syntax issues were found
    weekday=8  -> 0 3 * * 8    exit=1 "ct":1: bad day-of-week
    weekday=99 -> 0 3 * * 99   exit=1 "ct":1: bad day-of-week

Those premises are claims about somebody else's code, so they are asserted
rather than assumed. If the engine stops writing the stored number, or cron
starts accepting 8, this harness should fail instead of pinning a fiction.
"""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from helpers import TestApp, isolated_home, pump  # noqa: E402

KEY = 'profile1.schedule.weekday'


def cron_accepts(field):
    with tempfile.TemporaryDirectory() as folder:
        candidate = Path(folder) / 'ct'
        candidate.write_text(
            '0 3 * * %s /usr/bin/backintime backup-job\n' % field)
        return subprocess.run(['crontab', '-T', str(candidate)],
                              capture_output=True, text=True).returncode == 0


class WeekdayTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.app.backend.cfg.setSnapshotsMode('local')
        self.app.backend.cfg.save()
        self.path = Path(self.app.backend.config_path())
        self.base = self.path.read_text()
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()
        pump(8)

    # -- premises ----------------------------------------------------------

    def test_the_engine_writes_the_stored_weekday_into_the_crontab(self):
        sys.path.insert(0, '/usr/share/backintime/common')
        import schedule
        from bitbase import ScheduleMode, TimeUnit
        for weekday in (0, 8, 99):
            line = str(schedule.create_cron_line(
                schedule_mode=ScheduleMode.WEEK, day=1,
                cron_command='/usr/bin/backintime --profile-id 1 backup-job',
                hour=3, minute=0, weekday=weekday, offset=0,
                custom_backup_time='8,12', repeat_unit=TimeUnit.DAY, pid=1))
            self.assertEqual(
                line.split()[4], str(weekday),
                'the engine no longer puts the stored weekday in the cron '
                'line, so there is nothing to warn about')

    @unittest.skipUnless(shutil.which('crontab'), 'no crontab binary')
    def test_cron_takes_zero_as_a_day_and_refuses_eight(self):
        """The whole reason the two cases are treated differently."""
        for field in ('0', '1', '7'):
            self.assertTrue(cron_accepts(field),
                            'cron now refuses day-of-week %s' % field)
        for field in ('8', '9', '99', '-1'):
            self.assertFalse(cron_accepts(field),
                             'cron now accepts day-of-week %s, so the '
                             'warning is wrong' % field)

    def test_an_out_of_range_weekday_is_not_an_unreadable_one(self):
        """Different path, different note: this value reads perfectly well."""
        window = self._window_with_weekday('99')
        self.assertNotIn('weekday', window._schedule_unreadable,
                         'an out-of-range weekday was reported as unreadable')

    # -- what the window does ---------------------------------------------

    def _window_with_weekday(self, value):
        from bitgnome.prefs import PreferencesWindow
        lines = [line for line in self.base.splitlines()
                 if not line.startswith(KEY + '=')]
        self.path.write_text('\n'.join(lines + [KEY + '=' + value]) + '\n')
        window = PreferencesWindow(TestApp())
        window.present()
        pump(14)
        self.windows.append(window)
        return window

    def _shown(self, window):
        row = window.schedule_weekday_row
        index = row.get_selected()
        return row.get_model().get_string(index) if 0 <= index < 7 else None

    def _stored(self):
        for line in self.path.read_text().splitlines():
            if line.startswith(KEY + '='):
                return line.split('=', 1)[1]
        return None

    def test_a_stored_zero_is_shown_as_the_day_cron_means(self):
        window = self._window_with_weekday('0')
        self.assertEqual(window.schedule_weekday_row.get_selected(), 6,
                         'a backup that runs on Sunday was shown as Monday')

    def test_a_stored_zero_is_not_warned_about(self):
        """It schedules fine: a warning would be the next untruth along."""
        window = self._window_with_weekday('0')
        self.assertEqual(window.schedule_weekday_row.get_subtitle() or '', '',
                         'a working Sunday schedule was reported as broken')
        self.assertFalse(
            window.schedule_weekday_row.has_css_class('warning'))

    def test_a_stored_zero_is_not_rewritten_either(self):
        """Showing Sunday is enough; the stored 0 already means Sunday."""
        self._window_with_weekday('0')
        self.assertEqual(self._stored(), '0',
                         'opening Preferences rewrote a value that worked')

    def test_a_weekday_cron_refuses_is_named(self):
        for value in ('8', '9', '99', '-1'):
            window = self._window_with_weekday(value)
            subtitle = window.schedule_weekday_row.get_subtitle() or ''
            self.assertTrue(
                subtitle.strip(),
                'weekday %s was shown as an ordinary weekly backup' % value)
            self.assertIn(
                value, subtitle,
                'the warning does not say which weekday is stored, which is '
                'the one thing the list cannot show')
            self.assertTrue(
                window.schedule_weekday_row.has_css_class('warning'),
                'the row reads like an ordinary setting')

    def test_the_list_is_not_extended_to_hold_it(self):
        window = self._window_with_weekday('99')
        self.assertEqual(window.schedule_weekday_row.get_model().get_n_items(),
                         7,
                         'the list grew to fit the stored value, which lets '
                         'the user pick another unschedulable day')

    def test_opening_the_window_does_not_rewrite_it(self):
        self._window_with_weekday('99')
        self.assertEqual(self._stored(), '99',
                         'merely opening Preferences overwrote the stored '
                         'weekday')

    def test_choosing_a_day_stores_it_and_drops_the_warning(self):
        window = self._window_with_weekday('99')
        window.schedule_weekday_row.set_selected(2)
        pump(12)
        self.assertEqual(self._stored(), '3',
                         'the choice did not reach the config')
        self.assertEqual(window.schedule_weekday_row.get_subtitle() or '', '',
                         'the warning outlived the problem it described')
        self.assertFalse(
            window.schedule_weekday_row.has_css_class('warning'))

    def test_every_ordinary_weekday_is_shown_without_a_warning(self):
        days = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes',
                'sábado', 'domingo']
        for number, name in enumerate(days, start=1):
            window = self._window_with_weekday(str(number))
            self.assertEqual(self._shown(window), name,
                             'weekday %d is shown as the wrong day' % number)
            self.assertEqual(
                window.schedule_weekday_row.get_subtitle() or '', '',
                'a perfectly normal profile was warned about (weekday %d)'
                % number)
            self.assertEqual(self._stored(), str(number),
                             'opening the window changed weekday %d' % number)


if __name__ == '__main__':
    unittest.main(verbosity=2)
