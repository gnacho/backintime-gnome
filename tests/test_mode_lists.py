"""The mode list and the combo model must not drift apart.

_MODES and _MODE_LABELS were module globals and _mode_index() appended to
them. The model of the combo row is built from the labels once, in
_general_page(), while the appends can happen later and in another window,
so in one session the model and the id list ended up with different
lengths, and _on_mode_changed() did `_MODES[row.get_selected()]` with no
guard: a plain IndexError inside a GAction handler, where nothing catches
it.

The drift is reproduced here rather than argued: a profile carrying a mode
the core does not offer (a 1.6.x encfs profile under a 2.0 core, or the
other way round) is exactly what made _mode_index() append.
"""
import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome import prefs as prefs_module  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, first_child, isolated_home  # noqa: E402

# A mode no core offers, so it has to be added to the list either way. It
# has to be a different one per test: with the old module globals the
# appends of one test were still there for the next, and a leak that leaks
# into the test too looks like agreement.
_STRANGE = itertools.count()


def strange():
    return 'local_weird_fs%d' % next(_STRANGE)


def find_widget(widget, predicate):
    """First widget in the tree matching ``predicate``.

    The combo row is reached through the widget tree, so the assertions
    run against the old code too instead of dying with AttributeError.
    """
    if predicate(widget):
        return widget
    child = first_child(widget)
    while child is not None:
        found = find_widget(child, predicate)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def the_mode_row(window):
    from gi.repository import Adw
    return find_widget(window, lambda w: isinstance(w, Adw.ComboRow)
                       and 'Modo' in (w.get_title() or ''))


class ModeListTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')

    def _window(self, mode=None):
        """A preferences window, optionally for a profile with ``mode``."""
        if mode is not None:
            self.app.backend.cfg.snapshotsMode = lambda *_a, **_k: mode
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    def test_the_model_and_the_id_list_agree(self):
        window = self._window()
        row = the_mode_row(window)
        self.assertIsNotNone(row, 'no mode row in the window')
        ids = getattr(window, '_modes', None) or prefs_module.__dict__.get(
            '_MODES')
        self.assertEqual(
            row.get_model().get_n_items(), len(ids),
            'the combo model and the mode id list have different lengths')

    def test_an_unknown_mode_is_added_to_the_model_as_well(self):
        mode = strange()
        window = self._window(mode)
        row = the_mode_row(window)
        ids = getattr(window, '_modes', None) or prefs_module.__dict__.get(
            '_MODES')
        self.assertIn(mode, ids, 'the unknown mode was dropped')
        self.assertEqual(
            row.get_model().get_n_items(), len(ids),
            'the unknown mode went into the list but not into the model')

    def test_the_unknown_mode_is_the_one_selected(self):
        mode = strange()
        window = self._window(mode)
        row = the_mode_row(window)
        ids = getattr(window, '_modes', None) or prefs_module.__dict__.get(
            '_MODES')
        self.assertEqual(ids[row.get_selected()], mode,
                         'the row shows a mode other than the profile one')

    def test_a_second_window_does_not_inherit_the_first_one(self):
        # The appends used to pile up in the module, so the second window
        # started with a longer list than its own model.
        first = self._window(strange())
        self.assertIsNotNone(the_mode_row(first))
        self.app.backend.cfg.snapshotsMode = lambda *_a, **_k: 'local'
        second = self._window()
        row = the_mode_row(second)
        ids = getattr(second, '_modes', None) or prefs_module.__dict__.get(
            '_MODES')
        self.assertEqual(
            row.get_model().get_n_items(), len(ids),
            'the second window inherited the appends of the first')

    def test_a_selection_out_of_range_is_not_an_indexerror(self):
        window = self._window()
        row = the_mode_row(window)
        saved = []
        window.cfg.setSnapshotsMode = lambda value: saved.append(value)
        # What Gtk.INVALID_LIST_POSITION looks like to the handler.
        row.get_selected = lambda: 4294967295
        window._on_mode_changed(row)      # must not raise
        self.assertEqual(saved, [], 'a bogus selection was saved as a mode')


class HelperTests(unittest.TestCase):
    def test_each_call_hands_back_its_own_lists(self):
        maker = getattr(prefs_module, 'mode_lists', None)
        if maker is None:
            raise AssertionError(
                'the mode lists are still module globals, so appending to '
                'them leaks across windows')
        mode = strange()
        first_ids, first_labels = maker()
        first_ids.append(mode)
        first_labels.append(mode)
        second_ids, second_labels = maker()
        self.assertNotIn(mode, second_ids)
        self.assertNotIn(mode, second_labels)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('MODE_LIST_TESTS_PASSED')
    else:
        raise SystemExit(1)
