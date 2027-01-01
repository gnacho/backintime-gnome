"""The log offered after a restore is the restore's own (#448).

A restore that brought nothing back answered

    No se ha restaurado nada: los archivos no están en su sitio  ·  Ver registro

and «Ver registro» opened LogViewDialog, titled «Registro de instantáneas»,
which reads Backend.snapshot_log(). The engine does not write restores
there - it logs them through logger.info()/logger.warning(), to stderr and
syslog - so a user looking for the reason read the log of the last *backup*.

Measured: real backup, then a restore into a folder with mode 555, engine
2.0.0-rc2.

    restore() result                     missing=1  checked=1
    snapshot log before / after          29 / 29 lines
    lines mentioning the restore         0
    rsync lines the app received live    13

Among those 13:

    rsync error: some files/attrs were not transferred (see previous
    errors) (code 23) at main.c

The app held the diagnosis, showed it in the progress dialog, closed the
dialog and dropped it - and report() dropped it twice over, because the
filter that keeps the rsync *command line* out of the progress stage
starts with the same word as the rsync *error*.

Pinned as the distinction between two logs, not as wording: whatever the
action ends up being called, it has to open something that talks about the
operation that just failed.
"""
import itertools
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import backend as backend_module       # noqa: E402
from bitgnome import window as window_module         # noqa: E402
from bitgnome.backend import Backend                 # noqa: E402
from bitgnome.dialogs import LogViewDialog           # noqa: E402
from bitgnome.window import MainWindow               # noqa: E402

from helpers import TestApp, isolated_home, pump_until  # noqa: E402

# What the engine sends through the callback, measured on a restore into a
# read-only folder: the command line first, the diagnosis near the end.
RSYNC_LINES = [
    'rsync --recursive --times --devices --specials --hard-links '
    '--human-readable -s --links --perms --executability --group --owner '
    '--super --numeric-ids --info=progress2 --no-inc-recursive',
    'building file list ... done',
    'importante.txt',
    '             35B 100%       0B/s    0:00:00 (xfr#1, to-chk=0/1)',
    'sent 159 bytes  received 35 bytes  388,00 bytes/sec',
    'rsync error: some files/attrs were not transferred (see previous '
    'errors) (code 23) at main.c',
    'Restaurar permisos: Finalizado',
]

DIAGNOSIS = 'code 23'
SNAPSHOT_LINE = '[I] esto es el registro de la copia, no el de la restauración'


class FakeSid:
    """A snapshot id the way the core hands it over.

    _restore_misses() asks it for pathBackup() and compares the requested
    paths against what is inside, so a plain string answers nothing and
    `checked` would be 0 - a premise that measures nothing.
    """

    def __init__(self, root):
        self.root = str(root)

    def pathBackup(self):           # noqa: N802  - the core's spelling
        return self.root

    def __str__(self):
        return '20260101-000000-000'


class FakeSnapshots:
    """The core, reporting the lines of a restore that fails."""

    lines = RSYNC_LINES

    def __init__(self, cfg):
        # The core's plugin manager reads .config off whatever Snapshots
        # instance it is handed while mounting.
        self.config = cfg

    def restore(self, *args, **kwargs):
        callback = kwargs.get('callback')
        for line in self.lines:
            if callback is not None:
                callback(line)


class RestoreLogTestCase(unittest.TestCase):
    """A restore driven through the backend, with the core doubled."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        self.patch = mock.patch.object(backend_module.snapshots, 'Snapshots',
                                       FakeSnapshots)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def restore(self, lines=None):
        """Run one restore of a file that is in the snapshot and nowhere else.

        That is the shape of the measured failure: rsync had something to
        copy and the file is not at its destination afterwards.
        """
        wanted = Path(self.home.name) / 'origen' / 'importante.txt'
        inside = Path(self.home.name) / 'snapshot' / str(wanted).lstrip('/')
        inside.parent.mkdir(parents=True, exist_ok=True)
        inside.write_text('el contenido que hay que recuperar\n')
        self.assertFalse(wanted.exists(),
                         'premise: the file is not at its destination')
        with mock.patch.object(FakeSnapshots, 'lines',
                               RSYNC_LINES if lines is None else lines):
            return self.backend.restore(
                FakeSid(Path(self.home.name) / 'snapshot'), str(wanted))

    def log_text(self):
        return '\n'.join(str(line) for line in
                         (self.backend.restore_log() or []))


class ThePremiseTests(RestoreLogTestCase):
    """What has to be true for the rest of this to mean anything."""

    def test_the_restore_reports_a_failure(self):
        missing, checked = self.restore()
        self.assertEqual(1, checked, 'premise: one path was checkable')
        self.assertEqual(1, len(missing),
                         'premise: the file did not come back')

    def test_the_core_carries_the_diagnosis(self):
        self.assertTrue(
            any(DIAGNOSIS in line for line in RSYNC_LINES),
            'premise: the measured lines contain rsyncs own verdict')

    def test_the_snapshot_log_is_a_different_thing(self):
        # Not a tautology: it is the log that used to be offered, and the
        # point is that a restore leaves no trace in it.
        self.backend.snapshot_log = lambda: iter([SNAPSHOT_LINE])
        self.restore()
        self.assertNotIn(DIAGNOSIS, '\n'.join(self.backend.snapshot_log()),
                         'premise: the restore is absent from the copy log')


class TheRestoreLogTests(RestoreLogTestCase):
    """What the app keeps of a restore it has just run."""

    def test_the_diagnosis_is_kept(self):
        self.restore()
        self.assertIn(
            DIAGNOSIS, self.log_text(),
            'the only line that says why nothing came back was dropped')

    def test_it_is_empty_before_any_restore(self):
        self.assertEqual('', self.log_text(),
                         'control: nothing to show before a restore runs')

    def test_a_second_restore_does_not_inherit_the_first(self):
        self.restore()
        self.restore(lines=['building file list ... done', 'todo bien'])
        self.assertNotIn(
            DIAGNOSIS, self.log_text(),
            'the log of the previous restore was shown for this one')

    def test_a_huge_restore_does_not_grow_without_bound(self):
        # The cap is lowered rather than the line count raised: sizing the
        # fixture off the constant made this test disappear along with the
        # limit when the constant was mutated, instead of catching it.
        count = 200
        with mock.patch.object(Backend, 'RESTORE_LOG_LINES', 50):
            self.restore(lines=['fichero-%d.txt' % n for n in range(count)])
            lines = list(self.backend.restore_log() or [])
        self.assertEqual(50, len(lines), 'the log was not capped at all')
        self.assertIn('fichero-%d.txt' % (count - 1), lines,
                      'a restore goes wrong at the end: keep the end')

    def test_the_cap_is_a_number_that_caps_something(self):
        # rsync writes about a line per file, so this is held in memory
        # while the application runs. A limit of a billion is no limit.
        self.assertGreaterEqual(Backend.RESTORE_LOG_LINES, 100)
        self.assertLessEqual(Backend.RESTORE_LOG_LINES, 100000,
                             'a restore of a home directory would be kept '
                             'in memory in full')

    def test_the_rsync_error_counts_as_an_error(self):
        # The «Errores» chip of the viewer asks _level() about each line,
        # and the engine writes its verdict in lower case with no [E].
        self.assertEqual('E', LogViewDialog._level(
            'rsync error: some files/attrs were not transferred (code 23)'),
            'the one line that matters would be hidden by the Errores chip')

    def test_ordinary_lines_are_not_errors(self):
        self.assertNotEqual('E', LogViewDialog._level('importante.txt'),
                            'control: a file name is not an error')


class TheViewerTests(unittest.TestCase):
    """The dialog has to be able to show a log that is not the copy's."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()

    def open(self, source=None, title=None):
        dialog = LogViewDialog(None, self.app.backend, source=source,
                               title=title)
        self.addCleanup(dialog.destroy)
        self.assertTrue(pump_until(lambda: self.text(dialog).strip()
                                   not in ('', 'cargando…'), limit=30),
                        'the log never loaded')
        return dialog

    @staticmethod
    def text(dialog):
        buffer = dialog.view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(),
                               buffer.get_end_iter(), False)

    def test_it_shows_the_source_it_is_given(self):
        seen = []

        def source():
            seen.append(threading.get_ident())
            yield from RSYNC_LINES

        dialog = self.open(source=source)
        self.assertIn(DIAGNOSIS, self.text(dialog))
        self.assertTrue(seen, 'the source was never read')

    def test_the_given_source_is_read_off_the_main_loop(self):
        # Same reason as #366: a restore of a home directory is as long as
        # a backup of one, and this dialog opens when it went wrong.
        seen = []

        def source():
            seen.append(threading.get_ident())
            yield from RSYNC_LINES

        self.open(source=source)
        self.assertNotIn(threading.get_ident(), seen,
                         'the log was read on the GTK loop')

    def test_without_a_source_it_is_still_the_snapshot_log(self):
        self.app.backend.snapshot_log = lambda: iter([SNAPSHOT_LINE])
        dialog = self.open()
        self.assertIn('registro de la copia', self.text(dialog),
                      'control: every other caller keeps what it had')

    def test_it_can_be_titled_after_the_operation(self):
        dialog = self.open(source=lambda: iter(RSYNC_LINES),
                           title='Registro de la restauración')
        self.assertIn('restaur', dialog.get_title().lower(),
                      'the window said «instantáneas» over a restore log')


class TheWindowTests(unittest.TestCase):
    """What the action of the toast opens, driven through the window."""

    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id='net.local.BitgnomeRestoreLog%d' % next(self._ids),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)
        self.toasts = []
        self.window.toast = lambda *args, **kw: self.toasts.append(args)
        self.opened = []

        def show_log(*args, **kwargs):
            self.opened.append('snapshots')

        def show_restore_log(*args, **kwargs):
            self.opened.append('restore')

        self.window.show_log = show_log
        self.window.show_restore_log = show_restore_log
        self.captured = {}

        class CapturingWorker:
            def __init__(worker, fn, done):   # noqa: N805
                self.captured['fn'] = fn
                self.captured['done'] = done

        self.patch = mock.patch.object(window_module, 'Worker',
                                       CapturingWorker)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def finish(self, result):
        """Run a restore to its end and press the action it offers."""
        self.window._on_restore_confirmed(
            '20260101-000000-000', '/etc/hosts', '', False, True, False)
        done = self.captured.get('done')
        self.assertIsNotNone(done, 'the restore worker was never started')
        self.toasts.clear()
        done(result, None)
        self.assertTrue(self.toasts, 'the restore said nothing at the end')
        action = self.toasts[-1]
        self.assertGreaterEqual(len(action), 3,
                                'the toast offered no action at all')
        action[2]()
        return action

    def test_nothing_restored_opens_the_restore_log(self):
        self.finish((['/etc/hosts'], 1))
        self.assertEqual(['restore'], self.opened,
                         'it opened the log of the last backup instead')

    def test_restored_halfway_opens_the_restore_log(self):
        self.finish((['/etc/hosts'], 2))
        self.assertEqual(['restore'], self.opened,
                         'it opened the log of the last backup instead')

    def test_a_clean_restore_also_answers_about_the_restore(self):
        self.finish(([], 1))
        self.assertEqual(['restore'], self.opened,
                         'the log of a restore that worked is still the '
                         'restores own')


if __name__ == '__main__':
    unittest.main(verbosity=2)
