"""A schedule that stopped running was still «Todo protegido» (#360).

Measured on the real window, with a daily schedule and a last copy one
month old:

    schedule_mode_name(): 'DAY'
    hero_title: Todo protegido
    hero_sub  : Última copia hace 1 mes · la próxima, mañana a las 00:00

Nothing failed, so nothing looked wrong. This is the failure mode a
backup tool is worst at showing: no error, no red, the copies simply get
older while the interface keeps reassuring. The subtitle even promised a
copy «mañana a las 00:00», which is what it had been promising every day
for a month.

The tolerance is three intervals, decided rather than derived: a machine
switched off over a long weekend must not accuse its own schedule, or
the warning gets turned off and is not there on the day it matters. So
daily complains after three days, weekly after three weeks.

Half of these tests are about *not* warning. A warning that appears
always means nothing, and on a tool people trust with their files a false
alarm is not a small cost: it teaches them to ignore the one true one.
"""
import datetime
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402

# bitbase.ScheduleMode values, by number because the engines disagree on
# whether scheduleMode() answers with the member or the integer.
DISABLED = 0
AT_EVERY_BOOT = 1
DAY = 20
REPEATEDLY = 25
WEEK = 30


class ScheduleOverdueTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        ScheduleOverdueTests.serial += 1
        self.app = Adw.Application(
            application_id='org.test.BitGnomeOverdue%d'
                           % ScheduleOverdueTests.serial,
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.backend = self.backend
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        self.root = Path(tempfile.mkdtemp(prefix='bitgnome-overdue-'))
        self.backend.set_destination_path(str(self.root))
        # A working profile copies something: with an empty list the engine
        # refuses to run and the front page says so instead (#533).
        source = Path(self.home.name) / 'Documentos'
        source.mkdir(parents=True, exist_ok=True)
        self.backend.cfg.setInclude([(str(source), 0)])

    def _hero(self, days_ago, mode):
        """What the window says with one snapshot that old and that mode.

        A snapshot in the shape the engine lists, dated by its directory
        name, which is where the engine reads the date from.
        """
        full = Path(self.backend.cfg.snapshotsFullPath())
        when = datetime.datetime.now() - datetime.timedelta(days=days_ago)
        stamp = when.strftime('%Y%m%d-%H%M%S-000')
        (full / stamp / 'backup').mkdir(parents=True)
        (full / stamp / 'info').write_text('[main]\n')
        if mode is not None:
            self.backend.cfg.setScheduleMode(mode)
        self.win._apply_snapshots(self.backend.list_snapshots())
        return self.win.hero_title.get_text(), self.win.ring_state

    def test_a_daily_schedule_that_has_not_run_in_a_month_is_reported(self):
        """The defect, verbatim."""
        title, ring = self._hero(30, DAY)
        self.assertEqual(self.backend.schedule_mode_name(), 'DAY')
        self.assertNotEqual(
            title, 'Todo protegido',
            'a daily copy that has not run in a month is reported as '
            'everything being protected, which is what the user reads and '
            'believes')
        self.assertEqual(title, 'La copia programada no se ejecuta')
        self.assertEqual(ring, 'warn')

    def test_a_schedule_that_is_running_says_what_it_said_before(self):
        """The other half, and the more important one.

        If this ever changes, the warning above has become noise.
        """
        title, ring = self._hero(0, DAY)
        self.assertEqual(title, 'Todo protegido',
                         'a schedule that is running is reported as broken')
        self.assertEqual(ring, 'ok')

    def test_a_copy_within_the_tolerance_does_not_warn(self):
        """Two days on a daily schedule: a weekend, not a failure."""
        title, ring = self._hero(2, DAY)
        self.assertEqual(title, 'Todo protegido',
                         'a machine switched off for the weekend accuses its '
                         'own schedule, and the warning gets turned off')
        self.assertEqual(ring, 'ok')

    def test_a_copy_past_the_tolerance_warns(self):
        """Four days on a daily schedule: past three intervals."""
        title, _ring = self._hero(4, DAY)
        self.assertEqual(title, 'La copia programada no se ejecuta')

    def test_the_tolerance_follows_the_interval_of_the_mode(self):
        """Ten days is fine weekly and would be a month overdue daily.

        One rule derived from the user's own configuration, rather than a
        table of hand-picked margins.
        """
        title, ring = self._hero(10, WEEK)
        self.assertEqual(self.backend.schedule_mode_name(), 'WEEK')
        self.assertEqual(title, 'Todo protegido',
                         'ten days into a weekly schedule is reported as '
                         'overdue, so the margin is not following the mode')
        self.assertEqual(ring, 'ok')

    def test_a_weekly_schedule_three_weeks_late_is_reported(self):
        title, _ring = self._hero(30, WEEK)
        self.assertEqual(title, 'La copia programada no se ejecuta')

    def test_without_a_schedule_nothing_is_overdue(self):
        """Copies made by hand are not late. Nothing was promised.

        This is the case that would make the warning useless: it would
        fire on every profile that never asked for automation.
        """
        title, ring = self._hero(30, DISABLED)
        self.assertEqual(self.backend.schedule_mode_name(), 'DISABLED')
        self.assertEqual(title, 'Todo protegido',
                         'a profile with no schedule at all is told its '
                         'schedule is not running')
        self.assertEqual(ring, 'ok')

    def test_a_mode_without_a_knowable_period_does_not_warn(self):
        """REPEATEDLY keeps its period in other settings.

        Inventing one here would mean warning about a schedule whose
        actual interval this code never read.
        """
        title, ring = self._hero(30, REPEATEDLY)
        self.assertEqual(self.backend.schedule_mode_name(), 'REPEATEDLY')
        self.assertEqual(title, 'Todo protegido')
        self.assertEqual(ring, 'ok')

    def test_a_mode_that_waits_for_the_user_does_not_warn(self):
        """AT_EVERY_BOOT runs when the machine is started, and a machine
        that has not been started is not a schedule that failed."""
        title, ring = self._hero(30, AT_EVERY_BOOT)
        self.assertEqual(self.backend.schedule_mode_name(), 'AT_EVERY_BOOT')
        self.assertEqual(title, 'Todo protegido')
        self.assertEqual(ring, 'ok')

    def test_a_snapshot_dated_in_the_future_says_nothing(self):
        """A clock that moved, not a schedule that stopped.

        The subtraction goes negative; it must not come back as a large
        positive number or as a warning.
        """
        # The mode has to be set, or this answers None for the wrong
        # reason and the test proves nothing. Caught by a gate: putting
        # abs() back around the subtraction did not fail this.
        self.backend.cfg.setScheduleMode(DAY)
        self.assertEqual(self.backend.schedule_mode_name(), 'DAY')
        future = datetime.datetime.now() + datetime.timedelta(days=5)
        self.assertIsNone(self.backend.schedule_overdue(future),
                          'a clock that moved forward is reported as a '
                          'schedule five days behind')

    def test_without_a_dated_snapshot_nothing_is_claimed(self):
        """None means «nothing can be said», not «on time»."""
        self.backend.cfg.setScheduleMode(DAY)
        self.assertIsNone(self.backend.schedule_overdue(None))
        self.assertIsNone(self.backend.schedule_overdue('20261201-100000-000'))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SCHEDULE_OVERDUE_TESTS_PASSED')
    else:
        raise SystemExit(1)
