"""The size limit is the stored one, and a touch does not replace it.

The engine's own reader answers the switch instead of the size it
documents, and `bool` is an `int` in Python, so a profile storing 2000 MiB
reached a Gtk.Adjustment as `True` and drew **1**:

    == un perfil sano: excluir archivos de mas de 2000 MiB ==
        en disco: valor='2000'  activo='true'
        excludeBySize()        -> True
        excludeBySizeEnabled() -> True
        la propiedad buena     -> 2000
    == que dibuja Preferencias ==
        spin: 1   (en disco: 2000)
    == el usuario toca el interruptor (apagar y encender) ==
        tras apagar:  valor '2000' -> '1'

A display bug that writes itself into the configuration: `save_size`
stores whatever the spin shows, so merely turning the feature off - the
action of someone who wants *less* exclusion - pinned the limit at the
most aggressive value available.

It is a 2.0 regression. The vendored 1.5.5 and 1.7.0 sources answer
`profileIntValue(...)`, which is why the reader is still consulted rather
than bypassed, and why the bool check has to come before any `int()`.

The second half is not about this app: the engine formats the same broken
reader into the rsync command, so on an affected engine the switch does
not exclude large files, it stops the backup from running:

    $ rsync -a --max-size=TrueM src/ dst/
    rsync: --max-size=TrueM is invalid
    rsync error: syntax or usage error (code 1)

Which is why the row says so, detected positively the way
supports_gocryptfs() is rather than by version range.

What is pinned here is the distinction, not the wording.
"""
import itertools
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio, Gtk, GLib  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402

CONFIG = '~/.config/backintime/config'
VALUE_KEY = 'profile1.snapshots.exclude.bysize.value'
ENABLED_KEY = 'profile1.snapshots.exclude.bysize.enabled'
SIZE_ROW = 'Excluir archivos mayores de'
# Not 500, which is the stored default, and not 1, which is what a bool
# becomes: so neither coincidence can pass for the stored size.
STORED_SIZE = 2000
UNREADABLE = 'no se pudo leer esta opción'
MANGLED = 'no sabe aplicar un límite'


def pump():
    ctx = GLib.MainContext.default()
    for _ in range(50):
        while ctx.pending():
            ctx.iteration(False)


def _collect(widget, kind, out):
    child = (widget.get_first_child()
             if hasattr(widget, 'get_first_child') else None)
    while child is not None:
        if isinstance(child, kind):
            out.append(child)
        _collect(child, kind, out)
        child = child.get_next_sibling()
    return out


def stored(key):
    """What the config file says, read without the core's conversions."""
    path = Path(os.path.expanduser(CONFIG))
    if not path.exists():
        return None
    m = re.search(rf'^{re.escape(key)}=(.*)$', path.read_text(), re.M)
    return m.group(1) if m else None


def poison(key, value='x'):
    path = Path(os.path.expanduser(CONFIG))
    raw = path.read_text()
    if re.search(rf'^{re.escape(key)}=.*$', raw, re.M):
        raw = re.sub(rf'^{re.escape(key)}=.*$', f'{key}={value}', raw,
                     flags=re.M)
    else:
        raw = raw.rstrip('\n') + f'\n{key}={value}\n'
    path.write_text(raw)


class SizeTestCase(unittest.TestCase):
    """A profile that excludes files bigger than 2000 MiB."""

    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeSize%d' % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.app.backend.cfg.setExcludeBySize(True, STORED_SIZE)
        ui.save(self.app.backend.cfg)

    def fresh_backend(self):
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        return self.app.backend

    def page(self):
        """The exclude page, asked for directly.

        The walk from the window does not hand over the rows of a page
        that is not on screen (#420, #422).
        """
        self.fresh_backend()
        window = PreferencesWindow(self.app)
        pump()
        page = window._exclude_page()
        pump()
        return page

    def row(self):
        for row in _collect(self.page(), Adw.ActionRow, []):
            if (row.get_title() or '') == SIZE_ROW:
                return row
        self.fail('the size row is not on the exclude page')

    @staticmethod
    def controls(row):
        spin = (_collect(row, Gtk.SpinButton, []) or [None])[0]
        switch = (_collect(row, Gtk.Switch, []) or [None])[0]
        return spin, switch

    def engine_mangles(self):
        """Asked of the engine directly, not of the code under test.

        Routing this through Backend.engine_mangles_size_limit() made the
        guard circular: breaking the detection turned these checks into
        skips instead of failures, which is exactly the outcome a guard
        must not be able to produce.
        """
        try:
            return isinstance(self.fresh_backend().cfg.excludeBySize(), bool)
        except Exception:             # noqa: BLE001
            return False

    def require_mangled(self):
        if not self.engine_mangles():
            self.skipTest('this engine answers the size, not the switch')


class TheSizeWeShowTests(SizeTestCase):
    def test_the_screen_shows_the_stored_size(self):
        spin, _switch = self.controls(self.row())
        self.assertEqual(
            STORED_SIZE, spin.get_value_as_int(),
            'the size limit on screen is not the stored one: the config '
            'says %s' % stored(VALUE_KEY))

    def test_it_is_not_the_one_a_bool_becomes(self):
        """The defect in one number.

        True is 1 in a Gtk.Adjustment, and 1 MiB excludes nearly every
        file the user has.
        """
        spin, _switch = self.controls(self.row())
        self.assertNotEqual(
            1, spin.get_value_as_int(),
            'the size limit on screen is 1 MiB, which is what the switch '
            'becomes when it is mistaken for the size')

    def test_the_switch_is_on(self):
        _spin, switch = self.controls(self.row())
        self.assertTrue(switch.get_active(),
                        'the size limit is enabled and the switch is off')


class TheWriteThatReplacedItTests(SizeTestCase):
    """Why a display bug here was not only a display bug.

    `setExcludeBySize` writes the switch and the size together, so a
    control that showed the wrong size stored it the moment either one was
    touched.
    """

    def test_turning_it_off_keeps_the_size(self):
        row = self.row()
        _spin, switch = self.controls(row)
        switch.set_active(False)
        pump()
        self.assertEqual(
            str(STORED_SIZE), stored(VALUE_KEY),
            'turning the size limit off replaced the stored size: the '
            'user asked for less exclusion and got the most aggressive '
            'limit there is')
        self.assertEqual('false', stored(ENABLED_KEY),
                         'turning it off did not turn it off')

    def test_moving_the_spin_still_writes_what_it_shows(self):
        row = self.row()
        spin, _switch = self.controls(row)
        spin.set_value(STORED_SIZE + 50)
        pump()
        self.assertEqual(str(STORED_SIZE + 50), stored(VALUE_KEY),
                         'choosing a size did not store it')


class TheEngineThatCannotApplyItTests(SizeTestCase):
    """The half that this app cannot fix, only report."""

    def test_the_row_says_the_engine_cannot_apply_it(self):
        self.require_mangled()
        row = self.row()
        self.assertIn(
            MANGLED, (row.get_subtitle() or '').lower(),
            'the engine formats --max-size=TrueM and rsync aborts, and '
            'the row offering the switch said nothing: %r'
            % row.get_subtitle())

    def test_it_keeps_saying_it_after_the_user_writes(self):
        """It is about the engine, not about the stored value."""
        self.require_mangled()
        row = self.row()
        spin, _switch = self.controls(row)
        spin.set_value(STORED_SIZE + 50)
        pump()
        self.assertIn(MANGLED, (row.get_subtitle() or '').lower(),
                      'choosing a size cleared a warning that was never '
                      'about the size')

    def test_the_switch_is_still_usable(self):
        """Not a lockout: the user is told, and decides."""
        self.require_mangled()
        _spin, switch = self.controls(self.row())
        self.assertTrue(switch.get_sensitive(),
                        'the switch was disabled instead of explained')


class TheValueWeCouldNotReadTests(SizeTestCase):
    def test_the_row_says_the_size_could_not_be_read(self):
        poison(VALUE_KEY)
        row = self.row()
        self.assertIn(
            UNREADABLE, (row.get_subtitle() or '').lower(),
            'an unreadable size limit was drawn as the default with no '
            'warning: %r' % row.get_subtitle())

    def test_the_row_says_the_switch_could_not_be_read(self):
        poison(ENABLED_KEY)
        row = self.row()
        self.assertIn(
            UNREADABLE, (row.get_subtitle() or '').lower(),
            'an unreadable switch was drawn as off with no warning: %r'
            % row.get_subtitle())

    def test_the_default_it_falls_back_to_is_the_stored_default(self):
        """500, which is the engine's own default, and not 1."""
        poison(VALUE_KEY)
        spin, _switch = self.controls(self.row())
        self.assertEqual(500, spin.get_value_as_int())

    def test_the_warning_goes_away_once_the_user_writes(self):
        """Otherwise the warning becomes the stale claim itself."""
        poison(VALUE_KEY)
        row = self.row()
        self.assertIn(UNREADABLE, (row.get_subtitle() or '').lower(),
                      'the premise of this check does not hold')
        spin, _switch = self.controls(row)
        spin.set_value(1500)
        pump()
        self.assertNotIn(
            UNREADABLE, (row.get_subtitle() or '').lower(),
            'the size on screen is the one the user just chose and the '
            'row still says it could not be read: %r' % row.get_subtitle())

    def test_the_repair_is_still_possible(self):
        """Why this follows #413, #420 and #422 and not #415.

        The size is a single value replaced whole and writing it deletes
        nothing nobody has seen, so the user must still be able to fix an
        unparseable limit by choosing one.
        """
        poison(VALUE_KEY)
        row = self.row()
        spin, _switch = self.controls(row)
        spin.set_value(1500)
        pump()
        self.assertEqual(
            '1500', stored(VALUE_KEY),
            'with the stored size unparseable, choosing one did not write '
            'it, so the app offers no way to repair it')


class TheHonestCasesTests(SizeTestCase):
    def test_a_readable_size_is_not_called_unreadable(self):
        row = self.row()
        self.assertNotIn(
            UNREADABLE, (row.get_subtitle() or '').lower(),
            'a size read perfectly well was reported as unreadable: %r'
            % row.get_subtitle())

    def test_a_readable_switch_is_not_called_unreadable(self):
        poison(ENABLED_KEY, 'false')
        row = self.row()
        self.assertNotIn(UNREADABLE, (row.get_subtitle() or '').lower())

    def test_an_engine_that_answers_the_size_is_not_accused(self):
        """The warning is detection, not a blanket statement."""
        if self.engine_mangles():
            self.skipTest('this engine does mangle the size limit')
        row = self.row()
        self.assertNotIn(MANGLED, (row.get_subtitle() or '').lower())


class ThePremiseTests(SizeTestCase):
    """The facts this file stands on, against the real core."""

    def test_the_engine_reader_does_not_answer_the_size(self):
        """Written to pass on a corrected engine too.

        On 2.0 the reader answers the switch, which is the whole reason
        this file exists. On 1.5.5, 1.7.0 or a fixed 2.0 it answers the
        stored size, and then it must answer it exactly.
        """
        cfg = self.fresh_backend().cfg
        answer = cfg.excludeBySize()
        if isinstance(answer, bool):
            self.assertEqual(
                answer, cfg.excludeBySizeEnabled(),
                'the reader answers a bool that is not even the switch, '
                'so it is not the defect this file is about')
            return
        self.assertEqual(STORED_SIZE, int(answer),
                         'the reader answers neither the switch nor the '
                         'stored size')

    def test_the_konfig_property_answers_the_size(self):
        """The source the backend reads instead."""
        cfg = self.fresh_backend().cfg
        try:
            profile = cfg.get_profile(None)
        except AttributeError:
            self.skipTest('this engine has no konfig profiles')
        self.assertEqual(STORED_SIZE, int(profile.exclude_by_size))

    def test_the_setter_stores_the_size_correctly(self):
        """So the fix is about reading, and writing stays as it is."""
        cfg = self.fresh_backend().cfg
        cfg.setExcludeBySize(True, 1234)
        ui.save(cfg)
        self.assertEqual('1234', stored(VALUE_KEY))

    def test_an_unreadable_size_raises_and_the_write_survives(self):
        """The question that separates this from discarded candidates."""
        poison(VALUE_KEY)
        backend = self.fresh_backend()
        self.assertIsNone(backend.exclude_by_size(),
                          'an unparseable size was read as a number')
        backend.cfg.setExcludeBySize(True, 1800)
        ui.save(backend.cfg)
        self.assertEqual('1800', stored(VALUE_KEY))

    def test_rsync_refuses_the_formatted_bool(self):
        """Why the row warns, measured rather than assumed.

        The engine builds '--max-size=%sM' % excludeBySize(), so on an
        affected engine the backup does not exclude large files, it fails
        to start.
        """
        if shutil.which('rsync') is None:
            self.skipTest('rsync is not installed')
        src = Path(self.home.name) / 'src'
        dst = Path(self.home.name) / 'dst'
        src.mkdir(parents=True, exist_ok=True)
        dst.mkdir(parents=True, exist_ok=True)
        (src / 'f.txt').write_text('hola\n')
        done = subprocess.run(
            ['rsync', '-a', '--max-size=%sM' % True, f'{src}/', f'{dst}/'],
            capture_output=True, text=True)
        self.assertNotEqual(
            0, done.returncode,
            'rsync accepted --max-size=TrueM, so the engine defect is '
            'harmless and the warning on the row is not justified')
        self.assertFalse((dst / 'f.txt').exists(),
                         'the file was copied despite the usage error')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('EXCLUDE_SIZE_TESTS_PASSED')
    else:
        raise SystemExit(1)
