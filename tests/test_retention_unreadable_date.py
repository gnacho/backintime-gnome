"""One snapshot with an unreadable date must not truncate the plan.

plan() walks the list oldest first and had

    if date is None or date >= cutoff:
        break

so the error case shared a branch with "recent enough": a single snapshot
whose date could not be parsed ended the walk, and everything older that
followed it was reported as safe. The report then understated what the
engine would remove, which is the opposite of what a warning is for.

An unreadable date is not reported as doomed either: with no date there is
nothing to compare with the cutoff, and promising a removal that cannot be
justified is the mistake in the other direction.
"""
import datetime
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import retention  # noqa: E402

CUTOFF = datetime.date(2026, 6, 1)


class Sid:
    """What plan() reads off a snapshot id: a date and maybe a name."""

    def __init__(self, display, name=None, root=None):
        self.displayID = display
        self.displayName = display
        self.name = name
        self._root = root

    def pathBackup(self):
        return self._root

    def __repr__(self):
        return f'Sid({self.displayID})'


def ids(sids):
    return [sid.displayID for sid in sids]


class PremiseTests(unittest.TestCase):
    """The unreadable date has to be unreadable, or the suite proves nothing."""

    def test_a_good_id_is_parsed(self):
        self.assertEqual(retention._sid_date(Sid('20260101-010203')),
                         datetime.date(2026, 1, 1))

    def test_the_odd_id_is_not(self):
        self.assertIsNone(retention._sid_date(Sid('sin-fecha')))


class PlanTests(unittest.TestCase):
    # plan() takes the list newest first.
    def test_the_walk_does_not_stop_at_the_odd_snapshot(self):
        sids = [Sid('20260701-010203'),      # newest, after the cutoff
                Sid('20260201-010203'),
                Sid('sin-fecha'),
                Sid('20260101-010203')]      # oldest
        doomed, survivors = retention.plan(sids, CUTOFF, keep_named=False)
        self.assertIn('20260101-010203', ids(doomed),
                      'the oldest snapshot was hidden behind the odd one')
        self.assertIn('20260201-010203', ids(doomed))
        self.assertEqual(len(doomed), 2)
        self.assertIn('sin-fecha', ids(survivors))

    def test_the_oldest_being_odd_hides_nothing_behind_it(self):
        sids = [Sid('20260701-010203'), Sid('20260101-010203'),
                Sid('sin-fecha')]
        doomed, _survivors = retention.plan(sids, CUTOFF, keep_named=False)
        self.assertEqual(
            ids(doomed), ['20260101-010203'],
            'the oldest snapshot being odd ended the plan before it started')

    def test_the_odd_snapshot_is_never_doomed(self):
        sids = [Sid('20260701-010203'), Sid('sin-fecha'),
                Sid('20260101-010203')]
        doomed, survivors = retention.plan(sids, CUTOFF, keep_named=False)
        self.assertNotIn('sin-fecha', ids(doomed),
                         'a snapshot with no date was promised for removal')
        self.assertIn('sin-fecha', ids(survivors))

    def test_several_odd_snapshots_do_not_hang_the_walk(self):
        sids = [Sid('20260701-010203')] + [Sid(f'raro-{i}') for i in range(5)]
        sids.append(Sid('20260101-010203'))
        doomed, survivors = retention.plan(sids, CUTOFF, keep_named=False)
        self.assertEqual(ids(doomed), ['20260101-010203'])
        self.assertEqual(len(survivors), 6)

    def test_the_newest_is_still_never_removed(self):
        # The engine keeps at least one, which is the `len > 1` guard.
        doomed, survivors = retention.plan([Sid('20200101-010203')], CUTOFF,
                                           keep_named=False)
        self.assertEqual(doomed, [])
        self.assertEqual(len(survivors), 1)

    def test_only_odd_snapshots_means_nothing_is_removed(self):
        sids = [Sid('a'), Sid('b'), Sid('c')]
        doomed, survivors = retention.plan(sids, CUTOFF, keep_named=False)
        self.assertEqual(doomed, [])
        self.assertEqual(len(survivors), 3)

    def test_nothing_inside_the_retention_window_is_removed(self):
        # What the break is there for: the list is oldest first, so once a
        # snapshot is inside the window everything after it is too.
        sids = [Sid('20260701-010203'), Sid('20260615-010203'),
                Sid('20260101-010203')]
        doomed, survivors = retention.plan(sids, CUTOFF, keep_named=False)
        self.assertEqual(ids(doomed), ['20260101-010203'])
        self.assertEqual(sorted(ids(survivors)),
                         ['20260615-010203', '20260701-010203'])

    def test_named_snapshots_are_still_kept(self):
        sids = [Sid('20260701-010203'),
                Sid('20260201-010203', name='antes de formatear'),
                Sid('20260101-010203')]
        doomed, survivors = retention.plan(sids, CUTOFF, keep_named=True)
        self.assertEqual(ids(doomed), ['20260101-010203'])
        self.assertIn('20260201-010203', ids(survivors))


class ReportTests(unittest.TestCase):
    """The consequence: what audit() tells the user."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def sid(self, display, files=()):
        root = Path(self.tmp.name, display)
        root.mkdir(parents=True, exist_ok=True)
        for name in files:
            (root / name).write_text('x')
        return Sid(display, root=str(root))

    def test_the_report_counts_the_snapshots_behind_the_odd_one(self):
        # The odd one is the oldest, so the walk met it first: everything
        # the engine would remove was behind it.
        sids = [self.sid('20260701-010203', ['vivo.txt']),
                self.sid('20260101-010203', ['viejo.txt']),
                self.sid('sin-fecha', ['raro.txt'])]

        class Cfg:
            @staticmethod
            def removeOldSnapshots():
                return (True, 1, 'WEEK')

            @staticmethod
            def removeOldSnapshotsDate():
                return CUTOFF

            @staticmethod
            def dontRemoveNamedSnapshots():
                return False

            def __getattr__(self, _name):
                raise AttributeError(_name)

        result = retention.audit(Cfg(), sids)
        self.assertIsNotNone(result, 'the report said there was nothing to say')
        self.assertEqual(
            [name for name, _date in result['doomed']],
            ['20260101-010203'],
            'the report did not mention the snapshot behind the odd one')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_UNREADABLE_DATE_TESTS_PASSED')
    else:
        raise SystemExit(1)
