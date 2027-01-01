"""Guided setup of an encrypted profile on a remote host (#29).

Until now the app could only set up ``local_gocryptfs``. Choosing SSH with
Gocryptfs opened a dialog that said the flow "todavía no está disponible"
and sent the user to the profile manager, which cannot create one either:
the only way to get an encrypted remote profile was the official Back In
Time GUI, or editing the config by hand.

Most of this runs against a real ``sshd`` started on the loopback by
``sshd_fixture``: every interesting failure in this mode comes from ``ssh``
itself (a login shell that is not POSIX, a host key that is not trusted
yet, a remote folder with files in it), and a mocked ``subprocess`` only
ever tests the mock.

The full mount is opt-in, see ``RemoteMountTests``: the core looks for the
host in the ``known_hosts`` of the passwd home and cannot be pointed
anywhere else, so exercising it means writing into the key store of
whoever runs the suite.
"""
import os
import pwd
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as backend_module
from bitgnome.backend import Backend
from bitgnome.prefs import PreferencesWindow
from bitgnome import ui as _ui

from helpers import TestApp, isolated_home, widget_texts
from sshd_fixture import throwaway_ssh


def call(backend, name, *args, **kwargs):
    """Call a backend method, or say which one the app does not have."""
    method = getattr(backend, name, None)
    if method is None:
        raise AssertionError(
            f'there is no backend.{name}(): the guided setup for an '
            'encrypted SSH profile is not implemented, so the only way to '
            'get one is the official GUI or editing the config by hand')
    return method(*args, **kwargs)


def cipher_state(name):
    """One of the probe's answers, or say the probe does not exist.

    Imported by name rather than at the top of the file so the suite fails
    by assertion, with the reason in the message, instead of dying at
    import time with an ImportError nobody can read.
    """
    value = getattr(backend_module, name, None)
    if value is None:
        raise AssertionError(
            f'bitgnome.backend has no {name}: nothing asks the remote host '
            'about the cipher directory, so the app cannot tell an empty '
            'folder from one with files in it before writing the profile')
    return value


def dialog_attr(dialog, name):
    """Read a widget from the dialog, or say the field is missing."""
    value = getattr(dialog, name, None)
    if value is None:
        raise AssertionError(
            f'the encryption dialog has no {name}: it cannot describe a '
            'remote destination, only a folder on this machine')
    return value


class ValidationTests(unittest.TestCase):
    """What is refused before a single config key is written."""

    def setUp(self):
        self.backend = Backend.__new__(Backend)   # no core needed

    def problem(self, host='servidor', port=22, user='nacho', path='/copias'):
        return call(self.backend, 'ssh_setup_problem', host, port, user, path)

    def test_a_complete_destination_is_accepted(self):
        self.assertIsNone(self.problem())

    def test_an_empty_host_is_refused(self):
        self.assertIsNotNone(self.problem(host=''))

    def test_a_host_starting_with_a_dash_is_refused(self):
        """Otherwise it reaches ssh as an option, not a host."""
        self.assertIsNotNone(self.problem(host='-oProxyCommand=touch /tmp/x'))

    def test_an_empty_user_is_refused(self):
        self.assertIsNotNone(self.problem(user=''))

    def test_a_user_with_spaces_is_refused(self):
        self.assertIsNotNone(self.problem(user='na cho'))

    def test_a_port_out_of_range_is_refused(self):
        self.assertIsNotNone(self.problem(port=0))
        self.assertIsNotNone(self.problem(port=70000))
        self.assertIsNotNone(self.problem(port='veintidós'))

    def test_a_relative_remote_path_is_refused(self):
        self.assertIsNotNone(self.problem(path='copias'))

    def test_an_empty_remote_path_is_refused(self):
        self.assertIsNotNone(self.problem(path=''))

    def test_a_remote_path_that_could_end_the_quoting_is_refused(self):
        """The probe runs through a shell on the far side.

        There is no way to ask a remote host whether a directory is empty
        without one, and ssh joins its arguments into a single string, so
        the path cannot be passed out of band. Anything that could close
        the quoting or start a substitution is refused here instead.
        """
        for path in ("/copias'; touch /tmp/pwned; echo '",
                     '/copias"; touch /tmp/pwned; echo "',
                     '/copias$(touch /tmp/pwned)',
                     '/copias`touch /tmp/pwned`',
                     '/copias\\x', '/copias\nrm -rf /'):
            with self.subTest(path=path):
                self.assertIsNotNone(self.problem(path=path))


class RemoteProbeTests(unittest.TestCase):
    """What the far side answers about the folder, before anything is written.

    The core refuses to initialize a cipher directory that is not empty
    (``mount/_encryptors.py``, ``_ensure_cipher_dir_empty_for_init``), but
    only after the profile has been rewritten and mounted. Asking first is
    what lets the app say so in plain words instead of rolling back.
    """

    def setUp(self):
        self.home = isolated_home(self)
        self.server = throwaway_ssh(self)
        self.backend = Backend.__new__(Backend)
        # The isolated HOME is what makes this safe: with #190 fixed the
        # app writes the key there and hands that same file to ssh, so the
        # throwaway host never touches the real key store.
        ok, message = self.backend.trust_ssh_host(
            self.server.host, self.server.port,
            self.server.known_hosts_lines())
        self.assertTrue(ok, message)

    def probe(self, path):
        return call(self.backend, 'remote_cipher_state', self.server.host,
                    self.server.port, self.server.user, str(path),
                    key_file=str(self.server.key))

    def folder(self, name):
        path = self.server.remote / name
        path.mkdir()
        return path

    def test_a_folder_that_is_not_there_is_reported_as_missing(self):
        state, error = self.probe(self.server.remote / 'no-existe')
        self.assertIsNone(error)
        self.assertEqual(state, cipher_state('CIPHER_MISSING'))

    def test_an_empty_folder_is_reported_as_empty(self):
        state, error = self.probe(self.folder('vacia'))
        self.assertIsNone(error)
        self.assertEqual(state, cipher_state('CIPHER_EMPTY'))

    def test_a_gocryptfs_store_is_recognised(self):
        path = self.folder('cifrada')
        (path / 'gocryptfs.conf').write_text('{"Version": 2}')
        state, error = self.probe(path)
        self.assertIsNone(error)
        self.assertEqual(state, cipher_state('CIPHER_INITIALIZED'))

    def test_a_folder_with_other_files_is_reported_as_occupied(self):
        path = self.folder('con-cosas')
        (path / 'documento.txt').write_text('hola')
        state, error = self.probe(path)
        self.assertIsNone(error)
        self.assertEqual(state, cipher_state('CIPHER_OCCUPIED'))

    def test_a_dotfile_is_enough_to_call_it_occupied(self):
        """``ls`` without -A answers nothing for a folder with only dotfiles.

        Initializing over it would still fail, so the probe has to see it.
        """
        path = self.folder('solo-ocultos')
        (path / '.algo').write_text('x')
        state, error = self.probe(path)
        self.assertIsNone(error)
        self.assertEqual(state, cipher_state('CIPHER_OCCUPIED'))

    def test_the_probe_does_not_depend_on_a_posix_login_shell(self):
        """ssh runs the account's login shell, which may not be POSIX.

        Measured against this same server with an account using fish: the
        bare script came back as a syntax error and a column of '^~~~~'
        instead of a state, and the app reported "La comprobación falló".
        """
        out = subprocess.run(
            ['ssh', '-p', str(self.server.port), '-o', 'BatchMode=yes',
             '-o', 'IdentitiesOnly=yes', '-i', str(self.server.key),
             '-o', 'StrictHostKeyChecking=no',
             '-o', 'UserKnownHostsFile=/dev/null',
             f'{self.server.user}@{self.server.host}', '--',
             'if [ -d / ]; then echo POSIX; fi'],
            capture_output=True, text=True, timeout=30)
        if 'POSIX' in (out.stdout or ''):
            self.skipTest('the login shell of this account is POSIX anyway')
        # The shell is not POSIX, so the probe only works because it wraps
        # its script in /bin/sh.
        state, error = self.probe(self.folder('con-shell-raro'))
        self.assertIsNone(error)
        self.assertEqual(state, cipher_state('CIPHER_EMPTY'))

    def test_a_server_that_is_not_listening_is_reported_in_words(self):
        state, error = call(
            self.backend, 'remote_cipher_state', self.server.host,
            self.server.port + 1, self.server.user, '/tmp',
            key_file=str(self.server.key))
        self.assertIsNone(state)
        self.assertTrue(error)
        self.assertNotIn('Traceback', error)

    def test_an_untrusted_host_is_not_probed_silently(self):
        """A different host, never trusted, must not be accepted quietly."""
        state, error = call(
            self.backend, 'remote_cipher_state', '198.51.100.7',
            self.server.port, self.server.user, '/tmp',
            key_file=str(self.server.key), timeout=15)
        self.assertIsNone(state)
        self.assertTrue(error)


class SetupGuardTests(unittest.TestCase):
    """The profile is either set up or untouched, never half written."""

    def setUp(self):
        self.home = isolated_home(self)
        self.server = throwaway_ssh(self)
        self.backend = Backend()
        self.addCleanup(self.backend.release_mount)
        self.addCleanup(self._force_cleanup_mounts)
        self.backend.trust_ssh_host(self.server.host, self.server.port,
                                    self.server.known_hosts_lines())

    def _force_cleanup_mounts(self):
        root = Path(self.home.name, '.local/share/backintime/mnt')
        for path in sorted(root.glob('*/*'), reverse=True):
            if Backend._still_mounted(path):
                subprocess.run(['fusermount3', '-u', '-z', str(path)],
                               check=False)

    def setup(self, path, password='remote-secret', **kwargs):
        return call(self.backend, 'setup_ssh_gocryptfs',
                    self.server.host, self.server.port, self.server.user,
                    str(path), password, key_file=str(self.server.key),
                    save_in_keyring=False, use_ram_cache=False, **kwargs)

    def test_an_occupied_folder_is_refused_before_the_config_changes(self):
        path = self.server.remote / 'con-cosas'
        path.mkdir()
        (path / 'documento.txt').write_text('hola')
        before = self.backend.profile_mode()
        with self.assertRaises(RuntimeError) as caught:
            self.setup(path)
        message = str(caught.exception)
        self.assertIn('gocryptfs.conf', message)
        self.assertEqual(self.backend.profile_mode(), before)
        self.assertEqual(self.backend.cfg.sshHost(), '')

    def test_a_refused_setup_leaves_no_password_behind(self):
        path = self.server.remote / 'con-cosas'
        path.mkdir()
        (path / 'documento.txt').write_text('hola')
        with self.assertRaises(RuntimeError):
            self.setup(path, password='would-be-secret')
        config = Path(self.home.name, '.config/backintime/config')
        if config.exists():
            self.assertNotIn('would-be-secret',
                             config.read_text(encoding='utf-8'))

    def test_an_unreachable_server_rolls_the_profile_back(self):
        before = self.backend.profile_mode()
        # Not asserted as empty: the core fills sshUser() with the login
        # name by default, so the question is whether the values came back,
        # not whether they are blank.
        was = (self.backend.cfg.sshHost(), self.backend.cfg.sshUser(),
               str(self.backend.cfg.sshPort()),
               self.backend.cfg.sshSnapshotsPath())
        with self.assertRaises(RuntimeError):
            call(self.backend, 'setup_ssh_gocryptfs',
                 self.server.host, self.server.port + 1, 'otro-usuario',
                 '/tmp/nada', 'remote-secret',
                 key_file=str(self.server.key),
                 save_in_keyring=False, use_ram_cache=False)
        self.assertEqual(self.backend.profile_mode(), before)
        self.assertEqual(
            (self.backend.cfg.sshHost(), self.backend.cfg.sshUser(),
             str(self.backend.cfg.sshPort()),
             self.backend.cfg.sshSnapshotsPath()), was)

    def test_an_empty_password_is_refused(self):
        path = self.server.remote / 'vacia'
        path.mkdir()
        with self.assertRaises(RuntimeError):
            self.setup(path, password='')
        self.assertNotEqual(self.backend.profile_mode(), 'ssh_gocryptfs')

    def test_a_profile_with_snapshots_is_not_quietly_hidden(self):
        """Encrypting over existing snapshots would orphan them.

        Same guard as the local flow: with the destination unreachable
        list_snapshots() answers [] and nothing fires, so the strict
        reader is the one that has to be asked.
        """
        path = self.server.remote / 'vacia'
        path.mkdir()
        from unittest import mock
        with mock.patch.object(Backend, 'list_snapshots_strict',
                               return_value=['20200101-000000-000']):
            with self.assertRaises(RuntimeError) as caught:
                self.setup(path)
        self.assertIn('perfil', str(caught.exception).lower())
        self.assertNotEqual(self.backend.profile_mode(), 'ssh_gocryptfs')

    def test_an_unreadable_destination_is_not_treated_as_empty(self):
        path = self.server.remote / 'vacia'
        path.mkdir()
        from unittest import mock
        with mock.patch.object(Backend, 'list_snapshots_strict',
                               side_effect=OSError('destino caído')):
            with self.assertRaises(RuntimeError) as caught:
                self.setup(path)
        self.assertIn('destino', str(caught.exception).lower())
        self.assertNotEqual(self.backend.profile_mode(), 'ssh_gocryptfs')


class MountLayerTests(unittest.TestCase):
    """ssh_gocryptfs is the only mode with two mounts, so both are released."""

    def test_both_layers_are_reported(self):
        class FakeBackend:
            path = Path('/mnt/fingerprint/ssh')

        class FakeManager:
            path = Path('/mnt/fingerprint/mountpoint')
            backend = FakeBackend()

        layers = call(Backend, 'manager_layers', FakeManager())
        self.assertEqual([str(layer) for layer in layers],
                         ['/mnt/fingerprint/mountpoint',
                          '/mnt/fingerprint/ssh'])

    def test_a_single_layer_mode_reports_one(self):
        class FakeBackend:
            path = Path('/mnt/fingerprint/mountpoint')

        class FakeManager:
            path = Path('/mnt/fingerprint/mountpoint')
            backend = FakeBackend()

        layers = call(Backend, 'manager_layers', FakeManager())
        self.assertEqual(len(layers), 1)

    def test_a_manager_without_a_backend_is_not_a_crash(self):
        class FakeManager:
            path = Path('/mnt/fingerprint/mountpoint')
            backend = None

        layers = call(Backend, 'manager_layers', FakeManager())
        self.assertEqual(len(layers), 1)

    def test_nowhere_is_not_a_layer(self):
        """An empty path is not a mount point, it is a path nobody set.

        ``is not None`` let '' through and everything downstream turned
        it into a path. ``Path('')`` is ``'.'``, the current directory,
        and ``is_mounted('.')`` is True on every machine there is, so a
        manager whose path had not been filled in yet read as a live
        mount of the destination. The encrypted setup then refused with
        "the destination is still mounted at .", blaming a disk that was
        never involved (#276).
        """
        for empty in ('', '   ', Path('')):
            with self.subTest(path=repr(empty)):
                class FakeBackend:
                    path = empty

                class FakeManager:
                    path = empty
                    backend = FakeBackend()

                layers = call(Backend, 'manager_layers', FakeManager())
                self.assertEqual(
                    [str(layer) for layer in layers], [],
                    f'{empty!r} was taken for a mount layer, and it resolves '
                    f'to {str(Path(str(empty).strip()))!r}, which is mounted '
                    f'on any machine')

    def test_a_real_layer_still_counts_next_to_an_empty_one(self):
        """The filter has to drop the empty one, not the whole list."""
        class FakeBackend:
            path = ''

        class FakeManager:
            path = Path('/mnt/fingerprint/mountpoint')
            backend = FakeBackend()

        layers = call(Backend, 'manager_layers', FakeManager())
        self.assertEqual([str(layer) for layer in layers],
                         ['/mnt/fingerprint/mountpoint'])


class DialogTests(unittest.TestCase):
    """The dialog has to be able to describe a server, not just a folder."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)

    def open(self, remote=None):
        from bitgnome.encryption import EncryptionSetupDialog
        try:
            dialog = EncryptionSetupDialog(self.window, remote=remote)
        except TypeError as exc:
            if 'remote' not in str(exc):
                raise
            raise AssertionError(
                'the encryption dialog cannot be opened on the remote side: '
                'it only knows about folders on this machine, so choosing '
                'an encrypted SSH destination has nowhere to go') from exc
        self.addCleanup(dialog.destroy)
        return dialog

    def test_the_dialog_offers_a_remote_destination(self):
        dialog = self.open()
        self.assertTrue(dialog_attr(dialog, 'remote_supported'))
        texts = ' '.join(widget_texts(dialog.get_content())).lower()
        self.assertIn('servidor', texts)

    def test_the_server_fields_are_hidden_for_a_local_destination(self):
        dialog = self.open(remote=False)
        self.assertFalse(dialog_attr(dialog, 'ssh_box').get_visible())
        self.assertTrue(dialog_attr(dialog, 'destination_row').get_visible())

    def test_choosing_a_server_shows_its_fields(self):
        dialog = self.open(remote=True)
        self.assertTrue(dialog_attr(dialog, 'ssh_box').get_visible())
        # The folder chooser browses this machine, so a path picked here
        # would mean nothing on the server.
        self.assertFalse(dialog_attr(dialog, 'destination_row').get_visible())

    def test_the_fields_cover_what_a_connection_needs(self):
        dialog = self.open(remote=True)
        entries = dialog_attr(dialog, 'ssh_entries')
        self.assertEqual(sorted(entries), ['host', 'key', 'path', 'user'])
        self.assertIsNotNone(dialog_attr(dialog, 'ssh_port'))
        self.assertEqual(dialog.ssh_port.get_value_as_int(), 22)

    def test_switching_kind_follows_the_switch(self):
        dialog = self.open(remote=False)
        dialog.remote.set_active(True)
        self.assertTrue(dialog.ssh_box.get_visible())
        dialog.remote.set_active(False)
        self.assertFalse(dialog.ssh_box.get_visible())

    def test_an_incomplete_server_is_reported_in_the_dialog(self):
        dialog = self.open(remote=True)
        dialog.password_entry.set_text('secreto')
        dialog.password_confirm.set_text('secreto')
        dialog._apply()
        self.assertTrue(dialog.error_label.get_text())
        self.assertEqual(self.app.backend.profile_mode(), 'local')

    def test_mismatched_passwords_stop_a_remote_setup(self):
        dialog = self.open(remote=True)
        dialog.ssh_entries['host'].set_text('servidor')
        dialog.ssh_entries['user'].set_text('nacho')
        dialog.ssh_entries['path'].set_text('/copias')
        dialog.password_entry.set_text('secreto')
        dialog.password_confirm.set_text('otro')
        dialog._apply()
        self.assertIn('no coinciden', dialog.error_label.get_text().lower())

    def test_the_fields_are_prefilled_from_an_ssh_profile(self):
        """An SSH profile being encrypted keeps the server it backs up to."""
        cfg = self.app.backend.cfg
        cfg.setSnapshotsMode('ssh')
        cfg.setSshHost('servidor.example')
        cfg.setSshUser('nacho')
        cfg.setSshPort('2222')
        cfg.setSshSnapshotsPath('/srv/copias')
        dialog = self.open()
        self.assertEqual(dialog.ssh_entries['host'].get_text(),
                         'servidor.example')
        self.assertEqual(dialog.ssh_entries['user'].get_text(), 'nacho')
        self.assertEqual(dialog.ssh_entries['path'].get_text(), '/srv/copias')
        self.assertEqual(dialog.ssh_port.get_value_as_int(), 2222)
        self.assertTrue(dialog.remote.get_active())

    def test_choosing_the_encrypted_ssh_mode_opens_the_guided_setup(self):
        """It used to say the flow was not available yet."""
        before = self.app.backend.profile_mode()
        self.window.mode_row.set_selected(
            self.window._modes.index('ssh_gocryptfs'))
        self.window._on_mode_changed(self.window.mode_row)
        # Nothing is written until the dialog has checked the destination.
        self.assertEqual(self.app.backend.profile_mode(), before)
        dialog = getattr(self.window, 'encryption_dialog', None)
        self.assertIsNotNone(
            dialog, 'choosing ssh_gocryptfs did not open the guided setup')
        self.addCleanup(dialog.destroy)
        self.assertTrue(dialog.remote.get_active(),
                        'the dialog opened on the local side after the user '
                        'asked for a server')


class RsyncPortTests(unittest.TestCase):
    """The core's check commands have to reach the configured port (#192).

    ``SSHSetupValidator`` builds its rsync commands by hand and never gives
    them a ``-e``, so they go to rsync's default port whatever the profile
    says. ``rsync`` reads ``RSYNC_RSH`` in exactly that case, which is what
    the app sets around the validator run.
    """

    def setUp(self):
        self.home = isolated_home(self)
        self.server = throwaway_ssh(self)
        self.backend = Backend()
        self.addCleanup(self.backend.release_mount)
        self.backend.cfg.setSshHost(self.server.host)
        self.backend.cfg.setSshUser(self.server.user)
        self.backend.cfg.setSshPort(str(self.server.port))
        self.backend.cfg.setSshPrivateKeyFile(str(self.server.key))
        # Trusted through the app, as a user who accepted the fingerprint
        # would have done: the point of the fix is that the rsync the core
        # builds honours that same decision instead of asking again.
        self.backend.trust_ssh_host(self.server.host, self.server.port,
                                    self.server.known_hosts_lines())
        self.source = Path(self.home.name, 'origen')
        self.source.mkdir()
        (self.source / 'a').write_text('foo')
        self.target = self.server.remote / 'destino'
        self.target.mkdir()

    def bare_rsync(self):
        """What the core runs: no -e, so the port comes from the env."""
        return subprocess.run(
            ['rsync', '--archive', str(self.source / 'a'),
             f'{self.server.user}@{self.server.host}:{self.target}/'],
            capture_output=True, text=True, timeout=60)

    def test_a_bare_rsync_does_not_reach_the_configured_port(self):
        """The premise, measured, not assumed.

        Measured by whether the file arrived, not by what ssh said about
        why it did not. Looking for '22' in stderr only worked while
        nothing was listening there (#351):

            connect to host localhost port 22: Connection refused

        On a machine with its own sshd the connection is made and
        refused one layer later, on the host key, and no port is
        printed - so the premise held and the assertion could not see
        it. CI has no sshd, so it only ever failed on a developer's
        machine, and it failed with 'Host key verification failed' in a
        test about ports.

        Skips if a future rsync starts reading the ssh config or the
        port some other way, at which point the variable is belt and
        braces.
        """
        done = self.bare_rsync()
        if done.returncode == 0:
            # Deliberately only a skip. An sshd on port 22 of this same
            # machine serves the same filesystem, so a bare rsync that
            # succeeds puts the file at exactly the path the throwaway
            # server would have: arrival cannot tell the two apart here,
            # and asserting on it would fail for the wrong reason.
            self.skipTest('a bare rsync already reaches port 22 of this '
                          'host, so the premise cannot be measured here')
        self.assertFalse(
            (self.target / 'a').exists(),
            'the transfer failed and the file arrived anyway, which '
            'means this test is not measuring what it thinks: %s'
            % (done.stderr or '')[:200])

    def rsh(self):
        """The context manager, or say why its absence is the bug."""
        manager = getattr(self.backend, '_rsync_over_ssh', None)
        if manager is None:
            raise AssertionError(
                'there is no backend._rsync_over_ssh(): bare rsync commands '
                'reach the remote host on the default port, so the core '
                'check commands fail on any server that moved sshd')
        return manager()

    def test_the_app_points_rsync_at_the_profile_port(self):
        with self.rsh():
            self.assertIn(f'-p {self.server.port}',
                          os.environ.get('RSYNC_RSH', ''))
            done = self.bare_rsync()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.target / 'a').exists(),
                        'rsync reported success and delivered nothing')

    def test_the_variable_is_put_back_afterwards(self):
        previous = os.environ.get('RSYNC_RSH')
        self.addCleanup(lambda: os.environ.pop('RSYNC_RSH', None)
                        if previous is None
                        else os.environ.update({'RSYNC_RSH': previous}))
        os.environ['RSYNC_RSH'] = 'ssh -p 2222'
        with self.rsh():
            self.assertNotEqual(os.environ['RSYNC_RSH'], 'ssh -p 2222')
        self.assertEqual(os.environ['RSYNC_RSH'], 'ssh -p 2222')

    def test_an_unset_variable_is_left_unset(self):
        os.environ.pop('RSYNC_RSH', None)
        with self.rsh():
            self.assertIn('RSYNC_RSH', os.environ)
        self.assertNotIn('RSYNC_RSH', os.environ)

    def test_it_is_put_back_even_when_the_body_raises(self):
        os.environ.pop('RSYNC_RSH', None)
        with self.assertRaises(RuntimeError):
            with self.rsh():
                raise RuntimeError('boom')
        self.assertNotIn('RSYNC_RSH', os.environ)

    def test_the_check_commands_are_left_switched_on(self):
        """They used to be turned off here, which lost the hardlink check."""
        self.assertTrue(self.backend.cfg.sshCheckCommands())
        with self.rsh():
            pass
        self.assertTrue(self.backend.cfg.sshCheckCommands())


@unittest.skipUnless(os.environ.get('BITGNOME_SSH_E2E') == '1',
                     'set BITGNOME_SSH_E2E=1 to run the real remote mount; it '
                     'writes a throwaway key into the real known_hosts')
class RemoteMountTests(unittest.TestCase):
    """The whole thing, mount included, against the throwaway server.

    Opt-in because the core looks the host up with ``ssh-keygen -F`` and no
    ``-f``, and runs its own ``ssh`` the same way, so it always reads the
    ``known_hosts`` of the passwd home and cannot be pointed at the
    isolated one (the same defect the app had in #190). Running this means
    appending the throwaway host's key to the real file and taking it out
    again afterwards.
    """

    def setUp(self):
        self.home = isolated_home(self)
        self.server = throwaway_ssh(self)
        self.real = Path(pwd.getpwuid(os.getuid()).pw_dir, '.ssh',
                         'known_hosts')
        self.lines = self.server.known_hosts_lines()
        self.addCleanup(self._unpin)
        self._pin()
        self.backend = Backend()
        self.addCleanup(self.backend.release_mount)
        self.addCleanup(self._force_cleanup_mounts)
        self.backend.trust_ssh_host(self.server.host, self.server.port,
                                    self.lines)

    def _pin(self):
        self.real.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        before = (self.real.read_text(encoding='utf-8')
                  if self.real.exists() else '')
        with self.real.open('a', encoding='utf-8') as handle:
            if before and not before.endswith('\n'):
                handle.write('\n')
            for line in self.lines:
                handle.write(line + '\n')

    def _unpin(self):
        if not self.real.exists():
            return
        kept = [row for row
                in self.real.read_text(encoding='utf-8').splitlines()
                if row not in self.lines]
        self.real.write_text('\n'.join(kept) + ('\n' if kept else ''),
                             encoding='utf-8')

    def _force_cleanup_mounts(self):
        root = Path(self.home.name, '.local/share/backintime/mnt')
        for path in sorted(root.glob('*/*'), reverse=True):
            if Backend._still_mounted(path):
                subprocess.run(['fusermount3', '-u', '-z', str(path)],
                               check=False)

    def test_an_encrypted_remote_profile_is_created_and_released(self):
        target = self.server.remote / 'cifrada'
        target.mkdir()
        call(self.backend, 'setup_ssh_gocryptfs',
             self.server.host, self.server.port, self.server.user,
             str(target), 'remote-secret', key_file=str(self.server.key),
             save_in_keyring=False, use_ram_cache=False)
        self.assertEqual(self.backend.profile_mode(), 'ssh_gocryptfs')
        self.assertTrue((target / 'gocryptfs.conf').exists(),
                        'no Gocryptfs store was created on the server')
        config = Path(self.home.name, '.config/backintime/config')
        self.assertNotIn('remote-secret',
                         config.read_text(encoding='utf-8'))
        # Both layers released: the sshfs one used to be left mounted
        # because only manager.path was ever checked (#193).
        root = Path(self.home.name, '.local/share/backintime/mnt')
        left = [path for path in root.glob('*/*') if Backend._still_mounted(path)]
        self.assertFalse(left, f'left mounted: {left}')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SSH_GOCRYPTFS_SETUP_TESTS_PASSED')
    else:
        raise SystemExit(1)
