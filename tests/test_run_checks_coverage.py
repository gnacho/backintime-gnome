"""Every test file is run by run_checks.py, or this fails (#367).

run_checks.py lists its suites by hand, so a test file that nobody adds
to CHECKS is run by nobody -- locally or in CI -- and nothing notices.
This guard compares the directory with the list in both directions, so
an unlisted file and a stale entry for a deleted file both fail here
instead of silently shrinking the suite.
"""

import ast
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent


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


class RunChecksCoverageTests(unittest.TestCase):
    """The hand-written list and the directory agree."""

    def test_every_test_file_is_listed(self):
        on_disk = {f'tests/{path.name}'
                   for path in TESTS.glob('test_*.py')}
        listed = listed_checks()
        self.assertEqual(
            sorted(on_disk - set(listed)), [],
            'test files missing from CHECKS in run_checks.py are run '
            'by nobody; add them there')
        self.assertEqual(
            sorted(set(listed) - on_disk), [],
            'CHECKS entries in run_checks.py name test files that do '
            'not exist; remove them')
        self.assertEqual(
            sorted({name for name in listed if listed.count(name) > 1}),
            [], 'test files listed more than once in CHECKS')


if __name__ == '__main__':
    unittest.main()
