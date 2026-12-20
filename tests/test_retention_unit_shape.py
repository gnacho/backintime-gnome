"""The retention unit, in the two shapes the engines answer with (#307).

Same shape as #303, one page over, and worse: not only displayed wrong but
stored wrong, with the engine acting on what is stored.

    1.5.5   removeOldSnapshots() -> (True, 2, 30)
    1.7.0   removeOldSnapshots() -> (True, 2, <TimeUnit.WEEK: 30>)
    2.0     removeOldSnapshots() -> (True, 2, <TimeUnit.WEEK: 30>)

`bitbase.TimeUnit` is a plain `Enum` rather than an `IntEnum`, so the
member and the number do not compare equal and nothing may compare them
before they are made one shape.

The write mattered more than the read. `bitbase.TimeUnit` does exist on
1.5.5, unlike `ScheduleMode`, so the guard in settings_sheet passed and a
real enum member was handed over:

    setRemoveOldSnapshots(True, 2, TimeUnit.WEEK)
      -> setProfileIntValue('...unit', TimeUnit.WEEK)
        -> setIntValue: setStrValue(key, str(value))
          -> the file holds  ...remove_old_snapshots.unit=TimeUnit.WEEK
            -> intValue: int('TimeUnit.WEEK') raises, so the default is
               returned, and the default of that key is YEAR

Copies asked to go after two weeks were kept for two years, quietly, with
the save reporting success. `removeOldSnapshotsDate()` reads the same key,
so that is the policy the engine applies and not a label in a window.
"""
import sys
import unittest
from enum import Enum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Gtk', '4.0')

from gi.repository import Gtk  # noqa: E402

from bitgnome import backend as backend_module  # noqa: E402
from bitgnome import retention  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402

class TimeUnit(Enum):
    """bitbase.TimeUnit, verbatim, on every engine that has it."""

    HOUR = 10
    DAY = 20
    WEEK = 30
    MONTH = 40
    YEAR = 80


class OldConfigFile:
    """The 1.5.5 config file, which is a dict of strings.

    Copied from configfile.py rather than described: setIntValue stores
    str(value) and intValue falls back to the default when int() raises.
    Writing the enum through this is the bug, so the bug has to be
    reproducible here or the test proves nothing.
    """

    def __init__(self):
        self.dict = {}
        # What 1.5.5 passes as the default for this key.
        self.default_unit = TimeUnit.YEAR.value

    def setIntValue(self, key, value):
        self.dict[key] = str(value)

    def intValue(self, key, default=0):
        try:
            return int(self.dict[key])
        except Exception:                      # noqa: BLE001
            return default

    def setRemoveOldSnapshots(self, enabled, value, unit, profile_id=None):
        self.dict['profile1.snapshots.remove_old_snapshots.enabled'] = str(
            enabled)
        self.setIntValue('profile1.snapshots.remove_old_snapshots.value',
                         value)
        self.setIntValue('profile1.snapshots.remove_old_snapshots.unit', unit)

    def removeOldSnapshots(self, profile_id=None):
        return (
            True,
            self.intValue('profile1.snapshots.remove_old_snapshots.value',
                          10),
            self.intValue('profile1.snapshots.remove_old_snapshots.unit',
                          self.default_unit),
        )

    def removeOldSnapshotsDate(self, profile_id=None):
        return retention.NEVER


class ThePremiseTests(unittest.TestCase):
    """What the engines really do, read from source where it is here."""

    def test_the_enum_is_not_comparable_to_the_number(self):
        self.assertNotEqual(
            TimeUnit.WEEK, 30,
            'TimeUnit became an IntEnum, so the two shapes compare equal '
            'and this whole file can go')

    def test_the_double_below_is_the_chain_the_engine_walks(self):
        """The shape of the double, which is where the premise sits.

        1.5.5's own source says, word for word:

            def setIntValue(self, key, value):
                self.setStrValue(key, str(value))

            def intValue(self, key, default=0):
                try:
                    return int(self.dict[key])
                except Exception:
                    return default

        That is not asserted against the engine here, because reading it
        needs the 1.5.5 sources, which cannot be installed beside 2.0 and
        were being read from a scratch directory on one machine - the
        subject of #306, being fixed on its own branch with a verified
        cache of engine sources. Reading them from a second mechanism
        here would be a second mechanism. Once that cache is in, this
        becomes an assertion against the real file.

        What is checked meanwhile is that the double has not drifted into
        something that cannot reproduce the bug: a str() on the way in and
        a fallback on the way out.
        """
        cfg = OldConfigFile()
        cfg.setIntValue('k', 30)
        self.assertEqual(cfg.dict['k'], '30',
                         'the double no longer stringifies, so it cannot '
                         'show what 1.5.5 does to an enum member')
        self.assertEqual(cfg.intValue('missing', 99), 99)
        cfg.dict['bad'] = 'TimeUnit.WEEK'
        self.assertEqual(
            cfg.intValue('bad', 80), 80,
            'the double no longer falls back to the default, which is the '
            'step that turns two weeks into a year')


class WhatGetsStoredTests(unittest.TestCase):
    """The write path, through a config file that behaves like 1.5.5's."""

    def setUp(self):
        self.cfg = OldConfigFile()

    def key(self):
        return self.cfg.dict.get(
            'profile1.snapshots.remove_old_snapshots.unit')

    def test_a_number_is_what_lands_in_the_file(self):
        week = backend_module.retention_unit_for('WEEK')
        self.cfg.setRemoveOldSnapshots(True, 2, week)
        self.assertEqual(self.key(), '30')

    def test_an_enum_member_lands_as_its_repr(self):
        # Not an assertion about our code: proof that the shape handed over
        # is what decides, so the fix has to be about the shape.
        self.cfg.setRemoveOldSnapshots(True, 2, TimeUnit.WEEK)
        self.assertEqual(self.key(), 'TimeUnit.WEEK')

    def test_two_weeks_survives_the_round_trip(self):
        week = backend_module.retention_unit_for('WEEK')
        self.cfg.setRemoveOldSnapshots(True, 2, week)
        _enabled, value, unit = self.cfg.removeOldSnapshots()
        self.assertEqual((value, backend_module.retention_unit_name(unit)),
                         (2, 'WEEK'),
                         'the retention that was set is not the retention '
                         'that was stored')

    def test_the_enum_round_trip_silently_becomes_a_year(self):
        # The user-visible damage, stated so it cannot be argued about:
        # snapshots asked to go after two weeks are kept for two years.
        self.cfg.setRemoveOldSnapshots(True, 2, TimeUnit.WEEK)
        _enabled, _value, unit = self.cfg.removeOldSnapshots()
        self.assertEqual(backend_module.retention_unit_name(unit), 'YEAR')

    def test_every_unit_the_app_offers_has_a_number(self):
        for name in ('HOUR', 'DAY', 'WEEK', 'MONTH', 'YEAR'):
            self.assertIsInstance(
                backend_module.retention_unit_for(name), int,
                'the app offers a unit it cannot write')

    def test_a_unit_no_engine_has_answers_none(self):
        self.assertIsNone(backend_module.retention_unit_for('FORTNIGHT'))


class NamingTheUnitTests(unittest.TestCase):
    """The read path, for both shapes and for neither."""

    def test_a_member_is_named(self):
        self.assertEqual(
            backend_module.retention_unit_name(TimeUnit.WEEK), 'WEEK')

    def test_a_bare_int_is_named(self):
        self.assertEqual(backend_module.retention_unit_name(30), 'WEEK')

    def test_the_two_shapes_agree(self):
        for member in TimeUnit:
            self.assertEqual(
                backend_module.retention_unit_name(member),
                backend_module.retention_unit_name(member.value),
                'the same unit is named differently depending on which '
                'engine answered')

    def test_a_number_no_unit_uses_is_not_named(self):
        self.assertEqual(backend_module.retention_unit_name(77), '')

    def test_nonsense_does_not_reach_the_caller(self):
        for value in (None, 'WEEK', object()):
            self.assertEqual(backend_module.retention_unit_name(value), '')

    def test_the_label_follows_both_shapes(self):
        self.assertEqual(
            backend_module.retention_unit_label(TimeUnit.WEEK),
            backend_module.retention_unit_label(30))

    def test_the_label_of_an_unknown_unit_is_still_the_number(self):
        # prefs puts this in the dropdown for a unit it does not offer, so
        # it has to stay readable rather than become 'TimeUnit.FOO'.
        self.assertEqual(backend_module.retention_unit_label(77), '77')


class TheAuditReadsBothShapesTests(unittest.TestCase):
    """retention.state() carried its own copy of the numbers."""

    class Named:
        def __init__(self, unit):
            self.unit = unit

        def removeOldSnapshots(self, profile_id=None):
            return (True, 2, self.unit)

        def removeOldSnapshotsDate(self, profile_id=None):
            return retention.NEVER

    def test_both_shapes_give_the_same_audit(self):
        from_member = retention.state(self.Named(TimeUnit.WEEK))
        from_number = retention.state(self.Named(30))
        self.assertIsNotNone(from_member)
        self.assertEqual(from_member['unit'], from_number['unit'],
                         'the audit disagrees with itself depending on '
                         'which engine answered')
        self.assertEqual(from_member['unit'], 'WEEK')


def walk(widget):
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from walk(child)
        child = child.get_next_sibling()


def pill(root, label):
    for widget in walk(root):
        if (isinstance(widget, Gtk.ToggleButton)
                and widget.get_label() == label):
            return widget
    raise AssertionError('no pill labelled %r on the sheet' % label)


class TheSheetTestCase(unittest.TestCase):
    """The settings sheet, which is where both halves of #307 are."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg

    def build(self):
        sheet = SettingsSheet(self.app, on_change=lambda **kw: None)
        self.addCleanup(sheet.destroy)
        return sheet


class WhatTheSheetWritesTests(TheSheetTestCase):
    """What reaches the engine when somebody picks a retention."""

    def setUp(self):
        super().setUp()
        self.written = []
        self.cfg.setRemoveOldSnapshots = (
            lambda *args, **kw: self.written.append(args))

    def test_the_unit_handed_over_is_a_number(self):
        sheet = self.build()
        pill(sheet, '2 semanas').emit('clicked')
        self.assertTrue(self.written, 'nothing was written at all')
        unit = self.written[-1][2]
        self.assertIsInstance(
            unit, int,
            'the sheet hands the engine a %s, and 1.5.5 stores str() of '
            'whatever it is handed, so the config file gets a word where a '
            'number goes' % type(unit).__name__)
        self.assertEqual(unit, 30)

    def test_the_rest_of_the_triple_is_what_the_label_says(self):
        sheet = self.build()
        pill(sheet, '2 semanas').emit('clicked')
        enabled, value, _unit = self.written[-1][:3]
        self.assertEqual((enabled, value), (True, 2))

    def test_forever_is_written_as_a_number_too(self):
        sheet = self.build()
        pill(sheet, 'Siempre').emit('clicked')
        self.assertIsInstance(self.written[-1][2], int)


class WhatTheSheetShowsTests(TheSheetTestCase):
    """What the sheet shows for a profile stored by an older engine."""

    def stored(self, unit):
        """A profile whose unit arrives in 1.5.5's shape: a bare int."""
        self.cfg.removeOldSnapshots = lambda *_a, **_k: (True, 2, unit)

    def test_two_weeks_is_shown_as_two_weeks(self):
        self.stored(30)
        sheet = self.build()
        self.assertTrue(
            pill(sheet, '2 semanas').get_active(),
            'a retention of two weeks is not shown as two weeks, so the '
            'sheet offers to set what is already set and shows the stored '
            'value as a custom one')

    def test_a_year_is_shown_as_a_year(self):
        self.cfg.removeOldSnapshots = lambda *_a, **_k: (True, 1, 80)
        sheet = self.build()
        self.assertTrue(pill(sheet, '1 año').get_active())

    def test_the_same_profile_reads_the_same_in_both_shapes(self):
        self.stored(30)
        from_number = pill(self.build(), '2 semanas').get_active()
        self.stored(TimeUnit.WEEK)
        from_member = pill(self.build(), '2 semanas').get_active()
        self.assertEqual(from_number, from_member,
                         'the same stored retention is shown differently '
                         'depending on which engine answered')

    def test_an_unsupported_unit_still_says_so(self):
        # MONTH: the engine logs critical and removes nothing. The warning
        # compared names, so on an engine answering numbers it never fired.
        self.cfg.removeOldSnapshots = lambda *_a, **_k: (True, 10, 40)
        sheet = self.build()
        texts = [w.get_text() for w in walk(sheet)
                 if isinstance(w, Gtk.Label)]
        self.assertTrue(
            any('no borra' in (text or '') for text in texts),
            'the engine does not delete with months and the sheet does '
            'not say so')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_UNIT_SHAPE_TESTS_PASSED')
    else:
        raise SystemExit(1)
