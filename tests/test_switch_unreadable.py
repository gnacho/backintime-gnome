"""A switch whose stored value could not be read is not an "off" switch.

Both helpers that draw one collapsed a failed read to a default and said
nothing, so a profile with the pre-restore backup **on** was drawn as
having it off, and the first touch of the switch wrote that off to disk.

Measured, on «Copia de seguridad antes de restaurar», chosen out of the
eighteen because it is the one with consequences for data:

    == el usuario lo tiene ENCENDIDO ==
        en disco: profile1.snapshots.backup_on_restore.enabled=true
        lo lee: True
    == valor que el motor no sabe leer ==
        en disco: profile1.snapshots.backup_on_restore.enabled=1
        LANZA KeyError: '1'
        setBackupOnRestore() NO lanza -> la escritura sobrevive
    == que dibuja la pagina ==
        interruptor: False
        subtitulo: 'archivo.backup.YYYYMMDD'
        avisa?: False
    == el usuario toca el interruptor ==
        antes: ...enabled=1   despues: ...enabled=false
      *** UN TOQUE DEJO APAGADA LA RED DE SEGURIDAD ***

Reachable because the core parses booleans with a dict lookup:

    def to_bool(value: str) -> bool:
        return {'true': True, 'false': False}[value.lower()]

so anything else raises KeyError, and the config file is plain text with a
manpage of its own.

The decision follows #413 rather than #415, and the difference is which
one a write repairs. A boolean is a single value replaced whole, and
writing it deletes nothing nobody has seen, so the touch still writes and
the repair is still possible from inside the app - there is a check below
that fails if it stops being. What the row must not do is pass the default
off as the user's setting, so it says so instead, on the row itself.

The other half of the same helper is here too: a write that failed was
swallowed whole, leaving a switch on screen in a position the config file
never got.

What is pinned here is the distinction, not the wording.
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
from gi.repository import Adw, Gio, Gtk, GLib  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import isolated_home  # noqa: E402

CONFIG = '~/.config/backintime/config'
KEY = 'profile1.snapshots.backup_on_restore.enabled'
SHEET_KEY = 'profile1.snapshots.use_checksum'
PREFS_ROW = 'Copia de seguridad antes de restaurar'
SHEET_ROW = 'Sumas de comprobación'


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


def prefs_row(root, title):
    for row in _collect(root, Adw.ActionRow, []):
        if (row.get_title() or '') == title:
            return row
    return None


def sheet_row(root, title):
    """The settings sheet builds rows by hand, not as Adw.ActionRow."""
    for box in _collect(root, Gtk.Box, []):
        label = getattr(box, 'title_label', None)
        if label is not None and label.get_label() == title:
            return box
    return None


def subtitle_of(row):
    if isinstance(row, Adw.ActionRow):
        return row.get_subtitle() or ''
    sub = getattr(row, 'subtitle', None)
    return sub.get_label() if sub is not None else ''


def switch_of(row):
    return (_collect(row, Gtk.Switch, []) or [None])[0]


def stored(key):
    """What the config file says, read without the core's to_bool()."""
    path = Path(os.path.expanduser(CONFIG))
    if not path.exists():
        return None
    m = re.search(rf'^{re.escape(key)}=(.*)$', path.read_text(), re.M)
    return m.group(1) if m else None


def break_value(key, value='1'):
    """One stored boolean the core cannot parse.

    `1` rather than nonsense, because it is what someone editing the file
    by hand is most likely to write.
    """
    path = Path(os.path.expanduser(CONFIG))
    raw = path.read_text()
    if not re.search(rf'^{re.escape(key)}=.*$', raw, re.M):
        raw = raw.rstrip('\n') + f'\n{key}=placeholder\n'
    path.write_text(re.sub(rf'^{re.escape(key)}=.*$', f'{key}={value}',
                           raw, flags=re.M))


class SwitchTestCase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeSwitch%d' % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        cfg = self.app.backend.cfg
        # On, so that "off on screen" is demonstrably not the stored value.
        cfg.setBackupOnRestore(True)
        cfg.setUseChecksum(True)
        ui.save(cfg)

    def fresh_backend(self):
        """A backend that has read whatever is on disk right now."""
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        return self.app.backend.cfg

    def options_page(self, broken=True):
        if broken:
            break_value(KEY)
        self.fresh_backend()
        prefs = PreferencesWindow(self.app)
        pump()
        # The page itself: the walk from the window does not hand over the
        # rows of a page that is not on screen.
        return prefs._options_page()

    def sheet(self, broken=True):
        if broken:
            break_value(SHEET_KEY)
        self.fresh_backend()
        sheet = SettingsSheet(self.app)
        self.addCleanup(sheet.destroy)
        pump()
        # A collapsed Gtk.Expander does not hand its child to the walk, so
        # it is opened the way the user opens it (#413).
        for expander in _collect(sheet, Gtk.Expander, []):
            expander.set_expanded(True)
        pump()
        return sheet


class TheValueWeCouldNotReadTests(SwitchTestCase):
    def test_the_row_says_the_value_could_not_be_read(self):
        row = prefs_row(self.options_page(), PREFS_ROW)
        self.assertIsNotNone(row, 'the row is not on the page any more')
        self.assertIn(
            'no se pudo leer', subtitle_of(row).lower(),
            'the row showed a switch position it had not read and said '
            'nothing about it: %r' % subtitle_of(row))

    def test_it_does_not_look_like_an_option_that_is_off(self):
        """The distinction, which is the whole of this issue."""
        broken = subtitle_of(prefs_row(self.options_page(), PREFS_ROW))
        self.app.backend.cfg.setBackupOnRestore(False)
        ui.save(self.app.backend.cfg)
        honest = subtitle_of(prefs_row(self.options_page(broken=False),
                                       PREFS_ROW))
        self.assertNotEqual(
            honest, broken,
            'a value that could not be read and an option that is really '
            'off drew the same row')

    def test_the_sheet_says_it_too(self):
        """Two files and two helpers, exactly like #413."""
        row = sheet_row(self.sheet(), SHEET_ROW)
        self.assertIsNotNone(row, 'the row is not on the sheet any more')
        self.assertIn(
            'no se pudo leer', subtitle_of(row).lower(),
            'the settings sheet kept its own copy of the collapse: %r'
            % subtitle_of(row))


class TheWriteThatFailedTests(SwitchTestCase):
    """The other half of the same helper: `except Exception: pass`."""

    def setUp(self):
        super().setUp()
        self.failures = []

    def page_with_a_failing_setter(self):
        cfg = self.fresh_backend()

        class SetterFails:
            def __init__(self, wrapped):
                self._wrapped = wrapped

            def __getattr__(self, name):
                return getattr(self._wrapped, name)

            def setBackupOnRestore(self, value):
                raise OSError('read-only file system')

        self.app.backend.cfg = SetterFails(cfg)
        prefs = PreferencesWindow(self.app)
        prefs._profile_toast = lambda text: self.failures.append(text)
        pump()
        return prefs._options_page()

    def test_it_is_not_swallowed(self):
        page = self.page_with_a_failing_setter()
        switch = switch_of(prefs_row(page, PREFS_ROW))
        switch.set_active(not switch.get_active())
        pump()
        self.assertTrue(
            self.failures,
            'the write failed and nothing was said, so the switch sits in '
            'a position the config file never got')

    def test_the_switch_does_not_keep_the_position(self):
        page = self.page_with_a_failing_setter()
        switch = switch_of(prefs_row(page, PREFS_ROW))
        was = switch.get_active()
        switch.set_active(not was)
        pump()
        self.assertEqual(
            was, switch.get_active(),
            'the switch stayed where the user put it while the stored '
            'value never changed')


class TheHonestCasesTests(SwitchTestCase):
    """None of this may turn into "stop showing the option"."""

    def test_a_readable_value_is_not_marked(self):
        row = prefs_row(self.options_page(broken=False), PREFS_ROW)
        self.assertNotIn(
            'no se pudo leer', subtitle_of(row).lower(),
            'a value read perfectly well was reported as unreadable: %r'
            % subtitle_of(row))

    def test_a_readable_value_is_not_marked_on_the_sheet_either(self):
        row = sheet_row(self.sheet(broken=False), SHEET_ROW)
        self.assertNotIn(
            'no se pudo leer', subtitle_of(row).lower(),
            'the sheet reported a readable value as unreadable: %r'
            % subtitle_of(row))

    def test_the_switch_still_shows_what_is_stored(self):
        row = prefs_row(self.options_page(broken=False), PREFS_ROW)
        self.assertTrue(
            switch_of(row).get_active(),
            'an option stored as on is drawn off')

    def test_touching_a_readable_switch_still_writes(self):
        row = prefs_row(self.options_page(broken=False), PREFS_ROW)
        switch_of(row).set_active(False)
        pump()
        self.assertEqual(
            'false', (stored(KEY) or '').lower(),
            'turning an option off no longer turns it off')

    def test_turning_it_back_on_writes_too(self):
        """The second half of telling a revert from a real move.

        The handler compares against what the config file has, because a
        flag lowered after set_active() does not catch the nested notify -
        measured, one touch entered the handler 26 times. If that record
        stops being updated after a successful write, going back to the
        original position looks like a revert and is silently dropped.
        """
        row = prefs_row(self.options_page(broken=False), PREFS_ROW)
        switch = switch_of(row)
        switch.set_active(False)
        pump()
        switch.set_active(True)
        pump()
        self.assertEqual(
            'true', (stored(KEY) or '').lower(),
            'turning the option off and on again left the switch on while '
            'the config file kept it off')

    def test_the_repair_is_still_possible(self):
        """Why this follows #413 and not #415.

        A write here replaces a single value whole and deletes nothing
        nobody has seen, so the user must still be able to fix an
        unparseable value by choosing one. If this ever starts refusing,
        the only way out of a bad value is editing the file by hand.
        """
        row = prefs_row(self.options_page(), PREFS_ROW)
        switch_of(row).set_active(True)
        pump()
        self.assertEqual(
            'true', (stored(KEY) or '').lower(),
            'with the stored value unparseable, choosing one did not '
            'write it, so the app offers no way to repair it')


class ThePremiseTests(SwitchTestCase):
    """The facts this file stands on, against the real core."""

    def test_the_core_raises_on_a_value_it_cannot_parse(self):
        break_value(KEY)
        cfg = self.fresh_backend()
        with self.assertRaises(Exception):
            cfg.backupOnRestore()

    def test_the_write_survives_the_failed_read(self):
        """The question that separates this from the discarded candidates.

        If the setter raised for the same reason as the getter, nothing
        would ever reach disk and there would be no defect to fix - which
        is exactly what happened with the exclusion list.
        """
        break_value(KEY)
        cfg = self.fresh_backend()
        cfg.setBackupOnRestore(False)
        ui.save(cfg)
        self.assertEqual(
            'false', (stored(KEY) or '').lower(),
            'the write did not survive the failed read, so the premise of '
            'this file does not hold')

    def test_what_is_drawn_is_not_what_is_stored(self):
        """The defect in one line, before any wording is involved."""
        row = prefs_row(self.options_page(), PREFS_ROW)
        self.assertFalse(
            switch_of(row).get_active(),
            'the default drawn for an unreadable value is no longer off, '
            'so these checks are measuring something else')
        self.assertEqual(
            '1', stored(KEY),
            'the stored value is not the one this file sets up')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SWITCH_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
