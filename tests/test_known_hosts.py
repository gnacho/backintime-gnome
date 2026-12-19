"""The file the app writes keys into has to be the file ssh reads them from.

``trust_ssh_host()`` wrote to ``os.path.expanduser('~/.ssh/known_hosts')``,
which honours ``$HOME``. ``ssh`` and ``ssh-keygen`` do not: they expand
``~`` through ``getpwuid()`` and go to the home in the passwd database
whatever the environment says. Measured with openssh 10.6 against a
throwaway sshd, with the host's key already written into an isolated home:

    $ HOME=$BASE ssh -v -p 22222 ... nacho@127.0.0.1 -- 'echo HOLA'
    debug1: load_hostkeys: fopen /home/nacho/.ssh/known_hosts2: ...
    Host key verification failed.

while the same command with ``-o UserKnownHostsFile=$BASE/known_hosts``
connects. So whenever ``$HOME`` is not the passwd home - a systemd user
unit with ``Environment=HOME=``, ``su`` without ``-``, a sandboxed launch -
the user saw the fingerprint, said yes, was told the key was saved, and
every later connection still failed on host key verification, with
``ssh_host_is_known()`` answering False for ever because ``ssh-keygen -F``
read the other file too.

No server is needed to check this: ``trust_ssh_host()`` takes the lines to
write, so the keys are made here with ``ssh-keygen`` and the question is
only which file they land in and whether the app can find them again.
"""
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home  # noqa: E402

HOST = '198.51.100.7'              # TEST-NET-2, never routable
PORT = 22222


def known_hosts_path(backend):
    """backend.known_hosts_path(), or say the app has no single answer."""
    reader = getattr(backend, 'known_hosts_path', None)
    if reader is None:
        raise AssertionError(
            'there is no backend.known_hosts_path(): the file is spelled out '
            'at each call site, so the one the app writes and the one ssh '
            'reads are not the same file')
    return Path(reader())


def make_key(folder):
    """A real key, so the lines written are lines ssh-keygen accepts."""
    path = Path(folder, 'hostkey')
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-f', str(path),
                    '-N', ''], check=True, capture_output=True)
    return Path(str(path) + '.pub').read_text(encoding='utf-8').strip()


class KnownHostsPathTests(unittest.TestCase):
    def setUp(self):
        if shutil.which('ssh-keygen') is None:
            self.skipTest('ssh-keygen is not installed')
        self.home = isolated_home(self)
        self.backend = Backend.__new__(Backend)   # no core needed
        self.key = make_key(self.home.name)
        fields = self.key.split()
        self.line = f'[{HOST}]:{PORT} {fields[0]} {fields[1]}'

    def test_the_path_follows_the_home_of_the_session(self):
        path = known_hosts_path(self.backend)
        self.assertTrue(
            str(path).startswith(self.home.name),
            f'the app looked outside the home it was given: {path}')

    def test_trusting_a_host_writes_where_the_app_looks(self):
        ok, message = self.backend.trust_ssh_host(HOST, PORT, [self.line])
        self.assertTrue(ok, message)
        body = known_hosts_path(self.backend).read_text(encoding='utf-8')
        self.assertIn(self.line, body,
                      'the key was reported as saved and is not in the file '
                      'the app says it uses')

    def test_a_trusted_host_is_then_found(self):
        """The regression, in one line.

        Before the fix this wrote into the temporary home and asked
        ssh-keygen, which read the real one, so the app could not find a
        key it had just written.
        """
        self.backend.trust_ssh_host(HOST, PORT, [self.line])
        self.assertIs(
            self.backend.ssh_host_is_known(HOST, PORT), True,
            'the app cannot find the key it just wrote: it writes to one '
            'known_hosts and reads another')

    def test_an_untrusted_host_is_not_found(self):
        self.assertIs(self.backend.ssh_host_is_known(HOST, PORT), False)

    def test_the_file_is_not_world_readable(self):
        self.backend.trust_ssh_host(HOST, PORT, [self.line])
        mode = known_hosts_path(self.backend).stat().st_mode & 0o077
        self.assertEqual(mode, 0, 'known_hosts was left readable by others')

    def test_trusting_twice_does_not_duplicate_the_key(self):
        self.backend.trust_ssh_host(HOST, PORT, [self.line])
        self.backend.trust_ssh_host(HOST, PORT, [self.line])
        body = known_hosts_path(self.backend).read_text(encoding='utf-8')
        self.assertEqual(body.count(self.line), 1)


class PremiseTests(unittest.TestCase):
    """Why the path has to be passed and cannot be left to the tools."""

    def setUp(self):
        if shutil.which('ssh-keygen') is None:
            self.skipTest('ssh-keygen is not installed')
        self.home = isolated_home(self)
        self.key = make_key(self.home.name)
        fields = self.key.split()
        self.line = f'[{HOST}]:{PORT} {fields[0]} {fields[1]}'
        self.path = Path(self.home.name, '.ssh', 'known_hosts')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self.line + '\n', encoding='utf-8')

    def test_ssh_keygen_ignores_home_unless_the_file_is_given(self):
        """``ssh-keygen -F`` with no ``-f`` does not look at $HOME.

        If a future openssh starts honouring it, this skips and the
        explicit ``-f`` becomes belt and braces instead of the fix.
        """
        name = f'[{HOST}]:{PORT}'
        loose = subprocess.run(['ssh-keygen', '-F', name],
                               capture_output=True, text=True, timeout=10)
        pinned = subprocess.run(
            ['ssh-keygen', '-f', str(self.path), '-F', name],
            capture_output=True, text=True, timeout=10)
        self.assertTrue(
            pinned.returncode == 0 and pinned.stdout.strip(),
            'ssh-keygen cannot find a key in the file it was handed: '
            f'{pinned.stderr}')
        if loose.returncode == 0 and loose.stdout.strip():
            self.skipTest('this openssh honours $HOME for known_hosts')
        self.assertNotEqual(
            loose.returncode, 0,
            'ssh-keygen found the key without being told where to look')

    def test_the_real_home_was_not_touched(self):
        """The suite must not write into the key store of whoever runs it."""
        import pwd
        passwd_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        self.assertNotEqual(passwd_home, Path(self.home.name))
        real = passwd_home / '.ssh' / 'known_hosts'
        if not real.exists():
            return
        self.assertNotIn(self.line, real.read_text(encoding='utf-8',
                                                   errors='replace'),
                         'the test wrote a throwaway key into the real '
                         'known_hosts')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('KNOWN_HOSTS_TESTS_PASSED')
    else:
        raise SystemExit(1)
