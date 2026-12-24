"""The retention row must take its warnings back once they are fixed.

Both notes on "Eliminar instantáneas más antiguas de" told the user what to
do and then ignored them doing it. Measured: with an unreadable policy the
row said «lo que se muestra aquí no es tu configuración», a policy was
chosen, the engine read it back fine, and the note stayed. With months
stored it said the engine deletes nothing with that unit, days were chosen,
the config said `unit=20`, and the note stayed (#514).

They also wrote the same ``set_subtitle()``, so the second overwrote the
first - the mistake #503 made.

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

from bitgnome import backend as _backend  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402

from helpers import TestApp, first_child, isolated_home  # noqa: E402

DAY = 20
WEEK = 30
MONTH = 40
YEAR = 80
TITLE = 'Eliminar instantáneas más antiguas de'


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


class UnreadableUntilWritten:
    """``removeOldSnapshots()`` raises until something is written.

    Faithful to what a config with ``unit=patata`` does, measured: reading
    raises, and once a unit the engine understands has been written the
    same read answers normally. Everything else is the real Config.
    """

    def __init__(self, cfg):
        self._cfg = cfg
        self.failing = True

    def __getattr__(self, name):
        return getattr(self._cfg, name)

    def removeOldSnapshots(self, *args, **kwargs):
        if self.failing:
            raise ValueError("invalid literal for int() with base 10: "
                             "'patata'")
        return self._cfg.removeOldSnapshots(*args, **kwargs)

    def setRemoveOldSnapshots(self, *args, **kwargs):
        result = self._cfg.setRemoveOldSnapshots(*args, **kwargs)
        self.failing = False
        return result


class RetentionNoteTestCase(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg

    def _open(self):
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    def _row(self, window):
        row = find_widget(window, lambda w: isinstance(w, Adw.ActionRow)
                          and w.get_title() == TITLE)
        self.assertIsNotNone(row, 'the auto-remove row is not there')
        return row

    def _controls(self, window):
        row = self._row(window)
        return (find_widget(row, lambda w: isinstance(w, Gtk.Switch)),
                find_widget(row, lambda w: isinstance(w, Gtk.SpinButton)),
                find_widget(row, lambda w: isinstance(w, Gtk.DropDown)))

    def _note(self, window):
        row = self._row(window)
        return (row.get_subtitle() or ''), row.has_css_class('warning')

    def _unreadable_window(self):
        """A window whose stored policy cannot be read."""
        self.cfg = UnreadableUntilWritten(self.app.backend.cfg)
        self.app.backend.cfg = self.cfg
        return self._open()

    def _labels(self, drop):
        model = drop.get_model()
        return [model.get_string(i) for i in range(model.get_n_items())]


# --------------------------------------------------------------- premise
class PremiseTests(RetentionNoteTestCase):
    def test_a_readable_policy_says_nothing(self):
        self.app.backend.cfg.setRemoveOldSnapshots(True, 10, DAY)
        window = self._open()
        self.assertEqual(self._note(window), ('', False),
                         'the row warns about a policy that reads fine')

    def test_an_unreadable_policy_warns_when_opened(self):
        window = self._unreadable_window()
        text, warned = self._note(window)
        self.assertIn('No se pudo leer', text,
                      'nothing to withdraw, so the withdrawal tests below '
                      'would prove nothing')
        self.assertTrue(warned)

    def test_an_unsupported_unit_warns_when_opened(self):
        self.app.backend.cfg.setRemoveOldSnapshots(True, 10, MONTH)
        window = self._open()
        text, warned = self._note(window)
        self.assertIn('meses', text)
        self.assertTrue(warned)

    def test_writing_from_the_row_leaves_a_readable_policy(self):
        """Withdrawing the note would be a lie if this did not hold."""
        window = self._unreadable_window()
        _switch, spin, _drop = self._controls(window)
        spin.set_value(7)
        enabled, value, unit = self.app.backend.cfg.removeOldSnapshots()
        self.assertEqual(value, 7)
        self.assertIn(int(getattr(unit, 'value', unit)), (DAY, WEEK, YEAR),
                      'what the row wrote is not a unit the engine acts on')
        self.assertIn(enabled, (True, False))

    def test_the_two_notes_cannot_both_apply(self):
        """So no composition test: that state is unreachable.

        When the read raises, the row falls back to unit 80, which is one
        the engine acts on, so the unsupported-unit note cannot be raised
        at the same time. If that fallback ever changes, this fails and
        whoever changed it has to pin the composed text.
        """
        supported = [v for n, v, _l in _backend.RETENTION_UNITS
                     if n in _backend.RETENTION_SUPPORTED]
        self.assertIn(YEAR, supported,
                      'the unreadable fallback now uses a unit the engine '
                      'ignores, so both notes can appear together')


# ---------------------------------------------------------- the withdrawal
class WithdrawalTests(RetentionNoteTestCase):
    def test_the_unreadable_note_goes_once_a_policy_is_written(self):
        window = self._unreadable_window()
        _switch, spin, _drop = self._controls(window)
        spin.set_value(7)
        text, warned = self._note(window)
        self.assertEqual(
            (text, warned), ('', False),
            'the row still says the stored policy could not be read after '
            'writing one, so the user is told their choice did not take')

    def test_the_unit_note_goes_once_a_supported_unit_is_picked(self):
        self.app.backend.cfg.setRemoveOldSnapshots(True, 10, MONTH)
        window = self._open()
        _switch, _spin, drop = self._controls(window)
        drop.set_selected(self._labels(drop).index('días'))
        text, warned = self._note(window)
        self.assertEqual(
            (text, warned), ('', False),
            'the row still says the profile uses months after days were '
            'chosen and written')

    def test_the_unit_note_stays_while_the_unit_is_still_unsupported(self):
        """Only what was fixed is withdrawn."""
        self.app.backend.cfg.setRemoveOldSnapshots(True, 10, MONTH)
        window = self._open()
        _switch, spin, _drop = self._controls(window)
        spin.set_value(7)
        text, warned = self._note(window)
        self.assertIn('meses', text,
                      'the row stopped warning about a unit the engine '
                      'still will not act on')
        self.assertTrue(warned)

    def test_the_unit_note_comes_back_if_the_unit_is_chosen_again(self):
        self.app.backend.cfg.setRemoveOldSnapshots(True, 10, MONTH)
        window = self._open()
        _switch, _spin, drop = self._controls(window)
        labels = self._labels(drop)
        drop.set_selected(labels.index('días'))
        drop.set_selected(labels.index('meses'))
        text, warned = self._note(window)
        self.assertIn('meses', text,
                      'months were chosen again and the row no longer warns')
        self.assertTrue(warned)

    def test_the_note_does_not_return_on_the_next_opening(self):
        window = self._unreadable_window()
        _switch, spin, _drop = self._controls(window)
        spin.set_value(7)
        _ui.dismiss(window)
        again = self._open()
        self.assertEqual(self._note(again), ('', False),
                         'reopening brings back a warning about a policy '
                         'that is now stored and readable')


if __name__ == '__main__':
    unittest.main(verbosity=0)
