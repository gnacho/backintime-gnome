"""The unit written for retention is accepted by every engine (#320).

``retention_unit_for()`` used to return a plain number. 1.5.5 stores
``str(value)`` and 2.0 calls ``bitbase.TimeUnit(unit)``, so a number suits
both; 1.7.0's ``setRemoveOldSnapshots()`` reads ``unit.value`` and raised on
it. ``RetentionUnit`` is that number with a ``.value`` that answers itself.

The three setters below are copied from the pinned engine sources, the way
``test_retention_unit_shape.py`` copies the config file: the check has to run
against the bodies the engines really have. No GTK is needed.
"""
import sys
import unittest
from enum import Enum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend  # noqa: E402


class TimeUnit(Enum):
    """bitbase.TimeUnit, verbatim: a plain Enum, not an IntEnum."""

    HOUR = 10
    DAY = 20
    WEEK = 30
    MONTH = 40
    YEAR = 80


class OldConfigFile:
    """1.5.5's config: ``setIntValue`` does ``str(value)``."""

    def __init__(self):
        self.dict = {}

    def setRemoveOldSnapshots(self, enabled, value, unit, profile_id=None):
        self.dict['enabled'] = str(enabled)
        self.dict['value'] = str(value)
        self.dict['unit'] = str(unit)

    def removeOldSnapshots(self, profile_id=None):
        try:
            unit = int(self.dict['unit'])
        except Exception:                      # noqa: BLE001
            unit = TimeUnit.YEAR.value
        return True, int(self.dict['value']), unit


class Engine170:
    """1.7.0's setter, which reads ``unit.value``."""

    def __init__(self):
        self.stored = None

    def setProfileIntValue(self, key, value):
        self.stored = value

    def setRemoveOldSnapshots(self, enabled, value, unit, profile_id=None):
        self.setProfileIntValue('snapshots.remove_old_snapshots.unit',
                                unit.value)


class Engine200:
    """2.0's setter, which stores ``bitbase.TimeUnit(unit)``."""

    def __init__(self):
        self.stored = None

    def setRemoveOldSnapshots(self, enabled, value, unit, profile_id=None):
        self.stored = TimeUnit(unit)


class RetentionUnitTests(unittest.TestCase):
    def test_a_named_unit_is_a_number_with_a_value(self):
        unit = backend.retention_unit_for('WEEK')
        self.assertIsInstance(unit, int)
        self.assertEqual(unit.value, 30)
        self.assertEqual(str(unit), '30')

    def test_155_stores_and_reads_the_number(self):
        config = OldConfigFile()
        config.setRemoveOldSnapshots(True, 2, backend.retention_unit_for('WEEK'))
        self.assertEqual(config.dict['unit'], '30')
        self.assertEqual(config.removeOldSnapshots(), (True, 2, 30))

    def test_170_reads_value(self):
        engine = Engine170()
        engine.setRemoveOldSnapshots(True, 2, backend.retention_unit_for('WEEK'))
        self.assertEqual(engine.stored, 30)

    def test_200_builds_the_enum_from_the_value(self):
        engine = Engine200()
        engine.setRemoveOldSnapshots(True, 2, backend.retention_unit_for('WEEK'))
        self.assertIs(engine.stored, TimeUnit.WEEK)

    def test_an_unknown_unit_is_none(self):
        self.assertIsNone(backend.retention_unit_for('FORTNIGHT'))


if __name__ == '__main__':
    unittest.main()
