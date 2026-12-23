"""`created` is computed from the newest point, not the oldest (#452).

``newest_snapshot_path(sids)`` returns ``sids[0].path()`` and documents
that ``sids`` is newest first, the order ``list_snapshots()`` returns.
``window.take_snapshot()`` handed it ``self.chrono``, which is
``list(reversed(self.sids))`` - «oldest first, timeline order», as
window.py:241 says. So the window recorded the *oldest* snapshot as "the
newest one before the copy", and ``snapshot_was_created()`` then compared
the real newest against it, found them different, and said a snapshot had
been created.

Measured, a copy that wrote nothing:

    existing copies   before per window   before correct   says created
    0                 None                None             False
    1                 ...20261229         ...20261229      False
    2                 ...20261228         ...20261229      True
    3                 ...20261227         ...20261229      True
    9                 ...20261221         ...20261229      True

One copy or none was right by accident: the first element and the last are
the same one. From the second copy onwards ``created`` was True whatever
had happened.

Two branches of after_done() read it. The engine does not write a snapshot
identical to the previous one - it removes the candidate and reports
success (2.0.0-rc2, snapshots.py:1049-1082) - which is what
``elif not created`` exists to report, and that branch was unreachable with
two or more copies: «Punto en el tiempo creado» over a copy that saved
nothing. And a stopped copy was told «La copia terminó antes de poder
detenerla» instead of «Copia detenida. No se guardó nada».

Both halves were already tested and the defect lived between them:
test_delete_and_created.py pins the function with newest-first lists, which
is the contract it keeps, and test_copy_created_nothing.py pins what the
user is told but *injects* the verdict (``self._report([old],
created=False)``). Nothing pinned the order of the list the window passes
in, which was the one thing that was wrong - so this measures the verdict
the window computes, by running the worker that computes it.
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
from bitgnome.backend import Backend, newest_snapshot_path  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class FakeSid:
    """A snapshot id: a name, a path and nothing that lies about either."""

    failed = False

    def __init__(self, name):
        self.name = name

    def path(self, *_args, **_kwargs):
        return '/destino/backintime/' + self.name

    def displayName(self):          # noqa: N802  - the core's spelling
        return self.name

    def __str__(self):
        return self.name

    def __repr__(self):
        return 'FakeSid(%s)' % self.name


def copies(count):
    """``count`` snapshots, newest first, the way the core returns them."""
    return [FakeSid('202612%02d-120000-000' % (29 - n)) for n in range(count)]


class CopyVerdictTestCase(unittest.TestCase):
    """A copy driven through the window up to the verdict it computes."""

    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.workers = []
        test = self

        class CapturedWorker:
            """Hold the callbacks instead of running them.

            Running the real backup here would measure rsync; what is under
            test is the verdict the window reaches.
            """

            def __init__(self, work, done=None, *args, **kwargs):
                test.workers.append((work, done))

            def start(self):
                return None

        self.original_worker = window_module.Worker
        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore)

        CopyVerdictTestCase.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeCopySavedNothing%d'
                            % CopyVerdictTestCase.serial),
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

    def show(self, sids):
        """Put a list on screen the way the window does.

        self.sids is newest first and self.chrono is its reverse: set
        together, because a fixture that sets only one of them would be
        measuring a window that cannot exist.
        """
        self.win.sids = list(sids)
        self.win.chrono = list(reversed(self.win.sids))
        return self.win.sids

    def verdict(self, before, after):
        """What the window decides, with ``after`` in the destination.

        Returns ``(created, what_the_user_was_told)``. The second worker is
        run rather than faked: it is the one that computes the verdict.
        """
        self.show(before)
        self.app.backend.list_snapshots = lambda *a, **kw: list(after)
        self.said.clear()
        self.workers.clear()

        self.win.take_snapshot()
        self.assertTrue(self.workers, 'the copy never started')
        _work, done = self.workers[0]

        self.workers.clear()
        done(None, None)            # no error text, no exception
        self.assertTrue(self.workers,
                        'the result was never read off the main thread')
        work_after, after_done = self.workers[0]

        result = work_after()
        self.assertEqual(3, len(result),
                         'the worker no longer answers (fresh, created, '
                         'discard_error)')
        after_done(result, None)
        return result[1], ' | '.join(self.said)


class TheWindowsOwnListsTests(CopyVerdictTestCase):
    """The invariant everything below depends on."""

    def test_the_two_lists_run_in_opposite_directions(self):
        sids = self.show(copies(3))
        self.assertEqual(sids[0].path(), self.win.chrono[-1].path(),
                         'premise: chrono is sids reversed')
        self.assertNotEqual(
            sids[0].path(), self.win.chrono[0].path(),
            'premise: with three copies the ends are different, which is '
            'what makes handing over the wrong list visible')

    def test_the_newest_on_screen_is_the_newest_the_core_returned(self):
        self.show(copies(3))
        self.assertEqual(
            newest_snapshot_path(self.win.sids), self.win._newest_path(),
            'the window disagrees with the core about which point is the '
            'newest one')

    def test_with_nothing_on_screen_there_is_no_newest(self):
        self.show([])
        self.assertIsNone(self.win._newest_path(),
                          'control: an empty destination has no newest '
                          'point')


class TheVerdictTests(CopyVerdictTestCase):
    """What the window concludes about a copy that wrote nothing."""

    def test_several_copies_and_nothing_new_is_not_a_new_point(self):
        existing = copies(3)
        created, _said = self.verdict(existing, existing)
        self.assertFalse(
            created,
            'a copy that wrote nothing was called a point in time created, '
            'because the window compared against the oldest snapshot')

    def test_two_copies_and_nothing_new_is_not_a_new_point(self):
        # Two is the smallest number where the first and last element
        # differ, so it is where the defect starts.
        existing = copies(2)
        created, _said = self.verdict(existing, existing)
        self.assertFalse(created, 'two copies is where this began')

    def test_one_copy_and_nothing_new_is_not_a_new_point(self):
        # Control: this one was right even before the fix, by accident.
        existing = copies(1)
        created, _said = self.verdict(existing, existing)
        self.assertFalse(created, 'control: one copy was already right')

    def test_a_real_new_copy_is_still_detected(self):
        existing = copies(3)
        fresh = [FakeSid('20261230-120000-000')] + existing
        created, _said = self.verdict(existing, fresh)
        self.assertTrue(created,
                        'control: a copy that did write a point must be '
                        'reported as one')

    def test_the_first_copy_ever_is_detected(self):
        fresh = copies(1)
        created, _said = self.verdict([], fresh)
        self.assertTrue(created, 'control: the first copy counts')

    def test_retention_removing_an_old_point_is_not_mistaken_for_nothing(self):
        # The case #279 was about: the copy succeeded and retention removed
        # an old point in the same pass, so the count does not move.
        existing = copies(3)
        fresh = [FakeSid('20261230-120000-000')] + existing[:-1]
        created, _said = self.verdict(existing, fresh)
        self.assertTrue(created,
                        'control: counting would call this "nothing saved"')


class WhatTheUserIsToldTests(CopyVerdictTestCase):
    """The verdict has to reach the sentence, not just the variable."""

    def test_a_copy_that_saved_nothing_says_nothing_changed(self):
        existing = copies(3)
        _created, said = self.verdict(existing, existing)
        self.assertNotIn(
            'Punto en el tiempo creado', said,
            'the app claimed a point in time was created by a copy that '
            'wrote nothing: %r' % said)
        self.assertTrue(said, 'it said nothing at all')

    def test_a_copy_that_saved_something_still_says_so(self):
        existing = copies(3)
        fresh = [FakeSid('20261230-120000-000')] + existing
        _created, said = self.verdict(existing, fresh)
        self.assertIn('Punto en el tiempo creado', said,
                      'control: a real copy must still be announced')

    def test_the_two_outcomes_do_not_say_the_same_thing(self):
        """The property worth holding, rather than a wording."""
        existing = copies(3)
        _c1, nothing = self.verdict(existing, existing)
        _c2, something = self.verdict(
            existing, [FakeSid('20261230-120000-000')] + existing)
        self.assertNotEqual(
            nothing, something,
            'a copy that saved nothing and one that saved a point are '
            'announced with the same sentence')


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=2)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
