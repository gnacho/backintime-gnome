"""A new SSH host key must not be trusted behind the user's back.

check_ssh_destination() passed `-o StrictHostKeyChecking=accept-new`, so the
key of whoever answered the first connection was pinned into known_hosts
with nothing shown, and Back In Time's sshfs trusted it for every copy
afterwards. A man in the middle on that first connection was accepted
silently.

The core does the opposite: sshsetupvalidator._check_known_hosts() refuses a
host that is not in known_hosts and tells the user to add it. Pre-trusting
it from here defeated that guard, which is the part the issue does not say.

So the probe now refuses an unknown host, hands back the fingerprints, and
only trust_ssh_host() writes anything, from an explicit click.
"""
import os
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402

OK_OUTPUT = ('rsync=rsync  version 3.5.0  protocol version 32\n'
             'state=dir-writable\n'
             'free=1024\n')

KEYSCAN = ('copias.example ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFAKEKEY\n'
           'copias.example ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQFAKE\n')

FINGERPRINTS = ('256 SHA256:aaaa copias.example (ED25519)\n'
                '3072 SHA256:bbbb copias.example (RSA)\n')


class FakeRun:
    def __init__(self, stdout='', stderr='', returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class FakeTools:
    """One fake per tool, so the calls can be told apart.

    A single blanket fake for subprocess.run cannot express "the host is
    known but ssh refuses the login", which is most of what matters here.
    """

    def __init__(self, known=True, keyscan=KEYSCAN, ssh=None):
        self.known = known
        self.keyscan = keyscan
        self.ssh = ssh or FakeRun(OK_OUTPUT)
        self.calls = []

    def which(self, name):
        return f'/usr/bin/{name}'

    def run(self, argv, **kwargs):
        argv = list(argv)
        self.calls.append(argv)
        name = Path(argv[0]).name
        if name == 'ssh-keygen' and '-F' in argv:
            return (FakeRun('# Host found\ncopias.example ssh-ed25519 AAAA\n')
                    if self.known else FakeRun('', '', 1))
        if name == 'ssh-keygen' and '-l' in argv:
            return FakeRun(FINGERPRINTS)
        if name == 'ssh-keyscan':
            return (FakeRun(self.keyscan) if self.keyscan
                    else FakeRun('', 'ssh: connect to host copias.example '
                                     'port 22: No route to host', 1))
        if name == 'ssh':
            return self.ssh
        return FakeRun()

    def argv_of(self, tool):
        return [c for c in self.calls if Path(c[0]).name == tool]


class SshHostKeyTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = TestApp().backend
        self.known_hosts = Path(self.home.name, '.ssh', 'known_hosts')

    def probe(self, tools):
        original_which = _backend.shutil.which
        original_run = _backend.subprocess.run
        _backend.shutil.which = tools.which
        _backend.subprocess.run = tools.run
        try:
            return self.backend.check_ssh_destination(
                'copias.example', 22, 'nacho', '/copias')
        finally:
            _backend.shutil.which = original_which
            _backend.subprocess.run = original_run

    # ------------------------------------------------------------- premise
    def test_the_core_refuses_an_unknown_host_on_its_own(self):
        source = Path('/usr/share/backintime/common/sshsetupvalidator.py')
        if not source.exists():
            self.skipTest('the Back In Time core is not installed')
        text = source.read_text()
        self.assertIn('is not a known hosts', text,
                      'the core no longer refuses unknown hosts')

    # --------------------------------------------------------------- probe
    def test_the_probe_never_accepts_a_new_key_by_itself(self):
        tools = FakeTools(known=True)
        ok, message = self.probe(tools)
        self.assertTrue(ok, message)
        argv = tools.argv_of('ssh')[-1]
        self.assertIn('StrictHostKeyChecking=yes', argv)
        self.assertNotIn(
            'StrictHostKeyChecking=accept-new', argv,
            'the probe still pins the key of whoever answers first')

    def test_an_unknown_host_is_refused_without_connecting(self):
        tools = FakeTools(known=False)
        result = self.probe(tools)
        ok, message = result
        self.assertFalse(ok)
        self.assertEqual(
            tools.argv_of('ssh'), [],
            'it logged into a server whose key it could not verify')
        self.assertFalse(
            self.known_hosts.exists(),
            'the key was written without asking')
        self.assertIn('known_hosts', message)

    def test_the_refusal_carries_the_fingerprint_to_show(self):
        result = self.probe(FakeTools(known=False))
        pending = getattr(result, 'unknown_host', None)
        self.assertIsNotNone(
            pending, 'the user is given nothing to compare and no way to say '
                     'yes')
        self.assertEqual(pending['host'], 'copias.example')
        self.assertEqual(pending['port'], 22)
        self.assertEqual(len(pending['lines']), 2)
        self.assertTrue(any('SHA256:aaaa' in line
                            for line in pending['fingerprints']))

    def test_a_result_still_unpacks_as_two_values(self):
        # Every caller does `ok, message = result`.
        ok, message = self.probe(FakeTools(known=False))
        self.assertIsInstance(ok, bool)
        self.assertIsInstance(message, str)

    def test_an_unreachable_host_is_reported_as_unreachable(self):
        # Not as "it is not in known_hosts", which is true but not the
        # problem the user has.
        ok, message = self.probe(FakeTools(known=False, keyscan=''))
        self.assertFalse(ok)
        self.assertIn('No se puede conectar', message)

    def test_a_changed_key_is_not_offered_for_trusting(self):
        tools = FakeTools(known=True, ssh=FakeRun(
            '', 'WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!', 255))
        result = self.probe(tools)
        ok, message = result
        self.assertFalse(ok)
        self.assertIsNone(
            getattr(result, 'unknown_host', None),
            'it offered to trust a key that replaced the stored one')
        self.assertIn('suplantado', message)

    # ------------------------------------------------------------ trusting
    def test_known_hosts_is_only_written_when_asked(self):
        ok, message = self.backend.trust_ssh_host(
            'copias.example', 22, KEYSCAN.splitlines())
        self.assertTrue(ok, message)
        self.assertTrue(self.known_hosts.exists())
        self.assertIn('ssh-ed25519', self.known_hosts.read_text())

    def test_trusting_twice_does_not_duplicate_the_key(self):
        lines = KEYSCAN.splitlines()
        self.backend.trust_ssh_host('copias.example', 22, lines)
        self.backend.trust_ssh_host('copias.example', 22, lines)
        written = self.known_hosts.read_text().splitlines()
        self.assertEqual(len([line for line in written if line.strip()]), 2)

    def test_an_existing_file_without_a_final_newline_is_not_corrupted(self):
        self.known_hosts.parent.mkdir(parents=True, exist_ok=True)
        self.known_hosts.write_text('otro.example ssh-ed25519 AAAAVIEJA')
        self.backend.trust_ssh_host('copias.example', 22,
                                    KEYSCAN.splitlines())
        written = [line for line in self.known_hosts.read_text().splitlines()
                   if line.strip()]
        self.assertEqual(len(written), 3)
        self.assertTrue(written[0].startswith('otro.example'),
                        'the line that was already there got glued to ours')

    def test_known_hosts_is_not_left_world_readable(self):
        self.backend.trust_ssh_host('copias.example', 22,
                                    KEYSCAN.splitlines())
        mode = stat.S_IMODE(os.stat(self.known_hosts).st_mode)
        self.assertEqual(mode, 0o600, oct(mode))

    # ------------------------------------------------------------ lookup
    def test_both_spellings_of_the_host_are_looked_up(self):
        tools = FakeTools(known=False)
        original_which = _backend.shutil.which
        original_run = _backend.subprocess.run
        _backend.shutil.which = tools.which
        _backend.subprocess.run = tools.run
        try:
            self.assertFalse(
                self.backend.ssh_host_is_known('copias.example', 2222))
        finally:
            _backend.shutil.which = original_which
            _backend.subprocess.run = original_run
        asked = [c[-1] for c in tools.argv_of('ssh-keygen')]
        # ssh writes the bare host for port 22 and [host]:port otherwise,
        # and the core looks for the same two.
        self.assertIn('copias.example', asked)
        self.assertIn('[copias.example]:2222', asked)

    def test_it_says_it_cannot_tell_when_ssh_keygen_is_missing(self):
        original_which = _backend.shutil.which
        _backend.shutil.which = lambda name: None
        try:
            self.assertIsNone(
                self.backend.ssh_host_is_known('copias.example', 22),
                'a missing ssh-keygen must not read as "unknown host"')
        finally:
            _backend.shutil.which = original_which


class TrustButtonTests(unittest.TestCase):
    """The user-facing half: there has to be a way to say yes."""

    def setUp(self):
        from bitgnome.prefs import PreferencesWindow
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)

    def test_the_button_is_hidden_until_a_host_is_unknown(self):
        self.assertFalse(self.window.ssh_trust_btn.get_visible())

    def test_an_unknown_host_offers_the_button(self):
        self.window._show_ssh_result(
            False, 'mensaje',
            {'host': 'copias.example', 'port': 22,
             'lines': KEYSCAN.splitlines(), 'fingerprints': ['SHA256:aaaa']})
        self.assertTrue(self.window.ssh_trust_btn.get_visible())
        self.assertIn('desconocido', self.window.ssh_result.get_title().lower())

    def test_a_later_good_result_takes_the_button_away(self):
        self.window._show_ssh_result(
            False, 'mensaje',
            {'host': 'copias.example', 'port': 22,
             'lines': KEYSCAN.splitlines(), 'fingerprints': ['SHA256:aaaa']})
        self.window._show_ssh_result(True, 'Conexión correcta')
        self.assertFalse(self.window.ssh_trust_btn.get_visible())
        self.assertFalse(getattr(self.window, '_pending_host_key', None))

    def test_pressing_it_with_nothing_pending_does_nothing(self):
        written = []
        self.window.backend.trust_ssh_host = (
            lambda *a, **kw: written.append(a) or (True, 'ok'))
        self.window._offer_host_key()
        self.assertEqual(written, [])


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SSH_HOST_KEY_TESTS_PASSED')
    else:
        raise SystemExit(1)
