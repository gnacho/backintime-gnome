"""A copy is not called "nothing to copy" when the destination went away (#454).

A copy that finished, followed by a destination that can no longer be read,
was announced with the sentence meant for a copy that found nothing to do:

    Nada que copiar: no ha cambiado nada desde la última copia

Measured, driven through the window with three copies on screen and the
engine reporting no error:

                          destination readable   destination unreadable
    destination_problem   None                   'Transport endpoint ...'
    copies read after     3                      0
    created               False                  False
    the app said          Nada que copiar...     Nada que copiar...

The same sentence, word for word, for "everything is fine and there was
nothing to save" and for "the copy is over and I cannot see the
destination".

How it is reached, each step read in the source: take_snapshot() returns
None whenever the engine reported no error (backend.py:3331); the engine
unmounts at the end of a backup and a remount that fails afterwards is
swallowed with logger.debug and does not change that value
(backend.py:3327-3330); and list_snapshots() swallows a destination that
will not answer, setting destination_problem and returning []. So
`created` is False - correctly, nothing can be shown to have been created -
and after_done() fell into `elif not created`.

The branch's own comment suspected this and guarded the wrong shape: it
reasoned about `fresh is None`, which indeed only happens when the worker
raised. The shape this failure has is `fresh == []` with
destination_problem set and discard_error None.

The front page already refuses to confuse "no backups" with "cannot see the
backups" (_update_hero), and so does review_retention. This is the same
distinction, owed by the toast at the end of a copy, which is when the user
is actually looking.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import window as window_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402

PROBLEM = 'No se pudo leer el destino: Transport endpoint is not connected'


class FakeSid:
    """A snapshot id: a name, a path, and nothing that lies about either."""

    failed = False

    def __init__(self, name):
        self.name = name

    def path(self, *_args, **_kwargs):
        return '/destino/backintime/' + self.name

    def displayName(self):          # noqa: N802  - the core's spelling
        return self.name

    def __str__(self):
        return self.name


def copies(count):
    """``count`` snapshots, newest first, the way the core returns them."""
    return [FakeSid('202612%02d-120000-000' % (29 - n)) for n in range(count)]


class EndOfCopyTestCase(unittest.TestCase):
    """A copy driven through the window up to what it tells the user."""

    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.workers = []
        test = self

        class CapturedWorker:
            def __init__(self, work, done=None, *args, **kwargs):
                test.workers.append((work, done))

            def start(self):
                return None

        self.original_worker = window_module.Worker
        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore)

        EndOfCopyTestCase.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeUnreadableDestination%d'
                            % EndOfCopyTestCase.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)

        self.said = []
        self.win.toast = lambda text, *a, **k: self.said.append(text)

    def _restore(self):
        window_module.Worker = self.original_worker

    def finish(self, on_screen, after, problem=None):
        """Finish a copy and return what the user was told.

        ``problem`` is what list_snapshots() leaves behind when the
        destination will not answer: it sets destination_problem and
        returns [], without raising, which is the whole point.
        """
        self.win.sids = list(on_screen)
        self.win.chrono = list(reversed(self.win.sids))
        self.app.backend.list_snapshots = lambda *a, **kw: list(after)
        self.app.backend.destination_problem = problem

        self.said.clear()
        self.workers.clear()
        self.win.take_snapshot()
        self.assertTrue(self.workers, 'the copy never started')
        _work, done = self.workers[0]

        self.workers.clear()
        done(None, None)            # the engine reported no error
        self.assertTrue(self.workers,
                        'the result was never read off the main thread')
        work_after, after_done = self.workers[0]
        result = work_after()
        self.assertIsNone(result[2],
                          'premise: no exception, so discard_error is None '
                          'and the failure does not take the branch above')
        after_done(result, None)
        return ' | '.join(self.said)


class ThePremiseTests(EndOfCopyTestCase):
    """What has to be true for the guard to be trustworthy at all."""

    def test_a_good_read_clears_the_problem(self):
        # Otherwise a stale problem from an earlier read would turn every
        # later copy into a destination failure - the same lie pointing the
        # other way, which backend.py:3078-3082 already guards.
        #
        # The real read is the one that has to clear it, so nothing is
        # replaced here: the clearing lives inside list_snapshots_strict(),
        # and the first version of this test stubbed that very function and
        # therefore measured its own double. An isolated home has no
        # destination configured, which still counts as a destination that
        # answered - the empty list is the answer.
        self.app.backend.destination_problem = PROBLEM
        listed = self.app.backend.list_snapshots()
        self.assertEqual([], listed,
                         'premise: an isolated home has no copies to read')
        self.assertIsNone(self.app.backend.destination_problem,
                          'premise: the problem does not survive a read '
                          'that worked')

    def test_an_unreadable_destination_answers_empty_without_raising(self):
        def boom(*_a, **_kw):
            raise OSError('Transport endpoint is not connected')

        self.app.backend.destination_problem = None
        self.app.backend.list_snapshots_strict = boom
        self.assertEqual([], self.app.backend.list_snapshots(),
                         'premise: the failure is swallowed into an empty '
                         'list')
        self.assertTrue(self.app.backend.destination_problem,
                        'premise: and recorded where the window can see it')


class WhatTheUserIsToldTests(EndOfCopyTestCase):
    """The two situations must not share a sentence."""

    def test_an_unreadable_destination_is_not_called_nothing_to_copy(self):
        said = self.finish(copies(3), [], problem=PROBLEM)
        self.assertNotIn(
            'Nada que copiar', said,
            'the app said nothing had changed about a destination it could '
            'not read: %r' % said)
        self.assertTrue(said, 'it said nothing at all')

    def test_the_reason_reaches_the_user(self):
        said = self.finish(copies(3), [], problem=PROBLEM)
        self.assertIn('Transport endpoint', said,
                      'the user is told something went wrong without being '
                      'told what: %r' % said)

    def test_a_copy_that_really_found_nothing_still_says_so(self):
        existing = copies(3)
        said = self.finish(existing, existing)
        self.assertIn('Nada que copiar', said,
                      'control: the honest case must keep its sentence')

    def test_a_copy_that_saved_something_still_says_so(self):
        existing = copies(3)
        said = self.finish(existing,
                           [FakeSid('20261230-120000-000')] + existing)
        self.assertIn('Punto en el tiempo creado', said,
                      'control: a real copy must still be announced')

    def test_the_two_outcomes_do_not_say_the_same_thing(self):
        """The property worth holding, rather than a wording."""
        existing = copies(3)
        nothing = self.finish(existing, existing)
        unreadable = self.finish(copies(3), [], problem=PROBLEM)
        self.assertNotEqual(
            nothing, unreadable,
            'a destination that is fine with nothing to save and a '
            'destination that cannot be read are announced with the same '
            'sentence')

    def test_an_empty_destination_with_no_problem_is_still_nothing_to_copy(self):
        # The guard must key on the problem and not on the empty list: a
        # destination that is readable and genuinely empty is not a failure.
        said = self.finish([], [], problem=None)
        self.assertIn('Nada que copiar', said,
                      'an empty but readable destination was reported as a '
                      'failure: %r' % said)


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=2)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
