"""The premise tests have to be able to read the engines, everywhere.

Several suites check a claim about an engine against that engine's own
code, which is the lesson of #302. The first of them read 1.5.5 from a
path inside one machine's scratch workspace and skipped when it was
absent, so it never ran on CI and was about to stop running locally: the
contents of that workspace are deleted after seven days by a timer
(#306).

Two separate failures in that, and this file pins both. A premise test
that **skips** reports a pass for a claim nobody checked, and a premise
test that reads from somebody's **home directory** only works on one
computer.
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'

# A path handed to something that opens it, as opposed to a path that is
# merely text under test: tests/test_cron_profile.py carries real crontab
# lines and tests/test_known_hosts.py real ssh output, both of which name
# a home directory inside the data and are right to.
READS_A_HOME_PATH = re.compile(
    r"""(Path|open|read_text|read_bytes)\(\s*['"]/(home|root|Users)/""")


def sources(test):
    """The registry under test, or a failure that says what is missing."""
    try:
        import engine_sources
    except ImportError:
        engine_sources = None
    test.assertIsNotNone(
        engine_sources,
        'tests/engine_sources.py does not exist, so the older engines are '
        'read from wherever each test happens to look - which on CI is '
        'nowhere, and the premise is reported as checked (#306)')
    return engine_sources


class NoMachineSpecificPathsTests(unittest.TestCase):
    def test_no_suite_opens_a_path_in_somebody_s_home(self):
        offenders = []
        for path in sorted(TESTS.glob('*.py')):
            for number, line in enumerate(
                    path.read_text().splitlines(), start=1):
                if READS_A_HOME_PATH.search(line):
                    offenders.append(f'{path.name}:{number}')
        self.assertEqual(
            offenders, [],
            'these read a file from a home directory, so they only work '
            'on the machine that wrote them and silently stop checking '
            'anything anywhere else: ' + ', '.join(offenders))

    def test_the_cache_is_not_committed(self):
        ignored = (ROOT / '.gitignore').read_text()
        self.assertIn(
            '.engine-sources', ignored,
            'the fetched engine sources would be committed, which puts a '
            'copy of another project under this one and lets it rot')


class PremiseSuitesDoNotSkipTests(unittest.TestCase):
    """The suites that read an engine must fail, not skip, without it."""

    PREMISE_SUITES = ('test_schedule_on_old_engines.py',)

    def test_they_do_not_skip_themselves(self):
        for name in self.PREMISE_SUITES:
            with self.subTest(suite=name):
                text = (TESTS / name).read_text()
                self.assertNotIn(
                    'skipTest', text,
                    f'{name} skips instead of failing, so a premise about '
                    f'an engine nobody could read is reported as a pass - '
                    f'which is how #302 reached three releases')

    def test_the_suite_runner_fills_the_cache_first(self):
        text = (TESTS / 'run_checks.py').read_text()
        self.assertIn(
            'fetch_engine_sources.py', text,
            'nothing fills the engine source cache, so the premise suites '
            'fail on a fresh checkout instead of running')

    def test_the_workflow_fetches_them_too(self):
        """The gate that matters is the one in CI.

        run_checks.py filling the cache is what makes a local run work;
        CI doing it in its own step is what makes a failure to get them
        readable in the log, instead of a suite that runs and checks
        nothing. Same reasoning as the ruff wiring check in
        test_no_dead_code.py.
        """
        workflow = ROOT / '.github/workflows/tests.yml'
        self.assertTrue(workflow.is_file(), 'no Tests workflow in the tree')
        self.assertIn(
            'fetch_engine_sources.py', workflow.read_text(encoding='utf-8'),
            'CI runs the premise suites without the engine sources they '
            'read, which is the state #306 describes')

    def test_the_fetcher_exists_and_says_when_it_is_incomplete(self):
        fetcher = TESTS / 'fetch_engine_sources.py'
        self.assertTrue(fetcher.exists(), 'there is no fetcher')
        text = fetcher.read_text()
        self.assertIn('ENGINE_SOURCES_INCOMPLETE', text)
        self.assertIn('ENGINE_SOURCES_READY', text)


class PinnedByContentTests(unittest.TestCase):
    """A tag is not enough: the content is what the premise is read from."""

    def setUp(self):
        self.src = sources(self)

    def test_every_fetched_file_has_a_tag_and_a_hash(self):
        self.assertTrue(self.src.HASHES, 'nothing is pinned at all')
        for (version, relative), sha in sorted(self.src.HASHES.items()):
            with self.subTest(engine=version, file=relative):
                self.assertIn(version, self.src.TAGS)
                self.assertRegex(sha, r'^[0-9a-f]{64}$')

    def test_the_lock_is_in_the_tree_and_well_formed(self):
        """The pins live in a file, so a moved tag shows up as a diff.

        Twenty-three hashes inline in a Python literal is an edit nobody
        reads; the same list in its own file is a diff with one line per
        changed engine file.
        """
        self.assertTrue(
            self.src.LOCK.is_file(),
            f'{self.src.LOCK} is missing, so nothing pins the engine '
            f'sources and any content would be accepted')
        for number, line in enumerate(
                self.src.LOCK.read_text().splitlines(), start=1):
            body = line.split('#', 1)[0].strip()
            if not body:
                continue
            with self.subTest(line=number):
                self.assertEqual(
                    len(body.split()), 3,
                    'each line is "version path sha256"')

    def test_the_lock_is_not_refreshed_by_the_suite(self):
        """Refreshing on its own would pin nothing at all.

        A lock that rewrites itself adopts a moved tag silently, which
        is the failure it exists to catch, so --refresh is manual and
        run_checks.py must not pass it.
        """
        runner = (TESTS / 'run_checks.py').read_text()
        self.assertNotIn('--refresh', runner)

    def test_the_cached_files_match_what_is_recorded(self):
        """Run after run_checks.py has filled the cache.

        Not a tautology: it is the check that a moved tag, a rewriting
        proxy or a truncated download is noticed. A premise read from
        the wrong file is worse than one not read at all.
        """
        for version, relative in sorted(self.src.HASHES):
            with self.subTest(engine=version, file=relative):
                self.assertIsNone(self.src.problem(version, relative))

    def test_a_mismatch_is_reported_rather_than_read(self):
        cached = self.src.cached_path('1.5.5', 'common/config.py')
        if not cached.exists():
            self.fail('the cache is empty; run_checks.py fills it')
        original = cached.read_bytes()
        self.addCleanup(lambda: cached.write_bytes(original))
        cached.write_bytes(original + b'\n# tampered\n')
        reason = self.src.problem('1.5.5', 'common/config.py')
        self.assertIsNotNone(
            reason, 'a changed engine source was accepted as the engine')
        self.assertIn('does not match', reason)
        text, problem = self.src.read('1.5.5', 'common/config.py')
        self.assertIsNone(
            text, 'the tampered file was handed to a premise test anyway')
        self.assertIsNotNone(problem)

    def test_a_missing_source_answers_a_reason_and_no_text(self):
        text, problem = self.src.read('9.9', 'common/config.py')
        self.assertIsNone(text)
        self.assertIsNotNone(problem)

    def test_the_installed_engine_is_read_where_it_is_installed(self):
        """2.0 is not fetched: it is the engine under test.

        Pinning its content would pin a version, and the whole point of
        the matrix is that the installed one varies.
        """
        self.assertNotIn('2.0', self.src.TAGS)
        text, problem = self.src.read('2.0', 'common/config.py')
        if problem is not None:
            self.assertIn('installed engine', problem)
        else:
            self.assertIn('class Config', text)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ENGINE_SOURCES_TESTS_PASSED')
    else:
        raise SystemExit(1)
