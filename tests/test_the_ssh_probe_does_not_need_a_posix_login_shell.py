"""The SSH probe asks sh to parse sh, not the remote user's login shell.

`ssh host 'command'` hands the command to the *login shell* of the remote
user, which is under no obligation to be sh. SSH_REMOTE_CHECK is POSIX sh,
so against a real sshd whose user has fish the probe answered:

    returncode 127, stdout vacio, stderr:
      | fish: Uso no soportado de '=' . En fish, utiliza 'set rsync "MISSING"'.
      | rsync="MISSING"; command -v rsync >/dev/null 2>&1 && rsync=$(...
      | ^~~~~~~~~~~~~~^

and the app showed «La comprobación falló: ^~~~~~~~~~~~~~^», because
`detail` was `stderr[-1]`. The destination was fine throughout: the same
connection given `rsync --version`, which is the shape of command Back In
Time copies with, answered 0. So the probe refused a server that backs up
correctly (#499).

After, against that same sshd:

    check_ssh_destination -> (True, 'Conexión correcta con nacho@127.0.0.1 ·
                              rsync version 3.5.2 · 26.9 GiB libres en /tmp')

The first line rather than the last, measured across six real remote
failures: in three the two are the same line, in two the last is an echo of
the command or a caret underline carrying nothing, and in the remaining one
they are equivalent. The first is never worse and is sometimes the only line
that explains anything.
"""
import shlex
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_ssh_host_key import FakeRun, FakeTools  # noqa: E402

# What a login shell that is not sh answers, verbatim from the measurement.
FISH_REFUSAL = (
    'fish: Uso no soportado de ‘=’. En fish, utiliza ‘set rsync "MISSING"’.\n'
    'rsync="MISSING"; command -v rsync >/dev/null 2>&1 && rsync=$(rsync '
    '--version 2>/dev/null | head -1); echo "rsync=$rsync"; if [ -d /copias \n'
    '^~~~~~~~~~~~~~^'
)

GOOD_OUTPUT = ('rsync=rsync  version 3.5.2  protocol version 33\n'
               'state=dir-writable\n'
               'free=28171236\n')


class FishLogin:
    """An ssh double that behaves like a remote user whose shell is fish.

    Only a command already wrapped in `sh -c` gets through; anything else is
    refused the way fish refuses it. A blanket "always fails" double would
    not do: the point is that the wrapping is what makes the difference.
    """

    def __init__(self):
        self.commands = []

    def __call__(self, argv, **kwargs):
        command = list(argv)[-1]
        self.commands.append(command)
        if command.startswith('sh -c '):
            return FakeRun(GOOD_OUTPUT)
        return FakeRun('', FISH_REFUSAL, 127)


class _Base(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = TestApp().backend

    def _probe(self, tools, host='copias.example', path='/copias'):
        original_which = _backend.shutil.which
        original_run = _backend.subprocess.run
        _backend.shutil.which = tools.which
        _backend.subprocess.run = tools.run
        try:
            return self.backend.check_ssh_destination(host, 22, 'nacho', path)
        finally:
            _backend.shutil.which = original_which
            _backend.subprocess.run = original_run

    def _remote_command(self, tools):
        return tools.argv_of('ssh')[-1][-1]


class ThePremiseTests(_Base):
    def test_the_installed_fish_really_refuses_this_syntax(self):
        """Otherwise the double above is inventing a remote that does not
        exist, and everything built on it proves nothing."""
        if shutil.which('fish') is None:
            self.skipTest('fish is not installed')
        command = _backend.Backend.SSH_REMOTE_CHECK.format(
            path=shlex.quote('/tmp'))
        out = subprocess.run(['fish', '-c', command], capture_output=True,
                             text=True, timeout=30)
        self.assertNotEqual(
            0, out.returncode,
            'fish accepted the probe syntax, so the premise of #499 no '
            'longer holds on this machine')

    def test_sh_accepts_the_same_string_and_answers_the_three_keys(self):
        """And the wrapping has to keep producing what the parser reads."""
        if shutil.which('sh') is None:
            self.skipTest('sh is not installed')
        command = _backend.Backend.SSH_REMOTE_CHECK.format(
            path=shlex.quote('/tmp'))
        out = subprocess.run(['sh', '-c', command], capture_output=True,
                             text=True, timeout=30)
        self.assertEqual(0, out.returncode, out.stderr)
        for key in ('rsync=', 'state=', 'free='):
            self.assertIn(key, out.stdout)

    def test_an_ordinary_remote_is_still_accepted(self):
        """Without this, a fix that broke the probe outright would pass."""
        tools = FakeTools(known=True, ssh=FakeRun(GOOD_OUTPUT))
        ok, message = self._probe(tools)
        self.assertTrue(ok, message)


class TheLoginShellTests(_Base):
    def test_the_remote_command_is_handed_to_sh(self):
        tools = FakeTools(known=True, ssh=FakeRun(GOOD_OUTPUT))
        self._probe(tools)
        command = self._remote_command(tools)
        self.assertTrue(
            command.startswith('sh -c '),
            'the probe is still asking the remote login shell to parse sh, '
            'so a user whose shell is fish, csh or tcsh cannot save a '
            'destination that works: ' + command[:70])

    def test_it_is_a_single_word_after_sh_c(self):
        """`sh -c` with the script split across words would run only the
        first one and silently answer nothing."""
        tools = FakeTools(known=True, ssh=FakeRun(GOOD_OUTPUT))
        self._probe(tools)
        parts = shlex.split(self._remote_command(tools))
        self.assertEqual(['sh', '-c'], parts[:2])
        self.assertEqual(3, len(parts),
                         'the script reaches sh as more than one word')
        self.assertIn('state=dir-writable', parts[2],
                      'what sh receives is not the probe script')

    def test_a_fish_login_shell_now_answers_correctly(self):
        fish = FishLogin()
        tools = FakeTools(known=True)
        tools.ssh = None
        tools.run = self._wrap_ssh(tools, fish)
        ok, message = self._probe(tools)
        self.assertTrue(
            ok, 'a remote whose login shell is fish still cannot be saved: '
                + str(message))

    def test_a_caret_underline_is_never_shown_as_the_reason(self):
        fish = FishLogin()
        tools = FakeTools(known=True)
        tools.ssh = None
        tools.run = self._wrap_ssh(tools, fish)
        _ok, message = self._probe(tools)
        self.assertNotIn('^~', str(message),
                         'the window is showing the caret underline of a '
                         'remote shell error as the reason')

    def test_the_quoting_survives_a_path_with_spaces_and_a_quote(self):
        """The script is quoted twice now - once for the remote sh, once for
        the login shell - so a path that needs quoting is where that breaks.
        """
        if shutil.which('sh') is None:
            self.skipTest('sh is not installed')
        awkward = str(Path(self.home.name, "copias de ' prueba"))
        Path(awkward).mkdir(parents=True, exist_ok=True)
        tools = FakeTools(known=True, ssh=FakeRun(GOOD_OUTPUT))
        self._probe(tools, path=awkward)
        command = self._remote_command(tools)
        # Run locally what would have gone to the remote: the login shell
        # unwraps one level, sh the other.
        out = subprocess.run(['sh', '-c', command], capture_output=True,
                             text=True, timeout=30)
        self.assertEqual(0, out.returncode, out.stderr)
        self.assertIn('state=dir-writable', out.stdout,
                      'the path did not survive the two levels of quoting: '
                      + out.stdout[:80])

    def _wrap_ssh(self, tools, fish):
        original_run = tools.run

        def run(argv, **kwargs):
            if Path(list(argv)[0]).name == 'ssh':
                tools.calls.append(list(argv))
                return fish(argv, **kwargs)
            return original_run(argv, **kwargs)

        return run


class TheExplanationTests(_Base):
    def _failing(self, stderr):
        tools = FakeTools(known=True, ssh=FakeRun('', stderr, 1))
        return self._probe(tools)[1]

    def test_the_first_line_is_the_one_shown(self):
        message = self._failing('lo que de verdad pasa\neco del comando\n^~~^')
        self.assertIn('lo que de verdad pasa', str(message),
                      'the reason shown is not the line that explains the '
                      'failure')

    def test_the_echo_and_the_underline_are_not_shown(self):
        message = self._failing('lo que de verdad pasa\neco del comando\n^~~^')
        self.assertNotIn('^~~^', str(message))
        self.assertNotIn('eco del comando', str(message))

    def test_a_single_line_error_is_still_shown_whole(self):
        message = self._failing('df: no se puede leer el sistema de archivos')
        self.assertIn('no se puede leer el sistema de archivos', str(message))

    def test_an_empty_stderr_does_not_crash(self):
        tools = FakeTools(known=True, ssh=FakeRun('', '', 1))
        ok, message = self._probe(tools)
        self.assertFalse(ok)
        self.assertTrue(str(message).strip())


if __name__ == '__main__':
    unittest.main(verbosity=2)
