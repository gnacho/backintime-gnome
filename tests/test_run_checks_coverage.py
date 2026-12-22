"""Every test file is run by run_checks.py, or this fails (#367).

run_checks.py lists its suites by hand, so a test file that nobody adds
to CHECKS is run by nobody -- locally or in CI -- and nothing notices.
This guard compares the directory with the list in both directions, so
an unlisted file and a stale entry for a deleted file both fail here
instead of silently shrinking the suite.

One claim per test method (#374). The three checks started life in a
single method, and unittest stops a method at its first failing
assertion, so two different defects reported the same message:

    ### GATE B: entrada fantasma (fichero renombrado)
    AssertionError: Lists differ: ['tests/test_no_dead_code.py'] != []
    ### GATE C: entrada duplicada
    AssertionError: Lists differ: ['tests/test_no_dead_code.py'] != []

Both tripped the *first* assertion - renaming an entry also removes a
file from the list - and the assertions under test were never reached.
Confirming that the stale-entry check worked at all took a second pass
with a mutation that adds a phantom entry without removing anything. A
guard whose failures cannot be told apart is a guard nobody can verify
cheaply, which is the opposite of the point.
"""

import ast
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent


def listed_checks():
    """The test paths named in run_checks.py's CHECKS list."""
    tree = ast.parse((TESTS / 'run_checks.py').read_text())
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == 'CHECKS'
                   for t in node.targets):
            continue
        return [elt.value for elt in ast.walk(node.value)
                if isinstance(elt, ast.Constant)
                and isinstance(elt.value, str)
                and elt.value.endswith('.py')]
    raise AssertionError('no CHECKS list found in run_checks.py')


def on_disk():
    return {f'tests/{path.name}' for path in TESTS.glob('test_*.py')}


class RunChecksCoverageTests(unittest.TestCase):
    """The hand-written list and the directory agree."""

    def test_both_scans_found_something(self):
        """Guard against the rest passing on two empty sets.

        If CHECKS is renamed or spelled differently, `listed_checks`
        returns nothing and every comparison below is vacuously true:
        the suite goes green while checking that nothing is nothing.
        That is not hypothetical, a test passed here while measuring the
        wrong thing in #360, and it is the failure mode this whole file
        exists to prevent, so it gets its own check.
        """
        listed, files = listed_checks(), on_disk()
        self.assertGreater(
            len(listed), 50,
            'almost nothing was parsed out of CHECKS, so the checks below '
            'are comparing against an empty list: %r' % sorted(listed)[:5])
        self.assertGreater(
            len(files), 50,
            'almost no test files were found on disk, so the checks below '
            'are comparing against an empty directory')
        self.assertIn(
            f'tests/{Path(__file__).name}', files,
            'the directory scan cannot see this file, so it cannot see any')

    def test_this_guard_is_itself_listed(self):
        """A guard against tests nobody runs that nobody runs."""
        self.assertIn(
            f'tests/{Path(__file__).name}', listed_checks(),
            'this file is missing from CHECKS, so the check for test files '
            'nobody runs is itself a test nobody runs')

    def test_every_test_file_is_listed(self):
        missing = sorted(on_disk() - set(listed_checks()))
        self.assertEqual(
            missing, [],
            'test files missing from CHECKS in run_checks.py are run by '
            'nobody, locally or in CI; add them there: %s'
            % ', '.join(missing))

    def test_no_entry_names_a_missing_file(self):
        """The quieter half: a file renamed or deleted, still listed.

        Checked against the filesystem rather than against the set of
        test files, so an entry for a helper module is not reported as
        missing. run_checks.py does fail on a path that is gone, but it
        fails as python complaining about a missing file, which reads
        like a broken environment rather than a stale list.
        """
        phantom = sorted(name for name in listed_checks()
                         if not (ROOT / name).is_file())
        self.assertEqual(
            phantom, [],
            'CHECKS names files that are not in the tree: %s'
            % ', '.join(phantom))

    def test_no_file_is_listed_twice(self):
        """Costs minutes of CI and hides which entry was meant."""
        listed = listed_checks()
        twice = sorted({name for name in listed if listed.count(name) > 1})
        self.assertEqual(
            twice, [],
            'these are listed more than once in CHECKS, so the suite runs '
            'them twice: %s' % ', '.join(twice))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RUN_CHECKS_COVERAGE_TESTS_PASSED')
    else:
        raise SystemExit(1)
