"""No dead imports and no unused locals.

`ruff check --select F` reported 4 findings in bitgnome/ and 5 in tests/,
which is the kind of thing that only grows. The gate lives in CI (the Tests
workflow installs ruff), and this suite is the local half: it skips when
ruff is not installed rather than pretending everything is fine.

Only the F rules on purpose. Ruff's defaults flag 135 more findings in this
tree (I001 import order, RUF100 redundant noqa), all of them style, and a
gate that is always red is a gate nobody reads.
"""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def ruff():
    """How to run ruff here, or None.

    uvx is the fallback so the gate really runs on a machine without the
    package installed, instead of skipping and reporting success.
    """
    found = shutil.which('ruff')
    if found:
        return [found]
    uvx = shutil.which('uvx')
    return [uvx, 'ruff'] if uvx else None


class DeadCodeTests(unittest.TestCase):
    def setUp(self):
        if ruff() is None:
            self.skipTest('neither ruff nor uvx is available; '
                          'CI runs this gate')

    def _check(self, *targets):
        return subprocess.run(
            [*ruff(), 'check', '--select', 'F', '--output-format',
             'concise', *targets],
            capture_output=True, text=True, cwd=ROOT, check=False)

    def test_the_application_has_none(self):
        result = self._check('bitgnome/')
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_the_suite_has_none(self):
        result = self._check('tests/')
        self.assertEqual(result.returncode, 0, result.stdout)


class WorkflowTests(unittest.TestCase):
    """The real gate is in CI, so check it is actually wired there."""

    def test_the_tests_workflow_runs_the_check(self):
        workflow = ROOT / '.github/workflows/tests.yml'
        if not workflow.is_file():
            self.skipTest('no Tests workflow in the tree')
        text = workflow.read_text(encoding='utf-8')
        self.assertIn(
            'ruff check --select F', text,
            'nothing stops the dead imports from coming back')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('NO_DEAD_CODE_TESTS_PASSED')
    else:
        raise SystemExit(1)
