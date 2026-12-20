"""A release cannot be built without notes for the version it carries.

v0.5.7 was tagged, packaged and published with no `<release>` entry for
it in the AppStream metainfo, so the version history users see stopped at
0.5.6 (#289). `tests/test_metainfo.py` checks exactly that and had been
checking it correctly all along: after the version bump I ran three test
files instead of the suite, so nothing ran it until the next day.

"Run the suite before tagging" was already the rule, and the rule is what
failed, so these tests are about the condition that does not depend on
anybody remembering: the packages are built on every release without
exception, so the build is where it holds (#290).
"""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / 'packaging' / 'release-notes-check.sh'
METAINFO = ROOT / 'com.github.bitteam.BackInTimeGNOME.metainfo.xml'


def run_check(version, metainfo=None):
    return subprocess.run(
        ['sh', str(CHECK), version] + ([str(metainfo)] if metainfo else []),
        capture_output=True, text=True)


class ReleaseNotesCheckTests(unittest.TestCase):
    def test_the_check_exists(self):
        self.assertTrue(
            CHECK.is_file(),
            'nothing stops a release being built for a version with no '
            'release notes except remembering to run the suite (#290)')

    def test_it_passes_for_the_version_this_tree_is(self):
        version = next(
            line.split("'")[1]
            for line in (ROOT / 'bitgnome' / '__init__.py').read_text()
            .splitlines() if line.startswith('__version__'))
        result = run_check(version)
        self.assertEqual(result.returncode, 0,
                         f'{version} has no release notes: {result.stderr}')

    def test_it_refuses_a_version_with_no_notes(self):
        result = run_check('0.0.0-not-a-release')
        self.assertEqual(result.returncode, 1)
        self.assertIn('no release notes', result.stderr)

    def test_a_version_is_not_satisfied_by_a_longer_one(self):
        """0.5.7 must not be answered by 0.5.7.1.

        A bare substring match would let the next bump through whenever
        the previous entry happens to start the same way, which is most
        of the time.
        """
        metainfo = Path(self.enterContext(
            __import__('tempfile').TemporaryDirectory())) / 'test.metainfo.xml'
        metainfo.write_text(
            '<component>\n  <releases>\n'
            '    <release version="0.5.70" date="2026-12-20"/>\n'
            '  </releases>\n</component>\n')
        self.assertEqual(run_check('0.5.70', metainfo).returncode, 0)
        self.assertEqual(run_check('0.5.7', metainfo).returncode, 1)

    def test_it_says_what_to_do_rather_than_only_that_it_refused(self):
        result = run_check('0.0.0-not-a-release')
        self.assertIn('<release version=', result.stderr)


class BuildsRefuseTests(unittest.TestCase):
    """Both builds have to ask, or the one that does not is the way out."""

    def test_the_deb_build_asks_before_building(self):
        source = (ROOT / 'packaging' / 'deb' / 'build.sh').read_text()
        self.assertIn('release-notes-check.sh', source)

    def test_the_rpm_build_asks_before_building(self):
        source = (ROOT / 'packaging' / 'rpm' / 'build.sh').read_text()
        self.assertIn('release-notes-check.sh', source)

    def test_it_is_asked_before_the_package_is_built(self):
        """After the build is too late: the package can still be published.

        Both scripts print a "building ..." line once they commit to it,
        so the check has to come before that.
        """
        for flavour in ('deb', 'rpm'):
            source = (ROOT / 'packaging' / flavour / 'build.sh').read_text()
            self.assertIn('release-notes-check.sh', source, flavour)
            check_at = source.index('release-notes-check.sh')
            build_at = source.index('echo "building backintime-gnome')
            self.assertLess(check_at, build_at, flavour)


class VerifierAsksTheInstalledPackageTests(unittest.TestCase):
    """The AUR path never runs the builds, so the verifier asks too."""

    def test_the_verifier_checks_the_installed_metainfo(self):
        source = (ROOT / 'packaging' / 'verify.sh').read_text()
        self.assertIn('/usr/share/metainfo/', source)
        self.assertIn('<release version=', source)

    def test_it_is_in_the_common_body_rather_than_one_distribution(self):
        """Every mode, or it is not a gate.

        A check that only runs for the package that happened to break is
        a check that the next package walks past.
        """
        source = (ROOT / 'packaging' / 'verify.sh').read_text()
        body = source.split('$install_cmd', 1)[1]
        self.assertIn('/usr/share/metainfo/', body)


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=1).result
    print('RELEASE_NOTES_GATE_TESTS_PASSED' if result.wasSuccessful()
          else 'RELEASE_NOTES_GATE_TESTS_FAILED')
    sys.exit(0 if result.wasSuccessful() else 1)
