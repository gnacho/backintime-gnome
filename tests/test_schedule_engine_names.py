"""The schedule has to be installable on the engine Debian ships.

The app installed it with `cfg.setup_automation()` and read the time back
with `cfg.scheduleHourMinute()`. Neither name exists on 1.5.5, which is what
Debian ships and what the .deb in every release here is built for, so on
Debian the schedule was accepted, stored in the config, reported as
supported and never installed: no crontab entry, no copy ever running on its
own, and an AttributeError's text shown to the user as a status (#301).

Nothing caught it because `automation_supported()` answered "is there a
crontab binary" rather than "can this engine install anything", and because
`apply_automation()` files exceptions as strings instead of raising.

The same area had the mirror of that problem in `cron_line_runs_profile`,
whose regex accepted `--profile` only while 1.5.5 writes `--profile-id`
(#302), so on Debian the check that a schedule really reached the crontab
matched nothing at all.

Both are name drift between engines that agree underneath, which is what
#248 is about: the app accepts every spelling rather than reading a version
number and choosing one.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BIT = '/usr/bin/backintime'
CORE = Path('/usr/share/backintime/common/config.py')


class FakeMode:
    """What scheduleMode() answers: an enum member with a name."""

    def __init__(self, name):
        self.name = name


class Engine155:
    """The 1.5.5 surface: the old installer, the old reader, no sugar.

    And no enum: `scheduleMode()` answers a bare int, the disabled mode is
    called NONE rather than DISABLED, four of the modes are spelled with a
    leading underscore, and `DISK_UNIT_MB`/`DISK_UNIT_GB`/`DEFAULT_OFFSET`
    carry the same numbers as HOUR, DAY and NONE. All of that is measured
    from the Debian package, not invented, because it is what #303 trips on.
    """

    NONE = 0
    AT_EVERY_BOOT = 1
    _5_MIN = 2
    _10_MIN = 4
    _30_MIN = 7
    HOUR = 10
    _1_HOUR = 10
    _2_HOURS = 12
    _4_HOURS = 14
    _6_HOURS = 16
    _12_HOURS = 18
    CUSTOM_HOUR = 19
    DAY = 20
    REPEATEDLY = 25
    UDEV = 27
    WEEK = 30
    MONTH = 40
    YEAR = 80
    # The decoys, with values that collide with the modes above.
    DEFAULT_OFFSET = 0
    DISK_UNIT_MB = 10
    DISK_UNIT_GB = 20
    CONFIG_VERSION = 6

    def __init__(self, time=1345, mode=10):
        self.time = time
        self.mode = mode
        self.installed = 0

    def scheduleMode(self):
        return self.mode

    def setupCron(self):
        self.installed += 1
        return True

    def scheduleTime(self, profile_id=None):
        return self.time


class Engine20:
    """The 1.7.0 and 2.0 surface: both names, the newer one preferred."""

    def __init__(self, time=1345):
        self.time = time
        self.installed = 0

    def scheduleMode(self):
        return FakeMode('HOUR')

    def setup_automation(self):
        self.installed += 1
        return True

    def scheduleTime(self, profile_id=None):
        return self.time

    def scheduleHourMinute(self, profile_id=None):
        return (self.time // 100, self.time % 100)


class EngineWithNeither:
    """A core with no installer at all, which no release has - yet."""

    def scheduleMode(self):
        return FakeMode('HOUR')


class InstallerNameTests(unittest.TestCase):

    def setUp(self):
        from bitgnome.backend import engine_automation_installer
        self.resolve = engine_automation_installer

    def test_the_debian_engine_is_driven_through_its_own_name(self):
        engine = Engine155()
        install = self.resolve(engine)
        self.assertIsNotNone(
            install, 'setupCron() was not recognised as an installer')
        install()
        self.assertEqual(engine.installed, 1)

    def test_the_newer_name_is_preferred_when_both_are_there(self):
        engine = Engine20()
        self.resolve(engine)()
        self.assertEqual(engine.installed, 1)

    def test_a_core_with_no_installer_answers_nothing(self):
        self.assertIsNone(self.resolve(EngineWithNeither()))
        self.assertIsNone(self.resolve(None))


class ScheduleTimeTests(unittest.TestCase):

    def setUp(self):
        from bitgnome.backend import engine_schedule_hour_minute
        self.read = engine_schedule_hour_minute

    def test_the_time_is_read_on_the_engine_that_has_no_sugar(self):
        # 1345 is 13:45. scheduleHourMinute() does this arithmetic on 1.7.0;
        # here it is done by the app, so the engine need not have wrapped it.
        self.assertEqual(self.read(Engine155(1345)), (13, 45))

    def test_midnight_and_a_single_digit_hour_survive_the_arithmetic(self):
        self.assertEqual(self.read(Engine155(0)), (0, 0))
        self.assertEqual(self.read(Engine155(905)), (9, 5))
        self.assertEqual(self.read(Engine155(2359)), (23, 59))

    def test_the_newer_engine_gives_the_same_answer(self):
        self.assertEqual(self.read(Engine20(1345)), (13, 45))

    def test_a_core_with_neither_name_answers_nothing(self):
        # None rather than an exception: both callers are drawing a window.
        self.assertIsNone(self.read(EngineWithNeither()))

    def test_an_engine_that_raises_does_not_take_the_window_with_it(self):
        class Angry(Engine155):
            def scheduleTime(self, profile_id=None):
                raise RuntimeError('no config loaded')

        self.assertIsNone(self.read(Angry()))


class SupportedTests(unittest.TestCase):
    """automation_supported() has to answer the question it is named after."""

    def setUp(self):
        from helpers import isolated_home
        import bitgnome.backend as backend_module
        from bitgnome.backend import Backend
        self.home = isolated_home(self)
        self.module = backend_module
        self.backend = Backend()
        self.original_which = backend_module.shutil.which
        backend_module.shutil.which = lambda name: (
            '/usr/bin/crontab' if name == 'crontab' else None)
        self.addCleanup(self._restore)

    def _restore(self):
        self.module.shutil.which = self.original_which

    def test_a_crontab_binary_is_not_enough(self):
        # This is the answer that was wrong on Debian for three releases:
        # the binary is there, so the app said it could schedule, and the
        # engine had nothing to schedule with.
        self.backend.cfg = EngineWithNeither()
        self.assertFalse(self.backend.automation_supported())

    def test_the_debian_engine_is_supported(self):
        self.backend.cfg = Engine155()
        self.assertTrue(self.backend.automation_supported())

    def test_no_cron_binary_is_still_unsupported(self):
        self.module.shutil.which = lambda name: None
        self.backend.cfg = Engine155()
        self.assertFalse(self.backend.automation_supported())


class ApplyTests(unittest.TestCase):
    """The whole path, which is what the user presses Save on."""

    def setUp(self):
        from helpers import isolated_home
        import bitgnome.backend as backend_module
        from bitgnome.backend import Backend
        self.home = isolated_home(self)
        self.module = backend_module
        self.backend = Backend()
        self.original_which = backend_module.shutil.which
        self.original_run = backend_module.subprocess.run
        backend_module.shutil.which = lambda name: (
            '/usr/bin/crontab' if name == 'crontab' else None)
        self.addCleanup(self._restore)

    def _restore(self):
        self.module.shutil.which = self.original_which
        self.module.subprocess.run = self.original_run

    def _crontab_has_the_entry(self):
        class Answer:
            stdout = f'*/30 * * * * {BIT} backup --background\n'
            stderr = ''
            returncode = 0

        self.module.subprocess.run = lambda *a, **k: Answer()

    def test_saving_a_schedule_installs_it_on_the_debian_engine(self):
        # The measured failure in #301: apply_automation returned False with
        # "'Config' object has no attribute 'setup_automation'" as the
        # reason, and no crontab entry was ever written.
        engine = Engine155()
        self.backend.cfg = engine
        self._crontab_has_the_entry()
        self.assertTrue(self.backend.apply_automation(),
                        f'refused: {self.backend.last_automation_error}')
        self.assertEqual(engine.installed, 1,
                         'the engine was never asked to install anything')

    def test_a_core_that_cannot_schedule_is_refused_rather_than_crashed(self):
        self.backend.cfg = EngineWithNeither()
        self._crontab_has_the_entry()
        self.assertFalse(self.backend.apply_automation())
        self.assertTrue(self.backend.last_automation_error)


class ModeNameTests(unittest.TestCase):
    """#303: the mode has to have a name on an engine that returns a number.

    All eight places that ask read `getattr(mode, 'name', '')`, and on 1.5.5
    all eight got `''`, which made a daily copy, no copy at all and a copy on
    drive connection indistinguishable: the frequency control said "never"
    with an entry installed in the crontab, and an unscheduled profile was
    reported as a schedule that failed to install.
    """

    def setUp(self):
        from bitgnome.backend import engine_schedule_mode_name
        self.name_of = engine_schedule_mode_name

    def test_a_bare_int_is_named(self):
        self.assertEqual(self.name_of(Engine155(mode=20)), 'DAY')
        self.assertEqual(self.name_of(Engine155(mode=10)), 'HOUR')
        self.assertEqual(self.name_of(Engine155(mode=30)), 'WEEK')
        self.assertEqual(self.name_of(Engine155(mode=27)), 'UDEV')

    def test_no_schedule_is_told_apart_from_a_schedule(self):
        # The one that cost the most: 0 read as '' and '' is not 'DISABLED',
        # so a profile with no schedule demanded cron and was then reported
        # as a schedule that had not been installed.
        self.assertEqual(self.name_of(Engine155(mode=0)), 'DISABLED')

    def test_the_underscored_spellings_resolve(self):
        # 1.5.5 calls these _5_MIN, _30_MIN and _2_HOURS.
        self.assertEqual(self.name_of(Engine155(mode=2)), 'MINUTES_5')
        self.assertEqual(self.name_of(Engine155(mode=7)), 'MINUTES_30')
        self.assertEqual(self.name_of(Engine155(mode=12)), 'HOURS_2')

    def test_a_colliding_constant_does_not_name_the_mode(self):
        # DISK_UNIT_MB is 10 and DISK_UNIT_GB is 20 on the same class, so a
        # scan of its uppercase integers would answer with a disk unit.
        for mode, expected in ((10, 'HOUR'), (20, 'DAY'), (0, 'DISABLED')):
            self.assertEqual(self.name_of(Engine155(mode=mode)), expected)

    def test_an_enum_member_is_believed_as_it_is(self):
        self.assertEqual(self.name_of(Engine20()), 'HOUR')

    def test_an_explicit_mode_can_be_named_without_reading_the_config(self):
        # The preferences row names every mode in the list, not just the
        # current one, which is why the dropdown was a column of numbers.
        engine = Engine155()
        self.assertEqual(self.name_of(engine, engine.DAY), 'DAY')
        self.assertEqual(self.name_of(engine, engine.NONE), 'DISABLED')

    def test_an_unknown_number_answers_the_empty_string(self):
        # Same answer the old expression gave, so every caller's fallback
        # still holds rather than meeting None.
        self.assertEqual(self.name_of(Engine155(mode=999)), '')
        self.assertEqual(self.name_of(None), '')

    def test_an_engine_that_raises_does_not_take_the_window_with_it(self):
        class Angry(Engine155):
            def scheduleMode(self):
                raise RuntimeError('no config loaded')

        self.assertEqual(self.name_of(Angry()), '')


class ModeConsequenceTests(unittest.TestCase):
    """What the unnamed mode did to the app, through the app's own calls."""

    def setUp(self):
        from helpers import isolated_home
        import bitgnome.backend as backend_module
        from bitgnome.backend import Backend
        self.home = isolated_home(self)
        self.module = backend_module
        self.backend = Backend()
        self.original_which = backend_module.shutil.which
        self.original_run = backend_module.subprocess.run
        backend_module.shutil.which = lambda name: (
            '/usr/bin/crontab' if name == 'crontab' else None)

        # An empty crontab, stated rather than inherited. Without this the
        # unscheduled case read the crontab of whoever ran the suite, and it
        # passed on this machine for the worst possible reason: the developer
        # has a real Back In Time entry, so a broken _cron_installed() looked
        # correct here and would have failed on a CI runner with no crontab.
        class Empty:
            stdout = ''
            stderr = ''
            returncode = 1

        backend_module.subprocess.run = lambda *a, **k: Empty()
        self.addCleanup(self._restore)

    def _restore(self):
        self.module.shutil.which = self.original_which
        self.module.subprocess.run = self.original_run

    def test_an_unscheduled_profile_does_not_need_cron(self):
        self.backend.cfg = Engine155(mode=Engine155.NONE)
        self.assertFalse(self.backend._needs_cron(),
                         'a profile with no schedule asked for cron')

    def test_a_udev_profile_does_not_need_cron(self):
        self.backend.cfg = Engine155(mode=Engine155.UDEV)
        self.assertFalse(self.backend._needs_cron())

    def test_a_daily_profile_does_need_cron(self):
        self.backend.cfg = Engine155(mode=Engine155.DAY)
        self.assertTrue(self.backend._needs_cron())

    def test_the_unscheduled_profile_is_not_reported_as_broken(self):
        # _cron_installed() looked for a backintime line that should not be
        # there and reported its absence as a failure.
        self.backend.cfg = Engine155(mode=Engine155.NONE)
        self.assertTrue(self.backend._cron_installed())

    def test_the_status_carries_the_name_the_ui_switches_on(self):
        self.backend.cfg = Engine155(mode=Engine155.UDEV)
        status = self.backend.cron_status()
        self.assertEqual(status['mode'], 'UDEV',
                         'the status had no mode, so the udev branch was dead')
        self.assertFalse(status['needs_cron'])


class ProfileSpellingTests(unittest.TestCase):
    """#302: the crontab check has to read both spellings of the argument."""

    def setUp(self):
        from bitgnome.backend import cron_line_runs_profile
        self.matches = cron_line_runs_profile

    def test_the_debian_spelling_is_recognised(self):
        line = f'*/30 * * * * {BIT} --profile-id 2 backup --background'
        self.assertTrue(self.matches(line, '2'),
                        'a real Debian crontab line matched nothing')
        self.assertFalse(self.matches(line, '1'))
        self.assertFalse(self.matches(line, '3'))

    def test_the_newer_spelling_still_works(self):
        line = f'*/30 * * * * {BIT} --profile 2 backup --background'
        self.assertTrue(self.matches(line, '2'))
        self.assertFalse(self.matches(line, '1'))

    def test_the_first_profile_names_no_profile_in_either_spelling(self):
        line = f'*/30 * * * * {BIT} backup --background'
        self.assertTrue(self.matches(line, '1'))
        self.assertFalse(self.matches(line, '2'))

    def test_the_premise_is_read_from_the_installed_core(self):
        # The premise of #302 was first written from the *comment* above the
        # line that builds the cron command, which says "--profile-id" on all
        # three engines including the two whose code writes "--profile". So
        # this reads the code and fails if a third spelling ever appears.
        if not CORE.exists():
            self.skipTest('the Back In Time core is not installed')
        spellings = [
            line.strip()
            for line in CORE.read_text().splitlines()
            if 'cmd +=' in line and '--profile' in line
        ]
        self.assertTrue(spellings,
                        'the core no longer builds the cron command this way')
        for line in spellings:
            self.assertTrue(
                "'--profile %s " in line or "'--profile-id %s " in line,
                f'a spelling this app does not accept: {line}')


if __name__ == '__main__':
    unittest.main(verbosity=2)
