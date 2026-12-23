"""A copy that cannot work has to say why before it tries.

A profile in SSH mode whose server field is empty saved fine, read as
configured, and every copy from the button came back with four words.
Measured on an isolated home, with sshfs, ssh and rsync all present:

    modo guardado:      'ssh'
    sshHost():          ''
    destination_path(): '/copias'
    check_ssh_destination("", 22, user, path) -> (False, 'Escribe el servidor SSH')
    take_snapshot() -> 'La copia falló'

The bare message is honest rather than lossy, which is why this is not a
fix about keeping the engine's explanation. Asked directly:

    host=''                  sn.backup(force=True) -> True
                             takeSnapshotMessage() -> None
    host='noexiste.invalid'  sn.backup(force=True) -> True
                             takeSnapshotMessage() -> None

The engine reports failure and writes no message at all, so _('La copia
falló{detail}') had nothing to put in {detail}. The defect was that the app
already held the sentence - check_ssh_destination() answers it with no
network - and went the long way round anyway (#490).

The engine is never reached in these tests: it is replaced by something
that raises if it is built at all, which is how «the copy does not even
start» is measured rather than assumed.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend  # noqa: E402
from bitgnome.backend import Backend, ssh_settings_problem  # noqa: E402

from helpers import isolated_home  # noqa: E402

HOST_WORDS = 'servidor'
PATH_WORDS = 'ruta remota'
SSHFS_WORDS = 'sshfs'


class _Exploding:
    """An engine that reports being touched instead of being used."""

    def __init__(self, *_a, **_k):
        raise AssertionError(
            'the copy reached the engine: the settings were not checked '
            'before the slow path started')


class TheLocalAnswersTests(unittest.TestCase):
    """ssh_settings_problem() on its own, with no profile in the way."""

    def test_an_empty_server_is_asked_for_rather_than_judged(self):
        """The distinction, not the sentence.

        ssh_host_is_safe('') is false too, and its answer also contains the
        word «servidor» - «no es un nombre de servidor válido» - so a test
        that only looks for that word passes while an empty field is being
        told its name is invalid. Which of the two speaks depends on the
        order inside ssh_settings_problem(), and an empty field is asked to
        be filled in, not judged for its shape.
        """
        said = (ssh_settings_problem('', '/copias') or '').lower()
        self.assertIn(HOST_WORDS, said)
        self.assertIn(
            'escribe', said,
            'an empty server field is not asked to be filled in')
        self.assertNotIn(
            'no es un nombre', said,
            'an empty field is told that its name is invalid, which is a '
            'complaint about a name that is not there')

    def test_an_empty_remote_path_is_named(self):
        self.assertIn(PATH_WORDS,
                      (ssh_settings_problem('maquina', '') or '').lower())

    def test_a_server_shaped_like_an_option_is_refused(self):
        self.assertIsNotNone(
            ssh_settings_problem('-oProxyCommand=x', '/copias'),
            'a host starting with a dash is accepted, so ssh_host_is_safe() '
            'is no longer consulted here')

    def test_the_empty_server_comes_before_the_missing_sshfs(self):
        """Order, not coverage: the field is what the user can fix.

        Naming the dependency when the server is also empty would be a
        different wrong answer rather than a smaller one, and it is what
        happens on any machine without sshfs - a CI container, for one.
        """
        original = _backend.shutil.which
        self.addCleanup(setattr, _backend.shutil, 'which', original)
        _backend.shutil.which = lambda *_a, **_k: None
        said = (ssh_settings_problem('', '/copias') or '').lower()
        self.assertIn(HOST_WORDS, said)
        self.assertNotIn(SSHFS_WORDS, said)

    def test_a_complete_destination_has_nothing_local_wrong(self):
        original = _backend.shutil.which
        self.addCleanup(setattr, _backend.shutil, 'which', original)
        _backend.shutil.which = lambda name, *a, **k: '/usr/bin/' + name
        self.assertIsNone(
            ssh_settings_problem('maquina', '/copias'),
            'a destination with nothing locally wrong is refused, so every '
            'SSH copy is blocked')


class TheCopyChecksBeforeItStartsTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        self.cfg = self.backend.cfg
        if self.cfg is None:
            self.skipTest('the Back In Time core is not available')
        original = _backend.snapshots.Snapshots
        self.addCleanup(setattr, _backend.snapshots, 'Snapshots', original)
        _backend.snapshots.Snapshots = _Exploding

    def _ssh(self, host, path='/copias'):
        self.cfg.setSnapshotsMode('ssh')
        self.cfg.setSshHost(host)
        self.cfg.setSshUser('nacho')
        self.cfg.setSshSnapshotsPath(path)
        self.cfg.save()

    # ------------------------------------------------------------ premise
    def test_the_profile_really_saves_an_empty_server(self):
        self._ssh('')
        self.assertEqual(
            '', str(self.cfg.sshHost() or ''),
            'the core refuses to store an empty server by itself, so there '
            'is nothing for this guard to catch')
        self.assertIn(
            'ssh', str(self.backend.profile_mode()),
            'the profile did not stay in SSH mode, so the branch under '
            'test is not the one being run')

    def test_the_engine_stub_really_would_fire(self):
        """Without it, a passing test below could mean the engine ran fine."""
        with self.assertRaises(AssertionError):
            _backend.snapshots.Snapshots(self.cfg)

    # ----------------------------------------------------------- behaviour
    def test_a_copy_with_no_server_says_which_field_is_empty(self):
        self._ssh('')
        said = str(self.backend.take_snapshot() or '').lower()
        self.assertIn(
            HOST_WORDS, said,
            'the copy failed without naming the empty field, which is the '
            'one thing the app knew before starting')

    def test_a_copy_with_no_remote_path_says_so(self):
        self._ssh('maquina', path='')
        self.assertIn(
            PATH_WORDS, str(self.backend.take_snapshot() or '').lower())

    def test_an_unreadable_server_does_not_stop_the_copy(self):
        """Not knowing is not the same as knowing it is empty.

        An unreadable setting is #422's problem, and the engine reads the
        file itself and may well manage, so refusing the copy here would
        turn a bad reading into a refused backup.

        Written with an explicit try rather than assertRaises so that a
        copy which blows up instead of going ahead fails by assertion and
        says what happened, rather than erroring with a traceback.
        """
        self._ssh('maquina')

        def boom(*_a, **_k):
            raise RuntimeError('unreadable')

        self.cfg.sshHost = boom
        reached = False
        try:
            self.backend.take_snapshot()
        except AssertionError as exc:
            reached = 'reached the engine' in str(exc)
        except Exception as exc:          # noqa: BLE001
            self.fail('a copy whose server could not be read raised '
                      '{0!r} instead of going ahead'.format(exc))
        self.assertTrue(
            reached,
            'a profile whose server could not be read was refused a copy, '
            'so a bad reading is reported as an empty field')

    def test_a_local_profile_is_not_checked_for_an_ssh_server(self):
        """The guard belongs to SSH profiles and to no others.

        Reaching the engine is the pass condition: the stub stands in for
        it, so a copy that gets that far is one the SSH check did not
        stop. Written this way after the first version asserted on the
        returned message and failed - for a local profile, touching the
        engine is the correct behaviour, not the defect.
        """
        destination = Path(self.home.name, 'destino')
        destination.mkdir()
        self.cfg.setSnapshotsMode('local')
        self.cfg.set_snapshots_path(str(destination))
        self.cfg.setSshHost('')
        self.cfg.save()
        with self.assertRaises(AssertionError) as caught:
            self.backend.take_snapshot()
        self.assertIn(
            'reached the engine', str(caught.exception),
            'a local profile was stopped before the engine, so the SSH '
            'check is being applied to profiles it knows nothing about')


if __name__ == '__main__':
    unittest.main(verbosity=2)
