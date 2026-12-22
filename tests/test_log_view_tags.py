"""Filtering the log must not add the same tags to the buffer again.

_fill() created its tags on every call against the same buffer, and only
'w' was guarded with a lookup. A TextBuffer keeps its tag table across
set_text(), so pressing any filter chip ran _on_chip -> _load -> _fill and
GTK answered:

    Gtk-WARNING: A tag named 'i' is already in the tag table.
    Gtk-CRITICAL: gtk_text_buffer_apply_tag: assertion
                  'tag->priv->table == buffer->priv->tag_table' failed

after which info and error lines lost their colour.

The warning cannot be captured: installing a GLib writer func from the test
aborts the process. What is measured instead is the consequence, which is
the part that matters anyway: gtk_text_buffer_create_tag() answers NULL for
a name already in the table, so tags['I'] became None, apply_tag refused it
and the line ended up with no tag on it at all.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk  # noqa: E402

from bitgnome.dialogs import LogViewDialog  # noqa: E402

from helpers import TestApp, isolated_home, pump_until  # noqa: E402

LINES = ['[I] copia iniciada', '[W] fichero omitido', '[E] fallo de rsync']


class LogViewTagTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.app.backend.snapshot_log = lambda: list(LINES)
        # The lines come from the stub, but the viewer also asks whether
        # the log file is there, and says so when it is not (#404). With
        # no file this fixture asked for a log that does not exist while
        # handing back three lines of it, and the notice - correctly - was
        # painted above them, which is not what this test is measuring.
        self._have_a_log_file()
        self.dialog = LogViewDialog(None, self.app.backend)
        self.addCleanup(self.dialog.destroy)
        self.assertTrue(pump_until(self._loaded), 'the log never loaded')

    def _have_a_log_file(self):
        cfg = self.app.backend.cfg
        if cfg is None:
            self.skipTest('the Back In Time core is not available')
        path = Path(cfg.takeSnapshotLogFile(cfg.currentProfile()))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join(LINES) + '\n')

    def _loaded(self):
        buffer = self.dialog.view.get_buffer()
        return 'cargando' not in buffer.get_text(
            buffer.get_start_iter(), buffer.get_end_iter(), False)

    def _tag_names(self):
        table = self.dialog.view.get_buffer().get_tag_table()
        names = []
        table.foreach(lambda tag, _data: names.append(tag.get_property('name')),
                      None)
        return names

    def _press(self, key):
        self.dialog.chip_buttons[key].set_active(True)
        pump_until(self._loaded)

    def _tags_on_first_line(self):
        buffer = self.dialog.view.get_buffer()
        position = buffer.get_start_iter()
        return [tag.get_property('name') for tag in position.get_tags()]

    def test_the_lines_keep_their_colour_after_filtering(self):
        # create_tag() answers NULL for a name already in the table, so the
        # tag handed to apply_tag was None and the line kept no tag at all.
        self.assertEqual(self._tags_on_first_line(), ['i'],
                         'the first load is already wrong')
        self._press('E')
        self._press('all')
        self.assertEqual(
            self._tags_on_first_line(), ['i'],
            'the info line lost its colour after a filter was pressed')

    def test_the_tag_table_does_not_grow(self):
        before = sorted(self._tag_names())
        self._press('E')
        self._press('all')
        # GTK refuses the duplicate rather than storing it, so this one was
        # already true before the fix. It is here so a future "just call
        # create_tag with a unique name each time" does not pass unnoticed.
        self.assertEqual(sorted(self._tag_names()), before,
                         'the buffer collected a second set of tags')

    def test_the_three_levels_are_still_coloured(self):
        self._press('all')
        names = self._tag_names()
        for name in ('i', 'w', 'e'):
            self.assertIn(name, names,
                          f'the {name!r} tag is gone, so those lines are '
                          'no longer coloured')

    def test_the_lines_are_still_there_after_filtering(self):
        self._press('E')
        self._press('all')
        buffer = self.dialog.view.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(),
                               buffer.get_end_iter(), False)
        self.assertIn('fallo de rsync', text)


class TagHelperTests(unittest.TestCase):
    """The guard itself, with no dialog in the way."""

    def test_a_second_call_reuses_the_tag(self):
        helper = getattr(LogViewDialog, '_tag', None)
        if helper is None:
            raise AssertionError(
                'nothing guards the tag creation, so every filter adds the '
                'same tags again')
        buffer = Gtk.TextBuffer()
        first = helper(buffer, 'i', '#8ad8a0')
        second = helper(buffer, 'i', '#8ad8a0')
        self.assertIs(first, second)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('LOG_VIEW_TAG_TESTS_PASSED')
    else:
        raise SystemExit(1)
