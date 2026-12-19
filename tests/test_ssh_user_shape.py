"""A user name that is really an ssh option is refused (#203).

``ssh_setup_problem()`` refused a host starting with ``-`` and filtered
the remote path, but the user name was only checked for being non-empty
and space-free. Both end up in the same positional argument,
``f'{user}@{host}'``, so a name like ``-oProxyCommand=...`` turns that
element into an option.

Measured as **not exploitable** with this argument order, and measured
again here before changing anything::

    $ ssh -p 22 -o BatchMode=yes ... '-oProxyCommand=.../fakersh.sh %h %p' \\
          '-oProxyCommand=... %p@localhost' -- "/bin/sh -c 'echo hola'"
    hostname contains invalid characters
    $ ls /tmp/opencode/pwned.txt
    ls: no such file or directory

ssh ends up with no host, takes the remote command as the host name,
refuses it in ``ssh_valid_hostname`` and dies before connecting, so the
ProxyCommand never runs.

So this is hardening and a message, not a vulnerability: what the user
got was ssh's "hostname contains invalid characters", which says nothing
about the field they typed in. The same rule the host already has now
applies to the user.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import backend as _backend
from bitgnome.backend import Backend

OK_PATH = '/copias'


class UserShapeTests(unittest.TestCase):
    """What ssh_user_is_safe() accepts."""

    def safe(self, user):
        checker = getattr(_backend, 'ssh_user_is_safe', None)
        if checker is None:
            raise AssertionError(
                'there is no ssh_user_is_safe(): the user name is the only '
                'part of the SSH destination with no shape check, even '
                'though it lands in the same argument as the host')
        return checker(user)

    def test_an_ordinary_user_is_fine(self):
        self.assertTrue(self.safe('nacho'))

    def test_a_user_with_dots_and_dashes_inside_is_fine(self):
        """Real user names have these; only a *leading* dash is an option."""
        self.assertTrue(self.safe('copia-nocturna'))
        self.assertTrue(self.safe('nacho.lopez'))
        self.assertTrue(self.safe('backup_2'))

    def test_an_option_is_refused(self):
        self.assertFalse(
            self.safe('-oProxyCommand=/tmp/fakersh'),
            'a user name that is an ssh option was accepted')

    def test_a_bare_dash_is_refused(self):
        self.assertFalse(self.safe('-'))

    def test_surrounding_spaces_do_not_hide_it(self):
        """The field is stripped later, so the check has to strip too."""
        self.assertFalse(self.safe('  -oProxyCommand=/tmp/x  '))

    def test_a_space_inside_is_refused(self):
        self.assertFalse(self.safe('na cho'))

    def test_nothing_is_refused(self):
        self.assertFalse(self.safe(''))
        self.assertFalse(self.safe(None))

    def test_it_matches_the_rule_the_host_already_had(self):
        """The whole point of the issue was the inconsistency."""
        for value in ('-oProxyCommand=/tmp/x', '-', 'na cho', '', None):
            self.assertEqual(
                self.safe(value), _backend.ssh_host_is_safe(value),
                f'the user and the host disagree about {value!r}')


class SetupProblemTests(unittest.TestCase):
    """What the dialog shows for such a name."""

    def problem(self, user):
        return Backend.ssh_setup_problem('servidor', '22', user, OK_PATH)

    def complaint(self, user):
        """The sentence shown for ``user``, as a sentence.

        Without this a name that is accepted reaches the assertions as
        None and the measurement reads as a broken test instead of as the
        name that got through.
        """
        message = self.problem(user)
        if message is None:
            raise AssertionError(
                f'the setup had nothing to say about the user name '
                f'{user!r}, so it was accepted and ssh was left to '
                f'explain it with "hostname contains invalid characters"')
        return message

    def test_a_good_destination_has_no_problem(self):
        """Without this the rest could pass by refusing everything."""
        self.assertIsNone(self.problem('nacho'))

    def test_an_option_as_user_is_refused(self):
        self.assertIsNotNone(
            self.problem('-oProxyCommand=/tmp/fakersh'),
            'the setup accepted a user name that is an ssh option, and the '
            'user was left with ssh\'s "hostname contains invalid '
            'characters"')

    def test_the_message_says_what_is_wrong_with_it(self):
        message = self.complaint('-oProxyCommand=/tmp/fakersh')
        self.assertIn('usuario', message.lower())
        self.assertIn('-', message)

    def test_an_empty_user_still_says_it_is_missing(self):
        """A missing field is not the same complaint as a bad one."""
        self.assertIn('escribe el usuario', self.complaint('').lower())

    def test_a_user_with_a_space_is_still_refused(self):
        self.assertIsNotNone(self.problem('na cho'))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SSH_USER_SHAPE_TESTS_PASSED')
    else:
        raise SystemExit(1)
