"""#529: the front page called loose files folders.

Measured: a profile with three files and no folder read «3 carpetas
vigiladas».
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


class FilesAreNotFoldersTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeFiles%d' % next(self._ids)),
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

    def says(self, folders, files):
        self.win.cfg.setInclude(
            [('/x/d%d' % n, 0) for n in range(folders)]
            + [('/x/f%d' % n, 1) for n in range(files)])
        # The sources are not on disk: answer that question here, this is
        # about how they are counted.
        self.win._schedule_missing_includes = lambda *_a, **_k: None
        self.win._missing_includes = self.win._linked_includes = None
        self.win._update_hero()
        self.assertEqual(self.win.hero_title.get_text(), 'Todo protegido')
        return self.win.hero_sub.get_text()

    def test_only_folders(self):
        self.assertIn('\n1 carpeta vigilada ·', self.says(1, 0))
        self.assertIn('\n3 carpetas vigiladas ·', self.says(3, 0))

    def test_only_files(self):
        self.assertIn('\n1 archivo vigilado ·', self.says(0, 1))
        self.assertIn('\n3 archivos vigilados ·', self.says(0, 3))

    def test_both(self):
        self.assertIn('\n2 carpetas y 1 archivo vigilados ·', self.says(2, 1))
        self.assertIn('\n1 carpeta y 2 archivos vigilados ·', self.says(1, 2))


if __name__ == '__main__':
    unittest.main(verbosity=2)
