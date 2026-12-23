"""An SSH port that could not be read is not port 22.

Three screens read it, and all three collapsed the failed read to
something plausible: the spin in Preferences kept the 22 it was built
with, the field in the settings sheet was left empty, and the encryption
dialog showed 22 **and dropped the private key**, because all five of its
prefill reads share one `try` and the key is written after the port.

Measured:

    == un puerto que el motor no sabe leer ==
        en disco: profile1.snapshots.ssh.port='2222a'
        LANZA ValueError: invalid literal for int() with base 10: '2222a'
        setSshPort() NO lanza -> la escritura sobrevive
    == que dibuja la pagina ==
        spin: 22   subtitulo: ''   avisa?: False
    == el usuario sube el puerto un paso ==
        antes: ...ssh.port='2222a'   despues: ...ssh.port='23'

    == 2) la hoja de ajustes ==
        campo: ''   subtitulo: None   avisa?: False
    == 3) el dialogo de cifrado ==
        puerto: 22
        host: 'servidor.example'  user: 'nacho'  path: '/srv/copias'
        key: ''

Reachable for the same reason as #412, #413, #415 and #420: the getter
converts (`int(val)`) and the setter does not (`str(value)`). What the
measurement also ruled out is worth keeping, because it narrows what
counts as a trigger: `int()` tolerates surrounding whitespace, so a port
stored as `2222 ` reads back as 2222 and raises nothing.

22 is the worst possible default here. It is the commonest port there is,
so it is indistinguishable from a profile that really uses it, and a port
the core cannot parse already breaks scheduled backups - the one screen
that could explain why showed a perfectly normal 22 instead.

The decision follows #413 and #420 rather than #415: a port is a single
value replaced whole, writing it deletes nothing nobody has seen, so the
user can still repair it, and there is a check that fails if refusing
creeps in. What the screens must stop doing is passing 22 off as the
stored port.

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
from bitgnome.encryption import EncryptionSetupDialog  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import isolated_home  # noqa: E402

CONFIG = '~/.config/backintime/config'
KEY = 'profile1.snapshots.ssh.port'
PORT_ROW = 'Puerto'
STORED_PORT = '2222'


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
    """The settings sheet builds its rows by hand, not as Adw.ActionRow."""
    for box in _collect(root, Gtk.Box, []):
        label = getattr(box, 'title_label', None)
        if label is not None and label.get_label() == title:
            return box
    return None


def subtitle_of(row):
    if row is None:
        return ''
    if isinstance(row, Adw.ActionRow):
        return row.get_subtitle() or ''
    sub = getattr(row, 'subtitle', None)
    return sub.get_label() if sub is not None else ''


def spin_of(row):
    return (_collect(row, Gtk.SpinButton, []) or [None])[0]


def entry_of(row):
    return (_collect(row, Gtk.Entry, []) or [None])[0]


def stored():
    """What the config file says, read without the core's int()."""
    path = Path(os.path.expanduser(CONFIG))
    if not path.exists():
        return None
    m = re.search(rf'^{re.escape(KEY)}=(.*)$', path.read_text(), re.M)
    return m.group(1) if m else None


def write_port(value):
    """One stored port, straight into the file the core reads."""
    path = Path(os.path.expanduser(CONFIG))
    raw = path.read_text()
    if not re.search(rf'^{re.escape(KEY)}=.*$', raw, re.M):
        raw = raw.rstrip('\n') + f'\n{KEY}=placeholder\n'
    path.write_text(re.sub(rf'^{re.escape(KEY)}=.*$', f'{KEY}={value}',
                           raw, flags=re.M))


class PortTestCase(unittest.TestCase):
    """An ssh profile with a port that is not 22 and a key on disk."""

    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomePort%d' % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.keyfile = Path(self.home.name) / '.ssh/id_de_prueba'
        self.keyfile.parent.mkdir(parents=True, exist_ok=True)
        self.keyfile.write_text('no es una clave de verdad\n')
        cfg = self.app.backend.cfg
        cfg.setSnapshotsMode('ssh')
        cfg.setSshHost('servidor.example')
        cfg.setSshUser('nacho')
        cfg.setSshSnapshotsPath('/srv/copias')
        # Not 22, so that "22 on screen" is demonstrably not the stored
        # port rather than a coincidence.
        cfg.setSshPort(STORED_PORT)
        cfg.setSshPrivateKeyFile(str(self.keyfile))
        ui.save(cfg)

    def fresh_backend(self):
        """A backend that has read whatever is on disk right now."""
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        return self.app.backend.cfg

    def prefs_window(self, broken=True, port='2222a'):
        if broken:
            write_port(port)
        self.fresh_backend()
        window = PreferencesWindow(self.app)
        pump()
        return window

    def prefs(self, broken=True, port='2222a'):
        """The page itself, not the window.

        The walk from the window does not hand over the rows of a page
        that is not on screen, so asking it for «Puerto» finds nothing at
        all - the same thing the checks for #420 ran into.
        """
        page = self.prefs_window(broken=broken, port=port)._general_page()
        pump()
        return page

    def sheet(self, broken=True):
        if broken:
            write_port('2222a')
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

    def dialog(self, broken=True):
        window = self.prefs_window(broken=broken)
        dialog = EncryptionSetupDialog(window, remote=True,
                                       on_done=lambda *a: None)
        self.addCleanup(dialog.destroy)
        pump()
        return dialog


class ThePortWeCouldNotReadTests(PortTestCase):
    def test_the_row_says_the_port_could_not_be_read(self):
        row = prefs_row(self.prefs(), PORT_ROW)
        self.assertIsNotNone(row, 'the port row is not in Preferences')
        self.assertIn(
            'no se pudo leer', subtitle_of(row).lower(),
            'Preferences showed a port it had not read and said nothing '
            'about it: %r' % subtitle_of(row))

    def test_it_does_not_look_like_a_profile_on_22(self):
        """The distinction, which is the whole of this issue."""
        broken = subtitle_of(prefs_row(self.prefs(), PORT_ROW))
        honest = subtitle_of(prefs_row(self.prefs(port='22'), PORT_ROW))
        self.assertNotEqual(
            honest, broken,
            'a port that could not be read and a profile really on 22 '
            'drew the same row')

    def test_the_sheet_says_it_too(self):
        row = sheet_row(self.sheet(), PORT_ROW)
        self.assertIsNotNone(row, 'the port row is not in the settings sheet')
        self.assertIn(
            'no se pudo leer', subtitle_of(row).lower(),
            'the settings sheet left the field empty and said nothing: %r'
            % subtitle_of(row))

    def test_the_dialog_says_it_too(self):
        """Where #415 happened again: the place to show it comes later.

        The prefill runs at the top of __init__ and error_label is built
        some fifty lines below it, so saying this at the moment of the
        failed read would have said it to a label that does not exist yet.
        """
        dialog = self.dialog()
        self.assertIn(
            'no se pudo leer', dialog.error_label.get_text().lower(),
            'the encryption dialog showed 22 for a port it could not read '
            'and said nothing: %r' % dialog.error_label.get_text())


class TheKeyWeDroppedTests(PortTestCase):
    """Five reads in one `try`, and the port is not the last of them."""

    def test_the_private_key_is_still_filled_in(self):
        dialog = self.dialog()
        self.assertEqual(
            str(self.keyfile), dialog.ssh_entries['key'].get_text(),
            'the unreadable port took the private key with it: the line '
            'that reads it never ran')

    def test_the_fields_before_it_are_still_filled_in(self):
        """So the fix cannot be "stop prefilling"."""
        dialog = self.dialog()
        self.assertEqual('servidor.example',
                         dialog.ssh_entries['host'].get_text())
        self.assertEqual('nacho', dialog.ssh_entries['user'].get_text())
        self.assertEqual('/srv/copias', dialog.ssh_entries['path'].get_text())


class TheHonestCasesTests(PortTestCase):
    """None of this may turn into "stop showing the port"."""

    def test_a_readable_port_is_not_marked(self):
        row = prefs_row(self.prefs(broken=False), PORT_ROW)
        self.assertNotIn(
            'no se pudo leer', subtitle_of(row).lower(),
            'a port read perfectly well was reported as unreadable: %r'
            % subtitle_of(row))

    def test_a_readable_port_is_not_marked_on_the_sheet_either(self):
        row = sheet_row(self.sheet(broken=False), PORT_ROW)
        self.assertNotIn(
            'no se pudo leer', subtitle_of(row).lower(),
            'the sheet reported a readable port as unreadable: %r'
            % subtitle_of(row))

    def test_the_dialog_stays_quiet_about_a_readable_port(self):
        dialog = self.dialog(broken=False)
        self.assertNotIn('no se pudo leer',
                         dialog.error_label.get_text().lower())

    def test_the_spin_still_shows_the_stored_port(self):
        row = prefs_row(self.prefs(broken=False), PORT_ROW)
        self.assertEqual(
            int(STORED_PORT), spin_of(row).get_value_as_int(),
            'Preferences no longer shows the stored port')

    def test_the_sheet_still_shows_the_stored_port(self):
        row = sheet_row(self.sheet(broken=False), PORT_ROW)
        self.assertEqual(STORED_PORT, entry_of(row).get_text(),
                         'the sheet no longer shows the stored port')

    def test_the_dialog_still_shows_the_stored_port(self):
        dialog = self.dialog(broken=False)
        self.assertEqual(int(STORED_PORT),
                         dialog.ssh_port.get_value_as_int(),
                         'the encryption dialog no longer prefills the port')

    def test_the_warning_goes_away_once_the_user_chooses(self):
        """Otherwise the warning becomes the stale claim itself."""
        row = prefs_row(self.prefs(), PORT_ROW)
        self.assertIn('no se pudo leer', subtitle_of(row).lower(),
                      'the premise of this check does not hold')
        spin_of(row).set_value(2244)
        pump()
        self.assertNotIn(
            'no se pudo leer', subtitle_of(row).lower(),
            'the port on screen is the one the user just chose and the row '
            'still says it could not be read: %r' % subtitle_of(row))

    def test_the_repair_is_still_possible(self):
        """Why this follows #413 and #420 and not #415.

        A write here replaces a single value whole and deletes nothing
        nobody has seen, so the user must still be able to fix an
        unparseable port by choosing one. If this ever starts refusing,
        the only way out is editing the file by hand - on a profile whose
        scheduled backups are already failing.
        """
        row = prefs_row(self.prefs(), PORT_ROW)
        spin_of(row).set_value(2244)
        pump()
        self.assertEqual(
            '2244', stored(),
            'with the stored port unparseable, choosing one did not write '
            'it, so the app offers no way to repair it')


class ThePremiseTests(PortTestCase):
    """The facts this file stands on, against the real core."""

    def test_the_core_raises_on_a_port_it_cannot_parse(self):
        write_port('2222a')
        cfg = self.fresh_backend()
        with self.assertRaises(Exception):
            cfg.sshPort()

    def test_the_write_survives_the_failed_read(self):
        """The question that separates this from the discarded candidates."""
        write_port('2222a')
        cfg = self.fresh_backend()
        cfg.setSshPort('2200')
        ui.save(cfg)
        self.assertEqual(
            '2200', stored(),
            'the write did not survive the failed read, so the premise of '
            'this file does not hold')

    def test_surrounding_whitespace_is_not_a_trigger(self):
        """What the measurement ruled out, kept so it is not re-guessed.

        `int()` strips whitespace, so a port stored as `2222 ` reads back
        as 2222 and nothing here applies to it.
        """
        write_port('2222 ')
        cfg = self.fresh_backend()
        self.assertEqual(2222, int(cfg.sshPort()))

    def test_what_is_drawn_is_not_what_is_stored(self):
        """The defect in one line, before any wording is involved."""
        row = prefs_row(self.prefs(), PORT_ROW)
        self.assertEqual(
            22, spin_of(row).get_value_as_int(),
            'the value drawn for an unreadable port is no longer 22, so '
            'these checks are measuring something else')
        self.assertEqual(
            '2222a', stored(),
            'the stored port is not the one this file sets up')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PORT_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
