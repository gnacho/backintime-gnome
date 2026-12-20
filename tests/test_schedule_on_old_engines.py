"""Installing a schedule on the engine Debian ships (#301).

The app wrote the crontab with ``cfg.setup_automation()`` and read the
time back with ``cfg.scheduleHourMinute()``. Neither name exists on
1.5.5, which is the core in Debian stable - the distribution every .deb
in this repository is built for::

    1.5.5   def setupCron(self)          def scheduleTime(self)
    1.7.0   def setup_automation(self)   def scheduleHourMinute(self)
    2.0     def setup_automation(self)   def scheduleHourMinute(self)

Measured in a ``debian:stable-slim`` container with the published 0.5.8
.deb: the schedule was accepted, stored, reported as supported, and
never installed, with ``'Config' object has no attribute
'setup_automation'`` as the explanation the user was shown. Automatic
backups are the reason a backup tool is left installed, so this was the
application not doing the thing it is for, on the one platform it ships
a native package for.

Faked by attribute rather than by version number, the way #248 asks for:
what decides the answer is which names are there.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ENGINE_TREES = {
    '1.5.5': Path('/home/nacho/.opencode/workspace/temp/opencode-work/'
                  'bit-155/common/config.py'),
    '2.0': Path('/usr/share/backintime/common/config.py'),
}


class ScheduleMode:
    """Stands in for the engine's enum, which both engines return."""

    def __init__(self, name):
        self.name = name


class OldConfig:
    """A 1.5.5 shaped config: the old names and none of the new ones."""

    def __init__(self, stamp=1345):
        self.stamp = stamp
        self.cron_calls = 0

    def scheduleMode(self, profile_id=None):
        return ScheduleMode('DAY')

    def scheduleTime(self, profile_id=None):
        return self.stamp

    def setupCron(self):
        self.cron_calls += 1
        return True


class NewConfig:
    """A 1.7.0 or 2.0 shaped config."""

    def __init__(self, stamp=1345):
        self.stamp = stamp
        self.automation_calls = 0

    def scheduleMode(self, profile_id=None):
        return ScheduleMode('DAY')

    def scheduleTime(self, profile_id=None):
        return self.stamp

    def scheduleHourMinute(self, profile_id=None):
        return self.stamp // 100, self.stamp % 100

    def setup_automation(self):
        self.automation_calls += 1
        return True


class ConfigWithNeither:
    """An engine that cannot install a schedule at all."""

    def scheduleMode(self, profile_id=None):
        return ScheduleMode('DAY')


class UnnamedModeConfig(OldConfig):
    """A 1.5.5 config as it really is: scheduleMode() answers a bare int.

    The fakes above all return a named mode, which is why #303 lived
    through the fix for #301 - `bitbase.ScheduleMode` is a plain Enum
    rather than an IntEnum, so on 1.5.5 the method hands back the number
    itself and `getattr(mode, 'name', '')` is `''` for every mode alike.

    The constants are those of the Debian package, decoys included: the
    values collide with ones that have nothing to do with scheduling, so
    naming a mode by scanning the Config's uppercase integers answers
    `DISK_UNIT_MB` for an hourly schedule.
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
    DEFAULT_OFFSET = 0
    DISK_UNIT_MB = 10
    DISK_UNIT_GB = 20
    CONFIG_VERSION = 6

    def __init__(self, mode=20, stamp=1345):
        super().__init__(stamp=stamp)
        self.mode = mode

    def scheduleMode(self, profile_id=None):
        return self.mode


def requires(test, name):
    """Fail by assertion, not by AttributeError, when a piece is absent.

    Against a tree without the fix these tests have to say that a Debian
    user cannot schedule a backup, not that a Python name is missing.
    """
    from bitgnome.backend import Backend
    test.assertTrue(
        hasattr(Backend, name),
        f'Backend has no {name}(), so the schedule is driven through a '
        'method name the engine Debian ships does not have, and no '
        'automatic backup ever runs there (#301)')


def backend_with(cfg, test):
    from bitgnome.backend import Backend
    store = Backend.__new__(Backend)
    store.cfg = cfg
    store.last_automation_error = None
    import threading
    store._automation_lock = threading.RLock()
    return store


class TheEnginesReallyDisagreeTests(unittest.TestCase):
    """The premise, out of the engine trees rather than out of prose.

    #302 happened because a spelling was taken from a docstring. This
    one is read from source, and skips rather than guesses when a tree
    is not on the machine.
    """

    def test_the_old_engine_has_only_the_old_names(self):
        source = ENGINE_TREES['1.5.5']
        if not source.exists():
            self.skipTest('no 1.5.5 engine tree to read')
        text = source.read_text(errors='ignore')
        self.assertIn('def setupCron(self)', text)
        self.assertNotIn('def setup_automation(self)', text,
                         'the 1.5.5 engine grew the new name')
        self.assertNotIn('def scheduleHourMinute(', text,
                         'the 1.5.5 engine grew the new reader')

    def test_the_installed_engine_has_at_least_one_installer(self):
        source = ENGINE_TREES['2.0']
        if not source.exists():
            self.skipTest('the Back In Time core is not installed')
        text = source.read_text(errors='ignore')
        self.assertTrue(
            'def setup_automation(self)' in text
            or 'def setupCron(self)' in text,
            'the installed engine has no way to install a schedule under '
            'either name, so apply_automation() cannot work at all')


class InstallerLookupTests(unittest.TestCase):
    def test_the_old_name_is_found_when_it_is_the_only_one(self):
        store = backend_with(OldConfig(), self)
        requires(self, '_automation_installer')
        installer = store._automation_installer()
        self.assertIsNotNone(
            installer,
            'the schedule cannot be installed on the engine Debian ships')
        self.assertEqual(getattr(installer, '__name__', ''), 'setupCron')

    def test_the_new_name_is_preferred_when_both_exist(self):
        cfg = NewConfig()
        cfg.setupCron = lambda: None
        store = backend_with(cfg, self)
        requires(self, '_automation_installer')
        self.assertEqual(
            getattr(store._automation_installer(), '__name__', ''),
            'setup_automation',
            'an engine carrying both names should be driven by the new one')

    def test_an_engine_with_neither_is_reported_rather_than_crashed(self):
        store = backend_with(ConfigWithNeither(), self)
        requires(self, '_automation_installer')
        self.assertIsNone(store._automation_installer())


class ApplyAutomationTests(unittest.TestCase):
    """What the user pressing Save actually triggers."""

    def test_the_old_engine_gets_its_crontab_written(self):
        cfg = OldConfig()
        store = backend_with(cfg, self)
        # _cron_installed() asks the real crontab, which is not the point
        # here: the point is that the engine was asked to write at all.
        store._cron_installed = lambda: True
        store._cron_service_state = lambda binary=None: 'active'
        self.assertTrue(store.apply_automation())
        self.assertEqual(
            cfg.cron_calls, 1,
            'nothing asked the 1.5.5 engine to write the crontab, so no '
            'scheduled backup would ever run')
        self.assertIsNone(store.last_automation_error)

    def test_the_old_engine_no_longer_reports_a_python_attribute(self):
        """What it did before: an AttributeError shown as the problem.

        The message was \"'Config' object has no attribute
        'setup_automation'\", which tells a user nothing about backups.
        """
        cfg = OldConfig()
        store = backend_with(cfg, self)
        store._cron_installed = lambda: True
        store._cron_service_state = lambda binary=None: 'active'
        store.apply_automation()
        self.assertNotIn('has no attribute',
                         str(store.last_automation_error or ''))

    def test_an_engine_that_cannot_schedule_says_so_in_words(self):
        store = backend_with(ConfigWithNeither(), self)
        self.assertFalse(store.apply_automation())
        self.assertIsNotNone(store.last_automation_error)
        self.assertNotIn('has no attribute', store.last_automation_error)


class SupportedTests(unittest.TestCase):
    """automation_supported() has to answer the question in its name."""

    def test_an_engine_without_an_installer_is_not_supported(self):
        store = backend_with(ConfigWithNeither(), self)
        self.assertFalse(
            store.automation_supported(),
            'the app offered a schedule it had no way to install, which is '
            'how Debian spent three releases storing schedules that never '
            'ran')

    def test_the_old_engine_counts_as_supported(self):
        import bitgnome.backend as backend_module
        store = backend_with(OldConfig(), self)
        original = backend_module.shutil.which
        backend_module.shutil.which = lambda name: (
            '/usr/bin/crontab' if name == 'crontab' else None)
        self.addCleanup(lambda: setattr(backend_module.shutil, 'which',
                                        original))
        self.assertTrue(store.automation_supported())


class ScheduleTimeTests(unittest.TestCase):
    """Reading the time back, which Preferences does on every open."""

    def test_the_time_is_read_without_the_newer_wrapper(self):
        store = backend_with(OldConfig(1345), self)
        requires(self, 'schedule_hour_minute')
        self.assertEqual(
            store.schedule_hour_minute(), (13, 45),
            'the scheduled time read as nothing on the engine Debian '
            'ships, so opening Preferences showed midnight and saving '
            'wrote midnight back: the setting was lost by looking at it')

    def test_the_newer_wrapper_is_used_where_it_exists(self):
        store = backend_with(NewConfig(1345), self)
        requires(self, 'schedule_hour_minute')
        self.assertEqual(store.schedule_hour_minute(), (13, 45))

    def test_both_engines_agree_on_the_answer(self):
        """The arithmetic here is 1.7.0's own, so it has to match it."""
        requires(self, 'schedule_hour_minute')
        for stamp in (0, 5, 930, 1345, 2359):
            with self.subTest(stamp=stamp):
                self.assertEqual(
                    backend_with(OldConfig(stamp), self).schedule_hour_minute(),
                    backend_with(NewConfig(stamp), self).schedule_hour_minute())

    def test_an_engine_with_no_reader_answers_none(self):
        store = backend_with(ConfigWithNeither(), self)
        requires(self, 'schedule_hour_minute')
        self.assertIsNone(store.schedule_hour_minute())

    def test_a_reader_that_raises_does_not_reach_the_caller(self):
        class Angry(OldConfig):
            def scheduleTime(self, profile_id=None):
                raise RuntimeError('the config file is unreadable')

        store = backend_with(Angry(), self)
        requires(self, 'schedule_hour_minute')
        self.assertIsNone(store.schedule_hour_minute())


class ModeNameTests(unittest.TestCase):
    """#303: a mode has to have a name on an engine that returns a number.

    Eight places asked with ``getattr(mode, 'name', '')`` and on 1.5.5 all
    eight got ``''``, so a daily copy, no copy at all and a copy on drive
    connection were indistinguishable.
    """

    def name_of(self, cfg, mode=None):
        requires(self, 'schedule_mode_name')
        store = backend_with(cfg, self)
        return store.schedule_mode_name(mode)

    def test_a_bare_int_gets_its_name(self):
        for value, expected in ((20, 'DAY'), (10, 'HOUR'), (30, 'WEEK'),
                                (27, 'UDEV'), (19, 'CUSTOM_HOUR')):
            self.assertEqual(self.name_of(UnnamedModeConfig(value)), expected)

    def test_no_schedule_is_told_apart_from_a_schedule(self):
        # The one that cost the most. 0 read as '', '' is not 'DISABLED',
        # so a profile with no schedule asked for cron and was then
        # reported as a schedule that had not been installed.
        self.assertEqual(self.name_of(UnnamedModeConfig(0)), 'DISABLED')

    def test_the_underscored_spellings_resolve(self):
        # 1.5.5 calls these _5_MIN, _30_MIN and _2_HOURS.
        for value, expected in ((2, 'MINUTES_5'), (7, 'MINUTES_30'),
                                (12, 'HOURS_2')):
            self.assertEqual(self.name_of(UnnamedModeConfig(value)), expected)

    def test_a_colliding_constant_does_not_name_the_mode(self):
        # DISK_UNIT_MB is 10 like HOUR, DISK_UNIT_GB is 20 like DAY and
        # DEFAULT_OFFSET is 0 like NONE, all on the same class, so naming
        # the mode by scanning uppercase integers answers with a disk unit.
        for value, expected in ((10, 'HOUR'), (20, 'DAY'), (0, 'DISABLED')):
            self.assertEqual(self.name_of(UnnamedModeConfig(value)), expected)

    def test_a_named_mode_is_believed_as_it_is(self):
        self.assertEqual(self.name_of(NewConfig()), 'DAY')
        self.assertEqual(self.name_of(OldConfig()), 'DAY')

    def test_a_mode_can_be_named_without_reading_the_config(self):
        # The preferences row names every mode in its list, not just the
        # current one, which is why that row was a column of numbers.
        cfg = UnnamedModeConfig()
        self.assertEqual(self.name_of(cfg, cfg.DAY), 'DAY')
        self.assertEqual(self.name_of(cfg, cfg.NONE), 'DISABLED')

    def test_a_number_no_engine_names_answers_the_empty_string(self):
        # The same answer the old expression gave, so every caller's
        # fallback still holds rather than meeting None.
        self.assertEqual(self.name_of(UnnamedModeConfig(999)), '')

    def test_a_config_that_raises_does_not_reach_the_caller(self):
        class Angry(UnnamedModeConfig):
            def scheduleMode(self, profile_id=None):
                raise RuntimeError('the config file is unreadable')

        self.assertEqual(self.name_of(Angry()), '')


class UnnamedModeConsequenceTests(unittest.TestCase):
    """What the unnamed mode did, through the calls the windows make."""

    def setUp(self):
        import bitgnome.backend as backend_module
        self.module = backend_module
        self.original_which = backend_module.shutil.which
        self.original_run = backend_module.subprocess.run
        backend_module.shutil.which = lambda name: (
            '/usr/bin/crontab' if name == 'crontab' else None)

        # An empty crontab, stated rather than inherited. Read from the
        # machine instead, these pass here for the worst possible reason:
        # this developer has a real Back In Time entry, so a broken
        # _cron_installed() looks correct locally and fails on a runner.
        class Empty:
            stdout = ''
            stderr = ''
            returncode = 1

        backend_module.subprocess.run = lambda *a, **k: Empty()
        self.addCleanup(self._restore)

    def _restore(self):
        self.module.shutil.which = self.original_which
        self.module.subprocess.run = self.original_run

    def store_for(self, mode):
        requires(self, 'schedule_mode_name')
        return backend_with(UnnamedModeConfig(mode), self)

    def test_an_unscheduled_profile_does_not_ask_for_cron(self):
        self.assertFalse(
            self.store_for(UnnamedModeConfig.NONE)._needs_cron(),
            'a profile with no schedule at all asked for cron')

    def test_a_udev_profile_does_not_ask_for_cron(self):
        self.assertFalse(self.store_for(UnnamedModeConfig.UDEV)._needs_cron())

    def test_a_daily_profile_does_ask_for_cron(self):
        self.assertTrue(self.store_for(UnnamedModeConfig.DAY)._needs_cron())

    def test_an_unscheduled_profile_is_not_reported_as_broken(self):
        # _cron_installed() went looking for a backintime line that should
        # not be there and reported its absence as a failed schedule.
        self.assertTrue(
            self.store_for(UnnamedModeConfig.NONE)._cron_installed(),
            'a profile with no schedule was reported as a broken schedule')

    def test_the_status_carries_the_name_the_windows_switch_on(self):
        status = self.store_for(UnnamedModeConfig.UDEV).cron_status()
        self.assertEqual(
            status['mode'], 'UDEV',
            'the status had no mode, so its udev branch could never run')
        self.assertFalse(status['needs_cron'])


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SCHEDULE_OLD_ENGINE_TESTS_PASSED')
    else:
        raise SystemExit(1)
