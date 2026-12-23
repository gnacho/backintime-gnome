"""A scheduled time nobody could read was drawn as midnight (#439).

`konfig.schedule_time` is `int(self['schedule.time'])` (`konfig.py:685`),
so any value that is not a number raises - the 23rd surface of #342 and
the same shape as #430 and #434. `schedule_hour_minute()` catches it and
answers None, which is right, and then the preferences row did::

    when = self.backend.schedule_hour_minute()
    hour, minute = when if when else (0, 0)

00:00 is a perfectly ordinary time, which is the whole of it. Measured,
one process per value, own HOME, a daily schedule really set to 23:30::

    scheduleTime()        -> lanza ValueError: invalid literal for int(): 'x'
    schedule_hour_minute  -> None
    Preferencias dibuja   -> 00:00
    en disco tras abrir   -> 'x'            (opening writes nothing: good)
    en disco tras tocar el minuto -> '45'   (now it really is 00:45)

Opening the page does not write the fallback, which rules out the worst
case - same as #434, and for the same reason: the spin buttons take their
value from the `Adjustment` in the constructor, before `connect`. What was
wrong was the silence: the row claimed midnight, and the first touch of
the minute spinner turned that claim into the stored value.

The comment that was already next to those lines is about this very
fallback, from #301:

    Falling back to 00:00 here meant that on Debian opening this page
    showed midnight for a schedule set to any other time, and saving
    wrote midnight back: the setting was lost by looking at it.

#301 fixed *where the value is read from*. The fallback stayed for when
the read fails, and nothing marked the row.

This one was a hole rather than a decision because the block it lives in
already had the pattern. Five sibling values in the same window catch
their failure and mark their row - `mode`, `weekday`, `day`, `period`,
`unit` - with `_schedule_marked` drawing the note and `_repaired()`
clearing it. `'time'` was the only one of the six that was missing, and
the comment by the weekday fallback says what is wrong with staying
silent: "7 is Sunday and 1 is the first of the month, so an unreadable
schedule used to be drawn as a perfectly ordinary one".

What is pinned here is the distinction between a time that cannot be read
and a schedule really set to midnight, not the wording of the note.
"""
import itertools
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402

from helpers import isolated_home, pump  # noqa: E402

CONFIG = '~/.config/backintime/config'
TIME = 'profile1.schedule.time'
UNREADABLE = 'no se pudo leer esta opción'
# Not midnight, and not the fallback: the point of the whole file is that
# those two used to be the same thing on screen.
STORED = 2330


def stored():
    path = Path(os.path.expanduser(CONFIG))
    if not path.exists():
        return None
    found = re.search(rf'^{re.escape(TIME)}=(.*)$', path.read_text(), re.M)
    return found.group(1) if found else None


def poison(value='x'):
    path = Path(os.path.expanduser(CONFIG))
    raw = path.read_text()
    if re.search(rf'^{re.escape(TIME)}=.*$', raw, re.M):
        raw = re.sub(rf'^{re.escape(TIME)}=.*$', f'{TIME}={value}', raw,
                     flags=re.M)
    else:
        raw = raw.rstrip('\n') + f'\n{TIME}={value}\n'
    path.write_text(raw)


class ScheduleTimeTestCase(unittest.TestCase):
    """A profile scheduled daily at 23:30."""

    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeSchedTime%d'
                            % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        cfg = self.app.backend.cfg
        # 20 is daily, which is what puts the time row on screen.
        cfg.setScheduleMode(20)
        cfg.setScheduleTime(STORED)
        ui.save(cfg)
        self.assertEqual(str(STORED), stored(),
                         'the premise starts with a real time on disk')

    def prefs(self, broken=None):
        if broken is not None:
            poison(broken)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        window = PreferencesWindow(self.app)
        self.addCleanup(ui.dismiss, window)
        pump()
        return window

    def note(self, window):
        return (window.schedule_time_row.get_subtitle() or '').lower()

    def shown(self, window):
        return (window.schedule_hour_spin.get_value_as_int(),
                window.schedule_minute_spin.get_value_as_int())


class ThePremiseTests(ScheduleTimeTestCase):
    """Measured against the real core, not against a mock of it."""

    def test_the_read_raises_and_the_write_survives(self):
        """The question that separates a real defect from a theory.

        If the failed read also broke the write there would be nothing to
        warn about here: the setting would be gone either way.
        """
        for value in ('x', ''):
            with self.subTest(stored=value):
                poison(value)
                backend = Backend()
                if backend.cfg is None:
                    self.skipTest('the core did not load the poisoned file')
                with self.assertRaises(ValueError):
                    backend.cfg.scheduleTime()
                self.assertIsNone(backend.schedule_hour_minute(),
                                  'the backend is expected to swallow it')
                backend.cfg.setScheduleTime(145)
                ui.save(backend.cfg)
                self.assertEqual('145', stored(),
                                 'the write has to survive the failed read, '
                                 'or there is no setting left to protect')

    def test_what_is_drawn_is_an_ordinary_time(self):
        """The defect in one line: both screens said the same thing."""
        broken = self.shown(self.prefs('x'))
        self.setUp()
        self.app.backend.cfg.setScheduleTime(0)
        ui.save(self.app.backend.cfg)
        real_midnight = self.shown(self.prefs())
        self.assertEqual(real_midnight, broken,
                         'if these ever differ the fallback changed and '
                         'this file is measuring the wrong thing')


class TheRowTests(ScheduleTimeTestCase):
    def test_the_row_says_it(self):
        window = self.prefs('x')
        self.assertIn(UNREADABLE, self.note(window), self.note(window))

    def test_an_empty_value_says_it_too(self):
        window = self.prefs('')
        self.assertIn(UNREADABLE, self.note(window), self.note(window))

    def test_the_row_is_marked(self):
        """The note is not the only thing: the row is painted as well."""
        window = self.prefs('x')
        self.assertTrue(window.schedule_time_row.has_css_class('warning'))

    def test_opening_the_page_writes_nothing(self):
        """The worst case, ruled out: looking must not store the fallback.

        Kept as a test and not just as a note, because it is one `connect`
        away from being true again (#301, #434).
        """
        self.prefs('x')
        self.assertEqual('x', stored(),
                         'opening preferences overwrote the unreadable time '
                         'with the fallback it was showing')


class TheHonestCasesTests(ScheduleTimeTestCase):
    """None of this may put a warning on a schedule that is fine."""

    def test_a_readable_time_is_not_marked(self):
        window = self.prefs()
        self.assertEqual('', self.note(window))
        self.assertFalse(window.schedule_time_row.has_css_class('warning'))

    def test_a_readable_time_is_what_is_shown(self):
        self.assertEqual((23, 30), self.shown(self.prefs()))

    def test_a_schedule_really_set_to_midnight_is_not_marked(self):
        """The distinction this whole file exists for.

        `schedule_hour_minute()` answers `(0, 0)` here and None when it
        could not read. Writing the guard as `if not when:` would be the
        same thing today and was measured as such - a two-item tuple is
        truthy, so a real midnight never reaches it - which is why the
        gate for this test puts the two states back together explicitly
        instead.
        """
        self.app.backend.cfg.setScheduleTime(0)
        ui.save(self.app.backend.cfg)
        window = self.prefs()
        self.assertEqual((0, 0), self.shown(window))
        self.assertEqual('', self.note(window),
                         'a schedule really set to midnight was reported as '
                         'unreadable')


class TheRepairTests(ScheduleTimeTestCase):
    def test_the_time_can_still_be_chosen(self):
        window = self.prefs('x')
        window.schedule_hour_spin.set_value(7)
        window.schedule_minute_spin.set_value(45)
        pump()
        self.assertEqual('745', stored())

    def test_the_warning_goes_away_once_the_time_is_chosen(self):
        window = self.prefs('x')
        self.assertIn(UNREADABLE, self.note(window))
        window.schedule_minute_spin.set_value(45)
        pump()
        self.assertEqual('', self.note(window),
                         'what is stored is now what is on screen, so the '
                         'note is no longer true')
        self.assertFalse(window.schedule_time_row.has_css_class('warning'))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SCHEDULE_TIME_TESTS_PASSED')
    else:
        raise SystemExit(1)
