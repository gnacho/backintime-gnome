"""Writing one smart-remove field must not clip the other three.

The official Qt GUI stores up to 10000 in three of these fields
(``setRange(1, 10000)``) and our spins stop at 999, so a profile with
``keep_all=5000`` drew 999. ``save_smart`` read all four spins on every
write, so setting any one field wrote that 999 over the 5000 nobody had
touched - measured:

    guardado: (True, 5000, 3000, 520, 240)
    tras poner 10 en «una al dia»: (True, 999, 10, 520, 240)

And it is deletion, not cosmetics: ``smartRemoveList()`` over 244 snapshots
spanning 20 years removes 122 copies with 999 that it keeps with 5000
(#518).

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

ALL = 'Conservar todas durante (días)'
DAY = 'Conservar una al día durante (días)'
WEEK = 'Conservar una a la semana durante (semanas)'
MONTH = 'Conservar una al mes durante (meses)'
SWITCH = 'Eliminación inteligente'
# What the Qt GUI can leave behind: two fields past our 999, two inside it.
STORED = (True, 5000, 3000, 520, 240)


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


class SmartRemoveClipTestCase(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg

    def _open(self, policy=STORED):
        self.cfg.setSmartRemove(*policy)
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    def _row(self, window, title):
        row = find_widget(window, lambda w: isinstance(w, Adw.ActionRow)
                          and w.get_title() == title)
        self.assertIsNotNone(row, 'row %r is not there' % title)
        return row

    def _spin(self, window, title):
        return find_widget(self._row(window, title),
                           lambda w: isinstance(w, Gtk.SpinButton))

    def _switch(self, window):
        return find_widget(self._row(window, SWITCH),
                           lambda w: isinstance(w, Gtk.Switch))

    def _note(self, window, title):
        row = self._row(window, title)
        return (row.get_subtitle() or ''), row.has_css_class('warning')

    def _stored(self):
        enabled, keep_all, day, week, month = self.cfg.smartRemove()
        return (bool(enabled), int(keep_all), int(day), int(week),
                int(month))


# --------------------------------------------------------------- premise
class PremiseTests(SmartRemoveClipTestCase):
    def test_the_engine_keeps_a_value_our_spin_cannot_show(self):
        """Otherwise there is nothing to preserve."""
        self._open()
        self.assertEqual(self._stored(), STORED,
                         'the engine did not store the policy the Qt GUI '
                         'can store, so the defect is unreachable')

    def test_the_spin_draws_the_clipped_number(self):
        window = self._open()
        self.assertEqual(self._spin(window, ALL).get_value_as_int(), 999,
                         'the spin is not clipping, so the tests below '
                         'would prove nothing')

    def test_opening_the_window_writes_nothing(self):
        self._open()
        self.assertEqual(self._stored(), STORED,
                         'merely opening Preferences rewrote the policy')

    def test_a_policy_that_fits_is_shown_as_it_is(self):
        window = self._open((True, 2, 7, 4, 24))
        self.assertEqual(
            [self._spin(window, t).get_value_as_int()
             for t in (ALL, DAY, WEEK, MONTH)], [2, 7, 4, 24])


# ------------------------------------------------------------ the warning
class NoteTests(SmartRemoveClipTestCase):
    def test_the_row_names_the_value_it_cannot_show(self):
        window = self._open()
        text, warned = self._note(window, ALL)
        self.assertIn('5000', text,
                      'the row shows 999 over a stored 5000 and does not '
                      'say so')
        self.assertTrue(warned)

    def test_a_field_that_fits_says_nothing(self):
        window = self._open()
        self.assertEqual(self._note(window, WEEK), ('', False),
                         'a value the spin shows exactly is reported as a '
                         'problem')

    def test_the_note_goes_once_the_user_sets_that_field(self):
        window = self._open()
        self._spin(window, ALL).set_value(30)
        self.assertEqual(self._note(window, ALL), ('', False),
                         'the row still warns about a stored value the '
                         'user has just replaced')


# ------------------------------------------------------- the preservation
class PreservationTests(SmartRemoveClipTestCase):
    def test_setting_one_field_leaves_the_others_alone(self):
        window = self._open()
        self._spin(window, DAY).set_value(10)
        self.assertEqual(
            self._stored(), (True, 5000, 10, 520, 240),
            'setting the daily field rewrote a neighbour, which deletes '
            'the snapshots it was keeping')

    def test_the_switch_does_not_clip_the_numbers(self):
        window = self._open()
        self._switch(window).set_active(False)
        self.assertEqual(self._stored(), (False, 5000, 3000, 520, 240),
                         'turning smart removal off clipped the policy it '
                         'would use when turned back on')

    def test_the_field_the_user_sets_is_the_one_written(self):
        window = self._open()
        self._spin(window, ALL).set_value(30)
        self.assertEqual(self._stored(), (True, 30, 3000, 520, 240),
                         'the number the user chose was not written')

    def test_what_the_spin_shows_is_written_when_chosen(self):
        """No silent 5000 behind a 999 the user has accepted."""
        window = self._open()
        spin = self._spin(window, ALL)
        spin.set_value(spin.get_value_as_int())
        spin.emit('value-changed')
        self.assertEqual(self._stored()[1], 999,
                         'the row shows 999, the user wrote it, and 5000 '
                         'stayed stored')

    def test_a_policy_that_fits_is_written_unchanged(self):
        window = self._open((True, 2, 7, 4, 24))
        self._spin(window, DAY).set_value(9)
        self.assertEqual(self._stored(), (True, 2, 9, 4, 24),
                         'a policy with nothing to preserve was altered')

    def test_each_field_is_remembered_separately(self):
        window = self._open()
        self._spin(window, DAY).set_value(10)
        self._spin(window, MONTH).set_value(12)
        self.assertEqual(
            self._stored(), (True, 5000, 10, 520, 12),
            'the second write lost the first, or clipped what is still '
            'untouched')


if __name__ == '__main__':
    unittest.main(verbosity=0)
