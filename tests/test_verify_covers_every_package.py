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
    X windows: ['0x200005 "Back In Time for GNOME" ...']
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

    def test_the_aur_engine_can_be_verified_against(self):
        """The configuration every Arch user has, tested by nobody (#257).

        Everything on Arch was verified against backintime-cli-2.0 built
        here, while the AUR ships 1.7.0. The one time that was tried by
        hand it found #248, and the script that tried it lived in a
        temporary directory wiped after seven days.
        """
        self.assertIsNotNone(
            re.search(r'^\s+arch-aur\)\s*$', self.script, re.MULTILINE),
            'there is no way to verify the package against the engine the '
            'AUR actually installs')
        self.assertIn(
            'arch-aur', self.script.split('set -eu')[0],
            'arch-aur is not in the usage comment, so it exists only for '
            'whoever reads the case statement')
        branch = self.branch('arch-aur')
        self.assertIn(
            'aur.archlinux.org/backintime.git', branch,
            'the branch does not build the engine from the AUR, which is '
            'the entire point of it')
        self.assertNotIn(
            'backintime-cli.git', branch,
            'backintime-cli is a split package and its own AUR repository '
            'is empty, so cloning it builds nothing')
        # Not a ban on the string "/engine": the branch writes the build
        # log to /tmp/engine.log, and a test that failed on that was
        # measuring spelling. What must not happen is mounting the
        # locally built package in, which would test what arch tests.
        self.assertNotRegex(
            branch, r'mounts=.*engine',
            'the branch mounts the locally built engine, so it is testing '
            'the same thing the arch branch already tests')
        self.assertIn(
            'pacman -U', branch,
            'the branch does not install our package with pacman')

    def test_a_failed_engine_import_fails_the_run(self):
        """Printed in every run, acted on in none of them (#259).

        The probe asked the frontend to locate and import the engine and
        then ignored the answer, so ``config module: None`` - the app has
        no engine at all - still came out as VERIFIED. Same shape as the
        Cairo bug one layer deeper: the app starts, so a check that only
        asks whether it started says yes.
        """
        body = self.script.split('esac', 1)[1]
        self.assertIn(
            '_IMPORT_ERROR', body,
            'the verifier never looks at whether the engine imported')
        # Reading it is not checking it: what matters is that the value
        # decides the exit status.
        probe = body.split('_IMPORT_ERROR', 1)[1].split('PROBE', 1)[0]
        self.assertRegex(
            probe, r'_IMPORT_ERROR is not None',
            'the import error is printed but never compared, so a package '
            'with no engine behind its window still passes')
        self.assertIn(
            'SystemExit', probe,
            'nothing fails the run when the engine did not import')
        self.assertRegex(
            probe, r'backend\.config is None',
            'an engine that imports without leaving a config module is '
            'the state that was actually observed, and it is not checked')

    def test_the_nested_probe_carries_no_escape_sequences(self):
        """Measured by breaking it: three container runs died on this.

        The probe is Python inside a Python string inside a
        double-quoted shell string. A ``\\n`` written there survives as a
        real newline and breaks the literal it sits in, so every mode
        failed with ``SyntaxError: unterminated string literal`` and the
        failure had nothing to do with any package.
        """
        body = self.script.split('esac', 1)[1]
        probe = body.split("out = subprocess.run", 1)[1].split("'''],", 1)[0]
        self.assertNotIn(
            '\\n', probe,
            'the nested probe contains an escape sequence, which the '
            'shell resolves before Python ever sees it')
        # Every heredoc in the body is inside the same double-quoted
        # shell string and carries the same trap.
        for name in ('SMOKE', 'CRYPT', 'START'):
            with self.subTest(heredoc=name):
                # Asserted, not split blindly: a missing heredoc has to
                # say so, not raise IndexError from a list comprehension.
                self.assertIn(
                    f"<<'{name}'", body,
                    f'there is no {name} block in the shared body')
                block = body.split(f"<<'{name}'", 1)[1].split(f'\n{name}\n',
                                                              1)[0]
                self.assertNotIn(
                    '\\n', block,
                    f'the {name} source contains an escape sequence the '
                    f'shell resolves before Python sees it')

    def smoke(self):
        """The backup check, asserted into existence before being read."""
        self.assertIn(
            "<<'SMOKE'", self.script,
            'there is no backup check at all: the verifier stops at the '
            'engine importing, which is three gates of evidence that '
            'the layer below is never the one under test')
        return self.script.split("<<'SMOKE'", 1)[1].split('\nSMOKE\n', 1)[0]

    def test_a_verified_package_has_copied_a_file(self):
        """The fourth gate (#267).

        Installs, so it has to start. Starts, so it has to draw. Draws,
        so the engine has to load. The engine loads, so it has to copy
        something: importing config.py proves the module is on disk, not
        that a profile can be created or that rsync runs.
        """
        smoke = self.smoke()
        self.assertIn(
            'take_snapshot', smoke,
            'the check never runs a backup')
        self.assertIn(
            'list_snapshots', smoke,
            'the check runs a backup and never looks for a snapshot')
        # Asserting the return value is not asserting the result: the
        # backend itself has to handle finishing cleanly and producing
        # nothing, so that state has to fail the run.
        self.assertIn(
            'produced no snapshot', smoke,
            'a backup that reports success and creates nothing still '
            'passes, which is the exact shape of every bug the other '
            'three gates were added for')
        self.assertIn(
            'came back different', smoke,
            'the file is never read back out of the snapshot, so a '
            'snapshot directory that exists counts as a backup')

    def test_the_backup_check_runs_for_every_distribution(self):
        """In the shared body, like the Cairo check, not a fifth mode.

        A distribution whose package is verified without ever copying a
        file is a distribution where this gate does not exist, and the
        only way to guarantee that cannot happen is to write it once.
        """
        self.assertEqual(
            self.script.count("<<'SMOKE'"), 1,
            'the backup check is duplicated, so the copies can drift')
        body = self.script.split('esac', 1)[1]
        self.assertIn(
            "<<'SMOKE'", body,
            'the backup check sits inside a per-distribution branch, so a '
            'package can be verified without ever copying anything')

    def crypt(self):
        """The encrypted check, asserted into existence before being read."""
        self.assertIn(
            "<<'CRYPT'", self.script,
            'nothing runs the encrypted setup, which is the second largest '
            'flow in the program and the one that reached users broken in '
            'five releases: the unit tests mock the engine, and an engine '
            'that renamed a parameter or moved a module is precisely what a '
            'mock cannot catch')
        return self.script.split("<<'CRYPT'", 1)[1].split('\nCRYPT\n', 1)[0]

    def test_the_encrypted_setup_is_actually_executed(self):
        """The fifth gate (#273).

        Not "does the engine report local_gocryptfs" - the app asked that
        and offered the feature on the answer, which is how someone got
        told the backup failed with "module 'mount' has no attribute
        'MountManager'". Executed.
        """
        crypt = self.crypt()
        self.assertIn(
            'setup_local_gocryptfs', crypt,
            'the check never calls the setup, so it measures nothing')
        self.assertIn(
            'take_snapshot', crypt,
            'the encrypted check stops at setting encryption up, and a '
            'destination that is configured is not a backup that happened')

    def test_the_encrypted_check_never_simply_skips(self):
        """Both outcomes assert. A silent skip reads like a pass.

        That is not a hypothetical in this repository: VERIFIED_arch and
        VERIFIED_rpm meant nothing for three releases because the engine
        probe printed its result and did not act on it (#259).
        """
        crypt = self.crypt()
        self.assertIn(
            'CRYPT_DECLINED_CLEANLY', crypt,
            'an engine this app cannot drive produces no verdict at all, '
            'so the gate goes quiet exactly where it has something to say')
        self.assertIn(
            'CRYPT_OK', crypt,
            'there is no verdict for the engine where encryption works')
        # The refusal is the product on those engines, so it gets read
        # like one rather than merely counted.
        for leak in ('MountManager', 'core_events'):
            with self.subTest(leak=leak):
                self.assertIn(
                    leak, crypt,
                    f'nothing checks that the refusal keeps {leak} out of a '
                    f'sentence meant for a person')

    def test_an_encrypted_backup_is_not_readable_in_the_destination(self):
        """Otherwise it is a backup with a password field.

        And the unmount has to come first: read while the store is
        mounted, every file is plaintext through the mount and the check
        passes for the wrong reason.
        """
        crypt = self.crypt()
        self.assertIn(
            'release_mount', crypt,
            'the destination is inspected while the encrypted store is '
            'still mounted, so it is read through the plaintext view and '
            'anything at all would pass')
        self.assertIn(
            'plaintext copies in the destination', crypt,
            'nothing looks for the file in the destination, so an '
            'encrypted backup is taken on trust')
        self.assertLess(
            crypt.index('release_mount'),
            crypt.index('plaintext copies in the destination'),
            'the destination is read before the unmount, which reads the '
            'mount rather than the disk')

    def test_the_encrypted_check_runs_for_every_distribution(self):
        """In the shared body, written once, like the other four."""
        self.assertEqual(
            self.script.count("<<'CRYPT'"), 1,
            'the encrypted check is duplicated, so the copies can drift')
        body = self.script.split('esac', 1)[1]
        self.assertIn(
            "<<'CRYPT'", body,
            'the encrypted check sits inside a per-distribution branch, so '
            'a package can be verified without it')

    def test_every_distribution_can_actually_mount_an_encrypted_store(self):
        """A gate needs its tools, and the container needs permission.

        Measured rather than assumed: with the device alone gocryptfs
        gets "fusermount3: mount failed: Operation not permitted", and
        with the capability it mounts in rootless podman.
        """
        installs = self.script.split('esac', 1)[0]
        self.assertEqual(
            installs.count('gocryptfs'), 4,
            'gocryptfs is not installed for all four distributions, so the '
            'encrypted gate refuses for want of a binary and reports it as '
            'the app refusing')
        for flag in ('--device /dev/fuse', '--cap-add SYS_ADMIN'):
            with self.subTest(flag=flag):
                self.assertIn(
                    flag, self.script,
                    f'the container cannot mount FUSE without {flag}, so the '
                    f'encrypted gate cannot run at all')

    def crypt_source(self):
        """The encrypted gate's Python, up to the end of its heredoc.

        Split on the terminator and not on the word: the first bare
        ``CRYPT`` inside the body belongs to ``CRYPT_DECLINED_CLEANLY``,
        which cut the source off before the half these tests are about
        and made one of them pass for no reason.
        """
        body = self.script.split("<<'CRYPT'", 1)[1]
        return body.split(chr(10) + 'CRYPT' + chr(10), 1)[0]

    def test_the_fallback_unmount_path_is_executed(self):
        """The branch no gate had ever taken (#297).

        With the shim providing the FUSE2 name, the engine unmounts
        itself and the rescue in ``take_snapshot`` never runs. That is
        how the rescue stayed broken through three releases while four
        verification modes reported VERIFIED: it was eventually found by
        hand, in a probe written for it. A machine whose temp directory
        cannot be written takes that path on every backup (#287), so it
        is a shipped path and not a theoretical one.
        """
        self.assertIn(
            'CRYPT_FALLBACK_OK', self.script,
            'the encrypted gate only ever exercises the path where the '
            'engine unmounts itself, so the rescue that handles a machine '
            'without the shim is verified by nobody')
        self.assertIn(
            '_SHIM_READY', self.crypt_source(),
            'the shim is not taken away, so the second backup proves the '
            'same thing as the first')

    def test_the_fallback_is_asked_the_questions_that_matter(self):
        """Not just "did it return None".

        The failure in #288 was a backup that had been written, reported
        as an error, missing from the list, with the store left mounted
        and its cleartext readable. A check that only reads the return
        value would have passed on three of those five.
        """
        fallback = self.crypt_source().split('CRYPT_FALLBACK_OK', 1)[0]
        marker = 'the engine can still find fusermount'
        self.assertIn(
            marker, fallback,
            'there is no second round trip with the shim taken away, so '
            'there is nothing here to ask these questions of')
        fallback = fallback.split(marker, 1)[1]
        for question, why in (
                ('take_snapshot', 'the backup is never actually run'),
                ('list_snapshots', 'a written backup missing from the list '
                                   'is half of what #288 was'),
                ('mountinfo', 'the kernel is not asked whether the store is '
                              'still mounted, so the gate can agree with the '
                              'app'),
                ('release_mount', 'the destination is never released, so '
                                  'nothing is being tested')):
            with self.subTest(question=question):
                self.assertIn(question, fallback, why)

    def test_the_fallback_check_runs_for_every_distribution(self):
        """Common body, like every other gate here.

        A check that only runs for the package that happened to break is
        a check the next package walks past.
        """
        body = self.script.split('esac', 1)[1]
        self.assertIn(
            'CRYPT_FALLBACK_OK', body,
            'the fallback check sits in a per-distribution branch, so a '
            'package can be verified without it')

    def test_the_engine_modes_are_reported(self):
        """Capability, not version, is what the app branches on.

        1.5.5 has no gocryptfs, 1.7.0 has it over local paths only, 2.0
        dropped EncFS. A verification that does not say which modes the
        installed engine offers cannot be used to check a claim about
        them, which is what #248 turned out to be.
        """
        body = self.script.split('esac', 1)[1]
        self.assertIn(
            'SNAPSHOT_MODES', body,
            'the verifier never reports the snapshot modes the engine it '
            'resolved actually offers')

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

    def sched_source(self):
        """The schedule gate's Python, up to the end of its heredoc.

        Split on the terminator and not on the word, the same trap the
        encrypted gate hit: the body says SCHED_OK and SCHED_INSTALLED_OK
        before the heredoc ends.
        """
        self.assertIn(
            "<<'SCHED'", self.script,
            'verify.sh has no schedule gate, so a package can be declared '
            'VERIFIED without anything having checked that it can take a '
            'backup on its own - which is the only reason to leave a '
            'backup tool installed (#301)')
        body = self.script.split("<<'SCHED'", 1)[1]
        return body.split(chr(10) + 'SCHED' + chr(10), 1)[0]

    def test_a_schedule_is_actually_installed(self):
        """The gate for the thing the app is for (#301).

        Five gates covered installing, starting, loading the engine,
        copying a file and encrypting one. None of them scheduled
        anything, so Debian shipped three releases in which a schedule
        was accepted, stored, reported as supported and never written to
        the crontab - because the app drove it through a method name
        1.5.5 does not have, and caught the AttributeError.
        """
        source = self.sched_source()
        self.assertIn(
            'apply_automation()', source,
            'the gate never asks the app to install a schedule')
        self.assertRegex(
            source, r'subprocess\.run\(\[crontab',
            'the gate does not read the real crontab, so it can only ask '
            'the app whether the app succeeded - which is exactly what '
            'answered True on Debian for three releases')

    def test_the_gate_does_not_use_the_apps_own_parser(self):
        """Independence, because the parser had a bug of its own (#302).

        ``cron_line_runs_profile()`` could not read the spelling 1.5.5
        writes, so a gate built on it would have confirmed the app's
        wrong answer with the app's wrong reading. The match is written
        in the gate instead.
        """
        source = self.sched_source()
        self.assertNotIn(
            'cron_line_runs_profile', source,
            'the gate checks the crontab with the same function the app '
            'uses, so a bug in that function hides itself')
        self.assertIn(
            '--profile(-id)?', source,
            'the gate does not accept both spellings of the profile '
            'argument, so it passes on one engine and fails on the other '
            'for a schedule that is correctly installed')

    def test_an_engine_that_cannot_schedule_is_asserted_too(self):
        """Both outcomes, neither of them a skip.

        Same rule as the encrypted gate: a gate that quietly stops
        running looks exactly like a gate that passes, which is how
        VERIFIED meant nothing for three releases (#259). An engine with
        no installer has to make the app decline, not offer.
        """
        source = self.sched_source()
        self.assertIn('SCHED_DECLINED_CLEANLY', source)
        self.assertIn('SCHED_INSTALLED_OK', source)
        self.assertIn(
            'the app offers a schedule it cannot install', source,
            'the gate lets an engine with no installer pass without '
            'checking that the app admits it')

    def test_the_mode_the_app_shows_is_checked_too(self):
        """A schedule in the crontab the app cannot name (#303).

        The gate for #301 passed while printing ``schedule mode now: ?``,
        because an installed entry was all it asked about. On 1.5.5
        scheduleMode() answers a bare int, so the windows read every mode
        as nothing: a daily copy was displayed as "never", and a profile
        with no schedule asked for cron and was then reported as a
        schedule that had failed to install. Installing it is half the
        job; being able to say what was installed is the other half.
        """
        source = self.sched_source()
        self.assertIn(
            'schedule_mode_name()', source,
            'the gate never asks the app what schedule it thinks it has, '
            'so an entry in the crontab the app reports as "no schedule" '
            'passes')
        self.assertIn(
            "!= 'DAY'", source,
            'the gate reads the mode back without asserting it, so any '
            'answer including none at all counts as a pass')
        self.assertIn(
            'SCHED_DISABLED_OK', source,
            'the gate never checks that no schedule stays distinguishable '
            'from a schedule, which is the half of #303 that reported an '
            'unscheduled profile as a broken one')

    def retain_source(self):
        """The retention gate's Python, up to the end of its heredoc."""
        self.assertIn(
            "<<'RETAIN'", self.script,
            'verify.sh has no retention gate, so a package can be declared '
            'VERIFIED without anything having checked that the retention '
            'the user picks is the retention that gets stored - which is '
            'the other half of what a backup tool is for (#307)')
        body = self.script.split("<<'RETAIN'", 1)[1]
        return body.split(chr(10) + 'RETAIN' + chr(10), 1)[0]

    def test_the_retention_is_read_back_off_the_disk(self):
        """Asked of the config file, not of the app (#307).

        The app reading its own setting back was one of the two bugs: the
        unit was handed over as an enum member, 1.5.5 stored str() of it,
        and it read back as the default of a year while the window kept
        showing what had been clicked. A gate that asks the app the
        question agrees with the app.
        """
        source = self.retain_source()
        self.assertIn(
            ".config' / 'backintime' / 'config'", source,
            'the retention gate never opens the config file, so a unit '
            'stored as a word passes')
        self.assertIn(
            'isdigit()', source,
            'the gate reads the stored unit without checking that it is a '
            'number, which is the whole failure')
        self.assertIn(
            'TimeUnit.', source,
            'the gate does not look for an enum member in the file, so the '
            'same mistake in another setting passes')
        self.assertIn('RETAIN_OK', source)

    def test_the_retention_gate_asserts_the_engine_acts_on_it(self):
        """Stored is not the same as applied."""
        source = self.retain_source()
        self.assertIn(
            '0001-01-01', source,
            'the gate never checks that the engine would remove anything, '
            'and date(1, 1, 1) is how it says it will not')

    def test_the_crontab_binary_is_installed_everywhere(self):
        """A gate needs its tools, for all four packages."""
        installs = self.script.split('esac', 1)[0]
        self.assertEqual(
            installs.count('cron'), 4,
            'a crontab implementation is not installed for all four '
            'distributions, so the schedule gate reports the container as '
            'the app failing to schedule')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('VERIFY_COVERAGE_TESTS_PASSED')
    else:
        raise SystemExit(1)
