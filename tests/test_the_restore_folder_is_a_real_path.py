"""The alternative restore folder has to be a path, not just non-empty.

«Otra carpeta…» is a free-text entry with no browse button, so every
destination is typed. The string reached rsync untouched, and the engine
runs it through subprocess.Popen() with no shell, so nothing expanded `~`
and a relative path resolved against this process's working directory.

Measured with the engine's own shape of command: a relative path *succeeds*
there, and `_restore_misses()` joins the same relative path, finds the file
and reports nothing missing - a restore reported as done while the files
are not where they were asked for. With the delete switch on it is worse:
the confirmation names `{where}` from the raw text, so it promises to clear
`~/restaurado` while rsync is pointed at `<cwd>/~/restaurado` (#472).

Two of these tests check the premise rather than the behaviour: that the
harness sees the path the engine is actually given, and that the delete
confirmation's body can be read at all. Without them the rest would pass
over a dialog that was never asked anything.
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
from gi.repository import Adw  # noqa: E402

from bitgnome.dialogs import RestoreDialog  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class FakeSid:
    displayName = '20261105-090000-123'

    def path(self, *_args, **_kwargs):
        return '/destino/20261105-090000-123'


class RestoreFolderIsARealPathTests(unittest.TestCase):
    def setUp(self):
        # isolated_home() hands back the TemporaryDirectory itself, and it
        # also sets $HOME, which is what expanduser reads here.
        self.home = isolated_home(self).name
        self.app = TestApp()
        self.window = Adw.Window()
        self.addCleanup(self.window.destroy)
        self.dialog = RestoreDialog(self.window, self.app.backend, FakeSid(),
                                    'casa/nacho/Documentos')
        self.addCleanup(self.dialog.destroy)
        self.restored = []
        self.dialog.on_confirm = lambda *args: self.restored.append(args)
        self.dialog.other_check.set_active(True)

    # The argument the engine is handed, which is the whole point here.
    def _given_to_the_engine(self):
        self.assertTrue(self.restored, 'no restore was started')
        return self.restored[-1][2]

    def _type(self, text):
        self.dialog.other_entry.set_text(text)

    def _confirm(self):
        self.dialog._confirm()

    # ------------------------------------------------------------ premise
    def test_the_harness_sees_the_path_the_engine_is_given(self):
        """An absolute path reaches on_confirm as the third argument.

        Everything below reads that argument, so if the signature or the
        order changed, the other assertions would be inspecting nothing
        and would pass regardless of what the dialog does.
        """
        target = str(Path(self.home) / 'destino-llano')
        self._type(target)
        self._confirm()
        self.assertEqual(
            target, self._given_to_the_engine(),
            'the harness cannot see which folder the engine is sent to')

    def test_the_delete_confirmation_body_can_be_read(self):
        """The destructive confirmation exists and names the folder.

        The assertion about *which* folder it names is worthless if the
        body cannot be read, or if the dialog was never raised.
        """
        target = str(Path(self.home) / 'destino-llano')
        self._type(target)
        self.dialog.sw_delete.set_active(True)
        self._confirm()
        asked = getattr(self.dialog, '_delete_confirmation', None)
        self.assertIsNotNone(asked, 'nothing was asked before deleting')
        self.assertIn(target, asked.get_body(),
                      'the confirmation does not name the folder it clears')
        self.assertFalse(self.restored,
                         'the restore ran before anyone confirmed it')

    # --------------------------------------------------------------- tilde
    def test_a_tilde_is_expanded_before_the_engine_sees_it(self):
        self._type('~/restaurado')
        self._confirm()
        self.assertEqual(
            os.path.expanduser('~/restaurado'), self._given_to_the_engine(),
            'the engine was given a path with a ~ in it, which nothing '
            'expands: rsync creates a folder literally called ~ under the '
            "application's working directory")

    def test_the_expanded_path_is_what_the_person_reads(self):
        self._type('~/restaurado')
        self._confirm()
        self.assertEqual(
            os.path.expanduser('~/restaurado'),
            self.dialog.other_entry.get_text(),
            'the screen still shows ~/restaurado while the files go '
            'somewhere else')

    def test_a_bare_tilde_is_a_folder_too(self):
        self._type('~')
        self._confirm()
        self.assertEqual(os.path.expanduser('~'), self._given_to_the_engine())

    def test_the_delete_confirmation_names_the_expanded_folder(self):
        self._type('~/restaurado')
        self.dialog.sw_delete.set_active(True)
        self._confirm()
        asked = getattr(self.dialog, '_delete_confirmation', None)
        self.assertIsNotNone(asked, 'nothing was asked before deleting')
        self.assertIn(
            os.path.expanduser('~/restaurado'), asked.get_body(),
            'the only confirmation between a click and deleting the '
            "user's files names a place that is not the place")

    # ------------------------------------------------------ relative paths
    def test_a_relative_path_does_not_start_a_restore(self):
        self._type('restaurado-relativo')
        self._confirm()
        self.assertFalse(
            self.restored,
            'a relative path was accepted: it succeeds against the '
            "application's working directory, and the miss check joins the "
            'same relative path and finds it, so this is reported as a '
            'completed restore')

    def test_a_relative_path_says_what_is_wrong_where_it_can_be_seen(self):
        self._type('restaurado-relativo')
        self._confirm()
        self.assertTrue(
            self.dialog.other_row.get_subtitle(),
            'the restore silently did nothing and the dialog says nothing '
            'either')
        self.assertIn('error', self.dialog.other_entry.get_css_classes())

    def test_what_was_typed_is_not_thrown_away(self):
        self._type('un/camino/largo/escrito/a/mano')
        self._confirm()
        self.assertEqual('un/camino/largo/escrito/a/mano',
                         self.dialog.other_entry.get_text(),
                         'the path the person typed was cleared to make '
                         'room for the complaint')

    def test_a_dotted_path_is_relative_too(self):
        self._type('./destino')
        self._confirm()
        self.assertFalse(self.restored, './destino is a relative path')

    def test_an_unknown_user_tilde_is_not_a_path(self):
        """``~noexiste/x`` is left alone by expanduser, so it stays relative."""
        self._type('~noexiste/destino')
        self._confirm()
        self.assertFalse(self.restored)

    def test_correcting_it_restores_and_clears_the_complaint(self):
        self._type('restaurado-relativo')
        self._confirm()
        target = str(Path(self.home) / 'destino-bueno')
        self._type(target)
        self._confirm()
        self.assertEqual(target, self._given_to_the_engine())
        self.assertFalse(
            self.dialog.other_row.get_subtitle(),
            'the complaint about the previous path is still on screen')
        self.assertNotIn('error', self.dialog.other_entry.get_css_classes())

    # ------------------------------------------------- what already worked
    def test_an_absolute_path_is_passed_through_untouched(self):
        target = str(Path(self.home) / 'Carpeta Con Espacios' / 'sub')
        self._type(target)
        self._confirm()
        self.assertEqual(target, self._given_to_the_engine())

    def test_the_original_location_is_still_the_default(self):
        self.dialog.other_check.set_active(False)
        self.dialog.orig_check.set_active(True)
        self._confirm()
        self.assertEqual(
            '', self._given_to_the_engine(),
            'restoring in place has to keep sending an empty path')

    def test_an_empty_entry_is_still_refused(self):
        self._type('   ')
        self._confirm()
        self.assertFalse(self.restored)


if __name__ == '__main__':
    unittest.main(verbosity=2)
