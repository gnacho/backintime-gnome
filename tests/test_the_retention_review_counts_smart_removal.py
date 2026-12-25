"""#486: files were called safe in snapshots smart removal was deleting.

Measured with the engine: the review said one snapshot goes and no file is
lost. The engine removed 32 of 43 and one file was gone from all of them.
"""
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome import retention  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.dialogs import RetentionDialog  # noqa: E402

from helpers import isolated_home, widget_texts  # noqa: E402


class SmartRemovalTests(unittest.TestCase):
    def setUp(self):
        home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = cfg = self.backend.cfg
        dest = Path(home.name) / 'dest'
        dest.mkdir()
        cfg.setSnapshotsMode('local')
        self.backend.set_destination_path(str(dest))
        cfg.setInclude([(home.name, 0)])
        # The free space rules depend on this disk, and are not under test.
        cfg.minFreeSpaceEnabled = lambda *_a, **_k: False
        cfg.minFreeInodesEnabled = lambda *_a, **_k: False
        cfg.setRemoveOldSnapshots(True, 2, 80)
        cfg.setSmartRemove(True, 2, 7, 4, 24)
        cfg.save()
        self.full = Path(cfg.snapshotsFullPath())
        self.full.mkdir(parents=True, exist_ok=True)
        self.now = datetime.datetime.now()
        year = self.now.year - 1
        for days in range(40):
            self.snap(self.now - datetime.timedelta(days=days))
        self.snap(self.now - datetime.timedelta(days=1200), 'unico')
        self.snap(datetime.datetime(year, 6, 10, 12), 'unico')
        self.snap(datetime.datetime(year, 6, 20, 12))

    def snap(self, when, *extra):
        root = self.full / (when.strftime('%Y%m%d-%H%M%S') + '-123')
        (root / 'backup').mkdir(parents=True)
        (root / 'info').write_text('')
        for name in ('siempre',) + extra:
            (root / 'backup' / name).write_text('x')

    def on_disk(self):
        return [p for p in self.full.iterdir()
                if p.is_dir() and not p.is_symlink() and p.name[0] == '2']

    def audit(self, engine=None):
        return retention.audit(self.cfg, self.backend.list_snapshots(),
                               engine=engine or self.backend._snapshots_obj)

    def says(self, result):
        dialog = RetentionDialog(None, result)
        self.addCleanup(dialog.destroy)
        return '\n'.join(widget_texts(dialog))

    def test_the_review_matches_what_the_engine_deletes(self):
        before = len(self.on_disk())
        result = self.audit()
        self.assertEqual(len(self.on_disk()), before, 'the review deleted')
        self.backend._snapshots_obj().freeSpace(self.now)
        left = self.on_disk()
        self.assertGreater(result['smart'], 0, 'premise')
        self.assertEqual(len(result['doomed']) + result['smart'],
                         before - len(left))
        self.assertFalse(
            any((p / 'backup' / 'unico').exists() for p in left),
            'premise: the engine deletes every copy of this file')
        self.assertEqual(result['lost'], ['unico'])

    def test_a_snapshot_both_rules_delete_counts_once(self):
        # Two in the same old year: smart removal wants the older one too.
        old = self.now.year - 4
        self.snap(datetime.datetime(old, 3, 1))
        self.snap(datetime.datetime(old, 9, 1))
        both = self.backend._snapshots_obj().smartRemoveList(
            None, *self.cfg.smartRemove()[1:])
        self.assertIn('%d0301' % old, ' '.join(map(str, both)), 'premise')
        before = len(self.on_disk())
        result = self.audit()
        self.backend._snapshots_obj().freeSpace(self.now)
        self.assertEqual(len(result['doomed']) + result['smart'],
                         before - len(self.on_disk()))

    def test_the_dialog_gives_the_number(self):
        result = self.audit()
        self.assertIn('eliminaría %d más' % result['smart'],
                      self.says(result))

    def test_the_window_asks_the_engine_both_ways_in(self):
        from types import SimpleNamespace

        from bitgnome import window
        ran = []
        original = window.Worker
        self.addCleanup(setattr, window, 'Worker', original)
        window.Worker = lambda work, _done: ran.append(work())
        win = SimpleNamespace(
            sids=self.backend.list_snapshots(), cfg=self.cfg,
            backend=self.backend, _retention_last=0, _retention_token=0,
            _retention_result=None)
        window.MainWindow._schedule_retention(win)
        window.MainWindow.review_retention(win)
        self.assertEqual([r['lost'] for r in ran], [['unico'], ['unico']])

    def test_an_age_rule_that_does_not_apply_promises_only_that(self):
        """#546: «No se borrará ninguna instantánea», and 31 of 43 went."""
        from types import SimpleNamespace

        from bitgnome.window import MainWindow
        self.cfg.setRemoveOldSnapshots(True, 6, 40)      # months
        result = self.audit()
        self.assertTrue(result['engine_inert'], 'premise')
        self.assertGreater(result['smart'], 0, 'premise')
        toasts = []
        MainWindow._announce_retention(
            SimpleNamespace(toast=lambda text, *_a: toasts.append(text),
                            _show_retention=None), result)
        for unsupported in (True, False):
            said = self.says(dict(result, unsupported_unit=unsupported))
            with self.subTest(unsupported=unsupported):
                self.assertIn('antigüedad no se borrará nada', said)
                self.assertIn('eliminaría %d más' % result['smart'], said)
                for promise in ('ninguna instantánea', 'en riesgo'):
                    self.assertNotIn(promise, said)
        self.assertIn('por antigüedad no se borra nada', toasts[0])
        self.assertNotIn('instantáneas', toasts[0])

    def test_with_the_rule_off_there_is_no_number(self):
        self.cfg.setSmartRemove(False, 2, 7, 4, 24)
        result = self.audit()
        self.assertEqual(result['smart'], 0)
        self.assertEqual(result['lost'], [])
        self.assertNotIn('eliminaría', self.says(result))

    def test_nothing_is_called_safe_when_the_engine_does_not_answer(self):
        def broken():
            raise OSError('gone')
        result = self.audit(broken)
        self.assertIsNone(result['smart'])
        self.assertFalse(result['complete'])
        said = self.says(result)
        self.assertNotIn('Todos los archivos', said)
        self.assertNotIn('eliminaría', said)


if __name__ == '__main__':
    unittest.main(verbosity=2)
