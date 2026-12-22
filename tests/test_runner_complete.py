"""A test file missing from run_checks.py is run by nobody (#367).

The runner holds a hand-written list of the files it executes, and
nothing compared that list to what is in tests/. A file left out of it
is skipped by the suite and by CI, and the symptom is a green tick.

This is not hypothetical. It happened while writing the test for #366,
in the commit before this one:

    en disco: 111 | en CHECKS: 110
    NO los corre nadie: 1
      test_log_view_cap.py

Seven passing tests that nothing would ever have run.

Five files already check their own presence by reading the runner
(test_engine_matrix, test_engine_sources, test_session_guard,
test_srcinfo_current, test_ui_floor), which is the right instinct and
works - but only for the files whose authors remembered, and a file
forgotten in the runner was, by the same inattention, not given a
self-check either. The guard was only present where it was not needed.

The list stays explicit rather than becoming a glob: its order is
deliberate (cheap checks first, and the runner stops at the first
failure) and a glob would sweep in the helper modules. The fix is to
verify the list, not to replace it.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'
RUNNER = TESTS / 'run_checks.py'


class RunnerCompleteTests(unittest.TestCase):
    def setUp(self):
        self.source = RUNNER.read_text(encoding='utf-8')

    def _listed(self):
        """Every tests/*.py path the runner names."""
        return set(re.findall(r"'(tests/[a-z0-9_]+\.py)'", self.source))

    def _on_disk(self):
        return {'tests/%s' % path.name for path in TESTS.glob('test_*.py')}

    def test_the_scan_finds_both_sides(self):
        """Guard against passing because it compared two empty sets.

        Without this, a change to how the runner spells its paths turns
        the tests below into a green light that means nothing - which is
        exactly the failure mode they exist to catch.
        """
        listed, on_disk = self._listed(), self._on_disk()
        self.assertGreater(len(listed), 50,
                           'the runner scan found almost nothing, so the '
                           'comparison below is meaningless')
        self.assertGreater(len(on_disk), 50,
                           'the directory scan found almost no test files')
        self.assertIn('tests/%s' % Path(__file__).name, on_disk,
                      'the directory scan cannot even see this file')

    def test_this_file_is_in_the_runner(self):
        """A check nobody runs is the thing being checked for."""
        self.assertIn(
            'tests/%s' % Path(__file__).name, self._listed(),
            'this file is not in run_checks.py, so the guard against '
            'tests nobody runs is itself a test nobody runs')

    def test_every_test_file_is_in_the_runner(self):
        missing = sorted(self._on_disk() - self._listed())
        self.assertEqual(
            missing, [],
            'these exist in tests/ and the runner never executes them, '
            'so neither the suite nor CI ever sees them fail: %s'
            % ', '.join(missing))

    def test_every_entry_in_the_runner_exists(self):
        """The quieter half: a renamed or deleted file.

        run_checks.py runs each entry as a subprocess, so a path that is
        gone does surface as a failure - but it surfaces as python
        complaining about a missing file, which reads like a broken
        environment rather than a stale list.
        """
        phantom = sorted(name for name in self._listed()
                         if not (ROOT / name).is_file())
        self.assertEqual(
            phantom, [],
            'the runner names files that are not in the tree: %s'
            % ', '.join(phantom))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RUNNER_COMPLETE_TESTS_PASSED')
    else:
        raise SystemExit(1)
