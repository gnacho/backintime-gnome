"""A repeat unit the engine cannot schedule must not be shown as «days».

`prefs.py` built the repeat dropdown from [10, 20, 30, 40] and fell back to
index 1 for anything else, so a profile storing TimeUnit.YEAR (80) was shown
as «días» with nothing on screen saying otherwise. Measured against the
installed engine, that profile takes no backups at all:

    TimeUnit.MONTH   -> True
    TimeUnit.YEAR    -> RuntimeError: Unexpected situation. ...

`tools.crossed_at_least_units()` is what decides whether a repeated backup is
due, so the window was reporting a working daily schedule over a profile that
never runs.

The premise tests here matter more than usual, because the whole issue rests
on two claims about somebody else's code: that the engine keeps the 80, and
that it then refuses to work with it. If either stops being true this harness
is pinning a fiction, and it should say so by failing.
"""
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from helpers import TestApp, isolated_home, pump  # noqa: E402

SUPPORTED = (10, 20, 30, 40)
YEAR = 80


class RepeatUnitTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.app.backend.cfg.setSnapshotsMode('local')
        self.app.backend.cfg.save()
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()
        pump(8)

    # -- premises, about the engine rather than about us -------------------

    def test_the_engine_stores_the_unsupported_unit_as_given(self):
        """If it refused it, or normalised it, there is nothing to warn about."""
        import bitbase

        from bitgnome.backend import Backend
        cfg = self.app.backend.cfg
        cfg.setScheduleRepeatedUnit(bitbase.TimeUnit.YEAR)
        cfg.save()
        stored = Backend().cfg.scheduleRepeatedUnit()
        self.assertEqual(int(getattr(stored, 'value', stored)), YEAR,
                         'the engine no longer keeps an unsupported repeat '
                         'unit, so the warning has nothing to warn about')

    def test_the_engine_cannot_schedule_with_that_unit(self):
        """The reason the warning says «no backups», asserted not assumed."""
        sys.path.insert(0, '/usr/share/backintime/common')
        import tools
        from bitbase import TimeUnit
        now = datetime.now()
        before = now - timedelta(days=400)
        for unit in (TimeUnit.HOUR, TimeUnit.DAY, TimeUnit.WEEK,
                     TimeUnit.MONTH):
            self.assertIsInstance(
                tools.crossed_at_least_units(start=before, end=now, value=1,
                                             unit=unit),
                bool, 'a supported unit stopped answering')
        with self.assertRaises(Exception):
            tools.crossed_at_least_units(start=before, end=now, value=1,
                                         unit=TimeUnit.YEAR)

    def test_a_value_that_is_not_a_unit_at_all_is_a_different_path(self):
        """Those raise in the reader and are already reported as unreadable.

        Keeping this here so nobody widens the fix to cover them twice.
        """
        from bitgnome.backend import Backend
        path = Path(self.app.backend.config_path())
        text = path.read_text() if path.exists() else ''
        lines = [ln for ln in text.splitlines()
                 if not ln.startswith('profile1.schedule.repeatedly.unit=')]
        path.write_text('\n'.join(
            lines + ['profile1.schedule.repeatedly.unit=55']) + '\n')
        with self.assertRaises(Exception):
            Backend().cfg.scheduleRepeatedUnit()

    # -- what the window does with it --------------------------------------

    def _window_with_unit(self, unit):
        import bitbase
        from bitgnome.prefs import PreferencesWindow
        cfg = self.app.backend.cfg
        cfg.setScheduleRepeatedUnit(bitbase.TimeUnit(unit))
        cfg.setScheduleRepeatedPeriod(3)
        cfg.save()
        window = PreferencesWindow(self.app)
        window.present()
        pump(16)
        self.windows.append(window)
        return window

    @staticmethod
    def _options(window):
        model = window.schedule_unit_combo.get_model()
        return [model.get_string(i) for i in range(model.get_n_items())]

    def test_the_stored_unit_is_the_one_selected(self):
        window = self._window_with_unit(YEAR)
        options = self._options(window)
        selected = window.schedule_unit_combo.get_selected()
        self.assertEqual(
            window._repeat_units[selected], YEAR,
            'the dropdown is showing %r for a profile that stores years'
            % (options[selected],))

    def test_the_row_says_the_engine_will_not_schedule_it(self):
        window = self._window_with_unit(YEAR)
        subtitle = window.schedule_repeat_row.get_subtitle() or ''
        self.assertTrue(subtitle.strip(),
                        'nothing on screen says this profile takes no '
                        'backups')
        from bitgnome import backend as _backend
        self.assertIn(
            _backend.retention_unit_label(YEAR), subtitle,
            'the warning does not say which unit is stored, which is the '
            'one thing the user cannot see anywhere else')
        self.assertTrue(
            window.schedule_repeat_row.has_css_class('warning'),
            'the row reads like an ordinary setting')

    def test_touching_the_period_does_not_rewrite_the_unit(self):
        """What kept this issue mild: no stored setting is overwritten."""
        from bitgnome.backend import Backend
        window = self._window_with_unit(YEAR)
        window.schedule_period_spin.set_value(4)
        pump(12)
        stored = Backend().cfg.scheduleRepeatedUnit()
        self.assertEqual(int(getattr(stored, 'value', stored)), YEAR,
                         'touching the period overwrote the stored unit')

    def test_choosing_a_supported_unit_stores_it_and_drops_the_warning(self):
        from bitgnome.backend import Backend
        window = self._window_with_unit(YEAR)
        window.schedule_unit_combo.set_selected(
            window._repeat_units.index(20))
        pump(14)
        stored = Backend().cfg.scheduleRepeatedUnit()
        self.assertEqual(int(getattr(stored, 'value', stored)), 20,
                         'picking days did not reach the config')
        self.assertEqual(
            window.schedule_repeat_row.get_subtitle() or '', '',
            'the warning outlived the problem it described')
        self.assertFalse(
            window.schedule_repeat_row.has_css_class('warning'),
            'the row still looks like a warning after being repaired')

    def test_a_supported_unit_is_shown_without_any_warning(self):
        """So the fix is not a warning that everybody sees."""
        window = self._window_with_unit(30)
        self.assertEqual(len(self._options(window)), 4,
                         'an extra entry appeared for a supported unit')
        self.assertEqual(window._repeat_units, [10, 20, 30, 40])
        self.assertEqual(window.schedule_unit_combo.get_selected(), 2)
        self.assertEqual(
            window.schedule_repeat_row.get_subtitle() or '', '',
            'a perfectly normal profile was warned about')
        self.assertFalse(
            window.schedule_repeat_row.has_css_class('warning'))

    def test_every_supported_unit_round_trips(self):
        from bitgnome.backend import Backend
        for unit in SUPPORTED:
            window = self._window_with_unit(unit)
            selected = window.schedule_unit_combo.get_selected()
            self.assertEqual(window._repeat_units[selected], unit,
                             'unit %d was not the one selected' % unit)
            stored = Backend().cfg.scheduleRepeatedUnit()
            self.assertEqual(int(getattr(stored, 'value', stored)), unit,
                             'opening the window changed unit %d' % unit)
            pump(6)


if __name__ == '__main__':
    unittest.main(verbosity=2)
