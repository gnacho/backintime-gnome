"""«Cifrar» died silently on a destination that cannot be listed (#438).

`destination_is_empty_or_initialized()` listed the folder outside its
`try`::

    if not any(entry.name not in PROBE_NAMES
               for entry in destination.iterdir()):      # <- not guarded
        return True

`exists()` and `is_dir()` answer False instead of raising, so they let an
unreadable directory straight through and `iterdir()` raised out of
whatever asked. #358 measured this raise already, but as a footnote: there
it «stops one line later, but not by design», and the fix went into
`list_snapshots_strict()` for the `backend.py` guards. The two UI callers
have nothing one line later - they are button handlers, so the exception
left the handler, GTK printed it to the console, and the screen did not
move.

Measured, each frontend against its own healthy control (a folder with
real content, which has a message of its own):

    EncryptionSetupDialog._apply   (encryption.py:295, 'clicked')
      [control: carpeta con datos] no lanza | en pantalla: 'Elige una carpeta…'
      [carpeta sin permiso       ] LANZA PermissionError | en pantalla: ''

    FirstRunWizard._go -> _apply   (wizard.py:483, 'clicked')
      [control: carpeta con datos] no lanza | dijo: 'Elige una carpeta…'
      [carpeta sin permiso       ] LANZA PermissionError | dijo: ''

So the button did nothing, twice, with no message anywhere - and on the
wizard that is the last step of the first run.

The third and fourth callers were checked and are safe:
`setup_ssh_gocryptfs` (`backend.py:1374`) is inside a `try/except
Exception`, and `setup_local_gocryptfs` (`backend.py:1486`) runs inside a
`Worker`, which catches and hands the exception to its `done` callback.

Answering False was not enough on its own: that says «Elige una carpeta
nueva o vacía», which blames the user for a folder that may well be empty.
So the listing is now a separate question, `destination_unreadable()`,
asked first and answered with the message the engine path already uses,
«No se puede abrir la carpeta de destino: {error}».

A file where a folder was expected now says «No es un directorio» instead
of «Elige una carpeta nueva o vacía», which is on purpose: it is the same
answer, only true.
"""
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import gi

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw      # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend                            # noqa: E402
from bitgnome.encryption import (                               # noqa: E402
    EncryptionSetupDialog, destination_is_empty_or_initialized,
    destination_unreadable)
from bitgnome.wizard import FirstRunWizard                      # noqa: E402

from helpers import (TestApp, find_widget_by_label,             # noqa: E402
                     isolated_home)

NOTE = 'no se puede abrir la carpeta de destino'


class Parent(Adw.Window):
    """A real window, because transient_for demands one."""

    def __init__(self, backend):
        super().__init__()
        self.backend = backend


class DestinationTestCase(unittest.TestCase):
    """Four destinations: one unreadable, three that must not change."""

    def setUp(self):
        self.home = isolated_home(self)
        self.base = Path(tempfile.mkdtemp())

        self.blind = self.base / 'sin-permiso'
        self.blind.mkdir()
        (self.blind / 'algo.txt').write_text('x')
        os.chmod(self.blind, 0o000)
        self.addCleanup(os.chmod, self.blind, stat.S_IRWXU)

        self.full = self.base / 'con-datos'
        self.full.mkdir()
        (self.full / 'informe.odt').write_text('x')

        self.empty = self.base / 'vacia'
        self.empty.mkdir()

        self.source = self.base / 'origen'
        self.source.mkdir()

        # The premise: this folder really cannot be listed. Without it the
        # whole file would pass over a destination that reads fine.
        with self.assertRaises(OSError):
            list(self.blind.iterdir())


class TheQuestionTests(DestinationTestCase):
    def test_the_suitability_check_no_longer_raises(self):
        """Because two of its callers are button handlers.

        Caught and turned into a failure rather than left to propagate: a
        test that ends in ERROR says the same thing less clearly, and the
        gate for this defect has to be a failure by assertion to count.
        """
        try:
            answer = destination_is_empty_or_initialized(str(self.blind))
        except OSError as problem:
            self.fail('the check raised instead of answering, which is how '
                      'it escaped two button handlers: %r' % (problem,))
        self.assertFalse(answer, 'an unreadable destination was offered as '
                                 'suitable for encryption')

    def test_the_listing_is_a_question_of_its_own(self):
        problem = destination_unreadable(str(self.blind))
        self.assertIsInstance(problem, OSError)
        self.assertIsInstance(problem.strerror, str,
                              'the message shown to the user comes from '
                              'strerror, so it has to be there')

    def test_a_readable_destination_is_not_reported(self):
        for label, path in (('vacía', self.empty), ('con datos', self.full)):
            with self.subTest(destination=label):
                self.assertIsNone(destination_unreadable(str(path)))

    def test_a_destination_that_is_not_there_yet_is_not_a_problem(self):
        """An ordinary new profile, as in `_unreadable_destination` (#358)."""
        self.assertIsNone(destination_unreadable(str(self.base / 'nada')))
        self.assertIsNone(destination_unreadable(''))

    def test_an_empty_destination_is_still_accepted(self):
        """None of this may turn a good destination into a problem."""
        self.assertTrue(destination_is_empty_or_initialized(str(self.empty)))

    def test_a_destination_with_data_is_still_refused(self):
        self.assertFalse(destination_is_empty_or_initialized(str(self.full)))


class TheDialogTests(DestinationTestCase):
    """`EncryptionSetupDialog._apply`, wired straight to 'clicked'."""

    def setUp(self):
        super().setUp()
        self.backend = Backend()
        self.parent = Parent(self.backend)
        self.addCleanup(self.parent.destroy)

    def apply_with(self, destination):
        dialog = EncryptionSetupDialog(self.parent)
        self.addCleanup(dialog.destroy)
        dialog.destination = str(destination)
        dialog.password_entry.set_text('secreto')
        dialog.password_confirm.set_text('secreto')
        dialog.error_label.set_text('')
        dialog._apply()
        return dialog.error_label.get_text()

    def test_the_button_does_not_die(self):
        try:
            self.apply_with(self.blind)
        except OSError as problem:
            self.fail('the handler raised out to GTK, which is how the '
                      'button came to do nothing at all: %r' % (problem,))

    def test_it_says_the_destination_cannot_be_opened(self):
        self.assertIn(NOTE, self.apply_with(self.blind).lower())

    def test_it_does_not_blame_the_user_for_a_folder_they_cannot_read(self):
        said = self.apply_with(self.blind).lower()
        self.assertNotIn('elige una carpeta nueva o vacía', said, said)

    def test_a_destination_with_data_still_gets_the_old_message(self):
        said = self.apply_with(self.full).lower()
        self.assertIn('elige una carpeta nueva o vacía', said, said)
        self.assertNotIn(NOTE, said, said)


class TheWizardTests(DestinationTestCase):
    """`FirstRunWizard._go` -> `_apply`, the last step of the first run."""

    def setUp(self):
        super().setUp()
        self.app = TestApp()

    def go_with(self, destination):
        wizard = FirstRunWizard(self.app)
        self.addCleanup(wizard.destroy)
        wizard.step = 3
        wizard._render()
        find_widget_by_label(wizard.card, 'Cifrar la copia').set_active(True)
        wizard.folders = [str(self.source)]
        wizard.destination = str(destination)
        wizard.destination_confirmed = str(destination)
        wizard.password_entry.set_text('secreto')
        wizard.password_confirm.set_text('secreto')
        said = []
        with mock.patch.object(type(wizard), '_toast',
                               lambda _self, message, *a, **k:
                               said.append(message)):
            wizard._go(5)
        return ' '.join(said).lower()

    def test_the_button_does_not_die(self):
        try:
            self.go_with(self.blind)
        except OSError as problem:
            self.fail('the last step of the first run raised out to GTK: '
                      '%r' % (problem,))

    def test_it_says_the_destination_cannot_be_opened(self):
        self.assertIn(NOTE, self.go_with(self.blind))

    def test_it_does_not_start_the_setup(self):
        """Saying something is not enough: it must not go on either."""
        with mock.patch.object(Backend, 'setup_local_gocryptfs') as setup:
            self.go_with(self.blind)
        self.assertEqual(0, setup.call_count,
                         'the encrypted setup was started on a destination '
                         'nobody could list')

    def test_a_destination_with_data_is_not_called_unreadable(self):
        """It gets a new folder inside instead of a refusal (#583)."""
        with mock.patch.object(Backend, 'setup_local_gocryptfs'), \
                mock.patch('bitgnome.wizard.Worker'):
            said = self.go_with(self.full)
        self.assertNotIn(NOTE, said, said)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DESTINATION_LISTING_TESTS_PASSED')
    else:
        raise SystemExit(1)
