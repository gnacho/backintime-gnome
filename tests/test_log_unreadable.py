"""A log that could not be read must not look like a log with no errors.

The log is where someone looks when a copy went wrong, and «Errores» is
the chip they press to get to the point. Measured on one and the same file
with two errors in it, changing nothing but `chmod 000`:

    == registro con DOS errores dentro ==
      "Errores" pinta -> '[E] ... connection refused\\n[E] ... copia abortada'
    == MISMO registro, ahora ILEGIBLE ==
      "Errores" pinta -> ''

The engine does not raise. `SnapshotLog.get()` catches its own failure and
yields the message as log content (2.0.0-rc2, `snapshotlog.py:227`), so
`_fill`'s error branch never runs, and the line it yields does not start
with `[E]`, so `_level()` files it as Info and the error chip drops it.

Three states the viewer could not tell apart, all of them answerable by
looking at the file: no log yet (every profile before its first backup,
reported as `[Errno 2]` in English), a log that cannot be read, and a log
that is readable and empty.

What is pinned here is the distinctions and the fact that the notice
survives every filter, not the wording: pinning a sentence is how #342
came back in #396, #400 and #402.
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio, GLib  # noqa: E402

from bitgnome.backend import Backend  # noqa: E402
from bitgnome.dialogs import LogViewDialog  # noqa: E402

from helpers import isolated_home  # noqa: E402

TWO_ERRORS = ('[E] 20261222 23:00:00 rsync: connection refused\n'
              '[E] 20261222 23:00:01 copia abortada\n')
ONLY_INFO = ('[I] 20261222 23:00:00 copia iniciada\n'
             '[I] 20261222 23:00:01 copia terminada\n')


def pump():
    context = GLib.MainContext.default()
    for _ in range(300):
        if not context.pending():
            break
        context.iteration(False)


class LogTestCase(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        LogTestCase.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeLogUnreadable%d'
                            % LogTestCase.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        try:
            self.log = Path(self.backend.cfg.takeSnapshotLogFile(
                self.backend.cfg.currentProfile()))
        except Exception:  # noqa: BLE001
            self.skipTest('this engine does not say where the log lives')

    def write_log(self, text):
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text(text)

    def make_unreadable(self):
        os.chmod(self.log, 0o000)
        self.addCleanup(os.chmod, self.log, 0o644)
        try:
            self.log.read_text()
        except Exception:  # noqa: BLE001
            return True
        return False            # running as root, say so rather than lie

    def shown(self, chip='all'):
        """What the viewer paints with that chip pressed."""
        dialog = LogViewDialog(None, self.backend)
        self.addCleanup(dialog.destroy)
        dialog.filter = chip
        dialog._load()
        pump()
        buf = dialog.view.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)

    def notice(self, chip='all'):
        """Only the notice the app adds, without the log's own lines."""
        return self.shown(chip).split('\n\n')[0].strip()


class AnUnreadableLogTests(LogTestCase):
    def test_it_is_not_an_empty_panel_under_the_error_filter(self):
        self.write_log(TWO_ERRORS)
        if not self.make_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        self.assertNotEqual(
            '', self.shown('E').strip(),
            'a log that could not be read showed nothing at all under '
            '«Errores», and nothing at all reads as "no errors" - on a '
            'file that has two errors in it')

    def test_it_does_not_look_like_a_log_with_no_errors(self):
        """The distinction, which is the whole point.

        A readable log whose lines are all info really has no errors, and
        an empty error panel is the truth for it. The unreadable one must
        not produce that same panel.
        """
        self.write_log(ONLY_INFO)
        no_errors = self.shown('E')
        self.write_log(TWO_ERRORS)
        if not self.make_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        self.assertNotEqual(
            no_errors.strip(), self.shown('E').strip(),
            'a log that could not be read and a log with no errors in it '
            'produce the same view')

    def test_the_notice_survives_every_filter(self):
        """No chip may hide it, which is why it goes outside the filter."""
        self.write_log(TWO_ERRORS)
        if not self.make_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        for chip in ('all', 'I', 'W', 'E'):
            with self.subTest(chip=chip):
                self.assertIn(
                    'no se pudo leer', self.shown(chip).lower(),
                    'the "%s" chip hid the fact that the log could not be '
                    'read' % chip)


class AMissingLogTests(LogTestCase):
    def test_it_is_not_reported_as_a_failure(self):
        """Every profile looks like this before its first backup."""
        if self.log.exists():
            self.log.unlink()
        said = self.shown('all').lower()
        self.assertIn(
            'todavía no hay registro', said,
            'a profile that has simply not run a backup yet was reported '
            'with the engine\'s untranslated "Failed to get take_snapshot '
            'log from None": %r' % said[:160])

    def test_it_is_not_called_empty_either(self):
        """"No log yet" and "the log is empty" are different answers.

        Compared on the notice rather than on the whole view, and that is
        the interesting part: comparing the views passed before this fix
        existed, because the engine's own content differs between the two
        cases anyway (`[Errno 2]` for one, nothing for the other). It
        proved something about the engine and nothing about the app. The
        notice is where the app makes its claim, so that is what is pinned.
        """
        if self.log.exists():
            self.log.unlink()
        missing = self.notice('all')
        self.write_log('')
        empty = self.notice('all')
        self.assertTrue(missing and empty, 'one of the two said nothing')
        self.assertNotEqual(
            missing, empty,
            'a log that does not exist and a log that exists and is empty '
            'are announced with the same sentence')


class AReadableLogTests(LogTestCase):
    def test_an_empty_log_says_it_is_empty(self):
        self.write_log('')
        self.assertIn(
            'vacío', self.shown('all').lower(),
            'a log file that is readable and empty said nothing at all')

    def test_lines_without_errors_are_not_called_an_empty_log(self):
        """The mistake this fix could easily have introduced.

        `total` counts the lines that passed the chip, so using it to
        decide "the log is empty" would call a log full of info lines empty
        as soon as «Errores» was pressed. That claim is about the file, so
        it is counted before the filter.
        """
        self.write_log(ONLY_INFO)
        self.assertNotIn(
            'vacío', self.shown('E').lower(),
            'a log with lines in it was called empty because the error '
            'filter matched none of them')

    def test_a_log_with_errors_is_shown_untouched(self):
        """The ordinary case has to survive the fix."""
        self.write_log(TWO_ERRORS)
        said = self.shown('E')
        self.assertIn('connection refused', said)
        self.assertNotIn('no se pudo leer', said.lower())
        self.assertNotIn('vacío', said.lower())


class ThePremiseTests(LogTestCase):
    """Why the viewer has to look at the file itself.

    Without this the rest is a statement about a stub: it measures that the
    engine hands its own failure back as log content, with no error, so
    neither `snapshot_log()` nor `_fill`'s error branch can see it.
    """

    def test_the_engine_reports_a_failed_read_as_log_content(self):
        self.write_log(TWO_ERRORS)
        if not self.make_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        lines = list(self.backend.snapshot_log())
        self.assertTrue(
            lines,
            'this check assumes the engine yields its failure as lines; it '
            'yielded nothing, so the fix needs revisiting')
        self.assertFalse(
            any(line.startswith('[E]') for line in lines),
            'the engine marked its own failure as an error line, which '
            'would mean the «Errores» chip keeps it and the notice is no '
            'longer what holds this together')

    def test_the_problem_is_visible_by_asking_the_file(self):
        self.write_log(TWO_ERRORS)
        if not self.make_unreadable():
            self.skipTest('chmod 000 does not stop this user reading')
        problem = self.backend.snapshot_log_problem()
        self.assertIsNotNone(problem, 'the unreadable file read as fine')
        self.assertEqual('unreadable', problem[0])


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('LOG_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
