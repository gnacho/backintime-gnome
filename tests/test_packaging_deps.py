"""Every package definition has to declare what the app needs (#236).

The timeline and the progress ring are ``Gtk.DrawingArea`` widgets with
draw functions, so they receive a ``cairo.Context`` and need the pycairo
bridge. No packaging system installs it on its own: on Arch
``python-cairo`` is merely an *optdepend* of ``python-gobject``, and on
Debian ``python3-gi`` does not pull ``python3-gi-cairo`` either.
Measured in a clean Arch container with exactly what the PKGBUILD used
to declare::

    python-cairo installed by that:
      NO
    --- draw func with only the declared dependencies:
    TypeError: Couldn't find foreign struct converter for 'cairo.Context'
    --- same thing after installing python-cairo:
    draw func got: Context

What makes this worth a test rather than a one-line fix is how it hides:
the app starts, the window opens, the file list works, and the timeline
the whole interface is built around is simply blank, with the error
going to a terminal nobody is reading. It went unnoticed here because
this machine has ``python-cairo`` installed as an optdepend of something
else, which is the trap: satisfied by accident on the developer's
machine.

So this checks the package definitions as text, which is the only place
all three can be checked at once and the only thing that catches a
fourth one being added.
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# path -> (what it must say for the Cairo bridge, for the engine)
DEFINITIONS = {
    'packaging/aur/PKGBUILD': ('python-cairo', 'backintime-cli'),
    'packaging/deb/control.in': ('python3-gi-cairo', 'backintime-common'),
    'packaging/rpm/backintime-gnome.spec.in': ('python3-cairo',
                                               'backintime-common'),
}

# Where the launcher and the backend look, which is what the layout of
# every package has to agree with.
LAUNCHER_PATHS = ('/usr/lib/backintime-gnome', '/usr/share/backintime-gnome')


def read(relative):
    path = ROOT / relative
    return path.read_text(encoding='utf-8') if path.is_file() else None


def declared_lines(text):
    """Dependency lines only, so a mention in a comment does not count."""
    kept = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        kept.append(stripped)
    return '\n'.join(kept)


class PackageDefinitionTests(unittest.TestCase):
    def test_every_definition_exists(self):
        """The floor: a missing file would make the rest pass vacuously."""
        missing = [name for name in DEFINITIONS if read(name) is None]
        self.assertEqual(
            missing, [],
            f'these package definitions are not in the tree, so nothing '
            f'below is being checked for them: {missing}')

    def test_the_cairo_bridge_is_a_hard_dependency(self):
        offenders = []
        for name, (bridge, _engine) in DEFINITIONS.items():
            text = read(name)
            if text is None:
                continue
            if bridge not in declared_lines(text):
                offenders.append(f'{name} does not require {bridge}')
        self.assertEqual(
            offenders, [],
            f'the timeline and the progress ring would be blank: {offenders}')

    def test_the_engine_is_a_hard_dependency(self):
        """Without Back In Time's own core there is nothing to drive."""
        offenders = []
        for name, (_bridge, engine) in DEFINITIONS.items():
            text = read(name)
            if text is None:
                continue
            if engine not in declared_lines(text):
                offenders.append(f'{name} does not require {engine}')
        self.assertEqual(offenders, [], f'{offenders}')

    def test_the_launcher_knows_both_install_layouts(self):
        """Arch installs under /usr/lib, the deb and the rpm under /usr/share.

        The launcher is what has to find the code in either place, so if a
        package moves it somewhere the launcher does not look, the command
        installs fine and then cannot import anything.
        """
        launcher = read('backintime-gnome')
        self.assertIsNotNone(launcher, 'the launcher script is missing')
        for path in LAUNCHER_PATHS:
            self.assertIn(
                path, launcher,
                f'the launcher does not look in {path}, which one of the '
                f'packages installs into')

    def test_the_packages_install_where_the_launcher_looks(self):
        definitions = {
            'packaging/aur/PKGBUILD': '/usr/lib/$pkgname',
            'packaging/deb/build.sh': '/usr/share/$pkg',
            'packaging/rpm/backintime-gnome.spec.in': '%{_datadir}/%{name}',
        }
        for name, expected in definitions.items():
            text = read(name)
            self.assertIsNotNone(text, f'{name} is missing')
            self.assertIn(
                expected, text,
                f'{name} no longer installs the code into {expected}, so the '
                f'launcher would not find it')

    def test_the_verifier_checks_the_bridge_and_not_just_the_start(self):
        """Starting is not evidence: the failure is silent and the app runs.

        The first .deb built reported the Cairo error four times in a run
        that installed cleanly and opened a window, so the verifier has to
        read the output rather than count windows.
        """
        verifier = read('packaging/verify.sh')
        self.assertIsNotNone(verifier, 'packaging/verify.sh is missing')
        self.assertIn(
            'foreign struct converter', verifier,
            'the verifier does not look for the Cairo failure, so it would '
            'pass a package whose timeline never paints')
        self.assertTrue(
            re.search(r'xwininfo|mapped a window', verifier),
            'the verifier does not check that a window is actually mapped')

    def test_every_package_declares_the_icon_theme_it_installs_into(self):
        """All three install into hicolor and none of them said so (#253).

        namcap reports it as an error on Arch, and Debian and Fedora both
        ask for it from anything using that hierarchy. It arrives with
        gtk4 anyway, which is exactly why it went unnoticed: the packages
        install and the icons appear. A package that works because of
        what something else happens to require breaks for a reason nobody
        can see.
        """
        for path in ('packaging/aur/PKGBUILD', 'packaging/deb/control.in',
                     'packaging/rpm/backintime-gnome.spec.in'):
            with self.subTest(package=path):
                text = read(path)
                self.assertIsNotNone(text, f'{path} is missing')
                self.assertIn(
                    'hicolor-icon-theme', text,
                    f'{path} installs icons into /usr/share/icons/hicolor '
                    f'without depending on the theme that owns it')

    def test_the_arch_package_declares_python_and_glib(self):
        """Pure Python running /usr/bin/python, importing GLib (#253).

        Both reported as errors by namcap and both absent, while the
        .deb and the .rpm had declared python3 all along.
        """
        pkgbuild = read('packaging/aur/PKGBUILD')
        self.assertIsNotNone(pkgbuild, 'the PKGBUILD is missing')
        block = re.search(r'^depends=\((.*?)\)$', pkgbuild,
                          re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(block, 'the PKGBUILD declares no depends')
        declared = block.group(1).split()
        for needed in ('python', 'glib2'):
            with self.subTest(dependency=needed):
                self.assertIn(
                    needed, declared,
                    f'the Arch package does not depend on {needed}, which '
                    f'it only gets through python-gobject: {declared}')

    def test_the_binary_the_engine_runs_is_declared(self):
        """Absent on Arch and Fedora, and the app dies behind its window.

        The engine shells out to the which binary while being imported,
        in common/schedule.py. Measured in a clean Arch container with
        nothing else changed: without it the import raises and there is
        no engine at all, with it the snapshot modes appear (#260).

        Word tokens, not substrings: "which" is a common English word and
        both files are full of prose that contains it.
        """
        pkgbuild = read('packaging/aur/PKGBUILD')
        self.assertIsNotNone(pkgbuild, 'the PKGBUILD is missing')
        block = re.search(r'^depends=\((.*?)\)$', pkgbuild,
                          re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(block, 'the PKGBUILD declares no depends')
        self.assertIn(
            'which', block.group(1).split(),
            'the Arch package does not depend on which, so a clean Arch '
            'install opens a window with no engine behind it')

        spec = read('packaging/rpm/backintime-gnome.spec.in')
        self.assertIsNotNone(spec, 'the spec is missing')
        required = re.findall(r'^Requires:\s+(\S+)', spec, re.MULTILINE)
        self.assertIn(
            'which', required,
            f'the Fedora package does not require which, which Fedora 45 '
            f'does not install either: {required}')

    def test_debian_does_not_declare_a_package_that_does_not_exist(self):
        """The same bug, where the fix would be a different bug (#260).

        Debian has no package called which: /usr/bin/which is an
        alternative owned by debianutils, which is Essential and so never
        declared. Measured on trixie: dpkg -S finds no owner for it,
        debianutils 5.23.2 is installed, and the engine imports fine.
        Declaring it anyway would make the .deb uninstallable.
        """
        control = read('packaging/deb/control.in')
        self.assertIsNotNone(control, 'the control template is missing')
        depends = re.search(r'^Depends:(.*)$', control, re.MULTILINE)
        self.assertIsNotNone(depends, 'the control template has no Depends')
        declared = [part.split()[0]
                    for part in depends.group(1).split(',') if part.strip()]
        self.assertNotIn(
            'which', declared,
            'the .deb depends on a package Debian does not have, so it '
            'cannot be installed at all')
        # And the reason is written down where the next person looks,
        # because an undeclared dependency and a deliberately undeclared
        # one are indistinguishable from the file alone.
        build = read('packaging/deb/build.sh')
        self.assertIsNotNone(build, 'the deb build script is missing')
        self.assertIn(
            'debianutils', build,
            'nothing records why the .deb omits a dependency the other '
            'two declare, so it reads as the oversight it is not')

    def test_the_three_packages_agree_on_the_revision(self):
        """One version, one revision number, in all three formats.

        0.5.5 was first built as 0.5.5-3 for Debian and Fedora, because
        REVISION and RELEASE kept the value the previous version ended
        on, while the PKGBUILD had already been reset to pkgrel=1. Three
        packages of the same code under three different revisions, and
        nothing measured it. A user comparing what they have with what
        is published cannot do it when the number means a different
        thing per distribution.
        """
        pkgbuild = read('packaging/aur/PKGBUILD')
        self.assertIsNotNone(pkgbuild, 'the PKGBUILD is missing')
        deb_build = read('packaging/deb/build.sh')
        self.assertIsNotNone(deb_build, 'the deb build script is missing')
        rpm_build = read('packaging/rpm/build.sh')
        self.assertIsNotNone(rpm_build, 'the rpm build script is missing')

        pkgrel = re.search(r'^pkgrel=(\d+)$', pkgbuild, re.MULTILINE)
        self.assertIsNotNone(pkgrel, 'the PKGBUILD declares no pkgrel')
        deb = re.search(r'^REVISION=\D*(\d+)', deb_build, re.MULTILINE)
        self.assertIsNotNone(deb, 'the deb build declares no REVISION')
        rpm = re.search(r'^RELEASE=\D*(\d+)', rpm_build, re.MULTILINE)
        self.assertIsNotNone(rpm, 'the rpm build declares no RELEASE')

        self.assertEqual(
            (deb.group(1), rpm.group(1)),
            (pkgrel.group(1), pkgrel.group(1)),
            f'deb says revision {deb.group(1)}, rpm says {rpm.group(1)} '
            f'and the PKGBUILD says {pkgrel.group(1)}, so the same '
            f'version ships under three different revisions')

    def test_the_commit_built_is_the_one_the_tag_points_at(self):
        """pkgver says 0.5.4, so _commit should be what v0.5.4 is.

        Not pedantry: an AUR user reading the PKGBUILD can check that the
        source matches the release, and cannot if it points at some other
        commit that merely happened to be the tip at build time. Skipped
        where the tag is absent, which is any clone made without tags.
        """
        pkgbuild = read('packaging/aur/PKGBUILD')
        self.assertIsNotNone(pkgbuild, 'the PKGBUILD is missing')
        version = re.search(r'^pkgver=(\S+)$', pkgbuild, re.MULTILINE)
        commit = re.search(r'^_commit=(\S+)$', pkgbuild, re.MULTILINE)
        self.assertIsNotNone(version, 'the PKGBUILD declares no pkgver')
        self.assertIsNotNone(commit, 'the PKGBUILD declares no _commit')
        tag = f'v{version.group(1)}'
        found = subprocess.run(
            ['git', 'rev-parse', '--verify', '--quiet', f'{tag}^{{commit}}'],
            cwd=ROOT, capture_output=True, text=True)
        if found.returncode != 0:
            raise unittest.SkipTest(f'{tag} does not exist here yet')
        self.assertEqual(
            commit.group(1), found.stdout.strip(),
            f'the PKGBUILD builds a commit that is not what {tag} points '
            f'at, so the package cannot be checked against the release')

    def test_no_optdepend_promises_a_version_of_the_engine(self):
        """The mistake of #248, in the text pacman prints while installing.

        \"encrypted profiles with Back In Time 2.0\" is wrong the same way
        the in-app message was: gocryptfs arrived during 1.x, and 1.7.0,
        which the AUR itself ships, implements it over local paths::

            1.5.5  : local, ssh, local_encfs, ssh_encfs
            1.7.0  : local, local_gocryptfs, ssh, local_encfs, ssh_encfs
            2.0rc2 : local, local_gocryptfs, ssh, ssh_gocryptfs

        Measured in clean containers. The package cannot know which
        release a user would need, so it should name the capability and
        stop there.
        """
        pkgbuild = read('packaging/aur/PKGBUILD')
        self.assertIsNotNone(pkgbuild, 'the PKGBUILD is missing')
        block = re.search(r'^optdepends=\((.*?)\)$', pkgbuild,
                          re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(block, 'the PKGBUILD declares no optdepends')
        offending = [line.strip() for line in block.group(1).splitlines()
                     if re.search(r'Back In Time\s+\d+\.\d+', line)]
        self.assertEqual(
            offending, [],
            f'an optdepend promises a version of the engine, which is what '
            f'#248 was about: {offending}')

    def test_the_aur_download_is_named_after_the_commit_it_is(self):
        """Named by version, a cached archive of any commit matched (#245).

        makepkg reuses a download it already has, by file name, so
        $pkgname-$pkgver.tar.gz in the build directory could be the
        archive of any commit ever built as that version. Every time this
        happened the checksum caught it, which is what checksums are for;
        what it cost was a checksum failure that reads like a corrupted
        download, at the worst possible moment.
        """
        pkgbuild = read('packaging/aur/PKGBUILD')
        self.assertIsNotNone(pkgbuild, 'the PKGBUILD is missing')
        source = re.search(r'^source=\((.*)\)$', pkgbuild, re.MULTILINE)
        self.assertIsNotNone(source, 'the PKGBUILD declares no source')
        name = source.group(1).split('::', 1)[0]
        self.assertIn(
            '$_commit', name,
            f'the download is named {name}, which does not identify which '
            f'commit it holds, so a stale one is found and kept')


class WorkflowTests(unittest.TestCase):
    """The check above is only a check where the runner lets it run."""

    def test_the_test_workflow_fetches_the_tags(self):
        """Without tags, `test_the_commit_built_is_the_one_the_tag_points_at`
        skips itself, and `actions/checkout` fetches none by default. It
        skipped in every run this workflow had ever done, so #382 - a release
        whose PKGBUILD named a commit the tag does not point at - went out
        with the suite green. Measured both ways: a clone made the way CI
        makes one reports `OK (skipped=1)`, and the same tree with its tags
        fails on exactly that mismatch.

        Tied here rather than left as a comment for the reason #348 and #332
        both gave: the condition was already declared where someone had to
        remember it, and remembering is what failed.
        """
        text = (ROOT / '.github/workflows/tests.yml').read_text(encoding='utf-8')
        checkout = re.search(r'uses: actions/checkout@[^\n]*((?:\n[ ]{8,}[^\n]*)*)', text)
        self.assertIsNotNone(checkout, 'the checkout step changed shape')
        options = checkout.group(1)
        self.assertTrue(
            re.search(r'fetch-tags:\s*true', options)
            or re.search(r'fetch-depth:\s*0', options),
            'the checkout fetches no tags, so the check that the package '
            'matches the release silently skips in every run')

    def _concurrency_group(self, ref, sha):
        """The `concurrency.group` of tests.yml as one event would render it.

        Matching the line with a regex would only say the expression
        mentions `github.sha`, and what has to hold is a property of the
        groups themselves: two commits on master must not land in the same
        one. So the expression is evaluated, for the two operators it is
        written with. Anything else fails loudly rather than passing
        vacuously - a check that cannot read the condition is not reporting
        on it.
        """
        text = (ROOT / '.github/workflows/tests.yml').read_text(encoding='utf-8')
        declaration = re.search(
            r'^concurrency:\n(?:[ ]+[^\n]*\n)*?[ ]+group:[ ]*([^\n]*)',
            text, re.MULTILINE)
        self.assertIsNotNone(declaration, 'the workflow declares no concurrency group')

        def evaluate(match):
            body = match.group(1)
            body = body.replace('github.ref', repr(ref)).replace('github.sha', repr(sha))
            body = body.replace('&&', ' and ').replace('||', ' or ')
            try:
                return str(eval(body, {'__builtins__': {}}, {}))  # noqa: S307
            except Exception as error:
                self.fail(
                    f'the concurrency group is written with syntax this check '
                    f'cannot evaluate ({body.strip()}: {error}), so it no '
                    f'longer says whether master commits share a group')

        return re.sub(r'\$\{\{(.*?)\}\}', evaluate, declaration.group(1).strip())

    def test_two_commits_on_master_do_not_share_a_concurrency_group(self):
        """A merge used to be able to end with no completed run at all.

        `61e6698` is on master and has exactly one run, cancelled after
        3m59s by the merge that followed it; two of the twenty master runs
        around it are in that state. The release recipe reads master's
        colour before tagging, and "green" must not be able to mean "the
        run was cancelled and the one before it passed".
        """
        first = self._concurrency_group('refs/heads/master', 'a' * 40)
        second = self._concurrency_group('refs/heads/master', 'b' * 40)
        self.assertNotEqual(
            first, second,
            'both master commits queue in the group ' + first + ', so the '
            'second one takes the first one\'s run away')

    def test_two_pushes_to_a_pull_request_share_a_concurrency_group(self):
        """Cancelling is right where it was right: on a branch under review,
        a push makes the previous run pointless, and paying for both is
        paying twice to learn about a tree nobody will merge.
        """
        first = self._concurrency_group('refs/pull/42/merge', 'a' * 40)
        second = self._concurrency_group('refs/pull/42/merge', 'b' * 40)
        self.assertEqual(
            first, second,
            'each push to a pull request now runs in its own group, so a '
            'superseded run keeps a runner busy to the end')

    def test_a_superseded_pull_request_run_is_cancelled_rather_than_queued(self):
        """Sharing the group only supersedes anything while the cancellation
        is still switched on; without it the older run finishes first and the
        new one waits behind it, which is the slowest of the three options.
        """
        text = (ROOT / '.github/workflows/tests.yml').read_text(encoding='utf-8')
        declaration = re.search(
            r'^concurrency:\n(?:[ ]+[^\n]*\n)*?[ ]+cancel-in-progress:[ ]*([^\n]*)',
            text, re.MULTILINE)
        self.assertIsNotNone(
            declaration, 'the workflow no longer cancels superseded runs')
        self.assertEqual(
            declaration.group(1).strip(), 'true',
            'superseded pull request runs are no longer cancelled')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PACKAGING_DEPS_TESTS_PASSED')
    else:
        raise SystemExit(1)
