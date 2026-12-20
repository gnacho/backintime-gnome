"""The retention unit has to be writable on all three engines (#320).

#307 established that a TimeUnit member corrupts the config file on 1.5.5,
and the fix for it - write a bare number - raised on 1.7.0, which was
caught by ``verify.sh rpm`` before 0.5.9 was published:

    File "/usr/share/backintime/common/config.py", line 953
      self.setProfileIntValue('...unit', unit.value, profile_id)
    AttributeError: 'int' object has no attribute 'value'

So the two obvious shapes each break one engine, and the engine cannot be
told apart by what it exports: bitbase.TimeUnit is in all three, 1.5.5
included. The difference is in the setter body.

The setters are therefore copied here rather than described, in the shape
each engine really has, and each copy is checked against the engine source
it was copied from - pinned by hash for the older two - so that a copy
going stale fails instead of quietly proving nothing.
"""
import ast
import sys
import unittest
from enum import Enum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import engine_sources  # noqa: E402

from bitgnome import backend as backend_module  # noqa: E402

UNIT_KEY = 'snapshots.remove_old_snapshots.unit'
VALUE_KEY = 'snapshots.remove_old_snapshots.value'


class TimeUnit(Enum):
    """bitbase.TimeUnit, same members in all three engines.

    Copied rather than imported: the engine is not importable on an
    arbitrary machine, and the members are asserted against the pinned
    sources below.
    """

    HOUR = 10
    DAY = 20
    WEEK = 30
    MONTH = 40
    YEAR = 80


class Engine155:
    """setRemoveOldSnapshots as 1.5.5 has it.

    config.py hands ``unit`` straight to setProfileIntValue, and
    configfile.py's setIntValue is ``self.setStrValue(key, str(value))``,
    so whatever arrives is stored as str() of itself. That is the whole
    of #307: a TimeUnit member becomes the word.
    """

    def __init__(self):
        self.stored = {}

    def setProfileIntValue(self, key, value, profile_id=None):
        self.stored[key] = str(value)

    def setRemoveOldSnapshots(self, enabled, value, unit, profile_id=None):
        self.setProfileIntValue(VALUE_KEY, value, profile_id)
        self.setProfileIntValue(UNIT_KEY, unit, profile_id)


class Engine170:
    """setRemoveOldSnapshots as 1.7.0 has it.

    Unguarded ``unit.value``, unlike its own setScheduleMode and
    setScheduleRepeatedUnit, which both test isinstance first.
    """

    def __init__(self):
        self.stored = {}

    def setProfileIntValue(self, key, value, profile_id=None):
        self.stored[key] = str(value)

    def setRemoveOldSnapshots(self, enabled, value, unit, profile_id=None):
        self.setProfileIntValue(VALUE_KEY, value, profile_id)
        self.setProfileIntValue(UNIT_KEY, unit.value, profile_id)


class Engine20:
    """setRemoveOldSnapshots as 2.0 has it.

    The profile object takes a TimeUnit, built from whatever arrives, so
    this one accepts either shape.
    """

    def __init__(self):
        self.stored = {}

    def setRemoveOldSnapshots(self, enabled, value, unit, profile_id=None):
        self.stored[VALUE_KEY] = value
        self.stored[UNIT_KEY] = TimeUnit(unit)


def setter_source(test, version, relative):
    """The body of setRemoveOldSnapshots in one engine, as text."""
    if version == '2.0':
        path = engine_sources.INSTALLED / relative
        if not path.is_file():
            return None
        text = path.read_text(errors='ignore')
    else:
        text, problem = engine_sources.read(version, relative)
        test.assertIsNone(problem, problem)
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.FunctionDef) and \
                node.name == 'setRemoveOldSnapshots':
            return '\n'.join(ast.unparse(item) for item in node.body)
    test.fail(f'{version} has no setRemoveOldSnapshots to read')


class TheCopiedSettersStillMatchTheEnginesTests(unittest.TestCase):
    """A fake that has drifted from the engine proves nothing."""

    def test_the_old_engine_still_stores_the_unit_as_it_arrives(self):
        body = setter_source(self, '1.5.5', 'common/config.py')
        self.assertIn(
            f"setProfileIntValue('{UNIT_KEY}', unit, profile_id)", body,
            '1.5.5 no longer hands the unit straight to the int setter, so '
            'Engine155 here is not that engine any more')

    def test_the_old_engine_turns_an_int_setter_into_str(self):
        """The half of #307 that lives in the other file."""
        text, problem = engine_sources.read('1.5.5', 'common/configfile.py')
        self.assertIsNone(problem, problem)
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.FunctionDef) and \
                    node.name == 'setIntValue':
                self.assertIn(
                    'str(value)', ast.unparse(node),
                    'setIntValue no longer stringifies, so handing it an '
                    'enum would no longer write the word')
                return
        self.fail('1.5.5 has no setIntValue to read')

    def test_the_middle_engine_still_reads_value_off_the_unit(self):
        body = setter_source(self, '1.7.0', 'common/config.py')
        self.assertIn(
            'unit.value', body,
            '1.7.0 no longer reads .value off the unit, so a bare number '
            'would no longer raise and this whole file can be revisited')
        self.assertNotIn(
            'isinstance', body,
            '1.7.0 grew the isinstance guard its sibling setters have, '
            'which is the upstream fix for this')

    def test_the_new_engine_accepts_either_shape(self):
        body = setter_source(self, '2.0', 'common/config.py')
        if body is None:
            # No engine installed, so this cannot be read here. The claim
            # it would check is still exercised: Engine20 below is what
            # 2.0 does, and the unit has to survive TimeUnit().
            self.assertEqual(TimeUnit(backend_module.retention_unit_for(
                'WEEK')), TimeUnit.WEEK)
            return
        self.assertIn(
            'TimeUnit(unit)', body,
            '2.0 no longer builds a TimeUnit from whatever arrives')


class TheUnitTheAppWritesTests(unittest.TestCase):
    """One value, accepted by all three."""

    def unit(self):
        unit = backend_module.retention_unit_for('WEEK')
        self.assertIsNotNone(unit, 'the app has no unit to write for weeks')
        return unit

    def test_the_old_engine_stores_the_number(self):
        engine = Engine155()
        engine.setRemoveOldSnapshots(True, 2, self.unit())
        self.assertEqual(
            engine.stored[UNIT_KEY], '30',
            'the config file gets a word where a number goes, which reads '
            'back as the default of a year (#307)')

    def test_the_middle_engine_accepts_it_at_all(self):
        engine = Engine170()
        engine.setRemoveOldSnapshots(True, 2, self.unit())
        self.assertEqual(engine.stored[UNIT_KEY], '30')

    def test_the_new_engine_resolves_it_to_the_member(self):
        engine = Engine20()
        engine.setRemoveOldSnapshots(True, 2, self.unit())
        self.assertIs(engine.stored[UNIT_KEY], TimeUnit.WEEK)

    def test_it_is_a_number_as_far_as_anything_asking_is_concerned(self):
        unit = self.unit()
        self.assertIsInstance(unit, int)
        self.assertEqual(unit, 30)
        self.assertEqual(str(unit), '30')

    def test_nothing_about_it_prints_as_anything_but_the_number(self):
        """Including repr(), which is not cosmetic on 1.5.5.

        int inherits __str__ from object and object.__str__ calls
        __repr__, so a friendlier repr ends up in the config file. Giving
        this one a repr of 'retention unit 30' made the 1.5.5 test above
        fail with exactly that written to the unit key, which is #307
        arriving through our own class instead of through the engine's.
        """
        unit = self.unit()
        self.assertEqual(repr(unit), '30')
        self.assertEqual('%s' % unit, '30')
        self.assertEqual(f'{unit}', '30')

    def test_it_reads_back_through_the_app_as_the_same_unit(self):
        unit = self.unit()
        self.assertEqual(backend_module.retention_unit_number(unit), 30)
        self.assertEqual(backend_module.retention_unit_name(unit), 'WEEK')

    def test_every_unit_the_app_offers_is_writable_on_every_engine(self):
        for name, number, _label in backend_module.RETENTION_UNITS:
            with self.subTest(unit=name):
                unit = backend_module.retention_unit_for(name)
                for engine in (Engine155(), Engine170(), Engine20()):
                    engine.setRemoveOldSnapshots(True, 1, unit)
                self.assertEqual(int(unit), number)


class TheShapesThatBreakAnEngineTests(unittest.TestCase):
    """The two measurements this fix exists because of.

    Without these the fakes above could be wrong in the same direction as
    the code and everything would still pass.
    """

    def test_a_bare_number_raises_on_the_middle_engine(self):
        with self.assertRaises(AttributeError):
            Engine170().setRemoveOldSnapshots(True, 2, 30)

    def test_the_engine_enum_corrupts_the_old_engine(self):
        engine = Engine155()
        engine.setRemoveOldSnapshots(True, 2, TimeUnit.WEEK)
        self.assertNotEqual(
            engine.stored[UNIT_KEY], '30',
            'a TimeUnit member no longer writes the word on 1.5.5, so #307 '
            'was about something else')

    def test_neither_of_them_is_what_the_app_hands_over(self):
        unit = backend_module.retention_unit_for('WEEK')
        self.assertIsNot(unit, TimeUnit.WEEK)
        self.assertTrue(hasattr(unit, 'value'),
                        'a bare number is what raised on 1.7.0')


class TheConversionTests(unittest.TestCase):
    """retention_unit_to_store, for callers holding a number already."""

    def test_it_accepts_a_number(self):
        unit = backend_module.retention_unit_to_store(30)
        self.assertEqual((int(unit), unit.value), (30, 30))

    def test_it_accepts_what_the_engine_answered(self):
        unit = backend_module.retention_unit_to_store(TimeUnit.WEEK)
        self.assertEqual((int(unit), unit.value), (30, 30))

    def test_it_accepts_a_unit_the_app_does_not_offer(self):
        """Months and hours are stored by other frontends.

        The dropdown keeps such a unit as an entry of its own rather
        than rewriting it, so it has to survive being handed back.
        """
        self.assertEqual(int(backend_module.retention_unit_to_store(40)), 40)

    def test_it_refuses_what_is_not_a_unit(self):
        for value in (None, 'every other tuesday', object()):
            with self.subTest(value=repr(value)):
                self.assertIsNone(
                    backend_module.retention_unit_to_store(value),
                    'something unwritable answered as writable, and the '
                    'caller would store it')


class EveryCallSiteGoesThroughItTests(unittest.TestCase):
    """A call site handing over a raw number is the bug coming back.

    Checked statically, since the alternative is driving every dialog
    that can write retention on three engines.
    """

    def call_sites(self):
        found = []
        for path in sorted(
                (Path(__file__).resolve().parents[1] / 'bitgnome')
                .glob('*.py')):
            tree = ast.parse(path.read_text())
            names = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and \
                        isinstance(node.value, ast.Call):
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            names[target.id] = ast.unparse(node.value)
                if isinstance(node, ast.Call) and \
                        isinstance(node.func, ast.Attribute) and \
                        node.func.attr == 'setRemoveOldSnapshots' and \
                        len(node.args) >= 3:
                    found.append((path.name, node.args[2], names))
        return found

    def test_there_are_call_sites_to_check(self):
        self.assertTrue(
            self.call_sites(),
            'nothing writes retention any more, or this stopped finding it')

    def test_none_of_them_hands_over_a_bare_number(self):
        for filename, argument, names in self.call_sites():
            text = ast.unparse(argument)
            with self.subTest(call=f'{filename}: {text}'):
                resolved = names.get(text, text)
                self.assertIn(
                    'retention_unit_', resolved,
                    f'{filename} hands setRemoveOldSnapshots a {text} that '
                    f'does not come from retention_unit_for() or '
                    f'retention_unit_to_store(), so it is whatever shape '
                    f'that expression happens to be - a number raises on '
                    f'1.7.0 and an enum corrupts 1.5.5')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_UNIT_ENGINE_TESTS_PASSED')
    else:
        raise SystemExit(1)
