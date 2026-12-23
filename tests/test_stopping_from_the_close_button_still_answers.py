"""Stopping the first backup from the close button still answers (#466).

#459 made the wizard say what a stopped first backup left behind. It only
covered one of the two ways that backup ends. ``_done()`` decided in this
order::

    self._notify()
    if self._closing:
        self.close()
        return
    if stopped and not created:
        self._fail(_('Copia detenida. No se guardó nada.'))
        return
    if discard_error:
        self._fail(_('Copia detenida, pero la copia incompleta sigue en '
                     'el destino. {error}').format(error=discard_error))
        return

``_closing`` is set by the «Detener y salir» response of the dialog in
``_on_close_request()``, and it was answered *above* ``discard_error``.

Measured, same stopped backup and same refusing delete, the only
difference being which button was pressed:

    «Parar la copia»     en pantalla  'Copia detenida, pero la copia…'
    «Detener y salir»    en pantalla  'Preparando…'   cerro la ventana True

The discard is attempted in both; in the second the answer was dropped. The
reload then leaves the first screen reading «Última copia con errores · 1
punto en el tiempo · revisa el registro», which names neither the leftover
nor the cause - and the cause is what the engine's message already carries,
a read-only destination or missing permissions.

``window.py`` carries the same discard_error through the same decision and
toasts «No se pudo descartar la copia parcial: {error}», so this was the
third place with that decision and the only one without that answer.

``_fail()`` is no use here: it writes into the wizard's own file_label,
which is about to be destroyed, and keeping the window open would refuse
the «salir» the user just asked for. So the message goes to whoever opened
the wizard, through a channel of its own - ``on_done`` is called with no
arguments inside a swallow, and widening it would turn every caller that
still takes none into a silently skipped reload_snapshots().
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw, Gio  # noqa: E402

from bitgnome.wizard import FirstRunWizard  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import TestApp, isolated_home, pump_until  # noqa: E402

REFUSAL = ('El motor no pudo eliminar la instantánea. Revisa el registro: '
           'suele ser falta de permisos en el destino o un destino de solo '
           'lectura')


class FakeSid:
    """A snapshot the engine marked as failed, which is what is discarded.

    ``path`` is a method and not an attribute: newest_snapshot_path() calls
    it, and an attribute makes snapshot_was_created() answer False, after
    which the discard is never attempted and this file measures nothing.
    """

    def __init__(self, path, failed=True):
        self._path = path
        self.failed = failed

    def path(self):
        return self._path

    def __str__(self):
        return self._path


class ClosingWizardTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')

        ClosingWizardTests.serial += 1
        root = Path(self.home.name)
        self.source = root / ('datos%d' % self.serial)
        self.source.mkdir()
        self.destination = root / ('destino%d' % self.serial)
        self.destination.mkdir()

        self.app.backend.list_snapshots = lambda: []
        self.app.backend.take_snapshot = lambda *a, **kw: None
        self.app.backend.busy_backup = False

        self.deleted = []
        self.problems = []
        self.reloads = []
        self.closed = []

    def wizard_for(self, channel=True):
        wizard = FirstRunWizard(
            self.app,
            on_done=lambda *a, **kw: self.reloads.append((a, kw)))
        if channel:
            # Set rather than passed to the constructor on purpose: with
            # the parameter absent a keyword argument raises TypeError, and
            # an ERROR reports that nobody measured anything rather than
            # that the answer was dropped. What the constructor takes is
            # pinned where it matters, by the wiring test at the bottom.
            wizard.on_problem = lambda message: self.problems.append(message)
        self.addCleanup(wizard.destroy)
        wizard.folders = {str(self.source)}
        wizard.destination = str(self.destination)
        wizard.step = 5
        wizard._render()
        pump_until(lambda: wizard.bar is not None)
        wizard.close = lambda *a, **kw: self.closed.append(True)
        wizard._close_after = lambda *a, **kw: False
        # _notify() only fires for an applied wizard, and step 5 is only
        # reached through _go(), which requires _apply() -> True.
        wizard._applied = True
        return wizard

    def finish(self, closing, refuses=True, channel=True):
        """End a backup the user stopped, with the discard answering."""
        wizard = self.wizard_for(channel=channel)

        def delete_snapshot(sid):
            self.deleted.append(str(sid))
            if refuses:
                raise RuntimeError(REFUSAL)
            return True

        self.app.backend.delete_snapshot = delete_snapshot
        wizard._running = True
        wizard._stop_requested = True
        wizard._closing = closing
        wizard._newest_before = None
        wizard._fresh_after = [FakeSid('/destino/20261223-000000-001')]
        wizard._done(None, None)
        self.wizard = wizard
        return wizard.file_label.get_text()

    # ----------------------------------------------------------- premise

    def test_the_discard_is_really_attempted(self):
        self.finish(closing=True)
        self.assertEqual(
            1, len(self.deleted),
            'the wizard never tried to discard the partial backup, so '
            'there was no answer to drop and this file measures nothing')

    def test_the_other_button_still_says_it_in_place(self):
        # Control: #459's answer, which this must not replace.
        shown = self.finish(closing=False)
        self.assertIn(
            'sigue en el destino', shown,
            'the wizard stopped saying in place what the stopped backup '
            'left behind (#459)')
        self.assertFalse(
            self.closed,
            'the wizard closed itself over a leftover it could not delete')

    def test_an_ordinary_stop_says_nothing_extra(self):
        # Control: a discard that worked leaves nothing to report, and a
        # fix that always reported something would pass every test below.
        self.finish(closing=True, refuses=False)
        self.assertEqual(
            [], self.problems,
            'the window was warned about a leftover that was deleted')
        self.assertTrue(self.closed,
                        'the user asked to exit and the wizard stayed open')

    # ------------------------------------------------------- the answer

    def test_the_leftover_is_reported_when_the_window_is_closing(self):
        self.finish(closing=True)
        self.assertTrue(
            self.problems,
            'the wizard closed knowing the partial snapshot is still in '
            'the destination and told nobody')
        self.assertIn(
            'solo lectura', ' '.join(self.problems),
            'the message dropped the engine\'s own explanation, which is '
            'the part naming a read-only destination or missing '
            'permissions: %r' % (self.problems,))

    def test_it_is_the_phrase_the_window_already_uses(self):
        # The same decision in window.py already has a sentence for this,
        # and reusing it keeps the catalogue at zero new strings.
        from bitgnome.i18n import _
        self.finish(closing=True)
        # Asked as a list and not as problems[0]: with nothing reported the
        # index raises, and an ERROR says nobody measured anything.
        self.assertEqual(
            [_('No se pudo descartar la copia parcial: {error}').format(
                error=REFUSAL)],
            self.problems,
            'a second sentence was written for a decision that already '
            'had one')

    def test_it_still_closes(self):
        self.finish(closing=True)
        self.assertTrue(
            self.closed,
            'the user pressed «Detener y salir» and the wizard stayed '
            'open: saying this must not refuse the exit that was asked for')

    def test_the_reload_is_still_called_with_no_arguments(self):
        # on_done is invoked inside a swallow, so widening its signature
        # would turn every caller that still takes none into a silently
        # skipped reload_snapshots().
        self.finish(closing=True)
        self.assertEqual(
            [((), {})], self.reloads,
            'the reload the window does after the wizard was not called '
            'the way it is written: %r' % (self.reloads,))

    # ----------------------------------------------------- the edges

    def test_a_wizard_without_the_channel_still_closes(self):
        self.finish(closing=True, channel=False)
        self.assertTrue(
            self.closed,
            'a wizard opened without the channel refused to close')

    def test_a_channel_that_raises_does_not_keep_the_window_open(self):
        wizard = self.wizard_for(channel=False)
        wizard.on_problem = lambda message: (_ for _ in ()).throw(
            RuntimeError('la ventana ya no esta'))

        def delete_snapshot(sid):
            raise RuntimeError(REFUSAL)

        self.app.backend.delete_snapshot = delete_snapshot
        wizard._running = True
        wizard._stop_requested = True
        wizard._closing = True
        wizard._newest_before = None
        wizard._fresh_after = [FakeSid('/destino/20261223-000000-001')]
        try:
            wizard._done(None, None)
        except Exception as exc:  # noqa: BLE001
            # Wrapped so a report that re-raises reads as a failure rather
            # than an error: an ERROR says nobody measured anything.
            self.fail('a channel that could not deliver was allowed to '
                      'escape and take the close with it: %s' % exc)
        self.assertTrue(
            self.closed,
            'a channel that could not deliver stopped the exit the user '
            'asked for')

    # ------------------------------------------------------ the wiring

    def test_the_window_wires_the_channel_to_its_own_toast(self):
        # Without this the rest is a channel nobody connected.
        ClosingWizardTests.serial += 1
        app = Adw.Application(
            application_id=('org.test.BitGnomeClosingWizard%d'
                            % ClosingWizardTests.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.backend = self.app.backend
        app.force_wizard = False
        window = MainWindow(app)
        self.addCleanup(window.destroy)
        said = []
        window.toast = lambda message, *a, **kw: said.append(message)
        try:
            wizard = window.open_wizard()
        except TypeError as exc:
            # Wrapped so the absent parameter reads as a failure rather
            # than an error: an ERROR says nobody measured anything.
            self.fail('the window opened the wizard with an argument its '
                      'constructor does not take: %s' % exc)
        self.assertIsNotNone(
            wizard, 'the window refused to open the wizard at all, so '
                    'this measures nothing: %r' % (said,))
        self.addCleanup(wizard.destroy)
        self.assertIsNotNone(
            getattr(wizard, 'on_problem', None),
            'the window opened the wizard without a way to be told that '
            'the partial backup is still in the destination')
        wizard.on_problem('la copia parcial sigue ahi')
        self.assertEqual(
            ['la copia parcial sigue ahi'], said,
            'the channel the window passed does not reach its toast: %r'
            % (said,))


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=2)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
