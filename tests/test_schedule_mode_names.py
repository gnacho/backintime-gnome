"""Every schedule mode read as nothing on Debian's engine (#303).

``scheduleMode()`` does not answer the same kind of thing everywhere::

    1.5.5 (Debian)   20
    1.7.0, 2.0       <ScheduleMode.DAY: 20>

and ``bitbase.ScheduleMode`` is a plain ``Enum``, not an ``IntEnum``, so
the member and the number do not compare equal either. Eight places read
the mode with ``getattr(mode, 'name', '')`` and on Debian all eight got
``''``, which made a daily copy, no copy at all and a copy on drive
connection indistinguishable.

Measured in a ``debian:stable-slim`` container against the app tree: the
frequency control in Preferences offered

    '0'  '10'  '20'  '30'  '40'  '27'  '25'  '19'

and preselected the first of them every time, because every name read as
``''`` and nothing matched. Choosing a frequency therefore showed a
column of numbers, and reopening the page proposed the first entry - no
schedule - whatever the profile actually had.

1.5.5 also names the modes differently: the disabled one is ``NONE``
rather than ``DISABLED`` and four carry a leading underscore. And its
``Config`` reuses those numbers for unrelated constants, so a scan of
its uppercase integers answers with a disk unit instead of a mode. All
of that is read out of the engine trees, not assumed.

The fakes and the two measurement classes here come from the parallel
work in #304, which found this; the surrounding change is on top of what
#305 already merged.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def mode_namer(test):
    """The helper under test, or a clear failure saying why it matters.

    Imported through getattr rather than with a from-import so that a
    tree without it fails by assertion: an ImportError reports that a
    name is absent, which is not the same as reporting that no schedule
    mode has a name on the engine Debian ships.
    """
    import bitgnome.backend as backend_module

    namer = getattr(backend_module, 'engine_schedule_mode_name', None)
    test.assertIsNotNone(
        namer,
        'backend has no engine_schedule_mode_name(), so the mode is read '
        'as getattr(mode, "name", "") and on 1.5.5 every mode - a daily '
        'copy, no copy and a copy on drive connection - reads as the same '
        'empty string (#303)')
    return namer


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



class ModeNameTests(unittest.TestCase):
    """#303: the mode has to have a name on an engine that returns a number.

    All eight places that ask read `getattr(mode, 'name', '')`, and on 1.5.5
    all eight got `''`, which made a daily copy, no copy at all and a copy on
    drive connection indistinguishable: the frequency control said "never"
    with an entry installed in the crontab, and an unscheduled profile was
    reported as a schedule that failed to install.
    """

    def setUp(self):
        self.name_of = mode_namer(self)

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


class UnknownModeTests(unittest.TestCase):
    """What an unreadable mode must not turn into.

    ``engine_schedule_mode_name()`` answers ``''`` for a mode no engine
    here names, which is what the old expression answered too. The guards
    that consume it used to treat their own failure as "no schedule", and
    ``'' not in ('DISABLED', 'UDEV')`` would quietly promote it to "a
    schedule is set" - inventing a cron problem for a profile whose mode
    nobody can read. That is the same mistake as #303, one layer up, so
    it is pinned rather than left to the next reader.
    """

    def setUp(self):
        from helpers import isolated_home
        import bitgnome.backend as backend_module
        from bitgnome.backend import Backend
        self.home = isolated_home(self)
        self.module = backend_module
        self.backend = Backend()
        self.original_which = backend_module.shutil.which
        backend_module.shutil.which = lambda name: None
        self.addCleanup(
            lambda: setattr(self.module.shutil, 'which', self.original_which))

    def test_a_mode_nobody_can_name_does_not_ask_for_cron(self):
        self.backend.cfg = Engine155(mode=999)
        self.assertFalse(
            self.backend._needs_cron(),
            'an unreadable mode was treated as a schedule, so the app '
            'reports a cron problem for a profile it cannot read')

    def test_a_mode_nobody_can_name_is_not_reported_as_broken(self):
        self.backend.cfg = Engine155(mode=999)
        self.assertTrue(
            self.backend._cron_installed(),
            'the app demanded a crontab line for a schedule it cannot name')

    def test_a_mode_nobody_can_name_still_offers_the_setting(self):
        self.backend.cfg = Engine155(mode=999)
        self.assertTrue(
            self.backend.automation_supported(),
            'the setting was withdrawn because the mode could not be read, '
            'which is the harmful direction when the reason may simply be '
            'that there is no config yet')


class DropdownLabelTests(unittest.TestCase):
    """The frequency list, which is where this was visible.

    Preferences needs GTK, so what is checked here is the expression it
    builds the list with, over the engine fake. The measured symptom was
    a column of bare numbers.
    """

    def setUp(self):
        self.name_of = mode_namer(self)

    def test_every_offered_mode_has_a_name_on_the_debian_engine(self):
        engine = Engine155()
        offered = ('NONE', 'HOUR', 'DAY', 'WEEK', 'MONTH', 'UDEV',
                   'REPEATEDLY', 'CUSTOM_HOUR')
        modes = [getattr(engine, spelling) for spelling in offered]
        names = [self.name_of(engine, mode) for mode in modes]
        self.assertNotIn(
            '', names,
            'a mode in the frequency list has no name, so the control '
            'shows the raw number the engine stores')
        self.assertEqual(len(set(names)), len(names),
                         'two modes in the list resolve to the same name')

    def test_the_labels_are_words_rather_than_numbers(self):
        from bitgnome.prefs import MODE_LABELS

        engine = Engine155()
        for spelling in ('NONE', 'HOUR', 'DAY', 'WEEK', 'MONTH'):
            with self.subTest(mode=spelling):
                name = self.name_of(engine, getattr(engine, spelling))
                label = MODE_LABELS.get(name, name)
                self.assertFalse(
                    label.isdigit(),
                    f'{spelling} is offered to the user as the number '
                    f'{label}, which is what Debian saw')

    def test_the_current_mode_matches_one_of_the_offered_names(self):
        """Why the control reset itself: nothing in the list matched.

        With every name empty, ``names.index(cur)`` never found the
        configured mode, so the row fell to index 0 and saving wrote the
        first entry back.
        """
        engine = Engine155(mode=Engine155.DAY)
        offered = ('NONE', 'HOUR', 'DAY', 'WEEK', 'MONTH', 'UDEV',
                   'REPEATEDLY', 'CUSTOM_HOUR')
        names = [self.name_of(engine, getattr(engine, spelling))
                 for spelling in offered]
        self.assertIn(
            self.name_of(engine), names,
            'the configured mode is not in the list the control offers, so '
            'it selects the first entry and overwrites the schedule')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SCHEDULE_MODE_NAME_TESTS_PASSED')
    else:
        raise SystemExit(1)
