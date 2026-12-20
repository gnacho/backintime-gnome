"""The 1.5.5 constants the schedule and retention fixes rest on.

#301, #302, #303 and #307 all rest on claims about numbers in the
engine, and the cache from #306 pins the sources those numbers live in.
This pins the numbers themselves (#313).

The one that matters is not a value, it is a *collision*: on 1.5.5
Config reuses the schedule numbers for unrelated settings, which is why
a mode can never be named by sweeping the class for an attribute with
the right value.

    DISK_UNIT_MB   == HOUR == 10
    DISK_UNIT_GB   == DAY  == 20
    DEFAULT_OFFSET == NONE == 0

So the assertions here are equalities, not literals. A future engine
that renumbers DISK_UNIT_MB without renumbering HOUR is exactly the
case this has to catch, and asserting "HOUR is 10" would keep passing
through it.

Read out of the parsed engine source rather than out of an import: the
engine is not importable on an arbitrary machine, and Config.SNAPSHOT_MODES
already taught this repository what reading a class attribute answers
when the real value is assigned in __init__.
"""
import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import engine_sources  # noqa: E402

from bitgnome.backend import SCHEDULE_MODE_NAMES  # noqa: E402

# The engines that answer a schedule mode as an enum, and the module the
# enum lives in. 1.5.5 has no enum at all: its modes are plain ints on
# Config, which is the whole reason SCHEDULE_MODE_NAMES exists.
ENUM_ENGINES = {'1.7.0': 'common/bitbase.py', '2.0': 'common/bitbase.py'}


def class_constants(text, name):
    """name -> value for the literal assignments in one class.

    Both spellings of a shared value are returned, so a caller that
    cares about members rather than names has to fold them itself. That
    is not a detail: ScheduleMode on 1.7.0 and 2.0 declares

        HOUR = 10
        HOUR_1 = 10  # noqa: PIE796

    and Python folds the second into an alias of the first, so the enum
    has 17 members while the source has 18 assignments. Reading the
    source and comparing names reported HOUR_1 as a mode the app does
    not know about; the real enum answers `ScheduleMode.HOUR_1 is
    ScheduleMode.HOUR` and names it HOUR. Comparing values rather than
    names is what makes that a non-event.
    """
    found = {}
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, ast.ClassDef) or node.name != name:
            continue
        for item in node.body:
            if isinstance(item, ast.Assign) and \
                    isinstance(item.value, ast.Constant):
                for target in item.targets:
                    if isinstance(target, ast.Name):
                        found.setdefault(target.id, item.value.value)
    return found


def engine_text(test, version, relative):
    text, problem = engine_sources.read(version, relative)
    test.assertIsNone(problem, problem)
    return text


class TheCollisionsOnTheOldEngineTests(unittest.TestCase):
    """Measured on the pinned 1.5.5 source, as equalities."""

    @classmethod
    def setUpClass(cls):
        text, problem = engine_sources.read('1.5.5', 'common/config.py')
        cls.problem = problem
        cls.const = class_constants(text, 'Config') if text else {}

    def setUp(self):
        self.assertIsNone(self.problem, self.problem)

    def test_the_numbers_are_all_declared(self):
        for name in ('NONE', 'HOUR', 'DAY', 'DISK_UNIT_MB', 'DISK_UNIT_GB',
                     'DEFAULT_OFFSET'):
            with self.subTest(constant=name):
                self.assertIn(
                    name, self.const,
                    f'Config.{name} is gone from the 1.5.5 source, so a '
                    f'claim some fix rests on no longer has anything to '
                    f'rest on')

    def test_a_disk_unit_is_indistinguishable_from_a_schedule_mode(self):
        self.assertEqual(
            self.const['DISK_UNIT_MB'], self.const['HOUR'],
            'DISK_UNIT_MB and HOUR no longer share a number on 1.5.5. That '
            'collision is why a mode cannot be named by looking for a '
            'Config attribute with the right value, which is what #303 was '
            'about - if it is really gone, that reasoning can be revisited')
        self.assertEqual(
            self.const['DISK_UNIT_GB'], self.const['DAY'],
            'DISK_UNIT_GB and DAY no longer share a number on 1.5.5')

    def test_the_disabled_mode_shares_a_number_with_an_offset(self):
        self.assertEqual(
            self.const['DEFAULT_OFFSET'], self.const['NONE'],
            'DEFAULT_OFFSET and NONE no longer share a number on 1.5.5. '
            'That collision is why the combo row preselected the first '
            'entry and every schedule read as "none" (#303)')

    def test_the_old_engine_calls_the_disabled_mode_none(self):
        """The spelling, not just the number.

        #302 was written from a docstring instead of from the source,
        and the spelling is the half that got it wrong.
        """
        self.assertIn('NONE', self.const)
        self.assertNotIn(
            'DISABLED', self.const,
            'the 1.5.5 engine grew the newer spelling, so the alias table '
            'can be simplified')


class TheReaderItselfTests(unittest.TestCase):
    """The checks above are only as good as what reads the source.

    Exercised on synthetic text rather than on the cache, which is
    pinned by hash and would reject a doctored copy before any of this
    ran - correctly, but then the collision assertions would never be
    the thing that failed.
    """

    SYNTHETIC = (
        'class Config:\n'
        '    NONE = 0\n'
        '    HOUR = 10\n'
        '    DISK_UNIT_MB = 11\n'
        '    HOUR_1 = 10\n'
        '    NAME = "not a number"\n'
        '    def method(self):\n'
        '        self.SNAPSHOT_MODES = {}\n'
        'class Other:\n'
        '    HOUR = 99\n')

    def test_a_broken_collision_reads_as_broken(self):
        const = class_constants(self.SYNTHETIC, 'Config')
        self.assertNotEqual(
            const['DISK_UNIT_MB'], const['HOUR'],
            'the reader cannot tell a renumbered constant from a colliding '
            'one, so the collision assertions prove nothing')

    def test_it_reads_the_class_it_was_asked_for(self):
        self.assertEqual(class_constants(self.SYNTHETIC, 'Other')['HOUR'], 99)

    def test_it_keeps_both_spellings_of_a_shared_value(self):
        const = class_constants(self.SYNTHETIC, 'Config')
        self.assertEqual(const['HOUR'], const['HOUR_1'],
                         'the alias has to survive the read, so that folding '
                         'it is a decision here rather than an accident')

    def test_it_does_not_invent_values_from_assignments_on_self(self):
        """SNAPSHOT_MODES is the trap this repository already paid for.

        It is an instance attribute, so a class level read answers None;
        it must not turn up here as if the class declared it.
        """
        self.assertNotIn('SNAPSHOT_MODES',
                         class_constants(self.SYNTHETIC, 'Config'))


class TheModeTableCoversEveryEngineTests(unittest.TestCase):
    """Every mode an engine declares has a name the app knows.

    The gap this closes is a new engine adding a mode: the combo row
    would silently drop it, or show it unnamed, which is the shape of
    #303 all over again.
    """

    def known_names(self):
        return {alias for _canonical, aliases in SCHEDULE_MODE_NAMES
                for alias in aliases}

    def test_the_enum_engines_declare_no_mode_the_app_cannot_name(self):
        known = self.known_names()
        for version, relative in sorted(ENUM_ENGINES.items()):
            text = engine_text(self, version, relative)
            members = class_constants(text, 'ScheduleMode')
            self.assertTrue(
                members, f'{version} has no ScheduleMode to read')
            # Fold the aliases: a name sharing a value with a known one is
            # the same member, which is what Python does with HOUR_1 = 10.
            known_values = {value for name, value in members.items()
                            if name in known}
            unknown = sorted(
                name for name, value in members.items()
                if name not in known and value not in known_values)
            self.assertEqual(
                unknown, [],
                f'the {version} engine declares schedule modes the app has '
                f'no name for, so they cannot be offered or read back: '
                f'{unknown}')

    def test_the_old_engine_declares_no_mode_the_app_cannot_name(self):
        """1.5.5 has no enum, so this is asked the other way round.

        Its modes are plain ints mixed in with disk units and offsets,
        so there is no set of "the modes" to compare against. What can
        be checked is that every alias the table carries for that engine
        is really there, which is the direction #302 got wrong.
        """
        text = engine_text(self, '1.5.5', 'common/config.py')
        const = class_constants(text, 'Config')
        for canonical, aliases in SCHEDULE_MODE_NAMES:
            with self.subTest(mode=canonical):
                present = [a for a in aliases if a in const]
                self.assertTrue(
                    present,
                    f'the app knows {canonical} as {aliases}, and the '
                    f'1.5.5 engine declares none of those, so either the '
                    f'alias is misspelled or that mode does not exist '
                    f'there')
                for alias in present:
                    self.assertIsInstance(
                        const[alias], int,
                        f'Config.{alias} is not a number on 1.5.5, and the '
                        f'mode is compared as one')

    def test_no_alias_is_dead_on_every_engine(self):
        """An alias no engine has is a guess nobody removed."""
        texts = {'1.5.5': class_constants(
            engine_text(self, '1.5.5', 'common/config.py'), 'Config')}
        for version, relative in sorted(ENUM_ENGINES.items()):
            texts[version] = class_constants(
                engine_text(self, version, relative), 'ScheduleMode')
        dead = []
        for _canonical, aliases in SCHEDULE_MODE_NAMES:
            for alias in aliases:
                if not any(alias in names for names in texts.values()):
                    dead.append(alias)
        self.assertEqual(
            sorted(dead), [],
            'these aliases are not in any supported engine: ' + str(dead))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ENGINE_CONSTANTS_TESTS_PASSED')
    else:
        raise SystemExit(1)
