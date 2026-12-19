"""Restoring with --delete has to be confirmed, and look like what it is.

The "delete files not in the snapshot" switch becomes delete=True for
Snapshots.restore(), that is rsync --delete over the original location by
default: everything created since the snapshot goes. _confirm() only checked
that an alternative path was not empty and called on_confirm straight away,
and the Restore button kept suggested-action, so the most destructive thing
this app can do looked exactly like the safe default. Asking once, in the
same dialog that offers the switch, is not asking: the switch can be flipped
and the button pressed without ever reading its subtitle.

wizard.py already does this properly, with ResponseAppearance.DESTRUCTIVE
and set_close_response('cancel').
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
from gi.repository import Adw  # noqa: E402

from bitgnome.dialogs import RestoreDialog  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


def find_widget(widget, predicate):
    if predicate(widget):
        return widget
    child = widget.get_first_child()
    while child is not None:
        found = find_widget(child, predicate)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def the_restore_button(dialog):
    """The Restore button, found the way the user finds it.

    Through the widget tree rather than through the attribute this fix adds,
    so the assertions below also run against the old code instead of dying
    with AttributeError, which would prove nothing.
    """
    from gi.repository import Gtk
    return find_widget(dialog, lambda w: isinstance(w, Gtk.Button)
                       and w.get_label() == 'Restaurar')


class FakeSid:
    displayName = '20261105-090000-123'

    def path(self, *_args, **_kwargs):
        return '/destino/20261105-090000-123'


class RestoreConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.window = Adw.Window()
        self.addCleanup(self.window.destroy)
        self.dialog = RestoreDialog(self.window, self.app.backend, FakeSid(),
                                    'casa/nacho/Documentos')
        self.addCleanup(self.dialog.destroy)
        self.restored = []
        self.dialog.on_confirm = (
            lambda *args: self.restored.append(args))

    def _classes(self):
        button = the_restore_button(self.dialog)
        self.assertIsNotNone(button, 'the Restore button is not there')
        return button.get_css_classes()

    def _answer(self, response):
        dialog = getattr(self.dialog, '_delete_confirmation', None)
        self.assertIsNotNone(dialog, 'nothing was asked before deleting')
        dialog.emit('response', response)

    # ------------------------------------------------------ how it looks
    def test_the_safe_restore_is_the_suggested_one(self):
        self.assertIn('suggested-action', self._classes())
        self.assertNotIn('destructive-action', self._classes())

    def test_turning_the_switch_on_makes_the_button_destructive(self):
        self.dialog.sw_delete.set_active(True)
        self.assertIn(
            'destructive-action', self._classes(),
            'the most destructive thing this app can do looked like the '
            'safe default')
        self.assertNotIn('suggested-action', self._classes())

    def test_turning_it_off_again_puts_the_button_back(self):
        self.dialog.sw_delete.set_active(True)
        self.dialog.sw_delete.set_active(False)
        self.assertIn('suggested-action', self._classes())
        self.assertNotIn('destructive-action', self._classes())

    # ------------------------------------------------------ what it asks
    def test_a_plain_restore_is_not_interrupted(self):
        self.dialog._confirm()
        self.assertEqual(len(self.restored), 1,
                         'a harmless restore now asks for no reason')
        self.assertIsNone(getattr(self.dialog, '_delete_confirmation', None))

    def test_nothing_is_restored_until_the_question_is_answered(self):
        self.dialog.sw_delete.set_active(True)
        self.dialog._confirm()
        self.assertEqual(
            self.restored, [],
            'rsync --delete started with no confirmation at all')

    def test_cancelling_the_question_restores_nothing(self):
        self.dialog.sw_delete.set_active(True)
        self.dialog._confirm()
        self._answer('cancel')
        self.assertEqual(self.restored, [])

    def test_confirming_restores_with_delete_on(self):
        self.dialog.sw_delete.set_active(True)
        self.dialog._confirm()
        self._answer('restore')
        self.assertEqual(len(self.restored), 1)
        _sid, rel, restore_to, delete, backup, only_new = self.restored[0]
        self.assertEqual(rel, 'casa/nacho/Documentos')
        self.assertEqual(restore_to, '')
        self.assertTrue(delete)
        self.assertTrue(backup)
        self.assertFalse(only_new)

    def test_closing_the_question_counts_as_cancel(self):
        self.dialog.sw_delete.set_active(True)
        self.dialog._confirm()
        dialog = self.dialog._delete_confirmation
        self.assertEqual(dialog.get_close_response(), 'cancel')
        self.assertEqual(dialog.get_default_response(), 'cancel')
        self.assertEqual(
            dialog.get_response_appearance('restore'),
            Adw.ResponseAppearance.DESTRUCTIVE)

    def test_the_question_names_the_folder_it_will_empty(self):
        self.dialog.sw_delete.set_active(True)
        self.dialog._confirm()
        body = self.dialog._delete_confirmation.get_body()
        self.assertIn('/casa/nacho/Documentos', body,
                      'the user is not told where the deletion happens')

    def test_it_names_the_other_folder_when_that_is_the_target(self):
        self.dialog.other_check.set_active(True)
        self.dialog.other_entry.set_text('/mnt/rescate')
        self.dialog.sw_delete.set_active(True)
        self.dialog._confirm()
        self.assertIn('/mnt/rescate',
                      self.dialog._delete_confirmation.get_body())

    def test_losing_the_backup_copies_too_is_spelled_out(self):
        self.dialog.sw_delete.set_active(True)
        self.dialog.sw_backup.set_active(False)
        self.dialog._confirm()
        body = self.dialog._delete_confirmation.get_body()
        self.assertIn('.backup', body,
                      'the safety net was off and nobody said so')

    def test_an_empty_other_folder_is_still_refused_first(self):
        # The pre-existing validation must not be lost behind the new
        # question.
        self.dialog.other_check.set_active(True)
        self.dialog.other_entry.set_text('   ')
        self.dialog.sw_delete.set_active(True)
        self.dialog._confirm()
        self.assertIsNone(getattr(self.dialog, '_delete_confirmation', None))
        self.assertEqual(self.restored, [])
        self.assertIn('error', self.dialog.other_entry.get_css_classes())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RESTORE_CONFIRMATION_TESTS_PASSED')
    else:
        raise SystemExit(1)
