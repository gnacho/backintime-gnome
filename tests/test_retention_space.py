"""The engine prunes by free space and inodes, and the app has to say so.

Snapshots.freeSpace() applies four removal rules: older than X, smart
remove, remove until enough free space and remove until enough free inodes.
The core ships with min_free_space.enabled (1 GiB) and
min_free_inodes.enabled (2 %) on by default, verified on a clean config:

    removeOldSnapshots   (True, 10, <TimeUnit.YEAR: 80>)
    minFreeSpace         (True, 1, 20)
    minFreeInodesEnabled True
    smartRemove          (False, 2, 7, 4, 24)

The app never read those getters and retention.state() returned None as soon
as removeOldSnapshots() was off, so the window concluded there was no
retention at all while the engine deleted the oldest snapshots as soon as
the destination dropped below 1 GiB free or 2 % inodes.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw  # noqa: E402

from bitgnome import retention  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.dialogs import RetentionDialog  # noqa: E402

from helpers import isolated_home, widget_texts  # noqa: E402


class FakeSid:
    displayName = '2026-01-01 00:00:00'


class RetentionSpaceTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        self.cfg = self.backend.cfg

    def test_the_default_rules_are_reported(self):
        kinds = [rule['kind'] for rule in retention.space_rules(self.cfg)]
        self.assertIn('free_space', kinds)
        self.assertIn('free_inodes', kinds)

    def test_the_free_space_rule_names_its_threshold(self):
        rules = {r['kind']: r['text']
                 for r in retention.space_rules(self.cfg)}
        self.assertIn('1 GiB', rules['free_space'])
        self.assertIn('2 %', rules['free_inodes'])

    def test_smart_remove_is_reported_when_a_profile_has_it_on(self):
        self.cfg.smartRemove = lambda *_a, **_k: (True, 2, 7, 4, 24)
        kinds = [rule['kind'] for rule in retention.space_rules(self.cfg)]
        self.assertIn('smart_remove', kinds)

    def test_a_disabled_age_rule_no_longer_means_no_retention(self):
        self.cfg.removeOldSnapshots = lambda *_a, **_k: (False, 10, None)
        result = retention.audit(self.cfg, [FakeSid()])
        self.assertIsNotNone(
            result, 'the app claimed the engine removes nothing')
        self.assertTrue(result['age_disabled'])
        self.assertTrue(result['space_rules'])

    def test_a_profile_with_nothing_doomed_still_reports_the_rules(self):
        result = retention.audit(self.cfg, [FakeSid()])
        self.assertIsNotNone(result)
        self.assertEqual(result['doomed'], [])
        self.assertTrue(result['space_rules'])

    def test_the_dialog_lists_the_rules_and_scopes_the_report(self):
        parent = Adw.Window()
        self.addCleanup(parent.destroy)
        result = retention.audit(self.cfg, [FakeSid()])
        dialog = RetentionDialog(parent, result)
        self.addCleanup(dialog.destroy)
        texts = ' '.join(widget_texts(dialog)).lower()
        self.assertIn('1 gib', texts)
        self.assertIn('inodos', texts)
        self.assertIn('solo analiza la regla de antigüedad', texts)

    def test_no_rules_at_all_still_answers_nothing(self):
        self.cfg.removeOldSnapshots = lambda *_a, **_k: (False, 10, None)
        self.cfg.minFreeSpace = lambda *_a, **_k: (False, 1, 20)
        self.cfg.minFreeInodesEnabled = lambda *_a, **_k: False
        self.cfg.smartRemove = lambda *_a, **_k: (False, 2, 7, 4, 24)
        self.assertIsNone(retention.audit(self.cfg, [FakeSid()]))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('RETENTION_SPACE_TESTS_PASSED')
    else:
        raise SystemExit(1)
