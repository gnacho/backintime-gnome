"""A retention the spin cannot show must be kept, and a wipe must be said.

The age row drew ``0`` over a stored ``-5`` and said nothing, and the first
touch of any control in the row wrote that ``0``. Neither value is harmless
- measured against the engine's own ``removeOldSnapshotsDate()``, which only
computes a date:

    10 dias      -> corte 2026-12-14
    0 dias       -> corte 2026-12-24   (hoy)
    -5 dias      -> corte 2026-12-29   (futuro)

and ``snapshots.py`` removes everything older than that cutoff, guarded only
by ``# Keep min one backup``. So both the stored ``-5`` and the ``0`` we
wrote over it wipe the history and leave the newest snapshot (#511).

Two separate claims, tested separately: the stored value is preserved and
named until the user sets this field (the mechanism of #518), and a policy
that would wipe the history says so.

Nothing here deletes a snapshot: policies are written and read back.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gtk  # noqa: E402

from bitgnome import ui as _ui  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402

from helpers import TestApp, first_child, isolated_home  # noqa: E402

ROW = 'Eliminar instantáneas más antiguas de'
DAY = 20
WEEK = 30
# What an unusual config leaves behind, and the Qt GUI never does: its
# spbRemoveOlder is setRange(1, 1000).
STORED = (True, -5, DAY)
WIPE = 'más reciente'


def find_widget(widget, predicate):
    if predicate(widget):
        return widget
    child = first_child(widget)
    while child is not None:
        found = find_widget(child, predicate)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


class NegativeRetentionTestCase(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg
        self.cfg.setSnapshotsMode('local')

    def _open(self, policy=STORED):
        self.cfg.setRemoveOldSnapshots(*policy)
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    def _row(self, window):
        row = find_widget(window, lambda w: isinstance(w, Adw.ActionRow)
                          and w.get_title() == ROW)
        self.assertIsNotNone(row, 'the age row is not there')
        return row

    def _parts(self, window):
        row = self._row(window)
        return (find_widget(row, lambda w: isinstance(w, Gtk.SpinButton)),
                find_widget(row, lambda w: isinstance(w, Gtk.DropDown)),
                find_widget(row, lambda w: isinstance(w, Gtk.Switch)))

    def _note(self, window):
        row = self._row(window)
        return (row.get_subtitle() or ''), row.has_css_class('warning')

    def _stored(self):
        enabled, value, unit = self.cfg.removeOldSnapshots()
        return (bool(enabled), int(value),
                int(unit.value if hasattr(unit, 'value') else unit))


# --------------------------------------------------------------- premise
class PremiseTests(NegativeRetentionTestCase):
    def test_the_engine_keeps_a_value_our_spin_cannot_show(self):
        """Otherwise there is nothing to preserve."""
        self._open()
        self.assertEqual(self._stored(), STORED,
                         'the engine did not store the negative policy, so '
                         'the defect is unreachable')

    def test_the_spin_draws_zero(self):
        window = self._open()
        spin, _combo, _sw = self._parts(window)
        self.assertEqual(spin.get_value_as_int(), 0,
                         'the spin is not clipping, so the tests below '
                         'would prove nothing')

    def test_the_lower_bound_is_still_zero(self):
        """#412 lowered it on purpose: a stored 0 used to be drawn as 1."""
        window = self._open((True, 0, DAY))
        spin, _combo, _sw = self._parts(window)
        self.assertEqual(spin.get_adjustment().get_lower(), 0,
                         'raising the lower bound back would undo #412')

    def test_opening_the_window_writes_nothing(self):
        self._open()
        self.assertEqual(self._stored(), STORED,
                         'merely opening Preferences rewrote the policy')

    def test_a_policy_that_fits_is_shown_as_it_is(self):
        window = self._open((True, 10, DAY))
        spin, _combo, _sw = self._parts(window)
        self.assertEqual(spin.get_value_as_int(), 10)


# ------------------------------------------------- naming what is stored
class StoredNoteTests(NegativeRetentionTestCase):
    def test_the_row_names_the_value_it_cannot_show(self):
        window = self._open()
        text, warned = self._note(window)
        self.assertIn('-5', text,
                      'the row shows 0 over a stored -5 and does not say so')
        self.assertTrue(warned)

    def test_a_value_that_fits_says_nothing(self):
        window = self._open((True, 10, DAY))
        self.assertEqual(self._note(window), ('', False),
                         'a value the spin shows exactly is reported as a '
                         'problem')

    def test_the_note_goes_once_the_user_sets_the_field(self):
        window = self._open()
        spin, _combo, _sw = self._parts(window)
        spin.set_value(30)
        text, warned = self._note(window)
        self.assertNotIn('-5', text,
                         'the row still names a stored value the user has '
                         'just replaced')
        self.assertFalse(warned)


# ------------------------------------------------------- naming the wipe
class WipeNoteTests(NegativeRetentionTestCase):
    def test_a_stored_zero_says_what_it_deletes(self):
        """Clipping to 0 was no rescue: the cutoff lands on today."""
        window = self._open((True, 0, DAY))
        text, warned = self._note(window)
        self.assertIn(WIPE, text,
                      'a policy that removes everything but the newest '
                      'snapshot is shown without a word')
        self.assertTrue(warned)

    def test_the_negative_also_says_what_it_deletes(self):
        window = self._open()
        self.assertIn(WIPE, self._note(window)[0],
                      'the stored -5 puts the cutoff in the future and the '
                      'row only mentions the number')

    def test_walking_the_spin_down_to_zero_says_it(self):
        window = self._open((True, 10, DAY))
        spin, _combo, _sw = self._parts(window)
        spin.set_value(0)
        text, warned = self._note(window)
        self.assertIn(WIPE, text,
                      'the user chose 0 by hand and the row let it pass in '
                      'silence')
        self.assertTrue(warned)
        self.assertEqual(self._stored(), (True, 0, DAY),
                         'the number the user chose was not written')

    def test_a_switched_off_policy_deletes_nothing(self):
        window = self._open((False, 0, DAY))
        self.assertNotIn(WIPE, self._note(window)[0],
                         'the rule is off and the row claims it is about to '
                         'delete the history')

    def test_the_note_goes_when_the_value_stops_wiping(self):
        window = self._open((True, 0, DAY))
        spin, _combo, _sw = self._parts(window)
        spin.set_value(30)
        self.assertEqual(self._note(window), ('', False),
                         'the row still warns about a policy the user has '
                         'just replaced')

    def test_turning_the_rule_off_withdraws_the_note(self):
        window = self._open((True, 0, DAY))
        _spin, _combo, sw = self._parts(window)
        sw.set_active(False)
        self.assertNotIn(WIPE, self._note(window)[0],
                         'the rule was turned off and the row still says it '
                         'deletes')


# ------------------------------------------------------- the preservation
class PreservationTests(NegativeRetentionTestCase):
    def test_the_switch_does_not_write_the_clipped_number(self):
        window = self._open()
        _spin, _combo, sw = self._parts(window)
        sw.set_active(False)
        self.assertEqual(self._stored(), (False, -5, DAY),
                         'turning the rule off rewrote the stored value, '
                         'which is the policy it would use when turned on')

    def test_the_unit_does_not_write_the_clipped_number(self):
        window = self._open()
        _spin, combo, _sw = self._parts(window)
        combo.set_selected(1)
        self.assertEqual(self._stored(), (True, -5, WEEK),
                         'choosing another unit rewrote the number nobody '
                         'touched')

    def test_the_field_the_user_sets_is_the_one_written(self):
        window = self._open()
        spin, _combo, _sw = self._parts(window)
        spin.set_value(30)
        self.assertEqual(self._stored(), (True, 30, DAY),
                         'the number the user chose was not written')

    def test_a_policy_that_fits_is_written_unchanged(self):
        window = self._open((True, 10, DAY))
        _spin, _combo, sw = self._parts(window)
        sw.set_active(False)
        self.assertEqual(self._stored(), (False, 10, DAY),
                         'a policy with nothing to preserve was altered')


if __name__ == '__main__':
    unittest.main(verbosity=0)
