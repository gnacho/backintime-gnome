"""The module docstring names the surviving snapshot, so it has to be the
one that survives (#394).

`retention.py` opens by stating the rules it mirrors, because mirroring
them faithfully is the whole job: anyone touching `plan()` reads that
paragraph first. It said

    the oldest snapshot is never removed

and the oldest is the one removed first. What survives is the newest.

The engine lists oldest first, remembers `last_snapshot = snapshots[-1]`
and deletes from the front under a guard commented `# Keep min one backup`
(1.7.0, `snapshots.py:1978-2017`), so deleting until one is left leaves the
newest. `plan()` mirrors that correctly, and
`test_the_newest_is_still_never_removed` already pins the behaviour - the
sentence was the only thing pointing the other way.

This is not a test of prose. A reader who trusted that sentence would
"fix" `plan()` to preserve the oldest, and the result would not be a
crash: it would be an app reporting the wrong snapshots as about to be
deleted, about the one part of this app that destroys data. A note asking
people to be careful is what #373 already established is not enough, hence
a file in the shape of `test_cap_comment.py`.
"""
import datetime
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bitgnome import retention  # noqa: E402

SOURCE = ROOT / 'bitgnome/retention.py'
CUTOFF = datetime.date(2027, 1, 1)


class Sid:
    """A snapshot whose date `_sid_date` can read."""

    def __init__(self, stamp):
        self.sid = stamp
        self.date = datetime.datetime.strptime(stamp, '%Y%m%d-%H%M%S')

    def __repr__(self):
        return 'Sid(%s)' % self.sid


class WhatTheDocstringClaimsTests(unittest.TestCase):
    def setUp(self):
        text = SOURCE.read_text(encoding='utf-8')
        match = re.match(r'\s*"""(.*?)"""', text, re.S)
        self.docstring = match.group(1) if match else ''
        # The paragraph that lists the mirrored rules, flattened so a line
        # break in the middle of the sentence does not hide it.
        self.flat = ' '.join(self.docstring.split())

    def test_the_docstring_was_found_at_all(self):
        """Otherwise every assertion below passes against an empty string."""
        self.assertGreater(
            len(self.flat), 200,
            'the module docstring was not read, so the checks below say '
            'nothing: %r' % self.flat[:80])
        self.assertIn(
            'never removed', self.flat,
            'the sentence this file is about is gone from the docstring, '
            'so nothing is pinning the claim any more')

    def test_it_does_not_claim_the_oldest_survives(self):
        self.assertNotRegex(
            self.flat, r'oldest snapshot is\s+never removed',
            'the docstring states the invariant backwards: the oldest is '
            'the first one removed')

    def test_it_names_the_snapshot_that_really_survives(self):
        sentence = re.search(r'[^.]*never removed[^.]*', self.flat)
        self.assertIsNotNone(sentence, 'the claim is not a sentence any more')
        claim = sentence.group(0)
        self.assertIn(
            'newest', claim,
            'the sentence about what is never removed does not name the '
            'newest snapshot, which is the one that is: %r' % claim)


class WhatPlanReallyDoesTests(unittest.TestCase):
    """The other half of the claim, measured rather than read."""

    def test_the_newest_is_the_one_left_standing(self):
        sids = [Sid('20260301-000000'), Sid('20260201-000000'),
                Sid('20260101-000000')]
        doomed, survivors = retention.plan(sids, CUTOFF, keep_named=False)
        self.assertEqual(
            [s.sid for s in survivors], ['20260301-000000'],
            'with every snapshot older than the cutoff, the engine keeps '
            'exactly one and it is the newest')
        self.assertEqual(
            [s.sid for s in doomed],
            ['20260101-000000', '20260201-000000'],
            'the removals run oldest first, which is what makes the oldest '
            'the first to go')

    def test_the_oldest_is_not_spared(self):
        """Stated separately because it is the half the docstring claimed."""
        sids = [Sid('20260301-000000'), Sid('20260101-000000')]
        doomed, _survivors = retention.plan(sids, CUTOFF, keep_named=False)
        self.assertIn(
            '20260101-000000', [s.sid for s in doomed],
            'the oldest snapshot was reported as safe, so either plan() '
            'changed or the docstring was right after all')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_DOCSTRING_TESTS_PASSED')
    else:
        raise SystemExit(1)
