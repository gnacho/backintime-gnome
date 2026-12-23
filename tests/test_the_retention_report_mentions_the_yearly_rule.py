"""The retention report has to name every rule that keeps snapshots.

space_rules() described smart removal as four tiers and read as a complete
enumeration. The engine applies a fifth that none of the four numbers can
turn off: the four tiers each sit inside «if keep_one_per_X > 0:» and the
yearly loop does not (snapshots.py 1861 in 2.0.0-rc2, 1400 upstream).

Measured with the engine's own smartRemoveList(), inputs stubbed - two
years of snapshots cannot be taken for real with take_snapshot():

    por defecto (2,7,4,24)  de 45 quedan 15  de anos anteriores: 5
    todo a cero (0,0,0,0)   de 45 quedan  4  de anos anteriores: 3

So a policy of zeros was described as keeping nothing while the engine kept
the newest snapshot plus one per year, for every year that has any: a
destination taken down to reclaim space still held 2023, 2024 and 2025,
having been told it would not (#483).

The first three tests are the premise. Without them, asserting that a
sentence contains the word «año» is a rule about wording rather than about
what survives a backup.
"""
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend  # noqa: E402
from bitgnome import retention  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402

NOW = datetime.datetime(2026, 12, 23, 12, 0, 0)


class _Sid:
    """All smartRemoveList() touches of a snapshot."""

    def __init__(self, stamp):
        self.sid = stamp
        self.date = datetime.datetime.strptime(stamp, '%Y%m%d-%H%M%S')
        self.failed = False
        self.name = ''

    def __repr__(self):
        return self.sid[:8]


class _Cfg:
    def dontRemoveNamedSnapshots(self):
        return True


class TheEngineKeepsOnePerYearTests(unittest.TestCase):
    """The premise, asked of the engine rather than assumed."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.engine = getattr(_backend, 'snapshots', None)
        if self.engine is None or not hasattr(self.engine, 'Snapshots'):
            self.skipTest('the Back In Time core is not available')
        self.snapshots = [_Sid((NOW - datetime.timedelta(days=i))
                               .strftime('%Y%m%d-%H%M%S'))
                          for i in range(40)]
        self.snapshots += [_Sid(stamp) for stamp in
                           ('20250704-120000', '20250203-120000',
                            '20250115-120000', '20240920-120000',
                            '20230301-120000')]
        # Youngest first, the way listSnapshots(reverse=True) leaves them.
        self.snapshots.sort(key=lambda s: s.sid, reverse=True)
        # Restored rather than left patched: the engine module is shared
        # with every other suite in this process.
        original = self.engine.listSnapshots
        self.addCleanup(setattr, self.engine, 'listSnapshots', original)
        self.engine.listSnapshots = lambda **kw: list(self.snapshots)
        self.fake = self.engine.Snapshots.__new__(self.engine.Snapshots)
        self.fake.config = _Cfg()
        self.fake.mount_manager = type('M', (), {'path': '/'})()

    def _kept(self, keep_all, per_day, per_week, per_month):
        doomed = self.fake.smartRemoveList(NOW, keep_all, per_day, per_week,
                                           per_month)
        return [s for s in self.snapshots if s not in doomed]

    def test_the_harness_reaches_the_engines_own_decision(self):
        kept = self._kept(2, 7, 4, 24)
        self.assertTrue(
            0 < len(kept) < len(self.snapshots),
            'the stubbed list never reached smartRemoveList(), so nothing '
            'below is measuring the engine')

    def test_zeros_really_do_switch_the_four_tiers_off(self):
        kept = self._kept(0, 0, 0, 0)
        recent = [s for s in kept
                  if s.date > NOW - datetime.timedelta(days=30)
                  and s is not self.snapshots[0]]
        self.assertEqual(
            [], recent,
            'zeros kept recent snapshots, so they are not switching the '
            'tiers off and the premise of this file is wrong')

    def test_zeros_still_keep_one_snapshot_per_year(self):
        kept = self._kept(0, 0, 0, 0)
        years = sorted({s.sid[:4] for s in kept})
        self.assertEqual(
            ['2023', '2024', '2025', '2026'], years,
            'the engine stopped keeping one snapshot per year, so the '
            'report no longer needs to mention it')


class TheReportNamesTheYearlyRuleTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.cfg = self.app.backend.cfg
        if self.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg.setSmartRemove(True, 2, 7, 4, 24)

    def _smart(self):
        for rule in retention.space_rules(self.cfg):
            if rule.get('kind') == 'smart_remove':
                return rule
        return None

    def _text(self):
        """The reported sentence, or a failed assertion rather than a crash.

        Read through here and not as self._smart()['text']: a report with no
        smart rule in it at all made those tests raise TypeError instead of
        failing, and an error says the test cannot express the defect while
        a failure says what is wrong.
        """
        rule = self._smart()
        self.assertIsNotNone(
            rule, 'the report carries no smart_remove rule, so nothing '
                  'describes a policy that is switched on')
        return rule['text']

    # ------------------------------------------------------------ premise
    def test_the_report_carries_a_smart_removal_rule_at_all(self):
        self.assertIsNotNone(
            self._smart(),
            'no smart_remove rule is reported with the policy switched on, '
            'so the assertions below pass on nothing')

    # ----------------------------------------------------------- behaviour
    def test_the_rule_says_one_a_year_is_kept(self):
        self.assertIn(
            'al año', self._text(),
            'the report lists the four tiers and not the yearly copy the '
            'engine keeps whatever they say')

    def test_the_four_tiers_are_still_named_with_their_numbers(self):
        text = self._text()
        for number in ('2', '7', '4', '24'):
            self.assertIn(number, text,
                          'a tier lost its number: the report now says less '
                          'than it did before the yearly rule was added')

    def test_nothing_is_reported_when_the_policy_is_off(self):
        self.cfg.setSmartRemove(False, 2, 7, 4, 24)
        self.assertIsNone(
            self._smart(),
            'a disabled policy is reported as if it deleted snapshots')


if __name__ == '__main__':
    unittest.main(verbosity=2)
