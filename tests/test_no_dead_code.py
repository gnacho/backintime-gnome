"""No dead imports and no unused locals.

`ruff check --select F` reported 4 findings in bitgnome/ and 5 in tests/,
which is the kind of thing that only grows. The gate lives in CI (the Tests
workflow installs ruff), and this suite is the local half: it skips when
ruff is not installed rather than pretending everything is fine.

Only the F rules on purpose. Ruff's defaults flag 135 more findings in this
tree (I001 import order, RUF100 redundant noqa), all of them style, and a
gate that is always red is a gate nobody reads.
"""
import re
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


class UnusedBackendMethodTests(unittest.TestCase):
    """A method nobody calls, which ruff cannot see (#364).

    `ruff --select F` is the right tool for unused imports and unused
    locals and has no opinion on a method that is simply never reached.
    So this project had a dead-code gate and a dead method at the same
    time, which is the state most likely to grow: the gate was green, so
    the question looked answered.

    Scoped to bitgnome/backend.py deliberately. That module has no GTK
    template callbacks and no handlers resolved by name, which is where
    a check like this normally invents findings. Window methods are
    reached from action names and would need a different rule.
    """

    #: A method whose name appears nowhere else is dead. Measured when
    #: this was written: 69 public methods, exactly one unreferenced.
    SOURCE = ROOT / 'bitgnome/backend.py'

    def _unreferenced(self):
        source = self.SOURCE.read_text(encoding='utf-8')
        names = re.findall(r'^    def ([a-z][a-z0-9_]*)\(', source, re.M)
        haystack = [(path, path.read_text(encoding='utf-8'))
                    for path in sorted(list((ROOT / 'bitgnome').glob('*.py'))
                                       + list((ROOT / 'tests').glob('*.py')))]
        dead = []
        for name in sorted(set(names)):
            uses = 0
            for path, text in haystack:
                uses += len(re.findall(r'\b%s\b' % re.escape(name), text))
                if path == self.SOURCE:
                    # Its own definition is not a use of it.
                    uses -= len(re.findall(r'def %s\(' % re.escape(name),
                                           text))
            if not uses:
                dead.append(name)
        return names, dead

    def test_the_scan_finds_the_methods_at_all(self):
        """Guard against the check passing because it looked at nothing.

        Without this, a change to the file's layout that breaks the
        pattern turns the test below into a green light that means
        nothing - which is how a test of mine passed while measuring the
        wrong thing a few commits ago.
        """
        names, _dead = self._unreferenced()
        self.assertGreater(
            len(names), 50,
            'the scan found almost no methods, so the test below is '
            'reporting "no dead code" without having looked')
        self.assertIn('take_snapshot', names,
                      'a known method is missing from the scan')

    def test_no_public_method_is_unreferenced(self):
        _names, dead = self._unreferenced()
        self.assertEqual(
            dead, [],
            'nothing in bitgnome/ or tests/ ever names these, so they are '
            'dead code that ruff cannot see: %s' % ', '.join(dead))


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
