"""A restore folder may not land on the snapshot store.

«Otra carpeta…» accepted any absolute path, the destination included. With
«Eliminar archivos que no están en la instantánea» on, that is rsync
--delete over the store. Measured on a destination holding two snapshots:

    instantaneas en el destino, antes: ['20261220-...', '20261223-...']
    rsync --delete al destino salio con 24
    sigue existiendo el almacen de copias: False
    instantaneas que quedan: NINGUNA (se borro el almacen entero)

Exit 24 is rsync reporting that files vanished while it read them: it
deleted its own source as it went (#473).

The other direction is already refused - destination_inside_include(), for
a destination placed inside a watched folder (#121) - so the idea is not
new here, only the direction.

Two tests check the premise instead of the behaviour: that the harness
really decides which destination the dialog reads, and that the dialog asks
the backend at all. Without them the refusals below would be passing for
whatever reason the real backend happens to supply.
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


class RestoreCannotWipeDestinationTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self).name
        self.app = TestApp()
        self.window = Adw.Window()
        self.addCleanup(self.window.destroy)

        self.store = str(Path(self.home) / 'disco' / 'copias')
        os.makedirs(self.store)
        self.asked = []
        backend = self.app.backend
        backend.destination_path = lambda *a, **k: (
            self.asked.append('destination') or self.store)
        backend.profile_mode = lambda *a, **k: (
            self.asked.append('mode') or self.mode)
        self.mode = 'local'

        self.dialog = RestoreDialog(self.window, backend, FakeSid(),
                                    'casa/nacho/Documentos')
        self.addCleanup(self.dialog.destroy)
        self.restored = []
        self.dialog.on_confirm = lambda *args: self.restored.append(args)
        self.dialog.other_check.set_active(True)

    def _try(self, text):
        self.dialog.other_entry.set_text(text)
        self.dialog._confirm()

    # ------------------------------------------------------------ premise
    def test_the_harness_decides_which_destination_is_read(self):
        """A folder far from the store restores, and the store was consulted.

        If the dialog read some other destination, or none, every refusal
        below could be happening for an unrelated reason.
        """
        self._try(str(Path(self.home) / 'otro-sitio'))
        self.assertTrue(self.restored, 'a folder outside the store was '
                                       'refused')
        self.assertIn('destination', self.asked,
                      'the dialog never asked where the backups are')

    def test_the_mode_is_consulted_before_the_paths_are_compared(self):
        self._try(str(Path(self.home) / 'otro-sitio'))
        self.assertIn('mode', self.asked,
                      'the dialog compares paths without checking whether '
                      'the destination is even on this machine')

    # ------------------------------------------------------- the overlaps
    def test_the_destination_itself_is_refused(self):
        self._try(self.store)
        self.assertFalse(
            self.restored,
            'the restore folder was the snapshot store: with the delete '
            'switch on, rsync --delete removes every snapshot there')

    def test_a_folder_above_the_destination_is_refused(self):
        self._try(str(Path(self.home) / 'disco'))
        self.assertFalse(
            self.restored,
            'the restore folder contained the snapshot store, which is the '
            'case measured as wiping it entirely')

    def test_a_folder_inside_the_destination_is_refused(self):
        self._try(str(Path(self.store) / 'backintime' / 'equipo'))
        self.assertFalse(self.restored)

    def test_the_two_directions_are_not_told_with_the_same_words(self):
        """Writing into the store does not wipe it; saying so would be false."""
        self._try(self.store)
        wiping = self.dialog.other_row.get_subtitle()
        self._try(str(Path(self.store) / 'dentro'))
        inside = self.dialog.other_row.get_subtitle()
        self.assertTrue(wiping and inside, 'nothing was said on screen')
        self.assertNotEqual(
            wiping, inside,
            'a restore inside the store is reported as if it deleted every '
            'snapshot, which it does not')

    def test_the_refusal_is_visible_on_the_entry_too(self):
        self._try(self.store)
        self.assertIn('error', self.dialog.other_entry.get_css_classes())

    def test_a_symlink_to_the_destination_is_caught(self):
        link = str(Path(self.home) / 'atajo')
        os.symlink(self.store, link)
        self._try(link)
        self.assertFalse(
            self.restored,
            'the comparison went on the text instead of the real path, so '
            'a symlink walked straight past it')

    # ------------------------------------------- what must stay allowed
    def test_a_sibling_whose_name_is_a_prefix_still_restores(self):
        self._try(str(Path(self.home) / 'disco' / 'cop'))
        self.assertTrue(
            self.restored,
            '/disco/cop was taken for /disco/copias: the comparison is '
            'matching on string prefixes instead of path components')

    def test_a_sibling_whose_name_extends_the_destination_still_restores(self):
        """``/disco/copias-viejas`` is not inside ``/disco/copias``.

        The other prefix test covers the «above» direction, which carries
        its own separator and was never at risk. Measured as a gate: with
        the separator dropped from the «inside» comparison, that test
        passed and this folder was refused for sharing a few letters.
        """
        self._try(str(Path(self.home) / 'disco' / 'copias-viejas'))
        self.assertTrue(
            self.restored,
            'a folder beside the store was refused because its name starts '
            'with the same letters')

    def test_an_ssh_profile_does_not_block_a_local_folder(self):
        """On SSH the destination is a path over there, not here.

        Refusing a local folder that happens to share its name would stop a
        restore that is perfectly safe.
        """
        self.mode = 'ssh'
        self._try(self.store)
        self.assertTrue(
            self.restored,
            'a local folder was refused because a remote destination has '
            'the same path')

    def test_an_unreadable_destination_does_not_block_anything(self):
        """None means "not known", which must not become "overlap"."""
        self.app.backend.destination_path = lambda *a, **k: None
        self._try(self.store)
        self.assertTrue(self.restored)

    def test_a_backend_that_raises_does_not_block_anything(self):
        def boom(*_a, **_k):
            raise RuntimeError('no config')
        self.app.backend.destination_path = boom
        self._try(self.store)
        self.assertTrue(self.restored)

    def test_correcting_it_restores_and_clears_the_complaint(self):
        self._try(self.store)
        target = str(Path(self.home) / 'destino-bueno')
        self._try(target)
        self.assertTrue(self.restored, 'the corrected path was not accepted')
        self.assertEqual(target, self.restored[-1][2])
        self.assertFalse(self.dialog.other_row.get_subtitle())
        self.assertNotIn('error', self.dialog.other_entry.get_css_classes())

    def test_restoring_in_place_is_not_affected(self):
        self.dialog.other_check.set_active(False)
        self.dialog.orig_check.set_active(True)
        self.dialog._confirm()
        self.assertTrue(self.restored)
        self.assertEqual('', self.restored[-1][2])


if __name__ == '__main__':
    unittest.main(verbosity=2)
