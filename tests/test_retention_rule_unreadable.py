"""A deletion rule we could not read is not a rule that is switched off.

`space_rules()` read each rule's switch and its numbers in one go, inside
a `try/except: pass`. The core converts those numbers - `int(self[...])`
in konfig.py - so one stored value it cannot parse raised, and the rule
left the list exactly the way a disarmed rule leaves it. `window.py` reads
that list as a yes/no, so it then said there was no limit at all.

Measured on one profile, changing a single value in the config file:

    == regla de edad apagada, inodos apagados, espacio libre LEGIBLE ==
      space_rules -> ['free_space']
      la tarjeta dice: 'Retención · <b>solo por espacio libre</b>'
    == lo mismo pero con el valor de espacio libre ILEGIBLE ==
      space_rules -> []
      state() es UNREADABLE? False
      la tarjeta dice: 'Retención · <b>sin límite</b>'
      minFreeSpaceEnabled del motor: True

The last line is the point: the rule is armed and the engine says so with
a getter that reads a boolean and does not convert anything. The only
thing that could not be read was the threshold, and the frontend threw
away the rule along with it.

The proof that this was a mistake rather than a decision is in the same
module. `state()` keeps a separate UNREADABLE on purpose - "deliberately
not the same value, because the only caller turned both into a promise
that nothing would be deleted (#342)" - and `space_rules()`'s own
docstring describes this very symptom as the bug it was written to fix.
One function refuses to guess from a failed read, its neighbour swallowed
it, and the card #400 fixed was built on the second.

The fix could not be "stop saying sin límite": a profile with every rule
genuinely off has no limit and must still say so. There are checks on
both halves.

What is pinned here is the distinctions, not the wording.
"""
import itertools
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import retention, ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class Wrapped:
    """A cfg with some answers replaced, everything else the real thing."""

    def __init__(self, wrapped):
        self._wrapped = wrapped

    def __getattr__(self, name):
        return getattr(self._wrapped, name)


class AgeRuleOff(Wrapped):
    """The branch where the card talks about the space rules at all."""

    def removeOldSnapshots(self):
        return (False, 1, 20)


class EverythingOff(AgeRuleOff):
    """Every rule genuinely disarmed: the only state with no limit."""

    def minFreeSpaceEnabled(self):
        return False

    def minFreeSpace(self):
        return (False, 1, 20)

    def minFreeInodesEnabled(self):
        return False

    def smartRemove(self):
        return (False, 0, 0, 0, 0)


class ThresholdUnreadable(EverythingOff):
    """One armed rule whose threshold will not parse.

    Measured against the real core with a non numeric value in the config
    file: minFreeSpace() raises ValueError while minFreeSpaceEnabled()
    answers True.
    """

    def minFreeSpaceEnabled(self):
        return True

    def minFreeSpace(self):
        raise ValueError("invalid literal for int() with base 10: 'un giga'")


class ThresholdUnreadableAmongReadable(ThresholdUnreadable):
    """The unreadable rule next to one that answered fine."""

    def minFreeInodesEnabled(self):
        return True

    def minFreeInodes(self):
        return 2


class SwitchUnreadable(EverythingOff):
    """Not even "is it on" can be answered."""

    def minFreeSpaceEnabled(self):
        raise RuntimeError('el motor no contesta')

    def minFreeSpace(self):
        raise RuntimeError('el motor no contesta')


class SmartRemoveUnreadable(EverythingOff):
    def smartRemove(self):
        raise ValueError("invalid literal for int() with base 10: 'dos'")


class RetentionRuleTestCase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeRuleUnreadable%d'
                            % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        self.real = self.win.cfg

    def rules(self, wrapper):
        return retention.space_rules(wrapper(self.real))

    def kinds(self, wrapper):
        return [rule['kind'] for rule in self.rules(wrapper)]

    def unreadable(self, wrapper):
        return [rule['kind'] for rule in self.rules(wrapper)
                if rule.get('unreadable')]

    def card(self, wrapper):
        self.win.cfg = wrapper(self.real)
        try:
            return self.win._retention_text()
        finally:
            self.win.cfg = self.real


class ARuleWeCouldNotReadTests(RetentionRuleTestCase):
    def test_it_is_still_in_the_list(self):
        """The defect itself: the rule used to vanish."""
        self.assertIn(
            'free_space', self.kinds(ThresholdUnreadable),
            'a rule the engine reports as armed left the list because its '
            'threshold would not parse, and an absent rule is how this '
            'list says "this does not delete anything"')

    def test_the_card_does_not_promise_no_limit(self):
        """What the user met, as they met it."""
        card = self.card(ThresholdUnreadable)
        self.assertNotIn(
            'sin límite', card,
            'an armed destination was described as having no retention at '
            'all, which is a promise nothing will be deleted: %r' % card)

    def test_it_does_not_read_the_same_as_a_disarmed_rule(self):
        """The distinction, which is the whole of #412."""
        self.assertNotEqual(
            self.card(EverythingOff), self.card(ThresholdUnreadable),
            'a rule that could not be read and a rule that is switched off '
            'produced the same card, so no wording could tell them apart')

    def test_the_rules_it_could_read_are_not_passed_off_as_all_of_them(self):
        """One unreadable rule beside one that answered.

        Saying «solo por espacio libre» here would be claiming the known
        rules are the whole list, which is the same assertion in a quieter
        voice.
        """
        card = self.card(ThresholdUnreadableAmongReadable)
        self.assertIn(
            'no se pudo leer', card,
            'a rule that could not be read was hidden behind the ones that '
            'could: %r' % card)

    def test_a_switch_we_could_not_read_is_not_assumed_off(self):
        """Not even "is it armed" answered, which is still not "no"."""
        self.assertIn(
            'free_space', self.kinds(SwitchUnreadable),
            'a rule whose switch could not be read was reported as off, '
            'which is a claim about the user\'s data as much as on is')

    def test_smart_removal_that_could_not_be_read_is_not_absent(self):
        """Smart removal has no boolean getter, so it is all or nothing."""
        self.assertIn(
            'smart_remove', self.unreadable(SmartRemoveUnreadable),
            'a smart-remove policy that would not parse left the list '
            'silently')

    def test_the_audit_does_not_report_nothing_to_report(self):
        """audit() turned the same empty list into "no rules at all"."""
        result = retention.audit(ThresholdUnreadable(self.real), ['un-sid'])
        self.assertIsNotNone(
            result,
            'the retention report concluded there was nothing to report '
            'from a rule it could not read')
        self.assertTrue(
            [r for r in (result or {}).get('space_rules', [])
             if r.get('unreadable')],
            'the report carried no trace of the rule it could not read')


class TheHonestCasesTests(RetentionRuleTestCase):
    """The fix cannot be "always say it could not be read"."""

    def test_every_rule_really_off_still_says_no_limit(self):
        card = self.card(EverythingOff)
        self.assertIn(
            'sin límite', card,
            'a profile with every deletion rule genuinely disarmed stopped '
            'being told it has no limit: %r' % card)

    def test_a_stock_profile_lists_its_rules_without_marking_them(self):
        """The core ships two of these enabled, and they read fine."""
        kinds = self.kinds(AgeRuleOff)
        self.assertEqual(
            ['free_space', 'free_inodes'], kinds,
            'a profile with the shipped defaults stopped listing the rules '
            'the engine will apply: %r' % kinds)
        self.assertEqual([], self.unreadable(AgeRuleOff),
                         'rules that answered fine were marked unreadable')

    def test_a_readable_threshold_keeps_its_number(self):
        texts = {rule['kind']: rule['text'] for rule in self.rules(AgeRuleOff)}
        self.assertRegex(
            texts.get('free_space', ''), r'\b1\b.*GiB',
            'the free space rule stopped saying at what point it deletes')

    def test_the_card_still_names_the_space_rules(self):
        card = self.card(AgeRuleOff)
        self.assertIn(
            'solo por espacio libre', card,
            'a profile whose only limits are the space rules stopped '
            'saying so: %r' % card)


class ThePremiseTests(RetentionRuleTestCase):
    """The facts this file stands on, asked of the real core."""

    def _break(self, key, value):
        """The real config file with one key made unparseable."""
        cfg = self.app.backend.cfg
        cfg.setRemoveOldSnapshots(False, 10, 80)
        ui.save(cfg)
        path = Path(os.path.expanduser('~/.config/backintime/config'))
        if not path.exists():
            self.skipTest('the core did not write a config file')
        raw = path.read_text()
        self.addCleanup(path.write_text, raw)
        full = f'profile1.snapshots.{key}'
        if re.search(rf'^{re.escape(full)}=.*$', raw, re.M):
            raw = re.sub(rf'^{re.escape(full)}=.*$', f'{full}={value}',
                         raw, flags=re.M)
        else:
            raw = f'{raw}\n{full}={value}\n'
        path.write_text(raw)
        fresh = Backend()
        if fresh.cfg is None:
            self.skipTest('the core would not load the edited config')
        return fresh.cfg

    def test_the_threshold_getter_raises_on_a_stored_value(self):
        """Why any of this happens: the read converts, the file is text."""
        cfg = self._break('min_free_space.value', 'un giga')
        with self.assertRaises(Exception):
            cfg.minFreeSpace()

    def test_the_boolean_getter_survives_it(self):
        """And why the rule can still be known to be armed."""
        cfg = self._break('min_free_space.value', 'un giga')
        cfg.setMinFreeSpaceEnabled(True) \
            if hasattr(cfg, 'setMinFreeSpaceEnabled') else None
        self.assertTrue(
            cfg.minFreeSpaceEnabled(),
            'the engine no longer answers whether the rule is armed, so '
            'this whole file rests on an API that is gone')

    def test_the_core_ships_the_space_rules_enabled(self):
        """Otherwise none of this would be reachable on a normal profile."""
        enabled, _value, _unit = self.app.backend.cfg.minFreeSpace()
        self.assertTrue(
            enabled,
            'the core no longer ships the free space rule enabled, which '
            'is the reason this frontend reads it at all')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_RULE_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
