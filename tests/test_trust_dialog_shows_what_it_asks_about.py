"""The trust dialog cannot ask about a fingerprint it does not show (#449).

``ui.ask_host_key()`` asks the one security question this application
asks - whether to write a server's keys into known_hosts - and paints

    '\\n'.join(fingerprints or [])

so with an empty list the body ended after «suplantándolo.» and the dialog
asked the user to compare a fingerprint that was not on screen, with
«Confiar» still enabled.

Measured, engine 2.0.0-rc2, same call the encrypted setup makes:

    with a fingerprint   body ends in '...example.org (ED25519)'   trust=True
    with none            body ends in '...suplantándolo.\\n\\n'      trust=True

The two cases differed in nothing the user was asked and everything the
user needed in order to answer.

``Backend.ssh_key_fingerprints()`` answers ``[]`` for four reasons: no
ssh-keygen on PATH, no lines, a subprocess that raised, and lines
ssh-keygen does not parse - measured on that last one with a truncated key,
a known_hosts comment and the HTML of a captive portal. The probe in
``backend.py`` and the one in ``prefs.py`` both fall back to the raw
known_hosts lines, which are at least comparable; ``encryption.py`` did
not, and that is the value handed to this dialog.

Pinned as two separate things, because they fail separately:

* the setup shows what it has, like the other two call sites, and
* the dialog refuses to offer «Confiar» when there is nothing on screen to
  compare, whichever caller got it wrong.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.encryption import EncryptionSetupDialog  # noqa: E402

from helpers import isolated_home  # noqa: E402

# A real ed25519 known_hosts line: ssh-keygen -l reads this one.
GOOD = ('example.org ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIK7xT1V0xV0lGLQ1'
        'YQ8s5m0Z1rN3Kk3nGQ2Z0QbW6Yy1')

# What ssh-keyscan can hand over and ssh-keygen then refuses to fingerprint.
# Measured: every one of these produces zero fingerprints.
UNPARSEABLE = [
    'esto no es una clave de ningun tipo',
    '<html><body>401</body></html>',
    GOOD[:40],
    '# comentario suelto',
]


class Parent(Adw.Window):
    """A real window, because transient_for demands one."""

    def __init__(self, backend):
        super().__init__()
        self.backend = backend


class ThePremiseTests(unittest.TestCase):
    """What has to be true for the rest of this to mean anything."""

    def test_a_good_key_does_produce_a_fingerprint(self):
        # Control: if this ever fails, the measurements below are measuring
        # a broken ssh-keygen and not the application.
        prints = Backend.ssh_key_fingerprints([GOOD])
        self.assertEqual(1, len(prints), 'premise: ssh-keygen works here')
        self.assertIn('SHA256:', prints[0])

    def test_lines_the_engine_can_hand_over_produce_none(self):
        for line in UNPARSEABLE:
            self.assertEqual(
                [], Backend.ssh_key_fingerprints([line]),
                f'premise: {line[:30]!r} was expected to fingerprint to '
                f'nothing')

    def test_missing_ssh_keygen_produces_none(self):
        # Through the PATH lookup the method really does, not by doubling
        # the method itself: an equipment without ssh-keygen is the second
        # of the four ways the list comes back empty.
        with mock.patch('bitgnome.backend.shutil.which', lambda _n: None):
            self.assertEqual([], Backend.ssh_key_fingerprints([GOOD]),
                             'premise: without ssh-keygen there is nothing')


class TheDialogTests(unittest.TestCase):
    """What the dialog offers, given what it has to show."""

    def setUp(self):
        self.home = isolated_home(self)
        self.trusted = []

    def ask(self, fingerprints):
        dialog = ui.ask_host_key(None, 'example.org', fingerprints,
                                 lambda: self.trusted.append(True))
        self.assertIsNotNone(dialog, 'no dialog was built')
        self.addCleanup(dialog.close)
        return dialog

    @staticmethod
    def body(dialog):
        return dialog.get_body() or ''

    def test_with_a_fingerprint_it_asks_and_offers_to_trust(self):
        dialog = self.ask([GOOD])
        self.assertIn(GOOD.split()[-1][:20], self.body(dialog),
                      'control: the key is not on screen')
        self.assertTrue(dialog.has_response('trust'),
                        'control: the normal case must still be answerable')

    def test_with_nothing_to_show_it_does_not_offer_to_trust(self):
        dialog = self.ask([])
        self.assertFalse(
            dialog.has_response('trust'),
            'the dialog offers to write the key into known_hosts while '
            'showing nothing to compare it against')

    def test_with_nothing_to_show_it_still_says_something(self):
        dialog = self.ask([])
        text = self.body(dialog).strip()
        self.assertTrue(text, 'the body was left empty')
        self.assertNotIn(
            'Compara esta huella', text,
            'it asks to compare a fingerprint that is not on screen')

    def test_a_blank_fingerprint_is_nothing_to_show(self):
        # A list with an empty string in it is not a fingerprint: it paints
        # exactly the same empty space as an empty list, so it must not be
        # answerable either. ssh-keygen prints a trailing newline, which is
        # how a blank entry gets in.
        dialog = self.ask(['', '   \n'])
        self.assertFalse(dialog.has_response('trust'),
                         'a blank line counted as something to compare')

    def test_with_nothing_to_show_it_can_be_dismissed(self):
        # A dialog with no way out is worse than the one being replaced.
        dialog = self.ask([])
        self.assertTrue(dialog.has_response('cancel'),
                        'the only response left was removed too')
        self.assertEqual('cancel', dialog.get_close_response())

    def test_nothing_is_written_when_there_was_nothing_to_compare(self):
        dialog = self.ask([])
        dialog.emit('response', 'trust')
        self.assertEqual([], self.trusted,
                         'the keys were trusted without the user ever '
                         'seeing a fingerprint')

    def test_trusting_still_works_when_there_is_a_fingerprint(self):
        dialog = self.ask([GOOD])
        dialog.emit('response', 'trust')
        self.assertEqual([True], self.trusted,
                         'control: a fingerprint that was shown and '
                         'accepted must still be written')


class TheSetupTests(unittest.TestCase):
    """The guided encrypted setup shows what it has, like the other two."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        self.parent = Parent(self.backend)
        self.addCleanup(self.parent.destroy)
        self.dialog = EncryptionSetupDialog(self.parent)
        self.addCleanup(self.dialog.destroy)

    def probe(self, lines, prints):
        values = {'host': 'example.org', 'port': 22, 'user': 'nacho',
                  'path': '/srv/copias', 'key': None}
        with mock.patch.object(Backend, 'ssh_host_is_known',
                               lambda *a, **kw: False), \
             mock.patch.object(Backend, 'ssh_host_keys',
                               staticmethod(lambda *a, **kw: (lines, None))), \
             mock.patch.object(Backend, 'ssh_key_fingerprints',
                               staticmethod(lambda _lines: prints)):
            return self.dialog._probe_host(values)

    def test_unfingerprintable_keys_are_shown_as_they_are(self):
        probe = self.probe(UNPARSEABLE, [])
        self.assertEqual(
            UNPARSEABLE, list(probe['prints'] or []),
            'the setup asked the user to compare nothing, while holding '
            'the keys the server offered')

    def test_a_fingerprint_is_preferred_to_the_raw_key(self):
        prints = Backend.ssh_key_fingerprints([GOOD])
        probe = self.probe([GOOD], prints)
        self.assertEqual(prints, list(probe['prints'] or []),
                         'control: the comparable form is what gets shown')

    def test_the_lines_are_kept_for_writing(self):
        # trust_ssh_host() writes probe['lines'], not probe['prints']: the
        # fallback must not turn the display into the thing written.
        probe = self.probe([GOOD], Backend.ssh_key_fingerprints([GOOD]))
        self.assertEqual([GOOD], list(probe['lines'] or []),
                         'control: what gets written is the real key')


if __name__ == '__main__':
    unittest.main(verbosity=2)
