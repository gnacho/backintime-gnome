"""The harness has to wait for the work, not for the queue.

Ten files carried a private copy of `pump`, and the two that broke out of
their loop on `if not context.pending()` exited on the first empty queue.
That is not the same thing as the work being done: `Worker` publishes its
result with `GLib.idle_add` from a thread, so between the call returning and
that thread reaching the queue there is a window where nothing is pending at
all. Measured, with the reader of the log viewer delayed - which is what a
slower disk does:

    pump() del arnes
        retraso 0.00s -> ok           '[E] 20261222 23:00:00 rsync: …'
        retraso 0.01s -> CARGANDO     'cargando…'
        retraso 0.05s -> CARGANDO     'cargando…'
        retraso 0.20s -> CARGANDO     'cargando…'
    pump_until(), el que ya existe
        retraso 0.20s -> ok           '[E] 20261222 23:00:00 rsync: …'
    cuantas veces falla pump() SIN retraso, en 60 intentos
        0/60

Which is why this sat there: the thread wins the race on a fast machine, and
fifteen consecutive runs of the affected file pass. CI lost it and reported
the log viewer for hiding a notice it had not been handed yet (#432).

A guard that sometimes looks away is worse than no guard, because it also
passes while the defect is present: an assertion that some wrong text is
*absent* passes trivially against a panel that still says «cargando…», and
that half is silent.

The two things that mean "nothing is in flight" were measured rather than
assumed:

    hilos en reposo: ['MainThread']
    con un Worker vivo: 2 hilos
    tras esperar hilos+cola: done=['listo'] hilos=1
    pump() del arnes -> done=[]          <- no espero nada en absoluto
"""
import re
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio, GLib  # noqa: E402

from bitgnome.backend import Backend, Worker  # noqa: E402
from bitgnome.dialogs import LogViewDialog  # noqa: E402

from helpers import isolated_home, pump  # noqa: E402

TWO_ERRORS = ('[E] 20261222 23:00:00 rsync: connection refused\n'
              '[E] 20261222 23:00:01 copia abortada\n')


class WaitingTestCase(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        WaitingTestCase.serial += 1
        self.app = Adw.Application(
            application_id='org.test.BitGnomeHarness%d' % self.serial,
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)


class ItWaitsForTheWorkTests(WaitingTestCase):
    def test_a_slow_worker_still_lands(self):
        """The whole point. 50 ms is five times what breaks the old copy."""
        done = []
        Worker(lambda: time.sleep(0.05) or 'listo',
               lambda result, _error: done.append(result))
        pump()
        self.assertEqual(['listo'], done,
                         'the loop was turned until the queue was empty and '
                         'then stopped, so the result never arrived')

    def test_work_that_starts_more_work_also_lands(self):
        """A callback may queue another Worker, as the window's do."""
        done = []

        def second(_result, _error):
            Worker(lambda: time.sleep(0.03) or 'segundo',
                   lambda result, _error: done.append(result))
            return False

        Worker(lambda: time.sleep(0.03) or 'primero', second)
        pump()
        self.assertEqual(['segundo'], done,
                         'the second stage was left in flight')

    def test_an_error_from_the_thread_arrives_too(self):
        """Waiting may not swallow the failure half of Worker's contract.

        Slow on purpose: a failure that is raised immediately is already in
        the queue by the time anything looks, so without the delay this
        passes against the helper that does not wait at all.
        """
        def boom():
            time.sleep(0.05)
            raise ZeroDivisionError('a proposito')

        seen = []
        Worker(boom, lambda result, error: seen.append((result, type(error))))
        pump()
        self.assertEqual([(None, ZeroDivisionError)], seen)

    def test_it_does_not_wait_when_there_is_nothing_to_wait_for(self):
        """It may not turn an idle suite into a slow one."""
        started = time.monotonic()
        pump()
        self.assertLess(time.monotonic() - started, 0.5)

    def test_a_queue_that_never_empties_does_not_hang_it(self):
        """What `test_app_smoke` warned about, and why an empty queue is not
        the condition: "a frame clock that keeps asking to draw would turn a
        failing assertion into a hung suite".

        A source that re-queues itself is exactly that, and unlike a real
        window under Xvfb - where the queue does drain - it is the same on
        every machine.
        """
        turns = []

        def again():
            turns.append(1)
            return True                   # ask to be called again, forever

        source = GLib.idle_add(again)
        self.addCleanup(GLib.source_remove, source)
        started = time.monotonic()
        pump(limit=2)
        elapsed = time.monotonic() - started
        self.assertTrue(turns, 'the source never ran, so nothing was kept '
                               'pending and this check measures nothing')
        self.assertLess(
            elapsed, 1.5,
            'the helper waited %.2fs for a queue that never empties' % elapsed)


class ItSaysSoWhenItGivesUpTests(WaitingTestCase):
    """A timeout reported as a timeout, not as a window saying the wrong
    thing."""

    def test_it_raises_instead_of_returning_quietly(self):
        release = threading.Event()
        self.addCleanup(release.set)
        Worker(lambda: release.wait(10), lambda *_a: False)
        with self.assertRaises(AssertionError) as caught:
            pump(limit=0.2)
        self.assertIn('still in flight', str(caught.exception))
        release.set()
        pump()

    def test_the_message_names_what_was_still_running(self):
        release = threading.Event()
        self.addCleanup(release.set)
        Worker(lambda: release.wait(10), lambda *_a: False)
        try:
            pump(limit=0.2)
        except AssertionError as exc:
            self.assertIn('threads=', str(exc))
            self.assertNotIn('threads=[]', str(exc))
        else:
            self.fail('a worker that never finishes was reported as done')
        release.set()
        pump()


class TheCaseThatBrokeTheBuildTests(WaitingTestCase):
    """The log viewer, with its reader delayed the way a slow disk does."""

    def setUp(self):
        super().setUp()
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        try:
            self.log = Path(self.backend.cfg.takeSnapshotLogFile(
                self.backend.cfg.currentProfile()))
        except Exception:  # noqa: BLE001
            self.skipTest('this engine does not say where the log lives')
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text(TWO_ERRORS)

    def shown(self, delay):
        original = LogViewDialog._read

        def slow(inner):
            time.sleep(delay)
            return original(inner)

        LogViewDialog._read = slow
        self.addCleanup(setattr, LogViewDialog, '_read', original)
        dialog = LogViewDialog(None, self.backend)
        self.addCleanup(dialog.destroy)
        dialog.filter = 'all'
        dialog._load()
        pump()
        buf = dialog.view.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)

    def test_the_placeholder_is_never_what_a_check_reads(self):
        for delay in (0.0, 0.05, 0.2):
            with self.subTest(delay=delay):
                said = self.shown(delay)
                self.assertNotIn(
                    'cargando', said.lower(),
                    'the check read the text the view paints while it waits, '
                    'with the reader delayed by %gs' % delay)

    def test_the_log_itself_arrives(self):
        """Not just "no placeholder": the content it was waiting for."""
        self.assertIn('connection refused', self.shown(0.05))


class NoFileMayGoBackToNotWaitingTests(unittest.TestCase):
    """Deliberately not routed through the helper it is checking.

    The guard for #425 was written through the code it guarded and could
    not fail; this one reads the files.
    """

    @staticmethod
    def sources():
        return sorted(Path(__file__).resolve().parent.glob('test_*.py'))

    #: Files whose `pump` waits for a fixed stretch of wall clock on
    #: purpose, because what they are waiting for is GTK settling a layout
    #: and not a `Worker` landing. Measured one by one before being listed
    #: here; `test_the_exceptions_really_do_wait` keeps them honest.
    WAITS_BY_CLOCK = {
        'test_cancel_during_setup.py',
        'test_preferences_a11y.py',
        'test_screenshot_tooling.py',
        'test_search_work.py',
        'test_theme_handler_leak.py',
    }

    def test_nothing_defines_a_pump_that_does_not_wait(self):
        offenders = []
        for path in self.sources():
            if path.name == Path(__file__).name \
                    or path.name in self.WAITS_BY_CLOCK:
                continue
            text = path.read_text()
            if re.search(r'\n *def _?pump\(', text):
                offenders.append(path.name)
        self.assertEqual(
            [], offenders,
            'a private copy of the helper is back, and the ones that were '
            'there waited for the queue rather than for the work: %s'
            % ', '.join(offenders))

    def test_the_exceptions_really_do_wait(self):
        """Being on that list is a claim, so it is checked."""
        for name in sorted(self.WAITS_BY_CLOCK):
            with self.subTest(file=name):
                text = (Path(__file__).resolve().parent / name).read_text()
                found = re.search(r'\n *def _?pump\(', text)
                self.assertIsNotNone(
                    found, '%s no longer has a pump of its own, so it does '
                           'not belong on this list' % name)
                body = text[found.start():].split('\n\n', 1)[0]
                self.assertIn('time.sleep', body,
                              '%s is listed as waiting by the clock and does '
                              'not sleep' % name)
                self.assertIn('deadline', body)

    def test_the_helper_waits_for_the_threads(self):
        source = (Path(__file__).resolve().parent / 'helpers.py').read_text()
        body = source.split('\ndef pump(', 1)[1].split('\nclass ', 1)[0]
        self.assertIn('active_count', body,
                      'the helper no longer waits for the threads that '
                      'publish into the queue, which is the whole point')
        self.assertIn('raise AssertionError', body,
                      'expiry is reported by returning again, so a timeout '
                      'is read as the window saying the wrong thing')

    def test_every_file_that_pumps_imports_the_shared_one(self):
        missing = []
        for path in self.sources():
            text = path.read_text()
            if 'pump(' not in text or path.name == Path(__file__).name \
                    or path.name in self.WAITS_BY_CLOCK:
                continue
            if 'from helpers import' in text and 'pump' in \
                    text.split('from helpers import')[1].split('\n')[0]:
                continue
            missing.append(path.name)
        self.assertEqual([], missing,
                         'these call pump() without importing the shared '
                         'one: %s' % ', '.join(missing))


class ThePremiseTests(WaitingTestCase):
    """The facts the helper stands on, measured here rather than assumed."""

    def test_only_the_main_thread_is_alive_at_rest(self):
        """Which is what makes "no other thread" an honest condition."""
        pump()
        self.assertEqual(
            ['MainThread'], [t.name for t in threading.enumerate()],
            'something else keeps a thread alive, so waiting for the thread '
            'count is no longer a condition about Worker')

    def test_a_worker_is_visible_as_a_thread_while_it_runs(self):
        release = threading.Event()
        self.addCleanup(release.set)
        Worker(lambda: release.wait(10), lambda *_a: False)
        deadline = time.monotonic() + 2
        while threading.active_count() == 1 and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(2, threading.active_count())
        release.set()
        pump()

    def test_the_old_copy_really_does_exit_on_an_empty_queue(self):
        """The defect itself, run here so the measurement is not folklore."""
        context = GLib.MainContext.default()
        done = []
        Worker(lambda: time.sleep(0.05) or 'listo',
               lambda result, _error: done.append(result))
        for _ in range(300):              # the copy that was in ten files
            if not context.pending():
                break
            context.iteration(False)
        self.assertEqual(
            [], done,
            'the old helper now waits, which would mean this file is '
            'measuring nothing')
        pump()
        self.assertEqual(['listo'], done)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('HARNESS_WAITS_TESTS_PASSED')
    else:
        raise SystemExit(1)
