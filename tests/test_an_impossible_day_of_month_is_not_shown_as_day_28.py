"""A stored day of the month cron cannot use must not pass as «day 28».

The spin went to min(max(day, 1), 28) and said nothing, so a profile storing
day 99 looked like an ordinary monthly backup. Measured end to end (#505):

    day=28   -> 0 3 28 * * /usr/bin/backintime --profile-id 1 backup-job
    day=99   -> 0 3 99 * * /usr/bin/backintime --profile-id 1 backup-job

    day=28 -> exit=0 No syntax issues were found in the crontab file.
    day=99 -> exit=1 "ct-99.txt":1: bad day-of-month

`crontab` replaces the whole file, so that line costs every profile its
schedule, not just this one.

As in #503, the premises here are claims about somebody else's code, and they
are asserted rather than assumed: the engine really does write the stored
number into the crontab, and cron really does refuse it. If either stops being
true, this harness should fail instead of pinning a fiction.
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

KEY = 'profile1.schedule.day'


class ImpossibleDayTests(unittest.TestCase):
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

    def test_the_engine_writes_the_stored_day_into_the_crontab(self):
        sys.path.insert(0, '/usr/share/backintime/common')
        import schedule
        from bitbase import ScheduleMode, TimeUnit
        line = str(schedule.create_cron_line(
            schedule_mode=ScheduleMode.MONTH, day=99,
            cron_command='/usr/bin/backintime --profile-id 1 backup-job',
            hour=3, minute=0, weekday=1, offset=0,
            custom_backup_time='8,12', repeat_unit=TimeUnit.DAY, pid=1))
        self.assertIn('99', line.split()[2],
                      'the engine no longer puts the stored day in the cron '
                      'line, so there is nothing to warn about')

    @unittest.skipUnless(shutil.which('crontab'), 'no crontab binary')
    def test_cron_refuses_that_day(self):
        """The reason the warning says «no backups at all»."""
        with tempfile.TemporaryDirectory() as folder:
            results = {}
            for day in (28, 99):
                candidate = Path(folder) / ('ct-%d' % day)
                candidate.write_text(
                    '0 3 %d * * /usr/bin/backintime backup-job\n' % day)
                results[day] = subprocess.run(
                    ['crontab', '-T', str(candidate)],
                    capture_output=True, text=True).returncode
        self.assertEqual(results[28], 0, 'cron stopped accepting day 28')
        self.assertNotEqual(results[99], 0,
                            'cron now accepts day 99, so the warning is '
                            'wrong')

    def test_an_out_of_range_day_is_not_an_unreadable_one(self):
        """Different path, different note: this value reads perfectly well."""
        window = self._window_with_day('99')
        self.assertNotIn('day', window._schedule_unreadable,
                         'an out-of-range day was reported as unreadable')

    # -- what the window does ---------------------------------------------

    def _window_with_day(self, value):
        from bitgnome.prefs import PreferencesWindow
        lines = [line for line in self.base.splitlines()
                 if not line.startswith(KEY + '=')]
        self.path.write_text('\n'.join(lines + [KEY + '=' + value]) + '\n')
        window = PreferencesWindow(TestApp())
        window.present()
        pump(14)
        self.windows.append(window)
        return window

    def _stored(self):
        for line in self.path.read_text().splitlines():
            if line.startswith(KEY + '='):
                return line.split('=', 1)[1]
        return None

    def test_the_row_says_which_day_is_stored(self):
        window = self._window_with_day('99')
        subtitle = window.schedule_day_row.get_subtitle() or ''
        self.assertTrue(subtitle.strip(),
                        'day 99 was shown as an ordinary day 28')
        self.assertIn('99', subtitle,
                      'the warning does not say which day is stored, which '
                      'is the one thing the spin cannot show')
        self.assertTrue(window.schedule_day_row.has_css_class('warning'),
                        'the row reads like an ordinary setting')

    def test_a_day_below_the_range_warns_too(self):
        window = self._window_with_day('0')
        subtitle = window.schedule_day_row.get_subtitle() or ''
        self.assertIn('0', subtitle)
        self.assertTrue(window.schedule_day_row.has_css_class('warning'))

    def test_opening_the_window_does_not_rewrite_it(self):
        self._window_with_day('99')
        self.assertEqual(self._stored(), '99',
                         'merely opening Preferences overwrote the stored '
                         'day')

    def test_the_spin_shows_what_it_would_store(self):
        """Not the stored 99: picking it again has to be impossible."""
        window = self._window_with_day('99')
        self.assertEqual(window.schedule_day_spin.get_value_as_int(), 28)
        adjustment = window.schedule_day_spin.get_adjustment()
        self.assertEqual(int(adjustment.get_upper()), 28,
                         'the range was widened to fit the stored day, which '
                         'lets the user pick another unschedulable one')
        self.assertEqual(int(adjustment.get_lower()), 1)

    def test_choosing_a_valid_day_stores_it_and_drops_the_warning(self):
        window = self._window_with_day('99')
        window.schedule_day_spin.set_value(5)
        pump(12)
        self.assertEqual(self._stored(), '5', 'the choice did not reach the '
                                              'config')
        self.assertEqual(window.schedule_day_row.get_subtitle() or '', '',
                         'the warning outlived the problem it described')
        self.assertFalse(window.schedule_day_row.has_css_class('warning'))

    def test_a_day_inside_the_range_is_shown_without_any_warning(self):
        for value in ('1', '14', '28'):
            window = self._window_with_day(value)
            self.assertEqual(window.schedule_day_spin.get_value_as_int(),
                             int(value))
            self.assertEqual(
                window.schedule_day_row.get_subtitle() or '', '',
                'a perfectly normal profile was warned about (day %s)'
                % value)
            self.assertFalse(
                window.schedule_day_row.has_css_class('warning'))
            self.assertEqual(self._stored(), value,
                             'opening the window changed day %s' % value)


if __name__ == '__main__':
    unittest.main(verbosity=2)
