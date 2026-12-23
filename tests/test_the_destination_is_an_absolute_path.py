"""The backup destination has to be a full path.

«Guardar instantáneas en» is an editable Gtk.Entry. Enter runs
apply_path() -> _set_destination(), which probes with
destination_write_problem(). That probe required os.path.isdir() and never
asked whether the path was absolute, so a relative one was accepted
whenever a folder of that name happened to sit under the working
directory. Measured, with such a folder present:

    'copias'                 -> ACEPTADO
    './copias'               -> ACEPTADO
    '~/copias'               -> 'La carpeta de destino no existe: ~/copias'

The engine documents the setting as an absolute path and stores it
verbatim (`self['snapshots.path'] = path`, no normalisation), so each
process resolves it against *its own* working directory. The window and a
copy started by cron do not share one: copies land where the window does
not look, or the scheduled run writes into a path that is not there. Same
class as #276, on the destination rather than a mount point (#476).

The tilde is refused rather than expanded. This probe only reports - it
cannot rewrite what the entry shows - so expanding would let '~/copias'
through and still store the tilde, which nothing downstream expands.

Three tests check the premise instead of the behaviour: that an absolute
folder still reaches the configuration, that the harness sees what the
configuration receives, and that the complaint reaches the screen.
Without them every refusal below could be passing because nothing works.
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome import backend as _backend  # noqa: E402
from bitgnome import prefs as prefs_module  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class AbsoluteDestinationProbeTests(unittest.TestCase):
    """The shared probe, which is the gate both ways in pass through."""

    def setUp(self):
        self.home = isolated_home(self).name
        self.folder = str(Path(self.home) / 'copias')
        os.makedirs(self.folder)
        self.previous = os.getcwd()
        os.chdir(self.home)
        self.addCleanup(os.chdir, self.previous)

    # ------------------------------------------------------------ premise
    def test_an_absolute_folder_that_exists_is_still_accepted(self):
        self.assertEqual('', _backend.destination_write_problem(self.folder),
                         'nothing is accepted any more, so the refusals '
                         'below prove nothing')

    # ----------------------------------------------------------- refusals
    def test_a_relative_folder_that_exists_is_refused(self):
        """The dangerous one: it works here and nowhere else."""
        self.assertNotEqual(
            '', _backend.destination_write_problem('copias'),
            'a relative destination was accepted because a folder of that '
            'name sits under the current working directory')

    def test_a_dot_slash_folder_is_refused(self):
        self.assertNotEqual('', _backend.destination_write_problem('./copias'))

    def test_a_parent_relative_folder_is_refused(self):
        self.assertNotEqual('', _backend.destination_write_problem('../copias'))

    def test_a_tilde_is_refused_rather_than_expanded(self):
        """Expanding here would store the tilde and call it checked.

        The probe reports, it does not rewrite the entry, so a pass would
        mean '~/copias' reaching the configuration with the tilde in it.
        """
        problem = _backend.destination_write_problem('~/copias')
        self.assertNotEqual('', problem)
        self.assertNotIn(
            'no existe', problem,
            'the tilde is reported as a missing folder, which sends someone '
            'looking for a folder they can see is there')

    def test_the_relative_case_is_not_reported_as_a_missing_folder(self):
        problem = _backend.destination_write_problem('copias')
        self.assertNotIn(
            'no existe', problem,
            'the folder does exist - just somewhere else - so saying it is '
            'not there is both unhelpful and false')

    # ------------------------------------- what the other answers still say
    def test_an_absolute_folder_that_is_missing_still_says_so(self):
        problem = _backend.destination_write_problem(
            str(Path(self.home) / 'no-esta'))
        self.assertIn('no existe', problem,
                      'the absolute-path check swallowed the case it was '
                      'never meant to cover')

    def test_an_empty_destination_still_asks_for_one(self):
        problem = _backend.destination_write_problem('')
        self.assertNotEqual('', problem)
        self.assertNotIn('empezando por', problem,
                         'an empty entry is told to write a full path '
                         'instead of being asked to choose a folder')


class AbsoluteDestinationEntryTests(unittest.TestCase):
    """The entry in Preferences, which is where this is typed."""

    def setUp(self):
        self.home = isolated_home(self).name
        self.folder = str(Path(self.home) / 'copias')
        os.makedirs(self.folder)
        self.previous = os.getcwd()
        os.chdir(self.home)
        self.addCleanup(os.chdir, self.previous)

        self.app = TestApp()
        self.backend = self.app.backend
        self.stored = []
        self.backend.set_destination_path = self.stored.append
        self.backend.profile_mode = lambda: 'local'
        self.complaints = []
        self._capture_alerts()

    def _capture_alerts(self):
        original = prefs_module.ui.present_dialog
        self.complaints = []

        def fake(dialog, *args, **kwargs):
            try:
                self.complaints.append(dialog.get_body())
            except Exception:                 # noqa: BLE001
                self.complaints.append('')
            return None

        prefs_module.ui.present_dialog = fake
        self.addCleanup(setattr, prefs_module.ui, 'present_dialog', original)

    def _type(self, text):
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        window._update_ssh_visibility('local')
        window.path_entry.set_text(text)
        window.path_entry.emit('activate')
        return window

    # ------------------------------------------------------------ premise
    def test_an_absolute_folder_typed_in_reaches_the_configuration(self):
        self._type(self.folder)
        self.assertEqual([self.folder], self.stored,
                         'the harness never sees what the configuration '
                         'receives, so the refusal below means nothing')

    def test_the_complaint_reaches_the_screen(self):
        self._type('copias')
        self.assertTrue(self.complaints,
                        'the relative path was dropped in silence')
        self.assertIn('empezando por', self.complaints[-1])

    # ----------------------------------------------------------- behaviour
    def test_a_relative_folder_never_reaches_the_configuration(self):
        self._type('copias')
        self.assertEqual(
            [], self.stored,
            'a relative destination was written to the profile, where every '
            'process resolves it against its own working directory')

    def test_a_tilde_never_reaches_the_configuration(self):
        self._type('~/copias')
        self.assertEqual([], self.stored)

    def test_correcting_it_is_accepted(self):
        window = self._type('copias')
        window.path_entry.set_text(self.folder)
        window.path_entry.emit('activate')
        self.assertEqual([self.folder], self.stored,
                         'the corrected path was refused too')


if __name__ == '__main__':
    unittest.main(verbosity=2)
