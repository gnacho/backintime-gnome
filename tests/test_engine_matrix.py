"""The engine matrix has to stay true, which means it has to be checkable.

A table of measurements nobody re-checks goes wrong silently. That is
the same failure mode as a gate that skips, and this repository has
already paid for that one (#259), so the document gets a test like any
other claim.

What is asserted is the part that rots: a mode added to the code and not
to the table, and the loss of the instructions for re-measuring any of
it. Nothing here asserts the contents of a cell, because the cells are
measurements and the verifier is what measures them.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MATRIX = ROOT / 'docs' / 'engines.md'

# 'local', 'ssh', 'local_encfs', 'ssh_gocryptfs' and anything of that
# shape the code grows later. Written as a pattern rather than a list so
# that a new mode is caught instead of being whatever the list says.
A_MODE = re.compile(r"'((?:local|ssh)(?:_[a-z]+)?)'")


class EngineMatrixTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(
            MATRIX.is_file(),
            'the engine matrix is not written down anywhere, so the next '
            'person reading backend.py cannot tell which of its oddities '
            'are deliberate: three engines disagree three ways and five '
            'releases of defects came out of that (#280)')
        self.text = MATRIX.read_text()

    def test_every_mode_the_code_knows_is_in_the_table(self):
        """A mode the app handles and the table does not is a blind spot.

        This is the direction that rots. The table is written once and
        the code keeps moving, so the question asked here is whether the
        code has outgrown it.
        """
        source = (ROOT / 'bitgnome' / 'backend.py').read_text()
        modes = sorted(set(A_MODE.findall(source)))
        self.assertIn(
            'local_gocryptfs', modes,
            'the pattern stopped matching the mode names, so this test is '
            'measuring nothing')
        missing = [mode for mode in modes if mode not in self.text]
        self.assertEqual(
            missing, [],
            f'the app handles these modes and the engine matrix does not '
            f'mention them, so nobody knows which engines offer them: '
            f'{missing}')

    def test_the_three_engines_are_named(self):
        """Including the one nobody packages, which is the whole point."""
        for engine in ('1.5.5', '1.7.0', '2.0'):
            with self.subTest(engine=engine):
                self.assertIn(
                    engine, self.text,
                    f'the matrix does not cover the {engine} engine, and a '
                    f'matrix with an engine missing is how "it works here" '
                    f'gets mistaken for "it works"')

    def test_it_says_how_to_measure_it_again(self):
        """Otherwise it is a list of assertions with no way to check them.

        Every verify mode is named on purpose: each one is a different
        engine, and a reader who only knows about three of them cannot
        reproduce the fourth row.
        """
        self.assertIn(
            'packaging/verify.sh', self.text,
            'the matrix does not say how any of it was measured, so it '
            'cannot be re-checked and will be believed after it stops '
            'being true')
        for mode in ('deb', 'rpm', 'arch', 'arch-aur'):
            with self.subTest(mode=mode):
                self.assertIn(
                    f'verify.sh {mode}', self.text,
                    f'the matrix does not say that verify.sh {mode} is what '
                    f'measures one of its columns')

    def test_the_refactor_that_was_declined_is_still_explained(self):
        """So it does not get proposed again without the measurement.

        Wrapping every engine call in getattr is the obvious reaction to
        the table and it was declined because the sixteen guards already
        in backend.py would not have caught #268 or #270. Losing that
        reasoning means paying for it twice.
        """
        self.assertIn(
            'getattr', self.text,
            'the matrix does not mention the defensive-guard approach, '
            'which is what anyone reading it will reach for first')
        guards = len(re.findall(
            r'getattr\(', (ROOT / 'bitgnome' / 'backend.py').read_text()))
        self.assertGreater(
            guards, 10,
            'the guards the document reasons about are gone, so that '
            'section is now describing code that does not exist')


if __name__ == '__main__':
    # The verdict decides the exit code, and run_checks.py reads the exit
    # code. Printed first and exited zero regardless, this file announced
    # that it had passed while four of its tests were failing - the same
    # shape as #259, caught in the test written to prevent #259.
    result = unittest.main(verbosity=2, exit=False)
    if result.result.wasSuccessful():
        print('ENGINE_MATRIX_TESTS_PASSED')
    else:
        raise SystemExit(1)
