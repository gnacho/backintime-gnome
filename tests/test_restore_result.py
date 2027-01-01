"""A restore that wrote nothing used to report «Restaurado» (#361).

The engine does not report failure. snapshots.restore() calls
tools.Execute.run(), which *returns* rsync's exit code, as a bare
statement and drops the value, so Backend.restore() raised nothing and
the window reached its final `else`. Measured on a real snapshot and the
real window:

    toasts emitidos: ['Restaurado']
    sigue siendo carpeta: True
    el fichero volvio  : False

On a backup tool that is the one failure the user cannot recover from,
because they stop looking: the toast says the file is back, the window
is closed, and the snapshot it came from may be deleted later in good
faith.

rsync does say so - exit code 23, "cannot delete non-empty directory" -
and the information is discarded one frame below where it would be
useful, inside the core. Rather than parse someone else's log, this asks
the destination whether the files arrived.

These tests take real snapshots with the installed engine, because the
bug lives in what the engine does and does not report.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home  # noqa: E402


class RestoreResultTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.base = Path(tempfile.mkdtemp(prefix='bitgnome-restore-'))
        self.source = self.base / 'origen'
        self.source.mkdir()
        self.destination = self.base / 'destino'
        self.destination.mkdir()
        self.backend.cfg.setInclude([(str(self.source), 0)])
        self.backend.set_destination_path(str(self.destination))
        self.backend.cfg.save()

    def _snapshot(self, **files):
        """A real snapshot of real files, taken by the installed engine."""
        for name, text in files.items():
            (self.source / name).write_text(text)
        error = self.backend.take_snapshot()
        self.assertIsNone(error, 'the engine could not take the snapshot')
        sids = self.backend.list_snapshots()
        self.assertEqual(len(sids), 1)
        return sids[0]

    def test_a_restore_that_wrote_nothing_is_reported_as_such(self):
        """The defect: the original location now holds a directory.

        Which is what happens when a folder is recreated where a file
        used to be. rsync refuses to replace it and says so with exit
        code 23; the core drops that.
        """
        sid = self._snapshot(**{'importante.txt': 'lo que hay que recuperar\n'})
        target = self.source / 'importante.txt'
        target.unlink()
        target.mkdir()
        (target / 'dentro.txt').write_text('algo\n')

        missing, checked = self.backend.restore(sid, [str(target)])
        self.assertTrue(target.is_dir(), 'this test needs rsync to refuse')
        self.assertFalse(target.is_file())
        self.assertEqual(
            missing, [str(target)],
            'the restore wrote nothing and reported success, so the window '
            'says «Restaurado» over a file that never came back')
        self.assertEqual(checked, 1)

    def test_a_restore_that_worked_says_nothing_is_missing(self):
        """The other half: do not cry wolf on the ordinary case."""
        sid = self._snapshot(**{'informe.odt': 'contenido\n'})
        target = self.source / 'informe.odt'
        target.unlink()

        missing, checked = self.backend.restore(sid, [str(target)])
        self.assertTrue(target.is_file(), 'the restore itself broke')
        self.assertEqual(target.read_text(), 'contenido\n')
        self.assertEqual(missing, [],
                         'a restore that worked is reported as failed')
        self.assertEqual(checked, 1)

    def test_restoring_to_another_location_is_not_reported_as_missing(self):
        """The likeliest false positive, so it gets its own test.

        The engine decides the layout under restore_to. Measured on
        2.0.0-rc2 the file lands directly in the given root, with the
        folders above it dropped - not at the full original path - so a
        check that computed one path would call every working restore a
        failure.
        """
        sid = self._snapshot(**{'nomina.pdf': 'contenido\n'})
        elsewhere = self.base / 'otra-ubicacion'
        elsewhere.mkdir()

        missing, checked = self.backend.restore(
            sid, [str(self.source / 'nomina.pdf')], restore_to=str(elsewhere))
        arrived = list(elsewhere.rglob('nomina.pdf'))
        self.assertEqual(len(arrived), 1,
                         'the engine did not restore where expected')
        self.assertEqual(missing, [],
                         'a working restore to another location is reported '
                         'as a failure, which would make the warning noise')
        self.assertEqual(checked, 1)

    def test_restoring_into_a_file_is_reported(self):
        """restore_to pointing at a regular file: nothing can land there."""
        sid = self._snapshot(**{'factura.pdf': 'contenido\n'})
        blocker = self.base / 'no-soy-carpeta'
        blocker.write_text('soy un fichero\n')

        missing, _checked = self.backend.restore(
            sid, [str(self.source / 'factura.pdf')], restore_to=str(blocker))
        self.assertTrue(blocker.is_file(), 'the blocker was replaced')
        self.assertEqual(missing, [str(self.source / 'factura.pdf')],
                         'nothing was written and it reported success')

    def test_a_partial_restore_counts_what_came_back(self):
        """Some files back, some not: «Restaurado» is wrong, so is silence."""
        sid = self._snapshot(**{'uno.txt': 'primero\n', 'dos.txt': 'segundo\n'})
        good = self.source / 'uno.txt'
        blocked = self.source / 'dos.txt'
        good.unlink()
        blocked.unlink()
        blocked.mkdir()
        (blocked / 'dentro.txt').write_text('algo\n')

        missing, checked = self.backend.restore(
            sid, [str(good), str(blocked)])
        self.assertTrue(good.is_file(), 'the file that could come back did not')
        self.assertEqual(checked, 2)
        self.assertEqual(missing, [str(blocked)],
                         'a partial restore is reported as either total '
                         'success or total failure')

    def test_a_path_that_is_not_in_the_snapshot_is_not_reported(self):
        """Nothing was promised about it, so nothing is claimed."""
        sid = self._snapshot(**{'existente.txt': 'contenido\n'})
        absent = self.source / 'jamas-copiado.txt'

        missing, checked = self.backend.restore(sid, [str(absent)])
        self.assertEqual(checked, 0, 'it claimed to have checked something '
                                     'that is not in the snapshot')
        self.assertEqual(missing, [],
                         'a path the snapshot never held is reported as a '
                         'failed restore, which would fire on every stale '
                         'selection')

    def test_the_paths_may_arrive_as_a_single_string(self):
        """Both shapes reach restore(), and one of them used to iterate
        over the characters of the path."""
        sid = self._snapshot(**{'suelto.txt': 'contenido\n'})
        target = self.source / 'suelto.txt'
        target.unlink()
        missing, checked = self.backend.restore(sid, str(target))
        self.assertEqual((missing, checked), ([], 1))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RESTORE_RESULT_TESTS_PASSED')
    else:
        raise SystemExit(1)
