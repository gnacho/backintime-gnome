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


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
