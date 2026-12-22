"""The retention review must not promise what it never read (#342).

`retention.audit()` guards every getter it calls, deliberately: a report
that gives up because one optional field is missing is worse than one that
reports what it could read. The cost was a single return value that could
not tell "read it, nothing to report" from "could not read it at all", and
one caller that turned both into a sentence about the user's data:

    El motor no borrará ninguna instantánea

Measured before the fix, with a configuration that raises on every
attribute - the shape of an engine whose config API has moved, which is
what #270, #307 and #324 were all about:

    audit(hostile_cfg, three_snapshots)  ->  None
    audit(hostile_cfg, no_snapshots)     ->  None

Not an exception. None, and then a promise.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

import gi  # noqa: E402
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gio  # noqa: E402

import bitgnome.dialogs as dialogs  # noqa: E402
import bitgnome.window as window_module  # noqa: E402
from bitgnome import retention  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class Hostile:
    """An engine this app cannot talk to, which is a supported state.

    Three engine generations are supported on purpose, and the seams
    between them are where this repository's bugs have been. Raising on
    every attribute is the blunt version of a getter that moved.
    """

    def __getattr__(self, name):
        raise RuntimeError('incompatible engine: %s' % name)


class Sid:
    def __getattr__(self, name):
        raise RuntimeError('sid.%s' % name)


class AuditTests(unittest.TestCase):
    """What audit() returns, which is the half the window reads."""

    def test_an_unreadable_policy_is_not_reported_as_nothing_to_report(self):
        result = retention.audit(Hostile(), [Sid(), Sid(), Sid()])
        self.assertIs(
            result, retention.UNREADABLE,
            'an engine that answered nothing came back as None, which the '
            'window reads as "the engine will not delete any snapshot"')

    def test_audit_never_propagates_the_engine_s_failure(self):
        """It has to answer, not raise, and the answer has to be usable.

        Written because reverting the propagation in audit() made it walk
        on into `info['engine_inert']` with a sentinel in hand: a
        TypeError from inside the audit, which is a test erroring rather
        than a test failing, and reads as a broken test instead of a
        broken guard.
        """
        try:
            result = retention.audit(Hostile(), [Sid(), Sid()])
        except Exception as exc:  # noqa: BLE001
            self.fail('audit raised %s: %s. The window calls this on a '
                      'worker thread, where an exception becomes a toast '
                      'with no detail at best' % (type(exc).__name__, exc))
        self.assertIn(
            result, (None, retention.UNREADABLE),
            'audit returned something the window does not know how to '
            'read: %r' % (result,))

    def test_the_two_states_are_different_values(self):
        """The whole fix in one assertion.

        If these ever collapse back into the same value, the caller cannot
        tell them apart again however carefully it is written.
        """
        self.assertIsNot(retention.UNREADABLE, None)

    def test_state_says_which_of_the_two_it_is(self):
        self.assertIs(retention.state(Hostile()), retention.UNREADABLE)

        class RuleOff:
            def removeOldSnapshots(self):
                return (False, 0, 20)

        self.assertIsNone(
            retention.state(RuleOff()),
            'a profile with the age rule deliberately off is not an '
            'unreadable one, and the user gets told different things')

    def test_no_snapshots_still_reports_nothing_rather_than_unreadable(self):
        """Order matters: an empty profile is readable and empty.

        Checked because the unreadable branch sits next to the `not sids`
        one, and putting it first would relabel every fresh profile as a
        broken engine.
        """
        self.assertIsNone(retention.audit(Hostile(), []))


class WhatTheUserIsToldTests(unittest.TestCase):
    """The sentence itself, through the real window."""

    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.original_worker = window_module.Worker
        self.workers = []
        test = self

        class CapturedWorker:
            def __init__(self, work, done=None, *args, **kwargs):
                test.workers.append((work, done))

            def start(self):
                return None

        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore)

        WhatTheUserIsToldTests.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeRetentionUnreadable%d'
                            % WhatTheUserIsToldTests.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)

        self.said = []
        self.win.toast = lambda text, *a, **k: self.said.append(text)
        # review_retention returns early without these.
        self.win.sids = [Sid(), Sid()]
        self.win._retention_result = None

    def _restore(self):
        window_module.Worker = self.original_worker

    def _finish_with(self, result, error=None):
        self.win.review_retention()
        self.assertTrue(self.workers, 'no audit was started at all')
        _work, done = self.workers[-1]
        self.assertIsNotNone(done, 'the audit has no completion callback')
        done(result, error)
        return ' | '.join(self.said)

    def test_an_unreadable_policy_does_not_promise_anything(self):
        said = self._finish_with(retention.UNREADABLE)
        self.assertNotIn(
            'no borrará', said,
            'the app told the user nothing would be deleted, having read '
            'no policy at all: %r' % said)
        self.assertTrue(said, 'it said nothing, so the button looks broken')

    def test_a_failed_audit_does_not_promise_anything_either(self):
        said = self._finish_with(None, RuntimeError('the worker raised'))
        self.assertNotIn(
            'no borrará', said,
            'an exception from the audit was reported as good news: %r'
            % said)

    def test_a_policy_that_really_removes_nothing_still_says_so(self):
        """The true version of the sentence has to survive the fix.

        With the age rule off and no space rules the engine genuinely
        removes nothing, and that is worth saying. A fix that silenced
        this would have traded a false statement for a missing one.
        """
        said = self._finish_with(None)
        self.assertIn('no borrará', said,
                      'the honest version of the message was lost: %r' % said)

    def test_the_two_outcomes_do_not_say_the_same_thing(self):
        unreadable = self._finish_with(retention.UNREADABLE)
        self.said.clear()
        self.win._retention_result = None
        nothing = self._finish_with(None)
        self.assertNotEqual(
            unreadable, nothing,
            'both outcomes produce the same sentence, which is the bug '
            'with extra steps')


class TheBackgroundCheckTests(unittest.TestCase):
    """The other caller of audit(), which #342 left behind (#392).

    `review_retention` above handles all three answers. The periodic check
    in `_schedule_retention` handled two: `UNREADABLE` is an `object()`,
    not `None`, so it went past `if error or result is None` and was then
    subscripted. Measured with a config whose `removeOldSnapshots()`
    raises:

        el callback de fondo reviento   : TypeError: 'object' object is
                                          not subscriptable
        _retention_result quedo en      : el CENTINELA UNREADABLE
        "Revisar retencion" reviento    : AttributeError: 'object' object
                                          has no attribute 'get'
        avisos mostrados al usuario     : []

    Two failures, and the second is the one that reached the user. The
    first happens inside a `GLib.idle_add` callback, so it prints a
    traceback and is otherwise swallowed - but the sentinel was stored on
    the line before it, so `review_retention` saw a non-None cache, decided
    the answer was already known, and handed the sentinel to
    `RetentionDialog`. Clicking "Revisar retención" produced no dialog and
    no message at all, when there was a perfectly good sentence for the
    situation one branch away.
    """

    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.original_worker = window_module.Worker
        self.workers = []
        test = self

        class CapturedWorker:
            def __init__(self, work, done=None, *args, **kwargs):
                test.workers.append((work, done))

            def start(self):
                return None

        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore)

        TheBackgroundCheckTests.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeRetentionBackground%d'
                            % TheBackgroundCheckTests.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)

        self.said = []
        self.win.toast = lambda text, *a, **k: self.said.append(text)
        self.win.cfg = Hostile()
        self.win.sids = [Sid(), Sid()]
        self.win._retention_result = None
        self.win._retention_last = 0

        self.opened = []
        self.original_dialog = dialogs.RetentionDialog
        dialogs.RetentionDialog = self._spy_dialog
        self.addCleanup(self._restore_dialog)

    def _restore(self):
        window_module.Worker = self.original_worker

    def _restore_dialog(self):
        dialogs.RetentionDialog = self.original_dialog

    def _spy_dialog(self, parent, result, on_settings=None):
        self.opened.append(result)

        class Opened:
            def present(self_inner):
                return None

        return Opened()

    def _background_pass(self, result=retention.UNREADABLE, error=None):
        """Run the periodic check and hand it ``result``, as Worker would."""
        self.workers.clear()
        self.win._schedule_retention(force=True)
        self.assertTrue(self.workers, 'the periodic check never started')
        _work, done = self.workers[-1]
        self.assertIsNotNone(done, 'the periodic check has no callback')
        try:
            done(result, error)
        except Exception as exc:  # noqa: BLE001
            self.fail(
                'the periodic check raised %s: %s. It runs inside a '
                'GLib.idle_add callback, so this is a traceback on stderr '
                'and a half-updated window, not a crash anyone sees'
                % (type(exc).__name__, exc))

    def test_the_audit_really_does_answer_unreadable_here(self):
        """The premise, so the rest cannot pass against a straw man."""
        self.win._schedule_retention(force=True)
        self.assertTrue(self.workers)
        work, _done = self.workers[-1]
        self.assertIs(
            work(), retention.UNREADABLE,
            'this fixture does not reproduce the state the guard is for')

    def test_the_background_check_survives_an_unreadable_policy(self):
        self._background_pass()

    def test_an_unreadable_policy_is_not_cached_as_a_report(self):
        self._background_pass()
        self.assertIsNone(
            self.win._retention_result,
            'the sentinel was cached as if it were a report, so the next '
            'reader takes it for one')

    def test_the_background_check_does_not_interrupt_with_it(self):
        """Deliberate: this check only speaks when it has something to say.

        "Could not read the policy" is not worth a toast every five
        minutes, and an empty cache is what lets the explicit review ask
        again and say it once, when the user asks.
        """
        self._background_pass()
        self.assertEqual(
            self.said, [],
            'the periodic check started interrupting with something it was '
            'not asked about: %r' % (self.said,))

    def test_the_user_still_gets_an_answer_after_the_background_check(self):
        """The end of the measured chain, which is what the user saw.

        Before: silence. The background pass poisoned the cache,
        review_retention read it as a cached report, and the dialog died on
        `.get`.
        """
        self._background_pass()
        self.win.review_retention()
        work, done = self.workers[-1]
        done(work(), None)
        self.assertTrue(
            self.said,
            'the user clicked "Revisar retención" and was told nothing at '
            'all - no dialog, no message')
        self.assertEqual(
            self.opened, [],
            'a dialog was opened on an answer that was never read')

    def test_the_dialog_is_never_opened_on_the_sentinel(self):
        """Second line of defence, and the one the dialog depends on.

        `review_retention` gates on `is not None` alone, so whatever ends
        up in the cache reaches `RetentionDialog`, which reads it as a
        mapping (`dialogs.py:532`).
        """
        self.win._retention_result = retention.UNREADABLE
        try:
            self.win._show_retention()
        except Exception as exc:  # noqa: BLE001
            self.fail('showing the report raised %s: %s'
                      % (type(exc).__name__, exc))
        self.assertEqual(
            self.opened, [],
            'the sentinel was handed to the dialog, which reads it as a '
            'mapping and fails on .get')
        self.assertTrue(self.said, 'it said nothing either')
        self.assertNotIn(
            'No hay instantáneas fuera de retención', self.said,
            'an unreadable policy was reported as a readable one with '
            'nothing in it, which is #342 in the other caller')

    def test_a_real_report_still_opens_the_dialog(self):
        """The guards must not swallow the case they sit in front of."""
        report = {'age_disabled': False, 'engine_inert': False, 'label': '',
                  'cutoff': None, 'doomed': ['a'], 'lost': [], 'superseded': 0,
                  'scanned': 1, 'complete': True, 'reason': None,
                  'space_rules': []}
        self.win._retention_result = report
        self.win._show_retention()
        self.assertEqual(
            self.opened, [report],
            'a real report no longer reaches the dialog, so the fix cost '
            'the feature')


class AnUnreadableDestinationTests(unittest.TestCase):
    """The third shape of the same bug (#396).

    #342 was a promise about the user's data made from no evidence. #392
    was a policy that could not be read being reported as a readable one.
    This is a destination that could not be read being reported as a
    destination with nothing in it.

    `list_snapshots()` swallows a destination that will not answer: it
    sets `backend.destination_problem` and returns `[]`
    (`backend.py:2855-2866`). So an empty list means either "no backups" or
    "cannot see the backups". `_update_hero` already refuses to confuse the
    two, in as many words - "saying that over a disk with years of
    snapshots on it is a lie". Measured in the state an unplugged disk
    leaves behind, in the same window at the same moment:

        el heroe dice            : 'No se puede leer el destino'
        "Revisar retencion" dice : 'Todavía no hay instantáneas'

    One of those is false, and it is the one answering a direct question
    about what is about to be deleted.
    """

    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.original_worker = window_module.Worker
        self.workers = []
        test = self

        class CapturedWorker:
            def __init__(self, work, done=None, *args, **kwargs):
                test.workers.append((work, done))

            def start(self):
                return None

        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore)

        AnUnreadableDestinationTests.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeUnreadableDestination%d'
                            % AnUnreadableDestinationTests.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)

        self.said = []
        self.win.toast = lambda text, *a, **k: self.said.append(text)
        self.win._retention_result = None
        self.win.backend.destination_problem = None

    def _restore(self):
        window_module.Worker = self.original_worker

    def _review(self, sids, problem):
        self.win.sids = list(sids)
        self.win.backend.destination_problem = problem
        self.said.clear()
        self.workers.clear()
        self.win.review_retention()
        return ' | '.join(self.said)

    def test_an_unreadable_destination_is_not_reported_as_an_empty_one(self):
        said = self._review([], 'No se pudo montar el destino')
        self.assertNotIn(
            'Todavía no hay instantáneas', said,
            'the app told the user their destination was empty when it '
            'could not read it at all: %r' % said)
        self.assertTrue(
            said, 'it said nothing, so the button looks broken instead')

    def test_the_two_states_do_not_say_the_same_thing(self):
        """The property worth holding, rather than a particular wording.

        #342 came back in a second caller because what was pinned was a
        sentence and not the distinction.
        """
        unreadable = self._review([], 'No se pudo montar el destino')
        empty = self._review([], None)
        self.assertNotEqual(
            unreadable, empty,
            'an unreadable destination and an empty one produce the same '
            'sentence, which is the bug with extra steps')

    def test_a_genuinely_empty_destination_still_says_so(self):
        """The honest version of the message has to survive the fix."""
        said = self._review([], None)
        self.assertIn(
            'Todavía no hay instantáneas', said,
            'a destination that really is empty stopped being reported as '
            'empty: %r' % said)

    def test_a_stale_problem_does_not_block_a_destination_that_answered(self):
        """The cost of the fix, if it were written as `if problem:`.

        `destination_problem` is sticky - it is cleared on the next
        successful read - so a guard that ignores whether the snapshots
        arrived would refuse to audit a destination that just answered.
        """
        self._review([Sid(), Sid()], 'No se pudo montar el destino')
        self.assertTrue(
            self.workers,
            'the audit never started for a destination that returned '
            'snapshots, because a stale problem was treated as the whole '
            'answer')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
