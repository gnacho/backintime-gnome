"""The host check never runs on the GTK thread (#199).

``_apply_remote()`` is the Apply button's handler, so it runs on the main
loop. It used to call ``ssh_host_is_known()``, ``ssh_host_keys()`` and
``ssh_key_fingerprints()`` inline, and ``ssh_host_keys()`` runs
``ssh-keyscan -T 8`` with a 20 s timeout: measured at 8.01 s against a
host that does not route. For those seconds the window did not repaint,
not even the "Checking the server…" text set right next to the call.

What is measured here is the thread each call lands on and how long the
handler takes to give the loop back, with a probe that sleeps instead of
touching the network. The SSH probe in preferences already works this
way (``prefs.py:109``), so the pattern was there to follow.
"""
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend
from bitgnome.prefs import PreferencesWindow
from bitgnome import ui as _ui

from helpers import TestApp, isolated_home, pump_until

SLOW = 1.5
"""How long the fake keyscan takes. Short next to the real 8 s, long
enough that a blocked main loop cannot be mistaken for a free one."""


class HostCheckThreadTests(unittest.TestCase):

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)
        self.main = threading.current_thread()
        self.running_before = set(threading.enumerate())
        self.threads = {}
        self.counts = {}
        self.asked = []

    def drain(self):
        """Let this test's workers finish before the next one starts.

        A worker left running delivers its ``GLib.idle_add`` into whatever
        test is pumping the loop next. Since the host-key prompt is
        patched on the module, the stale callback then calls the *next*
        test's stand-in and satisfies a wait its own work had not reached.
        Measured: two tests failed that way and passed on their own.
        """
        pump_until(lambda: not [thread for thread in threading.enumerate()
                                if thread not in self.running_before
                                and thread.is_alive()], limit=10)

    # -- the dialog, filled in as a user would ---------------------------

    def open(self):
        from bitgnome.encryption import EncryptionSetupDialog
        dialog = EncryptionSetupDialog(self.window, remote=True)
        self.addCleanup(dialog.destroy)
        if not dialog.remote_wanted():
            raise AssertionError(
                'the dialog did not open on the remote side, so the host '
                'check this is about is never reached')
        dialog.ssh_entries['host'].set_text('servidor')
        dialog.ssh_entries['user'].set_text('nacho')
        dialog.ssh_entries['path'].set_text('/copias')
        dialog.password_entry.set_text('secreta')
        dialog.password_confirm.set_text('secreta')
        return dialog

    def record(self, name, answer, slow=False):
        """A backend call that notes its thread and optionally drags."""
        def fake(*_args, **_kwargs):
            self.threads.setdefault(name, threading.current_thread())
            self.counts[name] = self.counts.get(name, 0) + 1
            if slow:
                time.sleep(SLOW)
            return answer
        return fake

    def patch_backend(self, known, slow_scan=True):
        """Replace the network calls, keep everything else real."""
        lines = ['servidor ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA']
        patches = [
            mock.patch.object(Backend, 'ssh_host_is_known',
                              self.record('known', known)),
            mock.patch.object(Backend, 'ssh_host_keys',
                              self.record('keys', (lines, None),
                                          slow=slow_scan)),
            mock.patch.object(Backend, 'ssh_key_fingerprints',
                              self.record('prints', ['SHA256:aaaa'])),
            mock.patch.object(Backend, 'setup_ssh_gocryptfs',
                              self.record('setup', None)),
            mock.patch('bitgnome.ui.ask_host_key',
                       lambda *a, **k: self.asked.append(a)),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        # Added last, so it runs first: the workers are drained while the
        # stand-ins are still in place and the dialog still exists.
        self.addCleanup(self.drain)

    def settled(self, dialog):
        """Wait for the chain of workers to come back to the loop."""
        return pump_until(lambda: not dialog._working, limit=10)

    # -- the measurements ------------------------------------------------

    def test_the_known_host_check_runs_off_the_gtk_thread(self):
        self.patch_backend(known=True)
        dialog = self.open()
        dialog._apply_remote()
        self.settled(dialog)
        self.assertIn('known', self.threads,
                      'the host was never checked')
        self.assertIsNot(
            self.threads['known'], self.main,
            'ssh_host_is_known ran on the GTK thread, where anything it '
            'waits for freezes the window')

    def test_the_keyscan_runs_off_the_gtk_thread(self):
        self.patch_backend(known=False)
        dialog = self.open()
        dialog._apply_remote()
        pump_until(lambda: 'keys' in self.threads, limit=10)
        self.assertIn('keys', self.threads,
                      'the server was never asked for its keys')
        self.assertIsNot(
            self.threads['keys'], self.main,
            'ssh-keyscan ran on the GTK thread: measured at 8 s against an '
            'unroutable host, up to the 20 s timeout')

    def test_the_fingerprints_are_computed_off_the_gtk_thread(self):
        """They come from the keyscan output, so they belong beside it."""
        self.patch_backend(known=False)
        dialog = self.open()
        dialog._apply_remote()
        pump_until(lambda: 'prints' in self.threads, limit=10)
        self.assertIn('prints', self.threads,
                      'the fingerprints were never computed')
        self.assertIsNot(self.threads['prints'], self.main)

    def test_pressing_apply_gives_the_loop_back_at_once(self):
        """The handler returns long before the slow call is done."""
        self.patch_backend(known=False)
        dialog = self.open()
        start = time.monotonic()
        dialog._apply_remote()
        elapsed = time.monotonic() - start
        self.assertLess(
            elapsed, SLOW / 3,
            f'the Apply handler held the GTK loop for {elapsed:.2f} s; a '
            f'real keyscan takes up to 20 s and the window does not '
            f'repaint for any of it')

    def test_the_progress_message_is_on_screen_while_it_works(self):
        """The text set next to the call could never be painted before."""
        self.patch_backend(known=False)
        dialog = self.open()
        dialog._apply_remote()
        self.assertTrue(
            dialog.error_label.get_text(),
            'nothing was said while the server was being checked')

    # -- behaviour that has to survive the move --------------------------

    def test_an_unknown_host_is_still_asked_about(self):
        self.patch_backend(known=False)
        dialog = self.open()
        dialog._apply_remote()
        self.assertTrue(
            pump_until(lambda: bool(self.asked), limit=10),
            'the unknown host was never put to the user, so it was either '
            'accepted silently or dropped')
        self.assertNotIn('setup', self.threads,
                         'the setup started on a host nobody has trusted')

    def test_the_button_comes_back_when_the_user_has_to_answer(self):
        """The flow belongs to the user then, so Apply must work again."""
        self.patch_backend(known=False)
        dialog = self.open()
        dialog._apply_remote()
        self.assertTrue(pump_until(lambda: not dialog._working, limit=10),
                        'the dialog never came back from the check')
        self.assertTrue(dialog.apply_button.get_sensitive())

    def test_a_known_host_goes_straight_to_the_setup(self):
        self.patch_backend(known=True)
        dialog = self.open()
        dialog._apply_remote()
        self.assertTrue(pump_until(lambda: 'setup' in self.threads, limit=10),
                        'a host that is already known never got set up')
        self.assertFalse(self.asked,
                         'a known host was put to the user anyway')

    def test_the_setup_also_stays_off_the_gtk_thread(self):
        self.patch_backend(known=True)
        dialog = self.open()
        dialog._apply_remote()
        pump_until(lambda: 'setup' in self.threads, limit=10)
        self.assertIsNot(self.threads['setup'], self.main)

    def test_a_keyscan_that_fails_is_reported_and_releases_the_button(self):
        self.patch_backend(known=False)
        with mock.patch.object(Backend, 'ssh_host_keys',
                               lambda *a, **k: ([], 'no hay claves')):
            dialog = self.open()
            dialog._apply_remote()
            self.assertTrue(
                pump_until(lambda: not dialog._working, limit=10),
                'the dialog stayed stuck on a check that already failed')
        self.assertIn('no hay claves', dialog.error_label.get_text())
        self.assertTrue(dialog.apply_button.get_sensitive())
        self.assertFalse(self.asked)

    def test_a_second_press_while_it_works_is_ignored(self):
        """Apply is insensitive, but the handler guards itself anyway."""
        self.patch_backend(known=True)
        dialog = self.open()
        dialog._apply_remote()
        self.assertTrue(dialog._working)
        self.assertFalse(dialog.apply_button.get_sensitive())
        dialog._apply_remote()
        self.assertTrue(pump_until(lambda: 'setup' in self.threads, limit=10))
        self.assertEqual(self.calls('setup'), 1,
                         'the profile was set up twice from two presses')

    def calls(self, name):
        """How many times a recorded call ran."""
        return self.counts.get(name, 0)

    def test_bad_fields_are_still_refused_before_any_network_call(self):
        """The cheap checks stay on this thread: they only read widgets."""
        self.patch_backend(known=True)
        dialog = self.open()
        dialog.ssh_entries['host'].set_text('')
        dialog._apply_remote()
        self.assertTrue(dialog.error_label.get_text())
        self.assertNotIn('known', self.threads,
                         'an empty host was taken to the network')
        self.assertFalse(dialog._working)

    def test_mismatched_passwords_never_reach_the_server(self):
        self.patch_backend(known=True)
        dialog = self.open()
        dialog.password_confirm.set_text('otra')
        dialog._apply_remote()
        self.assertNotIn('known', self.threads)
        self.assertFalse(dialog._working)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('KEYSCAN_THREAD_TESTS_PASSED')
    else:
        raise SystemExit(1)
