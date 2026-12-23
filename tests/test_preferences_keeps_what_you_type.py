"""What you type in Preferences is what gets saved.

Five fields kept the text on screen and never wrote it unless Enter was
pressed, with nothing said and nothing shown. Measured on an isolated home,
with 'viejo.example' stored:

    --- tecleado "nuevo.example" sin pulsar Enter
    en pantalla:       'nuevo.example'
    en configuracion:  'viejo.example'
    --- cerrada la ventana
    en configuracion:  'viejo.example'
    releido de disco:  'viejo.example'
    --- y con Enter (señal apply):
    en configuracion:  'con-enter.example'

Worse than a plain loss: _check_ssh() reads the values *off the screen* on
purpose, so the connection test reported a green result for the new server
while every copy kept running against the old one (#491).

Two things were missing and they answer different halves of it: the write on
focus-out, which the settings sheet has done since its own version of this
bug (settings_sheet.py:680), and the apply button, which the same file turns
on for the custom schedule row and not for these.

'leave' was measured before being trusted, because a test asserting on
focus-out would otherwise pass on a signal that never arrives:

    tras grab_focus:            ['enter-host']
    al pasar a otra fila:       ['leave-host']
    al cerrar la ventana:       ['leave-host']
    al dar foco al boton Cambiar: ['leave-path']

That last one is why the destination entry is not simply wired to its Enter
handler: that one answers with a dialog for an empty field and for an
encrypted profile, so a blur would pop windows nobody asked for, over a
window on its way out. An empty field is not an intention that can be saved,
so on blur it is put back in silence and the complaint stays on Enter.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402
gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk  # noqa: E402

from bitgnome import ui as _ui  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402

from helpers import TestApp, isolated_home, pump  # noqa: E402


class _Base(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.cfg = self.app.backend.cfg
        if self.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.dialogs = []
        original = _ui.present_dialog
        self.addCleanup(setattr, _ui, 'present_dialog', original)

        def spy(dialog, parent=None, *a, **k):
            self.dialogs.append(
                str(getattr(dialog, 'get_heading', lambda: '?')() or ''))
            return dialog

        _ui.present_dialog = spy

    def _open(self):
        window = PreferencesWindow(self.app)
        window.present()
        pump()
        self.addCleanup(window.close)
        return window

    def _ssh_profile(self, host='viejo.example'):
        self.cfg.setSnapshotsMode('ssh')
        self.cfg.setSshHost(host)
        self.cfg.setSshUser('nacho')
        self.cfg.setSshSnapshotsPath('/copias')
        self.cfg.save()

    def _local_profile(self, name='destino-viejo'):
        path = Path(self.home.name, name)
        path.mkdir(exist_ok=True)
        self.cfg.setSnapshotsMode('local')
        self.cfg.set_snapshots_path(str(path))
        self.cfg.save()
        return path


class ThePremiseTests(_Base):
    """Without these, every assertion below could pass for a wrong reason."""

    def test_leave_arrives_when_the_focus_moves_to_another_field(self):
        self._ssh_profile()
        window = self._open()
        seen = []
        controller = Gtk.EventControllerFocus()
        controller.connect('leave', lambda *_a: seen.append('leave'))
        window.ssh_host_row.add_controller(controller)
        window.ssh_host_row.grab_focus()
        pump()
        window.ssh_user_row.grab_focus()
        pump()
        self.assertEqual(
            ['leave'], seen,
            'the focus controller never fired, so a test about saving on '
            'focus-out would be measuring nothing')

    def test_leave_arrives_when_the_window_closes(self):
        self._ssh_profile()
        window = self._open()
        seen = []
        controller = Gtk.EventControllerFocus()
        controller.connect('leave', lambda *_a: seen.append('leave'))
        window.ssh_host_row.add_controller(controller)
        window.ssh_host_row.grab_focus()
        pump()
        window.close()
        pump()
        self.assertEqual(
            ['leave'], seen,
            'closing the window does not blur the focused field, so text '
            'typed and left there can only be saved some other way')

    def test_pressing_enter_already_saved(self):
        """The fix is about the other ways out, not about Enter."""
        self._ssh_profile()
        window = self._open()
        window.ssh_host_row.set_text('con-enter.example')
        window.ssh_host_row.emit('apply')
        self.assertEqual('con-enter.example', str(self.cfg.sshHost()),
                         'Enter does not save either, so this file is '
                         'testing the wrong layer')

    def test_the_spy_really_catches_a_dialog(self):
        self._local_profile()
        window = self._open()
        window.path_entry.set_text('')
        window.path_entry.emit('activate')
        self.assertTrue(
            self.dialogs,
            'the dialog spy caught nothing on a case known to complain, so '
            'the "no dialog" assertions below prove nothing')


class TheSshFieldsTests(_Base):
    def test_a_typed_server_survives_moving_to_another_field(self):
        self._ssh_profile()
        window = self._open()
        window.ssh_host_row.grab_focus()
        pump()
        window.ssh_host_row.set_text('nuevo.example')
        self.assertEqual('viejo.example', str(self.cfg.sshHost()),
                         'the text was written before the field was even '
                         'left, so this is not measuring focus-out')
        window.ssh_user_row.grab_focus()
        pump()
        self.assertEqual(
            'nuevo.example', str(self.cfg.sshHost()),
            'a server typed and left behind is discarded, while the '
            'connection test reads it off the screen and reports on it')

    def test_a_typed_server_survives_closing_the_window(self):
        self._ssh_profile()
        window = self._open()
        window.ssh_host_row.grab_focus()
        pump()
        window.ssh_host_row.set_text('al-cerrar.example')
        window.close()
        pump()
        self.assertEqual('al-cerrar.example', str(self.cfg.sshHost()))

    def test_a_typed_remote_path_survives(self):
        """Not only the first field: the closure carries its own setter."""
        self._ssh_profile()
        window = self._open()
        window.ssh_path_row.grab_focus()
        pump()
        window.ssh_path_row.set_text('/copias-nuevas')
        window.ssh_host_row.grab_focus()
        pump()
        self.assertEqual('/copias-nuevas',
                         str(self.cfg.sshSnapshotsPath()))
        self.assertEqual(
            'viejo.example', str(self.cfg.sshHost()),
            'the remote path was written into the server as well, which is '
            'the closure-in-a-loop bug the settings sheet already had')

    def test_the_rows_show_that_the_value_needs_applying(self):
        self._ssh_profile()
        window = self._open()
        for name in ('ssh_host_row', 'ssh_user_row', 'ssh_path_row'):
            with self.subTest(row=name):
                self.assertTrue(
                    getattr(window, name).get_show_apply_button(),
                    'the row gives no sign that the value is unsaved, so '
                    'somebody who types and waits sees nothing at all')


class TheDestinationEntryTests(_Base):
    def test_a_typed_destination_survives_leaving_the_field(self):
        self._local_profile()
        target = Path(self.home.name, 'destino-nuevo')
        target.mkdir()
        window = self._open()
        window.path_entry.grab_focus()
        pump()
        window.path_entry.set_text(str(target))
        window.choose_button.grab_focus()
        pump()
        self.assertEqual(str(target), str(self.cfg.snapshotsPath()))
        self.assertEqual(
            [], self.dialogs,
            'a destination that saved cleanly still opened a dialog')

    def test_an_empty_destination_says_nothing_on_the_way_out(self):
        """The distinction: silence on blur, the complaint on Enter.

        A blur happens when the window closes and when «Cambiar…» takes
        the focus, both measured, so complaining here would pop a window
        over one that is leaving. An empty field is not an intention that
        can be saved.
        """
        stored = self._local_profile()
        window = self._open()
        window.path_entry.grab_focus()
        pump()
        window.path_entry.set_text('')
        window.choose_button.grab_focus()
        pump()
        self.assertEqual([], self.dialogs,
                         'leaving an empty destination field opens a '
                         'dialog, and so does closing the window')
        self.assertEqual(str(stored), str(self.cfg.snapshotsPath()))
        self.assertEqual(
            str(stored), window.path_entry.get_text(),
            'the entry was left empty while the config holds a path, which '
            'is the screen lying about the configuration')

    def test_an_empty_destination_still_complains_when_confirmed(self):
        self._local_profile()
        window = self._open()
        window.path_entry.set_text('')
        window.path_entry.emit('activate')
        self.assertTrue(
            self.dialogs,
            'pressing Enter on an empty destination says nothing, so the '
            'silence on blur has swallowed the deliberate act too')

    def test_an_unchanged_destination_is_not_rewritten(self):
        """Leaving a field alone is not a request to save it."""
        stored = self._local_profile()
        window = self._open()
        calls = []
        window._set_destination = lambda *a, **k: calls.append(a)
        window.path_entry.grab_focus()
        pump()
        window.choose_button.grab_focus()
        pump()
        self.assertEqual(
            [], calls,
            'moving through the destination field rewrites the '
            'destination, so every visit re-runs its checks and dialogs')
        self.assertEqual(str(stored), str(self.cfg.snapshotsPath()))

    def test_an_encrypted_profile_is_not_nagged_on_the_way_out(self):
        self._local_profile()
        window = self._open()
        window.backend.profile_mode = lambda: 'local_gocryptfs'
        window.path_entry.grab_focus()
        pump()
        window.path_entry.set_text(str(Path(self.home.name, 'otro')))
        window.choose_button.grab_focus()
        pump()
        self.assertEqual(
            [], self.dialogs,
            'an encrypted profile is told off for passing through the '
            'destination field, including on its way out of the window')


if __name__ == '__main__':
    unittest.main(verbosity=2)
