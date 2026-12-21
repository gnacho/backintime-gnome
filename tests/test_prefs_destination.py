"""Preferences must not repoint the destination of an encrypted profile.

setup_local_gocryptfs refuses it outright ("do not change the destination of
an encrypted profile from here") and the settings sheet honours that by
disabling its button. Preferences did not: _update_ssh_visibility only hid
the row for SSH, so with local_gocryptfs the row stayed editable and both
"Change..." and Enter in the entry called set_destination_path(), writing
setLocalGocryptfsPath and saving. The profile then pointed at a folder with
no gocryptfs.conf while the keyring still held the previous destination's
password: the mount became impossible and the earlier snapshots invisible.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class PrefsDestinationTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.backend = self.app.backend
        self.calls = []
        self.backend.set_destination_path = self.calls.append

    def prefs(self, mode):
        self.backend.profile_mode = lambda: mode
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        window._update_ssh_visibility(mode)
        return window

    def test_an_encrypted_profile_keeps_its_destination(self):
        window = self.prefs('local_gocryptfs')
        window.path_entry.set_text('/tmp/otra-carpeta')
        window.path_entry.emit('activate')
        self.assertEqual(self.calls, [],
                         'the encrypted destination was repointed')

    def test_the_encrypted_row_is_not_editable(self):
        window = self.prefs('local_gocryptfs')
        self.assertFalse(window.path_entry.get_editable())
        self.assertFalse(window.choose_button.get_sensitive())
        self.assertIn('perfil nuevo', window.path_row.get_subtitle())

    def test_the_file_chooser_is_refused_as_well(self):
        window = self.prefs('local_gocryptfs')
        window._choose_snapshot_path()
        self.assertEqual(self.calls, [])

    def test_a_plain_local_profile_can_still_be_repointed(self):
        window = self.prefs('local')
        self.assertTrue(window.path_entry.get_editable())
        self.assertTrue(window.choose_button.get_sensitive())
        # A real folder outside the include list: the destination is now
        # checked for existence and write access before it is written.
        destination = Path(self.home.name, 'destino-local')
        destination.mkdir()
        window.path_entry.set_text(str(destination))
        window.path_entry.emit('activate')
        self.assertEqual(self.calls, [str(destination)])

    def test_a_failed_write_is_reported_and_not_left_in_the_entry(self):
        def refuse(_path):
            raise RuntimeError('el destino no existe')

        window = self.prefs('local')
        self.backend.set_destination_path = refuse
        # The folder exists, so the failure comes from the setter, which is
        # what this test is about.
        destination = Path(self.home.name, 'destino-que-falla')
        destination.mkdir()
        window.path_entry.set_text(str(destination))
        self.assertFalse(window._set_destination(str(destination)))
        self.assertEqual(window.path_entry.get_text(),
                         self.backend.cfg.snapshotsPath())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PREFS_DESTINATION_TESTS_PASSED')
    else:
        raise SystemExit(1)
