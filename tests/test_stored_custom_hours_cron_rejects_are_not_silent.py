"""Stored custom hours cron refuses must not pass as an ordinary schedule.

`custom_hours_are_valid()` existed and was only ever asked when the field is
written, so hours already stored were shown with nothing said about them.
Measured, cron refuses them and `crontab` replaces the whole file, so one such
profile means no profile gets scheduled:

    hora=8,12,18 -> No syntax issues were found in the crontab file.
    hora=a,b,c   -> "ch.txt":1: bad hour
    hora=*/0     -> "ch.txt":1: bad hour

Unlike #505's day of the month, this needs no hand-edited config: the Qt
dialog validates with `tools.checkCronPattern()`, which accepts '24' and
'*/0'.

The warning leans on `cron_hour_field_is_valid()` rather than on the writing
policy, because the writing policy refuses '8,8', '8-12' and '*' - hours cron
takes without complaint - and warning with it told a different lie in the same
place. That predicate was checked against the installed cron, not against the
manual, and these tests keep doing it.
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

KEY = 'profile1.schedule.custom_time'

#: Patterns and what the installed cron said about each, measured.
AGREED = [
    ('8,12,18,23', True), ('*/3', True), ('0', True), ('8,12,18', True),
    ('25,30', False), ('a,b,c', False), ('8,8', True), ('*/0', False),
    ('24', False), ('', False), ('   ', False), ('*/24', True),
    ('8,', False), (',8', False), ('8,,12', False), ('-1', False),
    ('8-12', True), ('*', True), ('*/1', True), ('12-8', False),
    ('0-23', True), ('0-24', False), ('8-12/2', True), ('*/3,8', True),
    ('8-12,18', True), ('23', True), ('00', True), ('008', True),
    ('8 ,12', False), ('*/*', False), ('**', False), ('1-2-3', False),
    ('8/2', False), ('*/99', True), ('*/100', True), ('-', False),
    ('+8', False), ('8.5', False), ('0,0,0', True), ('23-23', True),
    ('1-0', False), ('0-23/4', True), ('5-5', True), ('0-1', True),
    ('22-23', True), ('*-2', False), ('2-*', False), ('0/1', False),
    ('*/3/2', False), (' 8', True), ('8 ', True), ('0,23', True),
    ('07', True), ('0023', True),
]


def cron_says(pattern):
    with tempfile.TemporaryDirectory() as folder:
        candidate = Path(folder) / 'ct'
        candidate.write_text(
            '0 %s * * * /usr/bin/backintime backup-job\n' % pattern)
        return subprocess.run(['crontab', '-T', str(candidate)],
                              capture_output=True, text=True).returncode == 0


class CustomHoursTests(unittest.TestCase):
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

    # -- premises, measured against the installed cron ---------------------

    @unittest.skipUnless(shutil.which('crontab'), 'no crontab binary')
    def test_the_predicate_agrees_with_cron(self):
        from bitgnome import backend as _backend
        disagreements = []
        for pattern, expected in AGREED:
            if cron_says(pattern) != _backend.cron_hour_field_is_valid(
                    pattern):
                disagreements.append(pattern)
        self.assertEqual(disagreements, [],
                         'the predicate and cron no longer agree, so the '
                         'warning is now saying something untrue')

    @unittest.skipUnless(shutil.which('crontab'), 'no crontab binary')
    def test_cron_still_refuses_what_the_warning_is_about(self):
        """If cron starts accepting these there is nothing to warn about."""
        for pattern in ('a,b,c', '25,30', '*/0', '24'):
            self.assertFalse(cron_says(pattern),
                             'cron now accepts %r' % pattern)
        for pattern in ('8,12,18', '8-12', '*', '8,8'):
            self.assertTrue(cron_says(pattern),
                            'cron now refuses %r' % pattern)

    def test_the_four_that_first_fooled_the_predicate(self):
        """Each one said yes where cron said no. Pinned individually.

        '8 ,12' is here for the same reason as the others, but it is not
        guarded for on its own: a `part != part.strip()` check was written
        and then removed, because a gate that dropped it changed no result.
        Measured - 60 patterns, 29 with spaces or tabs in every position,
        none decided by that check - and the reason is that ' 8'.isdigit()
        is already False. It stays asserted because the behaviour matters
        even though the line that seemed to provide it did not.
        """
        from bitgnome import backend as _backend
        for pattern in ('12-8', '1-0', '8 ,12', '8/2'):
            self.assertFalse(
                _backend.cron_hour_field_is_valid(pattern),
                '%r is accepted again, and cron rejects it' % pattern)

    def test_a_space_inside_the_field_is_refused_everywhere_it_can_appear(
            self):
        """The case that lost its guard, pinned wider instead of narrower."""
        from bitgnome import backend as _backend
        for pattern in ('8 ,12', '8, 12', '8 , 12', '8  ,12', '*, *',
                        '* ,*', '8 -12', '8- 12', '* /3', '*/ 3', '*/3, 8',
                        '8-12 /2', '8\t,12', '8,\t12'):
            self.assertFalse(
                _backend.cron_hour_field_is_valid(pattern),
                '%r is accepted, and cron rejects it' % pattern)

    def test_the_writing_policy_is_the_stricter_one(self):
        """Why there are two predicates, and why the warning uses this one."""
        from bitgnome import backend as _backend
        for pattern in ('8,8', '8-12', '*'):
            self.assertTrue(_backend.cron_hour_field_is_valid(pattern))
            self.assertFalse(_backend.custom_hours_are_valid(pattern),
                             'the writing policy stopped being stricter, so '
                             'warning with it would no longer be a lie - and '
                             'this test is the wrong place to find that out')

    # -- what the window does ---------------------------------------------

    def _window_with_hours(self, value):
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

    def test_hours_cron_refuses_are_reported(self):
        for value in ('a,b,c', '25,30', '*/0', '12-8'):
            window = self._window_with_hours(value)
            self.assertTrue(
                window.schedule_custom_error.get_visible(),
                'nothing said %r stops every profile being scheduled'
                % value)
            self.assertTrue(
                window.schedule_custom_error.get_text().strip(),
                'the warning is visible but empty for %r' % value)

    def test_hours_cron_accepts_are_not_reported(self):
        """Including the ones this app would refuse to type."""
        for value in ('8,12,18', '8,8', '8-12', '*', '*/24'):
            window = self._window_with_hours(value)
            self.assertFalse(
                window.schedule_custom_error.get_visible(),
                'a schedule cron accepts was reported as broken (%r)'
                % value)

    def test_the_stored_hours_are_the_ones_shown(self):
        for value in ('a,b,c', '8,12,18', '8-12'):
            window = self._window_with_hours(value)
            self.assertEqual(window.schedule_custom_row.get_text(), value,
                             'the field is not showing what is stored')

    def test_opening_the_window_does_not_rewrite_them(self):
        self._window_with_hours('a,b,c')
        self.assertEqual(self._stored(), 'a,b,c',
                         'merely opening Preferences overwrote the stored '
                         'hours')

    def test_repairing_them_stores_the_new_value_and_clears_the_warning(self):
        window = self._window_with_hours('a,b,c')
        window.schedule_custom_row.set_text('8,12,18')
        window.schedule_custom_row.emit('apply')
        pump(12)
        self.assertEqual(self._stored(), '8,12,18',
                         'the repair did not reach the config')
        self.assertFalse(window.schedule_custom_error.get_visible(),
                         'the warning outlived the problem it described')

    def test_the_row_is_only_visible_in_the_mode_that_uses_it(self):
        """So no profile is warned about a value nothing reads."""
        window = self._window_with_hours('a,b,c')
        self.assertFalse(window.schedule_custom_row.get_visible(),
                         'the custom-hours row is visible in a mode that '
                         'does not use custom hours')


if __name__ == '__main__':
    unittest.main(verbosity=2)
