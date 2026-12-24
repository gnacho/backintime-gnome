"""#535: a copy with no folders selected failed without a reason.

Measured with the real engine: it logs ``Not configured``, leaves no
message, and the user read «La copia falló» and nothing else.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bitgnome import backend as _backend  # noqa: E402
from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home  # noqa: E402


class CopyingNothingTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(isolated_home(self).name)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.folder = self.home / 'Documentos'
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / 'a.txt').write_text('a')
        self.backend.cfg.setSnapshotsMode('local')
        self.backend.set_destination_path(
            tempfile.mkdtemp(dir=str(self.home)))

    def copy(self, include):
        self.backend.cfg.setInclude(include)
        ui.save(self.backend.cfg)
        return self.backend.take_snapshot()

    def test_an_empty_list_says_what_is_missing(self):
        self.assertIn('Añade al menos una carpeta', self.copy([]) or '')

    def test_a_folder_is_still_copied(self):
        self.assertIsNone(self.copy([(str(self.folder), 0)]))
        self.assertEqual(len(self.backend.list_snapshots()), 1)

    def failing(self, message):
        """The engine fails and leaves ``message`` behind."""
        engine = _backend.snapshots.Snapshots
        for name, value in (('backup', True),
                            ('takeSnapshotMessage', message)):
            patch = mock.patch.object(engine, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_an_unreadable_list_is_not_called_empty(self):
        self.failing(None)

        def boom(*_args, **_kwargs):
            raise ValueError('x')

        self.backend.cfg.include = boom
        self.assertEqual(self.backend.take_snapshot(), 'La copia falló')

    def test_another_silent_failure_is_not_blamed_on_the_list(self):
        self.failing(None)
        self.assertEqual(self.copy([(str(self.folder), 0)]),
                         'La copia falló')

    def test_what_the_engine_says_comes_first(self):
        self.failing((1, 'Conecta el disco'))
        said = self.copy([])
        self.assertIn('Conecta el disco', said)
        self.assertNotIn('Añade al menos', said)


if __name__ == '__main__':
    unittest.main(verbosity=2)
