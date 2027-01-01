"""A throwaway SSH server, so the SSH paths can be tested for real.

Everything in the ``ssh_gocryptfs`` flow goes through ``ssh``: the probe
that asks whether the remote folder is empty, the host key the user has to
trust, sshfs, and the core's own setup validator. Mocking ``subprocess``
would only test the mock, and none of the interesting failures (a login
shell that is not POSIX, a host key that is not trusted yet, a folder that
has files in it) show up that way.

So the suite starts a real ``sshd`` on the loopback, as the normal user,
with its own host key, its own authorized_keys and its own port. Nothing
is installed, nothing is left running, and the account it logs into is the
same one running the tests. ``StrictModes no`` and ``UsePAM no`` are what
make that possible without root.

Skips, never fails, when the pieces are missing: ``sshd`` and
``sftp-server`` are not guaranteed to be installed on a machine that only
runs the client.
"""
import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

SSHD_CANDIDATES = ('/usr/bin/sshd', '/usr/sbin/sshd')
SFTP_CANDIDATES = ('/usr/lib/ssh/sftp-server', '/usr/libexec/sftp-server',
                   '/usr/lib/openssh/sftp-server',
                   '/usr/lib64/misc/sftp-server')


def _first_existing(paths):
    for path in paths:
        if os.path.isfile(path):
            return path
    return None


def missing_piece():
    """What is needed and absent, as a sentence, or None."""
    if _first_existing(SSHD_CANDIDATES) is None:
        return 'sshd is not installed'
    if _first_existing(SFTP_CANDIDATES) is None:
        return 'sftp-server is not installed'
    for tool in ('ssh', 'ssh-keygen', 'ssh-keyscan'):
        if shutil.which(tool) is None:
            return f'{tool} is not installed'
    return None


def _free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class ThrowawaySSH:
    """A loopback sshd that lives as long as the test does."""

    def __init__(self):
        self.user = os.environ.get('USER') or Path.home().name
        self.host = '127.0.0.1'
        self.port = _free_port()
        # Not in the isolated HOME: the server has to outlive it, and a
        # tmpfs HOME under /tmp is exactly where sshd's own checks get
        # picky. ignore_cleanup_errors because a stray sshfs mount must
        # not turn teardown into a failure.
        self._dir = tempfile.TemporaryDirectory(
            prefix='bitgnome-sshd-', ignore_cleanup_errors=True)
        self.base = Path(self._dir.name)
        self.remote = self.base / 'remote'
        self.remote.mkdir()
        self.key = self.base / 'id'
        self._process = None

    def start(self):
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-f',
                        str(self.base / 'hostkey'), '-N', ''],
                       check=True, capture_output=True)
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-f',
                        str(self.key), '-N', ''],
                       check=True, capture_output=True)
        authorized = self.base / 'authorized_keys'
        authorized.write_bytes(Path(str(self.key) + '.pub').read_bytes())
        authorized.chmod(0o600)
        config = self.base / 'sshd_config'
        config.write_text(
            f'Port {self.port}\n'
            f'ListenAddress {self.host}\n'
            f'HostKey {self.base / "hostkey"}\n'
            f'PidFile {self.base / "sshd.pid"}\n'
            f'AuthorizedKeysFile {authorized}\n'
            # Without these sshd refuses to run as a normal user: it wants
            # root-owned directories and a PAM stack it cannot open.
            'StrictModes no\n'
            'UsePAM no\n'
            'PasswordAuthentication no\n'
            'KbdInteractiveAuthentication no\n'
            'PubkeyAuthentication yes\n'
            f'Subsystem sftp {_first_existing(SFTP_CANDIDATES)}\n'
            'LogLevel VERBOSE\n', encoding='utf-8')
        self.log = self.base / 'sshd.log'
        self._process = subprocess.Popen(
            [_first_existing(SSHD_CANDIDATES), '-f', str(config),
             '-E', str(self.log), '-D'],
            # Both to /dev/null: -E already sends the interesting part to
            # the log file, and an open pipe nobody reads leaks a handle
            # that unittest reports as a ResourceWarning.
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                return False
            with socket.socket() as probe:
                probe.settimeout(0.5)
                if probe.connect_ex((self.host, self.port)) == 0:
                    return True
            time.sleep(0.2)
        return False

    def stop(self):
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._dir.cleanup()

    # -- what the tests need from it ------------------------------------

    def known_hosts_lines(self):
        """The server's key, in known_hosts form, to pre-trust it."""
        out = subprocess.run(['ssh-keyscan', '-p', str(self.port),
                              self.host],
                             capture_output=True, text=True, timeout=20)
        return [line for line in (out.stdout or '').splitlines()
                if line.strip() and not line.startswith('#')]

    def works(self):
        """Whether a plain command over this connection actually runs."""
        out = subprocess.run(
            ['ssh', '-p', str(self.port), '-o', 'BatchMode=yes',
             '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=no',
             '-o', 'UserKnownHostsFile=/dev/null',
             '-i', str(self.key), f'{self.user}@{self.host}',
             '--', '/bin/sh -c \'echo READY\''],
            capture_output=True, text=True, timeout=30)
        return 'READY' in (out.stdout or '')


def throwaway_ssh(test):
    """Start a server for ``test`` and stop it on cleanup, or skip."""
    reason = missing_piece()
    if reason:
        test.skipTest(reason)
    server = ThrowawaySSH()
    test.addCleanup(server.stop)
    if not server.start():
        detail = ''
        if server.log.exists():
            detail = server.log.read_text(encoding='utf-8',
                                          errors='replace')[-300:]
        test.skipTest(f'the throwaway sshd did not start: {detail}')
    if not server.works():
        test.skipTest('the throwaway sshd does not accept the key')
    return server
