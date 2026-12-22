"""The log view must not read or paint the whole log on the main loop.

Two defects, measured before the fix (#366):

1. _load did ``Worker(self.backend.snapshot_log, ...)`` and snapshot_log
   is a *generator function*, so calling it returned a generator without
   reading anything. The worker thread finished immediately and the
   reading happened in _fill, on the main loop:

       hilo principal:             140579997058944
       el callback corre en hilo:  140579997058944 (== principal)

2. Nothing capped the lines. _fill painted every one of them with
   insert_with_tags:

        200 000 lineas -> 1.13 s
        500 000 lineas -> 2.96 s
      1 000 000 lineas -> 5.58 s

   The engine's default log level is 3, which records every file, and
   every toast that reports a problem offers «Ver registro» as its
   action: the dialog is opened exactly when the log is longest.

After the fix, on the same million-line log:

      segundos de pintado EN el bucle de GTK: 0.102
      primera linea: Mostrando las últimas 20000 líneas de 1000000.
      conserva el final que importa: True

The cap is announced rather than applied silently, which is the
conclusion #354 reached: the problem with a limit is not that it exists,
it is that it is invisible. And a notice that showed up every time would
mean nothing, so test_a_short_log_says_nothing_about_limits guards the
sane case.
"""
import ast
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome.dialogs import LogViewDialog  # noqa: E402

from helpers import TestApp, isolated_home, pump_until  # noqa: E402


class LogViewCapTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.read_threads = []

    def _use(self, lines):
        """Serve ``lines`` the way the backend does: as a generator."""
        recorder = self.read_threads

        def snapshot_log():
            recorder.append(threading.get_ident())
            yield from lines

        self.app.backend.snapshot_log = snapshot_log
        # The lines come from the stub, but the viewer also asks whether
        # the log file is there and says so when it is not (#404). Without
        # this, the fixture asked for a log that does not exist while
        # serving thousands of lines of it, and the notice - correctly -
        # went above them, where these checks look for the cap notice.
        cfg = self.app.backend.cfg
        if cfg is None:
            self.skipTest('the Back In Time core is not available')
        log = Path(cfg.takeSnapshotLogFile(cfg.currentProfile()))
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text('[I] copia iniciada\n')
        self.dialog = LogViewDialog(None, self.app.backend)
        self.addCleanup(self.dialog.destroy)
        self.assertTrue(pump_until(self._loaded, limit=30),
                        'the log never loaded')
        return self.dialog

    def _loaded(self):
        buffer = self.dialog.view.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(),
                               buffer.get_end_iter(), False)
        return text.strip() not in ('', 'cargando…')

    def _text(self):
        buffer = self.dialog.view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(),
                               buffer.get_end_iter(), False)

    def _press(self, key):
        self.dialog.chip_buttons[key].set_active(True)
        self.assertTrue(pump_until(self._loaded, limit=30),
                        'the filtered log never loaded')

    @staticmethod
    def _long_log(count):
        return ['[I] rsync: enviando /home/nacho/fichero-%d.txt' % n
                for n in range(count)]

    # -- the thread ------------------------------------------------

    def test_the_log_is_read_off_the_main_loop(self):
        self._use(['[I] copia iniciada'])
        self.assertEqual(
            len(self.read_threads), 1,
            'the log was not read exactly once')
        self.assertNotEqual(
            self.read_threads[0], threading.get_ident(),
            'the log is read on the main loop, so the window is frozen '
            'for as long as the read takes - the worker was handed a '
            'generator function and returned without reading anything')

    # -- the cap ---------------------------------------------------

    def test_a_long_log_is_capped(self):
        lines = self._long_log(LogViewDialog.MAX_LINES + 10)
        self._use(lines)
        painted = self._text().count('\n')
        self.assertLessEqual(
            painted, LogViewDialog.MAX_LINES + 4,
            'every line of the log was painted on the main loop: at a '
            'million lines that measured 5.58 s of frozen window')

    def test_the_cap_keeps_the_end_of_the_log(self):
        lines = self._long_log(LogViewDialog.MAX_LINES + 10)
        lines[0] = '[I] rsync: LA PRIMERA'
        lines[-1] = '[E] rsync: EL FALLO DEL FINAL'
        self._use(lines)
        text = self._text()
        self.assertIn(
            'EL FALLO DEL FINAL', text,
            'the cap threw away the end of the log, which is the half '
            'that says why the copy failed')
        self.assertNotIn(
            'LA PRIMERA', text,
            'the cap kept the beginning instead of the end')

    def test_the_lines_keep_their_order(self):
        """A capped view is still a log: oldest first.

        Written because a gate for the test above passed while the lines
        came out backwards - keeping the right lines is not the same as
        keeping them in the right order.
        """
        lines = self._long_log(LogViewDialog.MAX_LINES + 10)
        lines[-2] = '[I] rsync: PENULTIMA'
        lines[-1] = '[E] rsync: ULTIMA'
        self._use(lines)
        painted = [line for line in self._text().split('\n') if line]
        self.assertEqual(
            painted[-2:], ['[I] rsync: PENULTIMA', '[E] rsync: ULTIMA'],
            'the log is painted out of order, so the last thing that '
            'happened is not the last thing shown')

    def test_the_cap_is_said_out_loud(self):
        count = LogViewDialog.MAX_LINES + 10
        self._use(self._long_log(count))
        first = self._text().split('\n')[0]
        self.assertIn(str(count), first,
                      'nothing tells the user how long the log really '
                      'is, so the view looks complete when it is not')
        self.assertIn(str(LogViewDialog.MAX_LINES), first,
                      'the notice does not say how much is shown')

    def test_a_short_log_says_nothing_about_limits(self):
        """The sane case must still read the way it did before.

        A notice that appears every time stops meaning anything.
        """
        self._use(['[I] copia iniciada', '[E] fallo de rsync'])
        text = self._text()
        self.assertTrue(
            text.startswith('[I] copia iniciada'),
            'a log that fits is being prefixed with a limit notice: %r'
            % text[:60])
        self.assertIn('[E] fallo de rsync', text,
                      'the short log lost a line')

    # -- the filters -----------------------------------------------

    def test_a_filter_answers_about_the_whole_log(self):
        """Errors buried before the cap window must still be found.

        Filtering while painting an already-truncated view would quietly
        change what «Errores» means, which is worse than no cap at all.
        """
        lines = self._long_log(LogViewDialog.MAX_LINES + 50)
        lines[0] = '[E] rsync: EL PRIMER FALLO'
        lines[1] = '[E] rsync: EL SEGUNDO FALLO'
        self._use(lines)
        self._press('E')
        text = self._text()
        self.assertIn('EL PRIMER FALLO', text,
                      'an error older than the cap window is invisible '
                      'even with the error filter pressed')
        self.assertIn('EL SEGUNDO FALLO', text)
        self.assertNotIn(
            'enviando', text,
            'the error filter is showing info lines')


class WorkerGeneratorTests(unittest.TestCase):
    """No generator function may be handed to Worker (#366).

    This is the shape of the bug rather than the instance of it. A
    generator function does nothing when called: the worker thread gets
    a generator object back, returns at once, and the work lands in the
    callback, which runs on the main loop. The thread is then pure
    decoration and the freeze it was added to prevent happens anyway.

    Measured when this was written: five generator functions in the tree
    (_rsync_over_ssh, engine_message, flatten, mounted, snapshot_log),
    exactly one of them handed to a Worker, which is the one this commit
    fixes. The check exists so the next one is caught by the suite
    rather than by someone wondering why the window went quiet.
    """

    SOURCES = sorted((Path(__file__).resolve().parents[1]
                      / 'bitgnome').glob('*.py'))

    @staticmethod
    def _is_generator(node):
        for child in ast.walk(node):
            if isinstance(child, (ast.Yield, ast.YieldFrom)):
                return True
        return False

    def _generator_names(self):
        names = set()
        for path in self.SOURCES:
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    # A nested def with a yield does not make the outer
                    # function a generator, so look at this body only.
                    body = ast.Module(body=node.body, type_ignores=[])
                    for inner in ast.walk(body):
                        if isinstance(inner, (ast.FunctionDef, ast.Lambda,
                                              ast.AsyncFunctionDef)):
                            inner.body = []
                    if self._is_generator(body):
                        names.add(node.name)
        return names

    def _workers(self):
        """(file, line, name) for every Worker(name, ...) in the tree."""
        out = []
        for path in self.SOURCES:
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                func = node.func
                called = getattr(func, 'attr', getattr(func, 'id', None))
                if called != 'Worker':
                    continue
                first = node.args[0]
                name = getattr(first, 'attr', getattr(first, 'id', None))
                out.append((path.name, node.lineno, name))
        return out

    def test_the_scan_finds_the_workers_at_all(self):
        workers = self._workers()
        self.assertGreater(
            len(workers), 15,
            'the scan found almost no Worker calls, so the test below '
            'is reporting a clean tree without having looked')
        self.assertIn('snapshot_log', self._generator_names(),
                      'a known generator is missing from the scan')

    def test_no_worker_is_handed_a_generator_function(self):
        generators = self._generator_names()
        offenders = ['bitgnome/%s:%d Worker(%s)' % entry
                     for entry in self._workers()
                     if entry[2] in generators]
        self.assertEqual(
            offenders, [],
            'these hand a generator function to a worker thread, so the '
            'thread returns without doing anything and the work happens '
            'on the main loop instead: %s' % ', '.join(offenders))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('LOG_VIEW_CAP_TESTS_PASSED')
    else:
        raise SystemExit(1)
