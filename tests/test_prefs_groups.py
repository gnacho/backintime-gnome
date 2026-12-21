"""Advanced preferences must not show headings with nothing under them.

The 2.0 core dropped fullRsync entirely: `grep -rn fullRsync` over
/usr/share/backintime/common finds nothing. _maybe_switch() correctly
dropped both rows of the "rsync" group, and the group was added anyway, so
the advanced page showed a bare heading. That reads as a broken dialog, not
as an option this core does not have.

The free_space() half: it imported diskusage.get_free_space and never used
it. The value comes from os.statvfs, which needs nothing from the core, so
the only effect of the import was turning an ImportError into a silent
(None, None).
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, isolated_home, widget_texts  # noqa: E402


class PrefsGroupTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)

    def test_the_core_really_has_no_full_rsync(self):
        # The premise of the empty group, checked rather than assumed.
        cfg = self.app.backend.cfg
        self.assertFalse(callable(getattr(cfg, 'fullRsync', None)),
                         'the core grew fullRsync back: review the group')

    def test_no_heading_is_shown_with_no_rows_under_it(self):
        texts = widget_texts(self.window)
        self.assertNotIn('rsync', texts,
                         'the advanced page shows an empty "rsync" heading')

    def test_the_groups_that_do_have_rows_are_still_there(self):
        texts = widget_texts(self.window)
        self.assertIn('SSH', texts, 'a group with rows went missing')


class FreeSpaceTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')

    def test_free_space_reports_a_readable_destination(self):
        path = os.path.join(self.home.name, 'destino')
        os.makedirs(path, exist_ok=True)
        self.backend.set_destination_path(path)
        free, total = self.backend.free_space()
        self.assertIsNotNone(free)
        self.assertGreater(total, 0)

    def test_free_space_does_not_depend_on_the_diskusage_module(self):
        # The import was dead code: hide the module and the answer must not
        # change. Before the fix this returned (None, None).
        path = os.path.join(self.home.name, 'destino2')
        os.makedirs(path, exist_ok=True)
        self.backend.set_destination_path(path)
        hidden = sys.modules.pop('diskusage', None)
        sys.modules['diskusage'] = None   # forces ImportError on import
        try:
            free, _total = self.backend.free_space()
        finally:
            if hidden is not None:
                sys.modules['diskusage'] = hidden
            else:
                sys.modules.pop('diskusage', None)
        self.assertIsNotNone(
            free, 'free_space() still depends on an import it never used')

    def test_an_unreadable_destination_answers_nothing(self):
        self.backend.set_destination_path(
            os.path.join(self.home.name, 'no-existe'))
        self.assertEqual(self.backend.free_space(), (None, None))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PREFS_GROUP_TESTS_PASSED')
    else:
        raise SystemExit(1)
