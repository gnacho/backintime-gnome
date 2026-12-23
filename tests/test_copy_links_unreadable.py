"""A backup that refuses to run, and the reason given is «'x'».

`prepare_destination_tree()` read the symlink setting inside the `try`
that wraps the engine call, and `Konfig.to_bool` is a dictionary lookup:

    def to_bool(value: str) -> bool:
        return {'true': True, 'false': False}[value.lower()]

so anything that is not `true` or `false` raises `KeyError`, and
`str(KeyError('x'))` is `"'x'"`. Measured against the real core, before
any of this was changed:

    en disco sano: False
    copyLinks() lanza KeyError: 'x'
    prepare_destination_tree -> ok=False detail="'x'"
    .../Destino/backintime existe: False
    tras escribir: 'true'

The tree the engine refuses to work without was never created, and
`take_snapshot()` handed that string back as the reason the backup did not
run. The write surviving the failed read is the same premise as #412,
#413, #415, #420, #422, #425 and #426; what is different is that this one
stops the backup instead of printing a wrong label.

One `try` covered two different failures: the engine could not prepare the
destination, and we could not even assemble the arguments to ask it. Only
the first is about the destination, and the checks here keep the two
apart.

`hostUserProfile()` is deliberately left where it is: its three values
come back as stored strings, with no conversion, so there is nothing for a
failed read to collapse. `test_the_other_arguments_cannot_fail` says so,
and fails if that stops being true.
"""
import itertools
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home  # noqa: E402

CONFIG = '~/.config/backintime/config'
KEY = 'profile1.snapshots.copy_links'
OPTION = 'enlaces simbólicos'


def stored(key=KEY):
    path = Path(os.path.expanduser(CONFIG))
    if not path.exists():
        return None
    m = re.search(rf'^{re.escape(key)}=(.*)$', path.read_text(), re.M)
    return m.group(1) if m else None


def poison(value='x', key=KEY):
    path = Path(os.path.expanduser(CONFIG))
    raw = path.read_text()
    if re.search(rf'^{re.escape(key)}=.*$', raw, re.M):
        raw = re.sub(rf'^{re.escape(key)}=.*$', f'{key}={value}', raw,
                     flags=re.M)
    else:
        raw = raw.rstrip('\n') + f'\n{key}={value}\n'
    path.write_text(raw)


class CopyLinksTestCase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.destination = Path(os.path.expanduser('~')) / 'Destino'
        self.destination.mkdir(parents=True, exist_ok=True)
        backend = Backend()
        if backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        backend.cfg.setCopyLinks(False)
        backend.cfg.set_snapshots_path(str(self.destination))
        ui.save(backend.cfg)

    def backend(self, broken=False):
        if broken:
            poison()
        backend = Backend()
        if backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        return backend

    def prepare(self, broken=False, path=None):
        backend = self.backend(broken)
        return backend.prepare_destination_tree(
            str(path or self.destination), 'local')


class TheReasonWeGiveTests(CopyLinksTestCase):
    def test_the_message_is_not_the_repr_of_a_dictionary_key(self):
        ok, detail = self.prepare(broken=True)
        self.assertFalse(ok, 'the premise of this check does not hold: the '
                             'preparation succeeded')
        self.assertNotIn(
            "'x'", detail or '',
            'the user was told the backup could not run because of «\'x\'», '
            'which is the repr of the unreadable value: %r' % detail)

    def test_the_message_names_the_option(self):
        _ok, detail = self.prepare(broken=True)
        self.assertIn(
            OPTION, (detail or '').lower(),
            'the message does not say which setting could not be read, so '
            'there is nothing the user can act on: %r' % detail)

    def test_the_backup_says_the_same_thing(self):
        """The surface a user actually meets, by pressing «Copiar ahora».

        `take_snapshot()` returns before it starts anything, so no copy is
        made here.
        """
        backend = self.backend(broken=True)
        self.assertEqual('local', backend.profile_mode(),
                         'this check never reached the branch it measures')
        problem = backend.take_snapshot()
        self.assertIsNotNone(problem, 'the backup went ahead with a setting '
                                      'that could not be read')
        self.assertNotIn("'x'", problem)
        self.assertIn(OPTION, problem.lower())


class TheTwoFailuresStayApartTests(CopyLinksTestCase):
    """One `try` used to cover both. They are not the same thing."""

    def test_an_unusable_destination_still_says_so(self):
        missing = Path(os.path.expanduser('~')) / 'NoExiste/Destino'
        ok, detail = self.prepare(path=missing)
        self.assertFalse(ok, 'an absent destination was accepted')
        self.assertNotIn(
            OPTION, (detail or '').lower(),
            'a destination problem was reported as a problem with the '
            'symlink setting: %r' % detail)

    def test_the_two_messages_are_different(self):
        _ok, destination_detail = self.prepare(
            path=Path(os.path.expanduser('~')) / 'NoExiste/Destino')
        _ok, setting_detail = self.prepare(broken=True)
        self.assertNotEqual(destination_detail, setting_detail)


class TheHonestCaseTests(CopyLinksTestCase):
    """None of this may turn into "never prepare the destination"."""

    def test_a_readable_setting_prepares_the_tree(self):
        ok, detail = self.prepare()
        self.assertTrue(ok, 'a perfectly readable profile could no longer '
                            'prepare its destination: %r' % detail)
        self.assertIsNone(detail)
        self.assertTrue(
            (self.destination / 'backintime').is_dir(),
            'the tree the engine refuses to work without was not created')

    def test_both_positions_of_the_switch_work(self):
        for value in (True, False):
            with self.subTest(copy_links=value):
                backend = self.backend()
                backend.cfg.setCopyLinks(value)
                ui.save(backend.cfg)
                ok, detail = backend.prepare_destination_tree(
                    str(self.destination), 'local')
                self.assertTrue(ok, detail)

    def test_the_switch_can_still_be_repaired(self):
        backend = self.backend(broken=True)
        backend.cfg.setCopyLinks(True)
        ui.save(backend.cfg)
        self.assertEqual('true', stored(),
                         'with the stored value unreadable, choosing one did '
                         'not write it')
        ok, _detail = backend.prepare_destination_tree(
            str(self.destination), 'local')
        self.assertTrue(ok, 'the destination still could not be prepared '
                            'after the setting was repaired')


class ThePremiseTests(CopyLinksTestCase):
    """The facts this file stands on, against the real core."""

    def test_the_read_raises_and_the_write_survives(self):
        backend = self.backend(broken=True)
        with self.assertRaises(Exception):
            backend.cfg.copyLinks()
        backend.cfg.setCopyLinks(True)
        ui.save(backend.cfg)
        self.assertEqual('true', stored(),
                         'the write did not survive the failed read, so the '
                         'premise does not hold')

    def test_to_bool_is_a_lookup_and_not_a_cast(self):
        """Which is why every engine boolean behaves this way."""
        self.backend()            # puts the engine on sys.path
        try:
            import konfig
        except ImportError:
            self.skipTest('this engine has no konfig module')
        with self.assertRaises(KeyError):
            konfig.Konfig.to_bool('x')
        self.assertIs(True, konfig.Konfig.to_bool('TRUE'))
        self.assertIs(False, konfig.Konfig.to_bool('false'))

    def test_the_other_arguments_cannot_fail(self):
        """What this change deliberately leaves inside the `try`.

        The three values behind `hostUserProfile()` come back as stored
        strings, with no conversion, so there is nothing to collapse.
        """
        backend = self.backend()
        for key in ('profile1.snapshots.path.host',
                    'profile1.snapshots.path.user'):
            with self.subTest(setting=key):
                poison(key=key)
        backend = Backend()
        host, user, _profile = backend.cfg.hostUserProfile()
        self.assertEqual('x', host)
        self.assertEqual('x', user)

    def test_this_is_the_only_unguarded_engine_boolean(self):
        """So the scope of this change is one reader, measured and not
        assumed."""
        source = (Path(__file__).resolve().parents[1]
                  / 'bitgnome').glob('*.py')
        names = ('copyLinks', 'oneFileSystem', 'copyUnsafeLinks',
                 'preserveAcl', 'preserveXattr', 'noSnapshotOnBattery',
                 'useChecksum', 'continueOnErrors')
        found = []
        for path in sorted(source):
            for lineno, line in enumerate(path.read_text().splitlines(), 1):
                for name in names:
                    if f'cfg.{name}()' in line:
                        found.append(f'{path.name}:{lineno}:{name}')
        self.assertEqual(
            1, len(found),
            'another engine boolean is now read outside a guarded helper, '
            'and it needs the same treatment: %s' % ', '.join(found))
        self.assertTrue(found[0].startswith('backend.py:'), found)
        self.assertTrue(found[0].endswith(':copyLinks'), found)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('COPY_LINKS_TESTS_PASSED')
    else:
        raise SystemExit(1)
