"""A stopped first backup says what it left behind (#459).

The wizard decided what to tell the user like this::

    if stopped and created:
        newest = fresh[0]
        if getattr(newest, 'failed', False):
            try:
                self.backend.delete_snapshot(newest)
                created = False
            except Exception:  # noqa: BLE001
                pass
    ...
    if stopped and not created:
        self._fail(_('Copia detenida. No se guardó nada.'))
        return
    ...
    self.file_label.set_text(_('Primera copia terminada'))
    GLib.timeout_add(900, self._close_after)

`created = False` is inside the try, and delete_snapshot() raises on purpose
when the engine removed nothing - «El motor no pudo eliminar la
instantánea. Revisa el registro: suele ser falta de permisos en el destino
o un destino de solo lectura». So the one case the except catches is the
case where `created` must not stay True, and the `pass` left it that way.

Measured, on a first backup the user stopped that left a snapshot marked
failed:

    delete refuses (raises)   showed «Primera copia terminada»   bar 1.0
    delete works              showed «Copia detenida. No se...»   bar 0.0

and in the first row the wizard also schedules _close_after(), so it
congratulates the user and closes while the partial backup it could not
delete is still in the destination.

The main window already carries a discard_error through the same decision
and says so (#452, #454). This is that decision without that answer, in the
one place that is a user's first impression of the app.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome.wizard import FirstRunWizard  # noqa: E402

from helpers import TestApp, isolated_home, pump_until  # noqa: E402

REFUSAL = 'El motor no pudo eliminar la instantánea'


class FakeSid:
    """A snapshot the engine marked as failed, which is what is discarded."""

    def __init__(self, path, failed=False):
        self._path = path
        self.failed = failed

    def path(self):
        return self._path

    def __str__(self):
        return self._path


class StoppedFirstBackupTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.wizard = FirstRunWizard(self.app)
        self.addCleanup(self.wizard.destroy)

        StoppedFirstBackupTests.serial += 1
        source = Path(self.home.name) / ('datos%d' % self.serial)
        source.mkdir()
        destination = Path(self.home.name) / ('destino%d' % self.serial)
        destination.mkdir()
        self.wizard.folders = {str(source)}
        self.wizard.destination = str(destination)

        self.app.backend.list_snapshots = lambda: []
        self.app.backend.take_snapshot = lambda *a, **kw: None
        self.app.backend.busy_backup = False

        self.deleted = []
        self.closed = []

        # The progress widgets are built by the step this measures.
        self.wizard.step = 5
        self.wizard._render()
        pump_until(lambda: self.wizard.bar is not None)
        self.wizard._notify = lambda *a, **kw: None
        self.wizard._close_after = lambda *a, **kw: (self.closed.append(True)
                                                     or False)

    def finish(self, refuses, failed=True):
        """Finish a backup the user stopped, with the delete answering.

        Returns what ended up on screen.
        """
        def delete_snapshot(sid):
            self.deleted.append(str(sid))
            if refuses:
                raise RuntimeError(REFUSAL)
            return True

        self.app.backend.delete_snapshot = delete_snapshot
        self.wizard._running = True
        self.wizard._stop_requested = True
        self.wizard._closing = False
        self.wizard._newest_before = None
        self.wizard._fresh_after = [
            FakeSid('/destino/20261223-000000-001', failed=failed)]
        self.wizard._done(None, None)
        return self.wizard.file_label.get_text()

    def test_the_delete_is_really_attempted(self):
        # Premise: without this the rest would pass over a wizard that
        # never tries to discard anything.
        self.finish(refuses=False)
        self.assertEqual(1, len(self.deleted),
                         'the wizard did not try to discard the partial '
                         'backup at all')

    def test_a_leftover_that_could_not_be_deleted_is_not_called_finished(self):
        said = self.finish(refuses=True)
        self.assertNotIn(
            'Primera copia terminada', said,
            'the user stopped the backup, the leftover could not be '
            'deleted, and the wizard congratulated them: %r' % said)

    def test_the_user_is_told_what_is_left_in_the_destination(self):
        said = self.finish(refuses=True)
        self.assertIn(
            REFUSAL, said,
            'the reason the engine gave never reached the screen, so the '
            'user has no idea there is a partial backup in the '
            'destination: %r' % said)

    def test_the_wizard_does_not_close_on_a_leftover_it_could_not_delete(self):
        self.finish(refuses=True)
        # Pumped on purpose: the close is scheduled with
        # GLib.timeout_add(900, ...), so asking straight away measures
        # nothing - the first version of this test passed against the
        # broken wizard for exactly that reason.
        pump_until(lambda: bool(self.closed), limit=2)
        self.assertEqual([], self.closed,
                         'the wizard closed itself over a destination it '
                         'had just failed to clean up')

    def test_a_backup_that_finished_really_does_close(self):
        # Control for the pumping above: if the close never fired at all,
        # the guard would pass over a wizard that simply hangs.
        self.finish(refuses=True, failed=False)
        self.assertTrue(pump_until(lambda: bool(self.closed), limit=2),
                        'the wizard never closed after a finished backup')

    def test_the_progress_bar_does_not_claim_a_finished_backup(self):
        self.finish(refuses=True)
        self.assertNotEqual(
            1.0, self.wizard.bar.get_fraction(),
            'the bar was filled for a backup that was stopped')

    def test_a_leftover_that_was_deleted_still_says_nothing_was_saved(self):
        said = self.finish(refuses=False)
        self.assertIn('No se guardó nada', said,
                      'control: the ordinary stop must keep working')

    def test_the_two_outcomes_do_not_say_the_same_thing(self):
        refused = self.finish(refuses=True)
        self.deleted.clear()
        worked = self.finish(refuses=False)
        self.assertNotEqual(
            refused, worked,
            'a stop that cleaned up and a stop that could not are '
            'announced with the same sentence')

    def test_a_stop_with_nothing_to_discard_is_untouched(self):
        # Nothing was marked failed, so there is nothing to delete and the
        # wizard has a real backup to report.
        said = self.finish(refuses=True, failed=False)
        self.assertEqual([], self.deleted,
                         'the wizard tried to delete a snapshot that was '
                         'not marked as failed')
        self.assertIn('Primera copia terminada', said,
                      'control: a stop that still produced a usable point '
                      'must keep saying so')


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=2)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
