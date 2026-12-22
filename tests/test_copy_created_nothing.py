"""A copy that wrote nothing must not be reported as one that did (#398).

The engine refuses to write a snapshot identical to the previous one: it
removes the candidate and reports success (2.0.0-rc2,
``snapshots.py:1049-1082``, beside a commented-out
``# else: logger.warning("No new backup")``). That is upstream's design.
The app only has to say so.

Measured before the fix, two real backups in a row with nothing touched in
between::

    == copia 2 ==
      ids                  : ['20261222-225549-948'] -> ['20261222-225549-948']
      snapshot_was_created : False
      la app dice          : 'Punto en el tiempo creado'

Same snapshot id either side, `snapshot_was_created()` saying ``False``,
and a toast claiming a point in time was created with a "Ver ahora" that
opens the *old* snapshot as if it were new. The answer was already in hand:
``after_done`` computes ``created`` one line up and only consulted it in
the two "copia detenida" branches.

Fourth shape of the same defect - #342 a promise made from no evidence,
#392 a policy that could not be read reported as readable, #396 a
destination that could not be read reported as empty - and the one hit
most often, because pressing the button twice is an ordinary thing to do.
Someone checking that their backups work is told a point was created, sees
nothing new in the list, and cannot tell a lie from a broken backup.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import window as window_module  # noqa: E402
from bitgnome.backend import Backend, snapshot_was_created  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class WhatTheUserIsToldAfterACopyTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.original_worker = window_module.Worker
        self.workers = []
        test = self

        class CapturedWorker:
            """Hold the callbacks instead of running them.

            The reporting branch is the unit under test; running the real
            backup here would measure rsync.
            """

            def __init__(self, work, done=None, *args, **kwargs):
                test.workers.append((work, done))

            def start(self):
                return None

        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore)

        WhatTheUserIsToldAfterACopyTests.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeCopyCreatedNothing%d'
                            % WhatTheUserIsToldAfterACopyTests.serial),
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

    def _report(self, fresh, created, discard_error=None, read_error=None):
        """Run a copy up to the point where the result is reported.

        Returns what the user was told.
        """
        self.said.clear()
        self.workers.clear()
        self.win.take_snapshot()
        self.assertTrue(self.workers, 'the copy never started')
        _work, done = self.workers[0]

        self.workers.clear()
        done(None, None)       # no error text, no exception
        self.assertTrue(
            self.workers,
            'the result was never read off the main thread, so there is '
            'nothing to report')
        _after, after_done = self.workers[0]

        result = (None if read_error is not None
                  else (fresh, created, discard_error))
        after_done(result, read_error)
        return ' | '.join(self.said)

    def test_a_copy_that_wrote_nothing_is_not_called_a_point_created(self):
        old = mock.Mock(path=lambda: 'old')
        said = self._report([old], created=False)
        self.assertNotIn(
            'Punto en el tiempo creado', said,
            'the app claimed a point in time was created by a copy that '
            'wrote nothing: %r' % said)
        self.assertTrue(
            said, 'it said nothing at all, so the copy looks unfinished')

    def test_the_two_outcomes_do_not_say_the_same_thing(self):
        """The property worth holding, rather than a wording.

        #342 came back in a second caller because a sentence was pinned
        instead of the distinction.
        """
        old = mock.Mock(path=lambda: 'old')
        new = mock.Mock(path=lambda: 'new')
        wrote_nothing = self._report([old], created=False)
        wrote_something = self._report([new, old], created=True)
        self.assertNotEqual(
            wrote_nothing, wrote_something,
            'a copy that saved something and a copy that saved nothing '
            'produce the same sentence, which is the bug with extra steps')

    def test_a_copy_that_wrote_something_still_says_so(self):
        """The honest version of the message has to survive the fix."""
        new = mock.Mock(path=lambda: 'new')
        said = self._report([new], created=True)
        self.assertIn(
            'Punto en el tiempo creado', said,
            'a copy that really created a snapshot stopped being reported '
            'as such: %r' % said)

    def test_a_listing_that_failed_is_not_called_nothing_to_copy(self):
        """The order of the branches, which is what keeps this honest.

        A read that failed also leaves `created` False, for a different
        reason, and "nothing has changed" would be a second false claim on
        top of a failure. A guard inside this branch was tried and could
        not be made to fail: `list_snapshots()` returns `[]` and not
        `None`, so the only way to get no list at all is the worker
        raising, which sets `discard_error` and is claimed by the branch
        above. So what has to hold is the order, and this says so.
        """
        said = self._report(None, created=False,
                            read_error=OSError('destino ilegible'))
        self.assertNotIn(
            'no ha cambiado nada', said,
            'a copy whose result could not be read was reported as a copy '
            'with nothing to do: %r' % said)

    def test_the_verdict_itself_comes_from_the_snapshot_list(self):
        """The other half, so the branch cannot drift from its evidence.

        A check that only reads the reporting branch would pass with a
        `created` that is computed wrongly.
        """
        old = mock.Mock(path=lambda: 'old')
        new = mock.Mock(path=lambda: 'new')
        self.assertFalse(
            snapshot_was_created('old', [old]),
            'an unchanged list was read as a new snapshot')
        self.assertTrue(
            snapshot_was_created('old', [new, old]),
            'a genuinely new snapshot was read as nothing to do')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('COPY_CREATED_NOTHING_TESTS_PASSED')
    else:
        raise SystemExit(1)
