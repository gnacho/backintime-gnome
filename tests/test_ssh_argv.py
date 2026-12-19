"""A host name must reach ssh as a host, not as an option.

`target = f'{user}@{host}'` went into argv with no `--` before it and after
several `-o` flags, so a host starting with `-` is parsed by ssh as an
option. The value comes from the user typing it, hence the low severity,
but it is real argument injection.

Measured against the installed ssh, so the premise is not taken on trust:

    $ ssh -o BatchMode=yes -o ConnectTimeout=2 '-oProxyCommand=...' true
    Connection closed by UNKNOWN port 65535          <- it ran the proxy
    $ ssh -o BatchMode=yes -o ConnectTimeout=2 -- '-oProxyCommand=...' true
    hostname contains invalid characters            <- it is a host now

ssh-keyscan needs the same: without it, '-raro' answers "unknown option
-- r" and prints its usage.
"""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_ssh_host_key import FakeTools  # noqa: E402

HOSTILE = '-oProxyCommand=echo injected'


def safe(host):
    checker = getattr(_backend, 'ssh_host_is_safe', None)
    if checker is None:
        raise AssertionError(
            'nothing refuses a host that is really an option')
    return checker(host)


class SshBehaviourTests(unittest.TestCase):
    """What the installed ssh actually does with and without the separator.

    No connection is made: a bad host fails at the name lookup, and the
    proxy command case fails on a closed pipe.
    """

    def setUp(self):
        if shutil.which('ssh') is None:
            self.skipTest('ssh is not installed')

    def _run(self, argv):
        return subprocess.run(argv, capture_output=True, text=True,
                              timeout=20, check=False)

    def test_without_the_separator_a_host_is_taken_as_an_option(self):
        out = self._run(['ssh', '-o', 'BatchMode=yes', '-o',
                         'ConnectTimeout=2', '-oProxyCommand=true', 'true'])
        text = (out.stdout + out.stderr).lower()
        self.assertNotIn(
            'invalid characters', text,
            'this ssh already refuses it as a host, so the premise of the '
            'issue no longer holds')

    def test_with_the_separator_it_is_taken_as_a_host(self):
        out = self._run(['ssh', '-o', 'BatchMode=yes', '-o',
                         'ConnectTimeout=2', '--', '-oProxyCommand=true',
                         'true'])
        text = (out.stdout + out.stderr).lower()
        self.assertTrue(
            'invalid characters' in text or 'could not resolve' in text
            or 'name or service not known' in text,
            f'ssh did not treat it as a host: {text!r}')

    def test_ssh_keyscan_needs_it_too(self):
        if shutil.which('ssh-keyscan') is None:
            self.skipTest('ssh-keyscan is not installed')
        without = self._run(['ssh-keyscan', '-T', '2', '-p', '22', '-raro'])
        self.assertIn('unknown option', (without.stdout
                                         + without.stderr).lower())
        with_sep = self._run(['ssh-keyscan', '-T', '2', '-p', '22', '--',
                              '-raro'])
        self.assertIn('getaddrinfo', (with_sep.stdout
                                      + with_sep.stderr).lower())


class ArgvTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = TestApp().backend

    def _probe(self, tools, host='copias.example'):
        original_which = _backend.shutil.which
        original_run = _backend.subprocess.run
        _backend.shutil.which = tools.which
        _backend.subprocess.run = tools.run
        try:
            return self.backend.check_ssh_destination(
                host, 22, 'nacho', '/copias')
        finally:
            _backend.shutil.which = original_which
            _backend.subprocess.run = original_run

    def test_the_ssh_target_comes_after_a_separator(self):
        tools = FakeTools(known=True)
        self._probe(tools)
        argv = tools.argv_of('ssh')[-1]
        self.assertIn('--', argv,
                      'the target is still parsed as an option when it '
                      'starts with a dash')
        self.assertEqual(
            argv[argv.index('--') + 1], 'nacho@copias.example',
            'the separator is not where the target is')

    def test_nothing_option_shaped_precedes_the_target(self):
        tools = FakeTools(known=True)
        self._probe(tools)
        argv = tools.argv_of('ssh')[-1]
        after = argv[argv.index('--') + 1:]
        self.assertFalse([a for a in after[:1] if a.startswith('-')],
                         'the element after -- is still an option')

    def test_the_keyscan_host_comes_after_a_separator(self):
        tools = FakeTools(known=False)
        self._probe(tools)
        calls = tools.argv_of('ssh-keyscan')
        self.assertTrue(calls, 'ssh-keyscan was never called')
        argv = calls[-1]
        self.assertIn('--', argv)
        self.assertEqual(argv[argv.index('--') + 1], 'copias.example')


class HostShapeTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = TestApp().backend

    def test_a_host_that_is_an_option_is_refused(self):
        self.assertFalse(safe(HOSTILE))

    def test_a_host_with_a_space_is_refused(self):
        self.assertFalse(safe('copias example'))

    def test_an_empty_host_is_refused(self):
        self.assertFalse(safe('   '))

    def test_an_ordinary_host_is_accepted(self):
        self.assertTrue(safe('copias.example'))

    def test_an_address_is_accepted(self):
        self.assertTrue(safe('192.168.1.10'))

    def test_the_probe_refuses_it_before_running_anything(self):
        tools = FakeTools(known=True)
        original_which = _backend.shutil.which
        original_run = _backend.subprocess.run
        _backend.shutil.which = tools.which
        _backend.subprocess.run = tools.run
        try:
            ok, message = self.backend.check_ssh_destination(
                HOSTILE, 22, 'nacho', '/copias')
        finally:
            _backend.shutil.which = original_which
            _backend.subprocess.run = original_run
        self.assertFalse(ok)
        self.assertEqual(
            tools.calls, [],
            'a host shaped like an option was handed to a tool anyway')
        self.assertIn('-', message)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SSH_ARGV_TESTS_PASSED')
    else:
        raise SystemExit(1)
