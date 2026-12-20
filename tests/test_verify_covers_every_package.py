"""The verifier has to cover every package that gets published (#243).

``packaging/verify.sh`` installs a built package in a clean container of
its own distribution and checks that the app starts, maps a window and
reports no Cairo error. It covered two of the three::

    # Usage: packaging/verify.sh deb|rpm

The one it did not cover was the Arch package, which is the only one
that had ever been published, and the one #236 was found in. The
sequence is worth keeping: the missing pycairo bridge was caught by
installing the ``.deb`` in a clean Debian container, and the Arch
package that had shipped with the same hole was then fixed by
*inference*. Inference was right that time, and is not a method.

Measured once the Arch branch existed, against the package exactly as
it was published in v0.5.2::

    still running after 14s: True
    X windows: ['0x200005 "Rewind" ...']
    TypeError: Couldn't find foreign struct converter for 'cairo.Context'
    the Cairo bridge is missing, so nothing custom-drawn is painted

So the published package really was broken, and starting really is not
enough to check.

These tests read the script and the three package definitions as text.
Running the real thing needs containers and several minutes, which is
what ``packaging/verify.sh`` itself is for; what belongs in the battery
is the part that silently rots: a fourth package, or a layout change,
that the verifier never hears about.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

VERIFY = ROOT / 'packaging' / 'verify.sh'

# Every package definition, with the directory it installs the code into
# and the directory the verifier must put on sys.path for it.
PACKAGES = {
    'arch': (ROOT / 'packaging' / 'aur' / 'PKGBUILD',
             '/usr/lib/backintime-gnome'),
    'deb': (ROOT / 'packaging' / 'deb' / 'control.in',
            '/usr/share/backintime-gnome'),
    'rpm': (ROOT / 'packaging' / 'rpm' / 'backintime-gnome.spec.in',
            '/usr/share/backintime-gnome'),
}


class VerifyCoversEveryPackageTests(unittest.TestCase):
    def setUp(self):
        self.script = VERIFY.read_text(encoding='utf-8')

    def branch(self, kind):
        """The case branch for one distribution, asserted into existence.

        Split blindly and a missing branch raises IndexError, which says
        the branch is absent in the least useful way available.
        """
        marker = f'{kind})'
        self.assertIn(
            marker, self.script,
            f'there is no {kind} branch at all, so the {kind} package '
            f'cannot be verified in a clean container')
        return self.script.split(marker, 1)[1].split(';;', 1)[0]

    def test_every_package_definition_has_a_branch(self):
        """The whole issue: one of the three had no way to be verified."""
        missing = [kind for kind in PACKAGES
                   if not re.search(rf'^\s+{kind}\)\s*$', self.script,
                                    re.MULTILINE)]
        self.assertEqual(
            missing, [],
            f'packages that can be built but not verified: {missing}. A '
            f'package no clean container has ever installed is a package '
            f'nobody has checked')

    def test_the_usage_line_offers_all_of_them(self):
        """Nobody runs a branch they cannot find."""
        for kind in PACKAGES:
            self.assertIn(
                kind, self.script.split('set -eu')[0],
                f'{kind} is not in the usage comment, so the only way to '
                f'discover it is to read the case statement')

    def test_each_branch_looks_where_its_package_installs(self):
        """A layout change has to break here rather than in the container.

        The deb and the rpm put architecture-independent code in
        /usr/share; the Arch package uses /usr/lib. Verifying one against
        the other's path imports nothing and proves nothing.
        """
        for kind, (_definition, libdir) in PACKAGES.items():
            found = re.search(r'libdir=(\S+)', self.branch(kind))
            self.assertIsNotNone(
                found, f'the {kind} branch does not say where the code goes')
            self.assertEqual(
                found.group(1), libdir,
                f'the {kind} branch verifies {found.group(1)} while the '
                f'package installs into {libdir}')

    def test_the_cairo_check_applies_to_all_three(self):
        """Written once, in the shared body, not per branch.

        This is the check that fails a package which starts, maps a
        window and draws nothing, so it must not be possible to add a
        distribution that skips it.
        """
        self.assertEqual(
            self.script.count('foreign struct converter'), 1,
            'the Cairo check is duplicated or missing: it belongs in the '
            'body every branch runs')
        body = self.script.split('esac', 1)[1]
        self.assertIn(
            'foreign struct converter', body,
            'the Cairo check sits inside a per-distribution branch, so a '
            'new package can be added without it')

    def test_exactly_one_package_is_accepted_for_the_run(self):
        """Measured the hard way: two builds in packaging/aur.

        The glob picked whichever sorted last, so the run reported on a
        different package than the one just built, and said nothing about
        the ambiguity.
        """
        self.assertRegex(
            self.script, r'-ne 1\b',
            'nothing stops the verifier running against one of several '
            'builds while the report names the one you had in mind')

    def test_the_engine_is_installed_as_a_package_not_copied_in(self):
        """Otherwise the declared dependencies are never actually resolved.

        backintime-cli is not in the official Arch repositories, so the
        locally built one has to go in, but it goes in through pacman so
        that every dependency of both packages still has to be satisfied
        from the repos.
        """
        branch = self.branch('arch')
        self.assertIn(
            'pacman -U', branch,
            'the Arch branch does not install the package with pacman, so '
            'the dependency resolution it exists to test does not happen')
        self.assertNotRegex(
            branch, r'(cp|tar -x|install) .*(/usr/lib|/usr/share)',
            'the Arch branch puts files into place itself, which tests the '
            'file list and nothing else')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('VERIFY_COVERAGE_TESTS_PASSED')
    else:
        raise SystemExit(1)
