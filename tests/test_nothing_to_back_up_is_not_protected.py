"""#533: a profile with nothing to copy still read «Todo protegido».

Measured on the front page with one snapshot and an empty include list::

    0 carpetas vigiladas · 1 punto en el tiempo
    titulo='Todo protegido' anillo='ok'

while the real engine, given that same empty list and a valid destination,
answered ``WARNING Not configured`` with exit code 1 and made no snapshot.
"""
import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home, pump  # noqa: E402


class FakeSid:
    def __init__(self, name):
        self.name = name
        self.displayName = name
        self.failed = False

    def path(self, *_args, **_kwargs):
        return '/destino/%s/backup' % self.name


class NothingToCopyTests(unittest.TestCase):
    _ids = itertools.count()
    TITLE = 'No hay nada que copiar'

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeNothing%d' % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        cfg = self.app.backend.cfg
        cfg.setSnapshotsMode('local')
        self.folder = Path(self.home.name) / 'Documentos'
        self.folder.mkdir(parents=True, exist_ok=True)
        cfg.setInclude([])
        ui.save(cfg)

        from bitgnome.window import MainWindow
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        pump(20)
        self.win.backend.destination_problem = None
        self.snapshots(1)

    def snapshots(self, count):
        self.win.chrono = [FakeSid('2026122%d-000000' % n)
                           for n in range(count)]
        self.win.sids = list(self.win.chrono)

    def title(self):
        self.win._update_hero()
        return self.win.hero_title.get_text()

    def test_an_empty_list_is_not_protected(self):
        self.assertEqual(self.title(), self.TITLE)
        self.assertEqual(self.win.ring_state, 'warn')

    def test_it_says_what_to_do(self):
        self.title()
        self.assertIn('Preferencias', self.win.hero_sub.get_text())

    def test_it_replaces_the_advice_to_make_a_first_copy(self):
        self.snapshots(0)
        self.assertEqual(self.title(), self.TITLE)

    def test_one_folder_takes_the_warning_away(self):
        self.win.cfg.setInclude([(str(self.folder), 0)])
        self.assertEqual(self.title(), 'Todo protegido')
        self.assertEqual(self.win.ring_state, 'ok')

    def test_an_unreadable_list_is_not_an_empty_one(self):
        def boom(*_args, **_kwargs):
            raise ValueError('x')

        self.win.cfg.include = boom
        self.addCleanup(lambda: self.win.cfg.__dict__.pop('include', None))
        self.assertNotEqual(self.title(), self.TITLE)

    def test_an_unreachable_destination_comes_first(self):
        self.win.backend.destination_problem = 'x'
        self.assertEqual(self.title(), 'No se puede leer el destino')


if __name__ == '__main__':
    unittest.main(verbosity=2)
