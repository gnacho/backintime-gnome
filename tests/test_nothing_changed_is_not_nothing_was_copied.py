"""#536: a copy that saved nothing was announced as if all were up to date.

Measured with the real window and engine, one folder in the profile::

    enlace     copias=0   Nada que copiar: no ha cambiado nada desde la ...
    ausente    copias=0   Nada que copiar: no ha cambiado nada desde la ...

A link whose contents are not followed, and a folder that is gone, both end
without an error and without a snapshot, just like a copy with no changes.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import window as window_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402

PROBLEM = 'No se pudo leer el destino: Transport endpoint is not connected'


class FakeSid:
    """A snapshot id: a name, a path, and nothing that lies about either."""

    failed = False

    def __init__(self, name):
        self.name = name

    def path(self, *_args, **_kwargs):
        return '/destino/backintime/' + self.name

    def displayName(self):          # noqa: N802  - the core's spelling
        return self.name

    def __str__(self):
        return self.name


def copies(count):
    """``count`` snapshots, newest first, the way the core returns them."""
    return [FakeSid('202612%02d-120000-000' % (29 - n)) for n in range(count)]


class EndOfCopyTestCase(unittest.TestCase):
    """A copy driven through the window up to what it tells the user."""

    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.workers = []
        test = self

        class CapturedWorker:
            def __init__(self, work, done=None, *args, **kwargs):
                test.workers.append((work, done))

            def start(self):
                return None

        self.original_worker = window_module.Worker
        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore)

        EndOfCopyTestCase.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeNothingCopied%d'
                            % EndOfCopyTestCase.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)

        self.said = []
        self.win.toast = lambda text, *a, **k: self.said.append(text)

    def _restore(self):
        window_module.Worker = self.original_worker

    def finish(self, on_screen, after, problem=None):
        """Finish a copy and return what the user was told.

        ``problem`` is what list_snapshots() leaves behind when the
        destination will not answer: it sets destination_problem and
        returns [], without raising, which is the whole point.
        """
        self.win.sids = list(on_screen)
        self.win.chrono = list(reversed(self.win.sids))
        self.app.backend.list_snapshots = lambda *a, **kw: list(after)
        self.app.backend.destination_problem = problem

        self.said.clear()
        self.workers.clear()
        self.win.take_snapshot()
        self.assertTrue(self.workers, 'the copy never started')
        _work, done = self.workers[0]

        self.workers.clear()
        done(None, None)            # the engine reported no error
        self.assertTrue(self.workers,
                        'the result was never read off the main thread')
        work_after, after_done = self.workers[0]
        result = work_after()
        self.assertIsNone(result[2],
                          'premise: no exception, so discard_error is None '
                          'and the failure does not take the branch above')
        after_done(result, None)
        return ' | '.join(self.said)


class NothingWasCopiedTests(EndOfCopyTestCase):
    SAME = 'no ha cambiado nada'

    def setUp(self):
        super().setUp()
        self.root = Path(self.home.name)
        self.real = self.root / 'Documentos'
        self.real.mkdir(parents=True, exist_ok=True)
        self.link = self.root / 'Enlace'
        self.link.symlink_to(self.real)
        self.gone = self.root / 'Renombrada'

    def told(self, *paths, **kwargs):
        self.win.cfg.setInclude([(str(path), 0) for path in paths])
        return self.finish([], [], **kwargs)

    def test_a_link_is_named_instead_of_nothing_changed(self):
        said = self.told(self.link)
        self.assertNotIn(self.SAME, said)
        self.assertIn('enlaces no se copia: Enlace', said)

    def test_a_folder_that_is_gone_is_named(self):
        said = self.told(self.gone)
        self.assertNotIn(self.SAME, said)
        self.assertIn('No se encontró en el disco: Renombrada', said)

    def test_a_missing_folder_comes_before_a_link(self):
        self.assertIn('Renombrada', self.told(self.link, self.gone))

    def test_a_link_that_is_followed_is_not_blamed(self):
        self.win.cfg.setCopyLinks(True)
        self.assertIn(self.SAME, self.told(self.link))

    def test_a_copy_with_no_changes_keeps_its_sentence(self):
        self.assertIn(self.SAME, self.told(self.real))

    def test_an_unreadable_list_blames_nobody(self):
        def boom(*_args, **_kwargs):
            raise ValueError('x')

        self.win.backend.cfg.include = boom
        self.assertIn(self.SAME, self.finish([], []))

    def test_a_long_list_is_cut(self):
        said = self.told(*[self.root / ('No%d' % n) for n in range(4)])
        self.assertIn('No0 · No1 y 2 más', said)

    def test_an_unreadable_destination_still_comes_first(self):
        self.assertIn('Transport', self.told(self.link, problem=PROBLEM))

    def test_a_copy_that_was_made_is_still_announced(self):
        self.win.cfg.setInclude([(str(self.real), 0), (str(self.link), 0)])
        self.assertIn('Punto en el tiempo creado',
                      self.finish([], copies(1)))


if __name__ == '__main__':
    unittest.main(verbosity=2)
