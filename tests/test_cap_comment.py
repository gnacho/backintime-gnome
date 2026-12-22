"""The measurements that justify a cap have to be internally consistent (#373).

`MAX_RENDERED_ENTRIES` is defended by a table of timings in the comment
above it, and that comment is the whole argument for the number: anyone
revisiting the cap - to lower it, or because someone reports that 2000 is
still slow on weaker hardware - decides from these figures and not from a
fresh measurement.

The table that was merged with the cap was wrong in three ways that are
all mechanically detectable, which is why this file exists rather than a
note asking people to be careful:

    #     1000 entradas -> construir   48 ms | total   610 ms
    #     5000 entradas -> construir  210 ms | total   699 ms
    #    10000 entradas -> construir  543 ms | total  1512 ms
    #    20000 entradas -> construir 1102 ms | total  3069 ms
    #
    # 2000 keeps the worst case near 200 ms.

1. There is no row for 2000, the only size the constant actually picks.
2. 1000 entries cost 0.61 ms each and every other row costs about 0.15 ms,
   because each size was measured from a cold window and the first one
   paid for warming up CSS and the theme. The rows are not comparable.
3. "near 200 ms" appears nowhere in the table. The real figure is 355 ms,
   which was measured and published on #368 before the cap was merged.

The third is the one that matters: a 75% error in the direction of
"there is headroom here".

None of this is a test of prose. Each check below is a statement about
numbers, and each one fails on the table as it was merged.
"""
import re
import statistics
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINDOW = ROOT / 'bitgnome' / 'window.py'

# '#     2000 entradas -> construir   105 ms | total    355 ms'
ROW = re.compile(r'^#\s+(\d[\d ]*)\s+entradas\s*->.*?total\s+(\d[\d ]*)\s*ms',
                 re.MULTILINE)
# A figure quoted in prose: 'a visible pause of 355 ms'
PROSE_MS = re.compile(r'(\d[\d ]*)\s*ms')


def _number(text):
    return int(text.replace(' ', ''))


class CapCommentTests(unittest.TestCase):
    def setUp(self):
        source = WINDOW.read_text(encoding='utf-8')
        marker = '\nMAX_RENDERED_ENTRIES ='
        self.assertIn(marker, source,
                      'MAX_RENDERED_ENTRIES is gone or spelled differently, '
                      'so this file is checking nothing')
        head, _, tail = source.partition(marker)
        self.cap = _number(tail.split('\n', 1)[0].strip())
        # The comment block immediately above the constant.
        block = []
        for line in reversed(head.splitlines()):
            if not line.startswith('#'):
                break
            block.append(line)
        self.comment = '\n'.join(reversed(block))
        self.rows = {_number(size): _number(total)
                     for size, total in ROW.findall(self.comment)}

    def test_the_block_was_found_at_all(self):
        """Guard against every check below passing on an empty parse.

        If the comment moves or the rows are reformatted, the scans
        return nothing and the assertions about them become vacuously
        true - a green tick that means the opposite of what it says.
        """
        self.assertGreater(len(self.comment), 400,
                           'the comment above MAX_RENDERED_ENTRIES was not '
                           'found, so the checks below are vacuous')
        self.assertGreaterEqual(
            len(self.rows), 4,
            'no timing table was parsed out of the comment, so nothing '
            'below is actually verifying the measurements: %r' % self.rows)

    def test_the_table_has_a_row_for_the_cap(self):
        """The one size the constant picks has to be in the evidence."""
        self.assertIn(
            self.cap, self.rows,
            'the table defends sizes %s but the cap is %d, so the comment '
            'never measured the case it chose'
            % (sorted(self.rows), self.cap))

    def test_every_row_was_measured_the_same_way(self):
        """A cold first row is 4x the per-entry cost of the rest.

        Timing each size from a cold window makes the first one pay for
        CSS and theme setup. The rows then look like a table and read
        like a table while being incomparable, which is worse than having
        no table, because it is quoted with confidence.
        """
        self.assertTrue(self.rows,
                        'no rows were parsed, so there is nothing to compare '
                        '(see the test above) - asserted rather than left to '
                        'blow up inside statistics.median')
        per_entry = {size: total / size for size, total in self.rows.items()}
        typical = statistics.median(per_entry.values())
        outliers = sorted(
            '%d entries: %.2f ms each' % (size, cost)
            for size, cost in per_entry.items()
            if cost > typical * 2 or cost < typical / 2)
        self.assertEqual(
            outliers, [],
            'these rows cost a very different amount per entry from the '
            'median of %.2f ms, which is what measuring from a cold window '
            'looks like: %s' % (typical, ', '.join(outliers)))

    def test_the_prose_states_what_the_cap_really_costs(self):
        """The merged comment said 'near 200 ms'. It is 355 ms.

        Not a check that every figure in the prose is a row - a comment
        is allowed to talk about round thresholds like 'under 100 ms'.
        The requirement is narrower and is the one that was broken: the
        price of the size actually chosen has to be written down, so the
        number cannot drift away from the table sitting above it.
        """
        self.assertIn(self.cap, self.rows,
                      'no row for the cap, so there is nothing to compare '
                      'the prose against (see the test above)')
        real = self.rows[self.cap]
        prose = ROW.sub('', self.comment)
        quoted = {_number(found) for found in PROSE_MS.findall(prose)}
        self.assertIn(
            real, quoted,
            'the comment never says that a cap of %d costs %d ms, and the '
            'figures it does quote are %s - which is how "near 200 ms" '
            'survived next to a table whose smallest total was 610 ms'
            % (self.cap, real, sorted(quoted) or 'none'))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('CAP_COMMENT_TESTS_PASSED')
    else:
        raise SystemExit(1)
