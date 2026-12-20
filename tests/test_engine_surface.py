"""Every engine name the app uses, checked against all three engines.

The expensive bugs in this tracker all have one shape: the app asks the
engine for a name that one version has and another does not, and the
user gets an AttributeError with a line number in it (#274, #288, #295,
#301, #302, #303, #310). Three of those were not found by hitting them.
They were found by walking the app's AST for every attribute read off
an engine module or an engine object, and checking each name against the
1.5.5, 1.7.0 and 2.0 sources.

That pass lived in a scratch directory outside the repository, which is
the same defect #306 was about, so it is a test now (#312).

A name that is not in all three engines is not automatically a bug: most
of them are reached through a getattr with an alternative branch, or sit
on a code path only one engine ever takes. Those are listed in ACCEPTED
with the reason, measured rather than assumed. What this pins is that a
*new* one cannot appear quietly: it fails here, with the file it is used
in, instead of in somebody's bug report.

ACCEPTED is checked in both directions. An entry that is no longer
missing, or no longer used, fails too - a list of exceptions nobody
prunes becomes noise, and noise gets suppressed.
"""
import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import engine_sources  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'bitgnome'

# The module names the app reaches the engine through, as imported.
ENGINE_MODULES = {'config', 'tools', 'snapshots', 'mount', 'logger',
                  'password', 'encfstools', 'gocryptfstools', 'sshtools',
                  'snapshotlog', 'bitbase', 'konfig'}
# And the attribute names that hold engine objects.
ENGINE_OBJECTS = {'cfg', 'sn', '_sn', 'snapshot', 'manager', '_controller'}
# ui.py's `manager` is Adw.StyleManager, which is not an engine object at
# all. Counting it put four GTK methods in the report as missing from
# every engine, which is true and meaningless.
NOT_THE_ENGINE = {('manager', 'ui.py')}

ENGINES = ('1.5.5', '1.7.0', '2.0')

# (accessed through, name) -> why it is allowed to be missing somewhere.
# Every reason here was checked against the code or measured in a
# container, not assumed. Adding an entry is a claim somebody can
# re-check; the tests below make sure it stays a claim about something
# that is still missing and still used.
ACCEPTED = {
    ('bitbase', 'DEFAULT_CONFIG_FILE_PATH'):
        'read with getattr(_bitbase, ..., None) and an alternative branch '
        'that builds the path itself (backend.py, _locate_common)',
    ('bitbase', 'context'):
        'read with getattr(_bitbase, "context", None) first; the branch '
        'that fills it only runs when the 2.0 module provides it',
    ('cfg', 'get_profile'):
        'the else branch of setProfileName, which both older engines have: '
        'only 2.0 made Profile.name read only',
    ('cfg', 'setLocalGocryptfsPath'):
        'reached with getattr, and 1.5.5 has no gocryptfs at all - it '
        'ships no gocryptfstools module, so the path is never offered',
    ('cfg', 'the_dict'):
        'the else branch of removeProfile, which both older engines have; '
        'only 2.0 dropped it in favour of the dict',
    ('_controller', 'get_backend'):
        'on the legacy adapter, which is only built when mount.MountManager '
        'is absent and gocryptfs_backend_available() is True: that needs '
        'mount.Mount and gocryptfstools.GocryptfsMount, so neither 1.5.5 '
        '(no gocryptfs) nor 2.0 (has MountManager) ever gets there',
    ('_controller', 'init_backend'):
        'same adapter, same gate: 1.5.5 has no gocryptfstools and 2.0 '
        'never builds the adapter because mount.MountManager exists',
    ('_controller', 'preMountCheck'):
        'same adapter; 2.0 never builds it, and the name is the 1.x '
        'spelling of what MountManager.validate() does',
    ('konfig', 'Konfig'):
        'imported inside a try/except in _reload_config, which answers '
        'False when the module is not there (1.x keeps no such cache)',
    ('manager', 'encryptor'):
        'only read in setup_ssh_gocryptfs, where the manager comes from '
        'mount.MountManager.create and is therefore the 2.0 one; the '
        'remote mode is not offered on the older engines',
    ('manager', 'validate'):
        'the legacy adapter implements validate() itself, so the name is '
        'answered by this repository rather than by the older engines',
    ('mount', 'MountManager'):
        'read with getattr(mount, "MountManager", None) and the legacy '
        'adapter is the alternative; the one unguarded use is in '
        'setup_ssh_gocryptfs, which the older engines never offer because '
        'ssh_gocryptfs is not in their snapshot_modes()',
}


def pinned_modules():
    """The module names the lock carries, which is what gets compared.

    Taken from the lock rather than from ENGINE_MODULES: the names the
    app imports are not the only files that define what the engine
    offers. On 1.x most of what ``cfg`` answers - currentProfile,
    addProfile, profileName - is defined in configfile.py, which the app
    never imports, and leaving it out reported four present methods as
    missing from both older engines.
    """
    from_lock = {Path(relative).stem
                 for _version, relative in engine_sources.HASHES}
    # konfig is 2.0 only, so nothing pins it, but it still has to be read
    # out of the installed core or Konfig looks absent everywhere.
    return sorted(from_lock | ENGINE_MODULES)


def engine_modules(version):
    """The engine sources to read for one version.

    The older two come from the hash-pinned cache, every file the lock
    has for that version. 2.0 is the installed core, read where it is,
    resolving each name to a file *or* a package: 2.0 turned mount.py
    into mount/, with MountManager in its __init__, and looking only for
    mount.py reported MountManager as missing from the one engine that
    has it.
    """
    found = {}
    if version != '2.0':
        for pinned_version, relative in sorted(engine_sources.HASHES):
            if pinned_version != version:
                continue
            text, _problem = engine_sources.read(version, relative)
            if text is not None:
                found[relative] = text
        return found
    for name in pinned_modules():
        single = engine_sources.INSTALLED / 'common' / f'{name}.py'
        package = engine_sources.INSTALLED / 'common' / name
        if single.is_file():
            found[f'common/{name}.py'] = single.read_text(errors='ignore')
        elif package.is_dir():
            for part in sorted(package.glob('*.py')):
                found[f'common/{name}/{part.name}'] = \
                    part.read_text(errors='ignore')
    return found


def names_defined(text):
    """Every name a source file defines, by AST rather than by regex.

    Functions, classes, module and class level assignments, and the
    attributes assigned on self: SNAPSHOT_MODES is an instance attribute
    filled in Config.__init__, and reading it off the class answers None.
    """
    names = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return names
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                names.update(_assigned(target))
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            names.update(_assigned(node.target))
    return names


def _assigned(target):
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, ast.Attribute):
        base = target.value
        if isinstance(base, ast.Name) and base.id == 'self':
            return {target.attr}
        return set()
    if isinstance(target, (ast.Tuple, ast.List)):
        found = set()
        for element in target.elts:
            found.update(_assigned(element))
        return found
    return set()


def engine_surface_used():
    """(via, name) -> the app files that read it off the engine."""
    used = {}
    for path in sorted(APP.glob('*.py')):
        tree = ast.parse(path.read_text('utf-8'))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute):
                continue
            base = node.value
            via = None
            if isinstance(base, ast.Name) and base.id in ENGINE_MODULES:
                via = base.id
            elif isinstance(base, ast.Name) and base.id in ENGINE_OBJECTS:
                via = base.id
            elif isinstance(base, ast.Attribute) and \
                    base.attr in ENGINE_OBJECTS:
                via = base.attr
            if via is None or (via, path.name) in NOT_THE_ENGINE:
                continue
            if node.attr.startswith('__'):
                continue
            used.setdefault((via, node.attr), set()).add(path.name)
    return used


class EngineSurfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.used = engine_surface_used()
        cls.defined = {}
        for version in ENGINES:
            names = set()
            for text in engine_modules(version).values():
                names.update(names_defined(text))
            cls.defined[version] = names

    def test_the_engines_could_be_read_at_all(self):
        """Without the sources this test would pass by checking nothing.

        Which is exactly the failure mode #306 was about, so it is
        asserted rather than skipped.
        """
        for version in ENGINES:
            with self.subTest(engine=version):
                self.assertGreater(
                    len(self.defined[version]), 200,
                    f'almost nothing was read for the {version} engine, so '
                    f'every name would look missing. Run '
                    f'tests/fetch_engine_sources.py; for 2.0, install the '
                    f'Back In Time core.')

    def test_the_app_still_touches_the_engine(self):
        self.assertGreater(
            len(self.used), 50,
            'the AST walk found almost no engine access, so either the '
            'app stopped using the engine or this stopped looking')

    def missing_now(self):
        """(via, name) -> which engines lack it, for everything used."""
        gaps = {}
        for key, where in sorted(self.used.items()):
            _via, name = key
            absent = [v for v in ENGINES if name not in self.defined[v]]
            if absent:
                gaps[key] = (absent, sorted(where))
        return gaps

    def test_no_unlisted_name_is_missing_from_an_engine(self):
        gaps = self.missing_now()
        surprises = {k: v for k, v in gaps.items() if k not in ACCEPTED}
        report = '; '.join(
            f'{via}.{name} is not in {"/".join(absent)} '
            f'(used in {",".join(where)})'
            for (via, name), (absent, where) in sorted(surprises.items()))
        self.assertEqual(
            surprises, {},
            'the app reads engine names that some supported engine does '
            'not have, which is an AttributeError in front of a user on '
            'that engine unless the call is guarded. Either guard it and '
            'add it to ACCEPTED with the reason, or stop calling it: '
            + report)

    def test_every_accepted_entry_is_still_needed(self):
        """A stale exception is worse than none: it hides the next one."""
        gaps = self.missing_now()
        stale = sorted(k for k in ACCEPTED if k not in gaps)
        self.assertEqual(
            [f'{via}.{name}' for via, name in stale], [],
            'these are listed as allowed to be missing, but are not '
            'missing any more - either the engines grew them or the app '
            'stopped calling them. Remove them from ACCEPTED so the list '
            'keeps meaning something')

    def test_every_accepted_entry_says_why(self):
        for key, reason in sorted(ACCEPTED.items()):
            with self.subTest(symbol='.'.join(key)):
                self.assertGreater(
                    len(reason), 25,
                    'an exception without a reason is an exception nobody '
                    'can re-check later')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ENGINE_SURFACE_TESTS_PASSED')
    else:
        raise SystemExit(1)
