"""The retention card is where someone reads whether this app deletes
their backups, so it must not say "no limit" when there is one (#400).

Two false claims, both measured in a real window.

A policy the engine would not answer used to read the same as a policy
that is switched off. `retention.state()` goes out of its way to keep
those apart, and says why: "deliberately not the same value, because the
only caller turned both into a promise that nothing would be deleted
(#342)". The card re-read `removeOldSnapshots()` itself and made exactly
that conflation::

    == politica ILEGIBLE ==   retention.state() -> UNREADABLE
      la tarjeta dice   -> 'Retención · <b>sin límite</b>'
    == regla DESACTIVADA ==   retention.state() -> None
      la tarjeta dice   -> 'Retención · <b>sin límite</b>'

And the age rule is not the only rule. The core runs three more and ships
two of them enabled - `minFreeSpace() -> (True, 1, 20)` on a clean config -
so "sin límite" over an armed destination is the same false reassurance
`space_rules()` describes this frontend having given before: "it told the
user there was no retention while the engine deleted the oldest snapshots
as soon as the destination ran low".

What is pinned here is the distinctions, not the wording: #342 came back
in a second caller (#396, and this card) because what had been pinned was
a sentence.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import retention  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class Wrapped:
    """A cfg with one answer replaced, everything else the real thing."""

    def __init__(self, wrapped):
        self._wrapped = wrapped

    def __getattr__(self, name):
        return getattr(self._wrapped, name)


class Unreadable(Wrapped):
    def removeOldSnapshots(self):
        raise RuntimeError('el motor no contesta')


class AgeRuleOff(Wrapped):
    def removeOldSnapshots(self):
        return (False, 1, 20)


class NothingWillBeRemoved(AgeRuleOff):
    """The age rule off *and* every space rule disarmed.

    The only state in which "sin límite" is true.
    """

    def minFreeSpace(self):
        return (False, 1, 20)

    def minFreeInodesEnabled(self):
        return False

    def smartRemove(self):
        return (False, 0, 0, 0, 0)


class TheRetentionCardTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        TheRetentionCardTests.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeRetentionCard%d'
                            % TheRetentionCardTests.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        self.real = self.win.cfg

    def _card(self, wrapper):
        self.win.cfg = wrapper(self.real)
        try:
            return self.win._retention_text()
        finally:
            self.win.cfg = self.real

    def test_a_policy_that_could_not_be_read_is_not_called_unlimited(self):
        card = self._card(Unreadable)
        self.assertNotIn(
            'sin límite', card,
            'a retention policy the engine would not answer was shown as '
            'no retention at all, which is a promise nothing will be '
            'deleted: %r' % card)

    def test_unreadable_and_switched_off_do_not_read_the_same(self):
        """The distinction, which is the thing that keeps being lost."""
        self.assertNotEqual(
            self._card(Unreadable), self._card(AgeRuleOff),
            'a policy that could not be read and a policy that is off '
            'produce the same card, which is #342 again')

    def test_the_space_rules_count_as_a_limit(self):
        """`minFreeSpace` and `minFreeInodes` ship enabled."""
        armed = retention.space_rules(self.real)
        self.assertTrue(
            armed,
            'this check says nothing unless the engine really arms space '
            'rules on a clean config')
        card = self._card(AgeRuleOff)
        self.assertNotIn(
            'sin límite', card,
            'the age rule being off was shown as no limit while %d space '
            'rule(s) were armed to delete the oldest snapshots: %r'
            % (len(armed), card))

    def test_a_destination_nothing_will_touch_still_says_so(self):
        """The honest version of the message has to survive the fix."""
        card = self._card(NothingWillBeRemoved)
        self.assertIn(
            'sin límite', card,
            'a profile with every removal rule off stopped being reported '
            'as unlimited: %r' % card)

    def test_a_real_policy_is_still_shown_as_itself(self):
        """The common case: the card keeps naming the age rule."""
        state = retention.state(self.real)
        if not isinstance(state, dict):
            self.skipTest('this engine ships with the age rule off')
        card = self.win._retention_text()
        self.assertIn(
            state['label'], card,
            'the card stopped showing the age rule it is there to show: '
            '%r' % card)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_CARD_TESTS_PASSED')
    else:
        raise SystemExit(1)
