"""A schedule that cannot be read is drawn as «Manual».

`ScheduleMode(int(self['schedule.mode']))` fails two ways - `int()` on
anything that is not a number, and the enum on a number it does not know -
and `schedule_mode_name()` answered '' for both, which is also what it
answers for a mode no engine here names (#303). Measured, one process per
value, because of the thing the premise checks below have to work around:

    == x ==
        scheduleMode() lanza ValueError: invalid literal for int(): 'x'
        schedule_mode_name -> ''
        portada            -> 'sin programación'
        cron_status  -> mode='' needs_cron=True problem=None
        tras escribir 25 -> '25'
    == 99 ==
        scheduleMode() lanza ValueError: 99 is not a valid ScheduleMode
        portada            -> 'sin programación'
    == «» (vacio) ==
        portada            -> 'sin programación'

and in Preferences, with a schedule really written and then made unreadable:

    == SANO: en disco ANTES: '25' ==
        COMBO «Programar instantáneas» -> [12] 'Repetidamente (anacron)'
    == x: en disco ANTES: 'x' ==
        COMBO «Programar instantáneas» -> [0] 'Manual' warning=False
        en disco DESPUES de construir la pagina: 'x'

So the row that says what this profile does showed the first entry in the
list, the way the repeat period drew **1** in #426. The write survives the
failed read, which is the question that separated the real defects from the
theory in #412, #413, #415, #420, #422, #425, #426 and #430.

## Why the broken value is not written to disk here

Because one profile with an unreadable mode poisons the whole process, and
a harness that poisons the file would measure that instead. Measured::

    Backend #1 (limpio):          cfg OK   error=None
    Backend #2 (tras envenenar):  cfg OK   error="invalid literal … 'x'"
    Backend #4 (valor sano):      cfg=None error="invalid literal … 'x'"

`_load_config()` goes through `cli.get_config_and_select_profile`, which
"fixes enum values" and raises on this one, so the second backend is left
half loaded and every later backend in the process is dead - with the stale
message, even after the file is clean again and even after the `Konfig`
singleton instance is removed. A fresh `HOME` per test does not help: what
is stale lives in the engine's modules, not in `HOME`. That is why the first
version of this file reported 24 skips of "the Back In Time core is not
available", which was not true and said nothing about the schedule.

So the UI checks make the getter fail exactly the way the stored values make
it fail, which is all the UI ever sees of it, and `ThePremiseTests` writes
the real values to a real config - one subprocess per value, which is the
only honest way to ask the question twice in a row.
"""
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome.settings_sheet import (MODE_LABELS, SettingsSheet,  # noqa: E402
                                     cron_status_text)
from bitgnome.window import MainWindow, next_copy_text  # noqa: E402

from helpers import TestApp, isolated_home, pump, widget_texts  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CONFIG = '~/.config/backintime/config'
KEY = 'profile1.schedule.mode'
NOTE = 'no se pudo leer'
#: What the row drew for an unreadable mode, which is also the mode a user
#: who wants no automatic copies has to be able to choose.
MANUAL = MODE_LABELS['DISABLED']

#: What the engine really raises for each way the stored value can fail to
#: become a mode, copied from the measurement above. `ThePremiseTests` is
#: what keeps these honest.
BROKEN = {
    'x': ValueError("invalid literal for int() with base 10: 'x'"),
    '99': ValueError('99 is not a valid ScheduleMode'),
    '': ValueError("invalid literal for int() with base 10: ''"),
}

#: Run in its own interpreter, with its own HOME, once per broken value:
#: writes a real schedule, breaks it in the file, and reports what the
#: engine does with it. Printed as one line so a failure says what it saw.
PREMISE = '''
import os, re, sys
sys.path.insert(0, %(root)r)
from bitgnome import ui
from bitgnome.backend import Backend

path = os.path.expanduser(%(config)r)
key = %(key)r
wanted = sys.argv[1]

backend = Backend()
if backend.cfg is None:
    print('SKIP core unavailable: %%r' %% (backend.error,))
    raise SystemExit(0)
backend.cfg.setScheduleMode(25)
ui.save(backend.cfg)
raw = open(path).read()
if re.search('^' + re.escape(key) + '=.*$', raw, re.M):
    raw = re.sub('^' + re.escape(key) + '=.*$', key + '=' + wanted, raw,
                 flags=re.M)
else:
    raw = raw.rstrip('\\n') + '\\n' + key + '=' + wanted + '\\n'
open(path, 'w').write(raw)

backend = Backend()
if backend.cfg is None:
    print('SKIP half loaded: %%r' %% (backend.error,))
    raise SystemExit(0)
try:
    backend.cfg.scheduleMode()
    print('READ ok')
except Exception as exc:
    print('READ raises %%s: %%s' %% (type(exc).__name__, exc))
print('UNREADABLE %%r' %% (backend.schedule_unreadable(),))
print('NAME %%r' %% (backend.schedule_mode_name(),))
backend.cfg.setScheduleMode(25)
ui.save(backend.cfg)
found = re.search('^' + re.escape(key) + '=(.*)$', open(path).read(), re.M)
print('AFTER WRITE %%r' %% (found.group(1) if found else None,))
'''


def stored():
    path = Path(os.path.expanduser(CONFIG))
    if not path.exists():
        return None
    found = re.search(rf'^{re.escape(KEY)}=(.*)$', path.read_text(), re.M)
    return found.group(1) if found else None


def descendants(widget, out):
    child = (widget.get_first_child()
             if hasattr(widget, 'get_first_child') else None)
    while child is not None:
        out.append(child)
        descendants(child, out)
        child = child.get_next_sibling()


class ScheduleModeTestCase(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        backend = Backend()
        if backend.cfg is None or backend.error:
            self.skipTest('core unavailable: %r' % (backend.error,))
        # A real schedule, so that every claim below is about a profile
        # that genuinely has one.
        backend.cfg.setScheduleMode(25)                 # REPEATEDLY
        ui.save(backend.cfg)
        self.assertEqual('25', stored(),
                         'the schedule this file breaks was never written')
        self.app = TestApp()
        if self.app.backend.cfg is None or self.app.backend.error:
            self.skipTest('core unavailable: %r' % (self.app.backend.error,))

    def break_mode(self, value='x'):
        """Make the getter fail the way the stored value makes it fail."""
        problem = BROKEN[value]

        def raises():
            raise problem

        self.app.backend.cfg.scheduleMode = raises
        return self.app.backend

    def front_page_text(self, value=None):
        backend = self.break_mode(value) if value is not None \
            else self.app.backend
        return next_copy_text(backend.schedule_mode_name(),
                              unreadable=backend.schedule_unreadable())

    def combo(self, value=None, save=False):
        """The «Programar instantáneas» row of the preferences page.

        ``save`` left off by default so that building the page cannot write
        anything; the checks about what choosing does turn it on, because
        with it off the write they are about never reaches the file.
        """
        if value is not None:
            self.break_mode(value)
        window = PreferencesWindow(self.app)
        # `ui.dismiss` and not `destroy`: _BASE is Adw.PreferencesDialog
        # where the toolkit has one, and a dialog has no `destroy`.
        self.addCleanup(ui.dismiss, window)
        if not save:
            window._save = lambda *a, **kw: True
        self.window = window
        found = []
        descendants(window._general_page(), found)
        pump()
        for row in found:
            if isinstance(row, Adw.ComboRow) \
                    and 'programar' in (row.get_title() or '').lower():
                return row
        self.fail('the schedule row is not on the general page any more')

    def frequency_row(self, value=None, save=False):
        """The «Frecuencia» row of the settings sheet."""
        if value is not None:
            self.break_mode(value)
        sheet = SettingsSheet(self.app)
        self.addCleanup(sheet.destroy)
        if not save:
            sheet._save = lambda *a, **kw: True
        found = []
        descendants(sheet.body, found)
        pump()
        for row in found:
            if any('frecuencia' in text.lower()
                   for text in widget_texts(row)):
                return row
        self.fail('the frequency row is not on the sheet any more')


class TheFrontPageTests(ScheduleModeTestCase):
    def test_it_does_not_claim_there_is_no_schedule(self):
        for value in BROKEN:
            with self.subTest(stored=value):
                said = self.front_page_text(value)
                self.assertNotIn(
                    'sin programación', said.lower(),
                    'a profile whose schedule could not be read was reported '
                    'as having none: %r' % said)

    def test_it_says_the_schedule_could_not_be_read(self):
        said = self.front_page_text('x')
        self.assertIn(NOTE, said.lower(), said)

    def test_a_profile_with_no_schedule_still_says_so(self):
        """None of this may turn into "unreadable" for everybody."""
        self.app.backend.cfg.setScheduleMode(0)         # DISABLED
        ui.save(self.app.backend.cfg)
        said = self.front_page_text()
        self.assertIn('sin copias automáticas', said.lower(), said)

    def test_a_real_schedule_is_untouched(self):
        said = self.front_page_text()
        self.assertNotIn(NOTE, said.lower(), said)
        self.assertNotIn('sin programación', said.lower(), said)

    def test_a_mode_this_engine_cannot_name_still_says_no_schedule(self):
        """The '' of #303 is a different state and keeps its sentence."""
        self.assertEqual('sin programación', next_copy_text(''))

    def test_the_card_itself_asks(self):
        """Through the window's own method, not around it.

        A gate caught this missing: every check above called
        `next_copy_text` directly, so none of them would have noticed
        `_next_copy_text` not passing the argument along - which is the one
        line that puts any of this on screen. Built with `__new__` because
        the method reads nothing but `self.backend`, and a whole MainWindow
        would drag the rest of the app in to measure one sentence.
        """
        window = MainWindow.__new__(MainWindow)
        window.backend = self.break_mode('x')
        said = MainWindow._next_copy_text(window)
        self.assertIn(NOTE, said.lower(), said)


class ThePreferencesRowTests(ScheduleModeTestCase):
    def test_it_is_not_drawn_as_the_first_entry_without_saying_so(self):
        row = self.combo('x')
        model = row.get_model()
        self.assertTrue(
            row.has_css_class('warning'),
            'the row drew %r for a profile whose mode could not be read, '
            'with nothing on it to say so'
            % (model.get_string(row.get_selected()) if model else '?'))

    def test_the_warning_says_what_happened(self):
        row = self.combo('x')
        self.assertIn(NOTE, (row.get_subtitle() or '').lower(),
                      row.get_subtitle())

    def test_it_keeps_the_subtitle_the_row_already_had(self):
        base = self.combo().get_subtitle()
        self.assertIn(base, self.combo('x').get_subtitle(),
                      'the warning replaced what the row says it does')

    def test_a_readable_mode_carries_no_warning(self):
        row = self.combo()
        self.assertFalse(row.has_css_class('warning'))
        self.assertNotIn(NOTE, (row.get_subtitle() or '').lower())

    def test_it_does_not_draw_a_mode_it_could_not_read(self):
        """Index 0 is «Manual», and saying «Manual» is saying something."""
        row = self.combo('x')
        shown = row.get_model().get_string(row.get_selected())
        self.assertIn(NOTE, shown.lower(),
                      'the row drew %r for a mode nobody could read' % shown)

    def test_choosing_a_mode_clears_the_warning(self):
        row = self.combo('x')
        row.set_selected(1)
        pump()
        self.assertFalse(
            row.has_css_class('warning'),
            'what is on screen is the stored value now, so the warning is '
            'the stale claim this time')
        self.assertNotIn(NOTE, (row.get_subtitle() or '').lower())

    def test_the_entry_that_said_so_goes_away_once_it_is_not_true(self):
        row = self.combo('x')
        row.set_selected(1)
        pump()
        labels = [row.get_model().get_string(i)
                  for i in range(row.get_model().get_n_items())]
        self.assertFalse(
            [label for label in labels if NOTE in label.lower()],
            'the entry is still selectable, and selecting it would show '
            'something while writing nothing: %r' % labels)
        self.assertEqual(
            len(self.window._schedule_mode_list), len(labels),
            'the list of labels and the list of modes behind it disagree')

    def test_the_mode_is_one_of_the_values_that_can_be_reported(self):
        """Per value and not per row, the rule #426 arrived at."""
        self.combo('x')
        marked = {key for _row, keys, _base in self.window._schedule_marked
                  for key in keys}
        self.assertIn('mode', marked)

    def test_repairing_the_mode_leaves_the_other_warnings_alone(self):
        self.combo('x')
        self.window._schedule_unreadable['weekday'] = True
        self.window._repaired('mode')
        self.assertTrue(
            self.window.schedule_weekday_row.has_css_class('warning'),
            'repairing the mode cleared a warning about the weekday')


class TheSettingsSheetTests(ScheduleModeTestCase):
    def test_the_frequency_row_says_it_could_not_be_read(self):
        texts = ' '.join(widget_texts(self.frequency_row('x'))).lower()
        self.assertIn(NOTE, texts, texts)

    def test_a_readable_mode_carries_no_warning(self):
        texts = ' '.join(widget_texts(self.frequency_row())).lower()
        self.assertNotIn(NOTE, texts, texts)


class TheCronStatusLineTests(ScheduleModeTestCase):
    """The line under «Estado», where the contradiction showed."""

    def test_it_does_not_say_the_profile_does_not_depend_on_cron(self):
        said = cron_status_text(self.break_mode('x').cron_status(), None)
        self.assertNotIn('no depende de cron', said.lower(), said)
        self.assertIn(NOTE, said.lower(), said)

    def test_a_profile_that_really_does_not_need_cron_still_says_so(self):
        self.app.backend.cfg.setScheduleMode(0)         # DISABLED
        ui.save(self.app.backend.cfg)
        said = cron_status_text(self.app.backend.cron_status(), None)
        self.assertIn('no depende de cron', said.lower(), said)

    def test_a_working_schedule_still_reports_the_service(self):
        said = cron_status_text(self.app.backend.cron_status(), None)
        self.assertNotIn(NOTE, said.lower(), said)
        self.assertNotIn('no depende de cron', said.lower(), said)

    def test_a_failed_check_still_says_so(self):
        said = cron_status_text({}, RuntimeError('boom'))
        self.assertIn('no se pudo comprobar', said.lower(), said)


class TheBackendStopsGuessingTests(ScheduleModeTestCase):
    def test_it_does_not_claim_to_know_whether_cron_is_needed(self):
        for value in BROKEN:
            with self.subTest(stored=value):
                status = self.break_mode(value).cron_status()
                self.assertIsNone(
                    status.get('needs_cron'),
                    'the front page says there is no schedule while this '
                    'says the profile needs cron: %r' % status)

    def test_it_does_not_accuse_cron_for_a_mode_it_could_not_read(self):
        """`problem='binary'` would raise «No hay cron instalado: las copias
        automáticas no se ejecutarán» about a profile nobody could read."""
        status = self.break_mode('x').cron_status()
        self.assertEqual('mode', status.get('problem'), status)

    def test_a_readable_mode_still_answers(self):
        self.assertIs(True, self.app.backend.cron_status().get('needs_cron'))

    def test_a_disabled_profile_still_answers(self):
        self.app.backend.cfg.setScheduleMode(0)
        ui.save(self.app.backend.cfg)
        self.assertIs(False, self.app.backend.cron_status().get('needs_cron'))


class WhatItDoesNotDoTests(ScheduleModeTestCase):
    """Measured rather than assumed, and pinned so it is not guessed again."""

    def test_opening_preferences_does_not_write_the_fallback(self):
        """`on_sched` is connected to `notify::selected`, so a page that
        falls back to entry 0 could disarm a schedule by being looked at.

        `save=True`, which is the whole check: with the write stubbed out
        this asserted that a page which cannot write anything wrote
        nothing. A gate that made the row fall back to a different entry
        left it passing.
        """
        self.combo('x', save=True)
        self.assertEqual('25', stored(),
                         'building the page wrote the mode it fell back to')

    def test_opening_the_sheet_does_not_write_the_fallback(self):
        """A pin on something measured, with no one line behind it.

        The sheet is kept from writing three separate ways, none of them
        added here: `ui.segmented` starts `state` on the value it is about
        to select, so the selection it makes while being built is not a
        change; that selection passes `notify=False` anyway; and
        `_on_schedule_changed` returns early for `'__none__'`, which is
        what an unreadable mode selects. Breaking any one of the three is
        measured changing nothing, so this has no gate - unlike the
        preferences half, where the order of two lines is the whole guard.
        """
        self.frequency_row('x', save=True)
        self.assertEqual('25', stored(),
                         'building the sheet wrote a mode of its own')

    def test_choosing_the_mode_that_was_drawn_before_does_write_it(self):
        """The other half, and the reason for the extra entry.

        «Manual» is what the row used to draw for an unreadable mode, so it
        is the one choice the user could not make: picking the value already
        on screen is not a change and emits nothing.
        """
        row = self.combo('x', save=True)
        manual = [i for i in range(row.get_model().get_n_items())
                  if row.get_model().get_string(i) == MANUAL]
        self.assertTrue(manual, 'there is no «Manual» entry any more')
        row.set_selected(manual[0])
        pump()
        self.assertEqual('0', stored(), 'choosing «Manual» wrote nothing')

    def test_choosing_a_mode_writes_that_one_and_only_that_one(self):
        """Rebuilding the model re-emits notify::selected, so the handler
        sees its own echo; writing «Manual» on the way past would turn a
        schedule off while repairing it."""
        row = self.combo('x', save=True)
        written = []
        real = self.app.backend.cfg.setScheduleMode
        self.app.backend.cfg.setScheduleMode = lambda mode: (
            written.append(mode), real(mode))[1]
        row.set_selected(2)
        pump()
        self.assertEqual(1, len(written),
                         'one choice wrote %d times: %r'
                         % (len(written), written))


class ThePremiseTests(unittest.TestCase):
    """The stored values really do break the read, in a real config.

    One subprocess per value: the second backend of any process that has
    loaded an unreadable mode is already broken, so asking twice in one
    process measures the engine's module state and not the schedule.
    """

    def run_for(self, value):
        home = isolated_home(self)
        env = dict(os.environ)
        env['HOME'] = home.name
        env['XDG_CONFIG_HOME'] = os.path.join(home.name, '.config')
        env['BACKINTIME_GNOME_LANG'] = 'es'
        program = PREMISE % {'root': str(ROOT), 'config': CONFIG, 'key': KEY}
        done = subprocess.run([sys.executable, '-c', program, value],
                              capture_output=True, text=True, env=env,
                              timeout=180)
        lines = [line for line in done.stdout.splitlines()
                 if line.startswith(('READ', 'UNREADABLE', 'NAME',
                                     'AFTER WRITE', 'SKIP'))]
        if any(line.startswith('SKIP') for line in lines):
            self.skipTest(lines[0])
        self.assertTrue(lines, 'the subprocess said nothing: %r'
                               % done.stderr[-400:])
        return dict(zip(('read', 'unreadable', 'name', 'after'), lines))

    def test_every_broken_value_really_breaks_the_read(self):
        for value in BROKEN:
            with self.subTest(stored=value):
                said = self.run_for(value)
                self.assertIn('raises ValueError', said['read'], said)
                self.assertEqual('UNREADABLE True', said['unreadable'], said)
                self.assertEqual("NAME ''", said['name'], said)

    def test_the_write_survives_the_failed_read(self):
        for value in BROKEN:
            with self.subTest(stored=value):
                said = self.run_for(value)
                self.assertEqual("AFTER WRITE '25'", said['after'], said)


class TheOtherEmptyNameTests(unittest.TestCase):
    """A mode this engine has no word for is not an unreadable one."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None or self.backend.error:
            self.skipTest('core unavailable: %r' % (self.backend.error,))

    def test_an_unnamed_mode_is_not_an_unreadable_one(self):
        """Asked by making the name empty, not by hoping for an old engine.

        A mode nobody can name only happens on engines that have no names
        for them, 1.5.5 among them, and this one has names for all of its.
        Asserting on `schedule_mode_name(999) == ''` alone was unfalsifiable
        here: a gate that answered «unreadable» for every unnamed mode left
        it passing. So the name is emptied and the question asked again.
        """
        self.assertEqual('', self.backend.schedule_mode_name(999))
        self.backend.schedule_mode_name = lambda mode=None: ''
        self.assertFalse(
            self.backend.schedule_unreadable(),
            'a mode with no name on this engine is reported as one that '
            'could not be read, which is what #303 is about')

    def test_a_readable_mode_is_not_reported_as_unreadable(self):
        self.backend.cfg.setScheduleMode(25)
        ui.save(self.backend.cfg)
        self.assertFalse(self.backend.schedule_unreadable())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SCHEDULE_MODE_TESTS_PASSED')
    else:
        raise SystemExit(1)
