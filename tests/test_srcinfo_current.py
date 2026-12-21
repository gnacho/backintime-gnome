"""A .SRCINFO that disagrees with its PKGBUILD fails here, not only in CI.

``packaging/aur/.SRCINFO`` said 0.5.4-3 while the PKGBUILD beside it said
0.5.9-1, and the workflow that compares them had failed on every run since
v0.5.8 - eight in a row, by tag and by pull request. Nobody looked (#332).

Two reasons it went unseen, and this file is about the second:

1. the workflow only runs on a pull request touching the PKGBUILD, or on a
   tag push, where nothing is watching
2. the check existed *only* in CI

That is the situation #290 was in: v0.5.7 shipped with no release notes
because "run the suite before tagging" was the rule and the rule is what
failed. The answer then was to put the condition where it cannot be
skipped. The suite runs on every pull request, so this is that place.

Deliberately not asserted here: that nothing reached users. aurweb
regenerates .SRCINFO on push and refuses an inconsistent one, so the AUR
was correct while this repository was not. The damage was a check that is
always red, which reports nothing and hides the next real failure.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / 'packaging' / 'srcinfo-check.sh'
PACKAGES = ('aur', 'backintime-cli-2.0')


def run(directory, path=None):
    env = dict(os.environ)
    if path is not None:
        env['PATH'] = path
    return subprocess.run(['sh', str(CHECK), str(directory)],
                          capture_output=True, text=True, env=env)


def without_makepkg():
    """A PATH with the tools the script needs and not makepkg.

    This is the configuration the suite runs in on CI, which is Ubuntu, so
    it is the branch that actually guards pull requests - the reason the
    script does not simply shell out to makepkg and give up otherwise.
    """
    directory = Path(tempfile.mkdtemp(prefix='nomakepkg-'))
    for tool in ('sh', 'bash', 'sed', 'grep', 'awk', 'mktemp', 'diff',
                 'wc', 'rm', 'dirname', 'basename', 'cat'):
        found = shutil.which(tool)
        if found is None:
            raise unittest.SkipTest(f'no {tool} on this machine')
        (directory / tool).symlink_to(found)
    return directory


class EveryPackageInThisRepositoryTests(unittest.TestCase):
    """Both of them, because the stale one was not the only one."""

    def test_the_script_is_there_and_runnable(self):
        self.assertTrue(CHECK.is_file(), f'{CHECK} is gone')
        self.assertTrue(os.access(CHECK, os.X_OK),
                        f'{CHECK} is not executable')

    def test_each_srcinfo_matches_its_pkgbuild(self):
        for name in PACKAGES:
            with self.subTest(package=name):
                directory = ROOT / 'packaging' / name
                self.assertTrue((directory / '.SRCINFO').is_file(),
                                f'no .SRCINFO in packaging/{name}')
                result = run(directory)
                self.assertEqual(
                    result.returncode, 0,
                    f'packaging/{name}/.SRCINFO no longer matches its '
                    f'PKGBUILD. Regenerate it on an Arch machine with '
                    f'`cd packaging/{name} && makepkg --printsrcinfo > '
                    f'.SRCINFO`.\n{result.stdout}\n{result.stderr}')

    def test_it_also_passes_where_makepkg_does_not_exist(self):
        """The branch CI takes, measured rather than assumed."""
        path = without_makepkg()
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        for name in PACKAGES:
            with self.subTest(package=name):
                result = run(ROOT / 'packaging' / name, path=str(path))
                self.assertEqual(result.returncode, 0,
                                 f'{result.stdout}\n{result.stderr}')
                self.assertIn('not a full comparison', result.stdout,
                              'the makepkg-less branch was not the one '
                              'taken, so this test measures nothing')


class ItActuallyCatchesThingsTests(unittest.TestCase):
    """The gate, as a test: put the defect back and watch it fail.

    A check nobody has ever seen fail is indistinguishable from a check
    that cannot fail, which is most of how #332 happened.
    """

    def copy_of_the_aur_package(self):
        directory = Path(tempfile.mkdtemp(prefix='srcinfo-'))
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        for name in ('PKGBUILD', '.SRCINFO'):
            shutil.copy(ROOT / 'packaging' / 'aur' / name, directory / name)
        return directory

    def test_a_version_left_behind_is_refused(self):
        """The exact failure: .SRCINFO on an older version."""
        directory = self.copy_of_the_aur_package()
        text = (directory / '.SRCINFO').read_text()
        (directory / '.SRCINFO').write_text(
            text.replace('\tpkgver = ', '\tpkgver = 0.0.', 1))

        result = run(directory)
        self.assertEqual(result.returncode, 1,
                         'a stale version was accepted')

        path = without_makepkg()
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        result = run(directory, path=str(path))
        self.assertEqual(
            result.returncode, 1,
            'a stale version was accepted where makepkg does not exist, '
            'which is where this runs in CI')
        self.assertIn('pkgver', result.stderr)

    def test_a_dependency_dropped_from_the_pkgbuild_is_refused(self):
        """Only the reverse count catches this one.

        Checking that every PKGBUILD entry is present in .SRCINFO says
        nothing about an entry that is in .SRCINFO and no longer in the
        PKGBUILD, which is what removing a dependency looks like.
        """
        directory = self.copy_of_the_aur_package()
        pkgbuild = (directory / 'PKGBUILD').read_text()
        self.assertIn(' which)', pkgbuild,
                      'the depends array no longer ends in `which`, so '
                      'this test is editing something else')
        (directory / 'PKGBUILD').write_text(pkgbuild.replace(' which)', ')'))

        path = without_makepkg()
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        for name, result in (('with makepkg', run(directory)),
                             ('without makepkg',
                              run(directory, path=str(path)))):
            with self.subTest(configuration=name):
                self.assertEqual(result.returncode, 1,
                                 'a dependency present in .SRCINFO and '
                                 'absent from the PKGBUILD was accepted')

    def test_a_missing_srcinfo_is_refused_rather_than_skipped(self):
        directory = self.copy_of_the_aur_package()
        (directory / '.SRCINFO').unlink()
        self.assertEqual(run(directory).returncode, 1)


class WhereItIsCalledFromTests(unittest.TestCase):
    """Being in the suite is not enough on its own.

    The suite does not build or publish anything. `verify.sh` is what
    stands between a package and a release, which is where #290 put the
    release notes check for the same reason.
    """

    def test_verify_runs_it_before_blessing_an_arch_package(self):
        text = (ROOT / 'packaging' / 'verify.sh').read_text()
        self.assertIn(
            'srcinfo-check.sh', text,
            'verify.sh does not run the .SRCINFO check, so a package can '
            'still be verified and published with a .SRCINFO that '
            'disagrees with the PKGBUILD it was built from')

    def test_the_arch_workflow_runs_the_same_script(self):
        """One definition of the comparison, not two.

        The workflow had its own copy of `makepkg --printsrcinfo | diff`.
        Two implementations of the same check drift, and drifting is the
        subject of this issue.
        """
        text = (ROOT / '.github' / 'workflows' / 'arch-package.yml').read_text()
        self.assertIn(
            'srcinfo-check.sh', text,
            'the Arch workflow no longer calls srcinfo-check.sh, so there '
            'are two definitions of the same comparison again')

    def test_the_suite_runs_it_at_all(self):
        text = (ROOT / 'tests' / 'run_checks.py').read_text()
        self.assertIn(
            'test_srcinfo_current.py', text,
            'this file is not in run_checks.py, so it does not run on a '
            'pull request and #332 can happen again exactly as before')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SRCINFO_TESTS_PASSED')
    else:
        sys.exit(1)
