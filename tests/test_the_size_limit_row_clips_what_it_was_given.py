"""A stored size limit the spin cannot show must be kept, and 0 explained.

The row's spin is ``lower=1, upper=999999`` and ``save_size`` read it on
every write, so both ends of what the engine stores were clipped and the
clipped number written at the first touch of either control - measured:

    guardado (True, 0)        -> backend lee 0, spin pinta 1
       tras tocar el INTERRUPTOR -> backend lee 1
    guardado (True, 50000000) -> backend lee 50000000, spin pinta 999999
       tras tocar el INTERRUPTOR -> backend lee 999999

Neither clip is cosmetic. ``--max-size=0M`` copies only empty files
(measured with rsync 3.5.2) while ``--max-size=1M`` copies everything up to
a mebibyte, and 50000000 -> 999999 tightens the limit fifty-fold. The Qt
GUI reaches both: ``spbExcludeBySize.setRange(0, 100000000)`` (#515).

Nothing here copies or deletes anything: settings are written and read
back.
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

ROW = 'Excluir archivos mayores de'
EMPTY_ONLY = 'vacíos'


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


class SizeLimitTestCase(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg
        self.cfg.setSnapshotsMode('local')

    def _open(self, enabled=True, value=0):
        self.cfg.setExcludeBySize(enabled, value)
        self.cfg.save()
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    def _row(self, window):
        row = find_widget(window, lambda w: isinstance(w, Adw.ActionRow)
                          and w.get_title() == ROW)
        self.assertIsNotNone(row, 'the size-limit row is not there')
        return row

    def _parts(self, window):
        row = self._row(window)
        return (find_widget(row, lambda w: isinstance(w, Gtk.SpinButton)),
                find_widget(row, lambda w: isinstance(w, Gtk.Switch)))

    def _note(self, window):
        return self._row(window).get_subtitle() or ''

    def _stored(self):
        return (self.app.backend.exclude_by_size_enabled(),
                self.app.backend.exclude_by_size())


# --------------------------------------------------------------- premise
class PremiseTests(SizeLimitTestCase):
    def test_the_engine_keeps_a_zero(self):
        self._open(True, 0)
        self.assertEqual(self._stored(), (True, 0),
                         'the engine did not store 0, so the defect is '
                         'unreachable')

    def test_the_engine_keeps_a_number_above_our_maximum(self):
        self._open(True, 50000000)
        self.assertEqual(self._stored(), (True, 50000000),
                         'the engine did not store the value the Qt GUI can '
                         'store')

    def test_the_spin_clips_at_both_ends(self):
        window = self._open(True, 0)
        spin, _sw = self._parts(window)
        self.assertEqual(spin.get_value_as_int(), 1)
        other = self._open(True, 50000000)
        spin, _sw = self._parts(other)
        self.assertEqual(spin.get_value_as_int(), 999999)

    def test_opening_the_window_writes_nothing(self):
        self._open(True, 0)
        self.assertEqual(self._stored(), (True, 0),
                         'merely opening Preferences rewrote the setting')


# ------------------------------------------------------- the preservation
class PreservationTests(SizeLimitTestCase):
    def test_the_switch_does_not_write_the_clipped_zero(self):
        window = self._open(True, 0)
        _spin, sw = self._parts(window)
        sw.set_active(False)
        self.assertEqual(self._stored(), (False, 0),
                         'turning the rule off rewrote the limit, which is '
                         'the one it would use when turned back on')

    def test_the_switch_does_not_write_the_clipped_maximum(self):
        window = self._open(True, 50000000)
        _spin, sw = self._parts(window)
        sw.set_active(False)
        self.assertEqual(self._stored(), (False, 50000000),
                         'the limit tightened fifty-fold because a switch '
                         'was touched')

    def test_the_number_the_user_sets_is_written(self):
        window = self._open(True, 0)
        spin, _sw = self._parts(window)
        spin.set_value(200)
        self.assertEqual(self._stored(), (True, 200),
                         'the number the user chose was not written')

    def test_a_value_that_fits_is_written_unchanged(self):
        window = self._open(True, 2000)
        _spin, sw = self._parts(window)
        sw.set_active(False)
        self.assertEqual(self._stored(), (False, 2000),
                         'a setting with nothing to preserve was altered')


# ------------------------------------------------------------ the notes
class NoteTests(SizeLimitTestCase):
    def test_the_row_names_the_value_it_cannot_show(self):
        window = self._open(True, 50000000)
        self.assertIn('50000000', self._note(window),
                      'the row shows 999999 over a stored 50000000 and does '
                      'not say so')

    def test_a_stored_zero_says_what_it_copies(self):
        window = self._open(True, 0)
        self.assertIn(EMPTY_ONLY, self._note(window),
                      'a limit of 0 copies nothing but empty files and the '
                      'row does not say it')

    def test_a_switched_off_zero_copies_nothing_odd(self):
        window = self._open(False, 0)
        self.assertNotIn(EMPTY_ONLY, self._note(window),
                         'the rule is off and the row claims the backup is '
                         'about to be empty')

    def test_a_value_that_fits_says_nothing_new(self):
        window = self._open(True, 2000)
        note = self._note(window)
        self.assertNotIn('2000', note)
        self.assertNotIn(EMPTY_ONLY, note)

    def test_the_engine_warning_is_not_replaced(self):
        """#503 and #514 were both this mistake: one note eating another."""
        if not self.app.backend.engine_mangles_size_limit():
            self.skipTest('this engine applies the size limit')
        window = self._open(True, 0)
        note = self._note(window)
        self.assertIn('motor', note,
                      'the engine warning of #425 was overwritten by the '
                      'new one')
        self.assertIn(EMPTY_ONLY, note, 'and the new one has to be there too')

    def test_the_note_goes_once_the_user_sets_the_field(self):
        window = self._open(True, 50000000)
        spin, _sw = self._parts(window)
        spin.set_value(200)
        self.assertNotIn('50000000', self._note(window),
                         'the row still names a stored value the user has '
                         'just replaced')


if __name__ == '__main__':
    unittest.main(verbosity=0)
