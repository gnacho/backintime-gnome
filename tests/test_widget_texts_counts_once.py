"""#488: widget_texts() reported every label twice."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Gtk  # noqa: E402

from helpers import widget_texts  # noqa: E402


class WidgetTextsTests(unittest.TestCase):
    def setUp(self):
        if not Gtk.init_check():
            self.skipTest('no display')

    def test_a_label_is_one_text(self):
        label = Gtk.Label(label='dentro')
        self.assertEqual(label.get_label(), label.get_text(), 'premise')
        self.assertEqual(widget_texts(label), ['dentro'])

    def test_two_labels_with_the_same_text_are_two(self):
        box = Gtk.Box()
        box.append(Gtk.Label(label='igual'))
        box.append(Gtk.Label(label='igual'))
        self.assertEqual(widget_texts(box), ['igual', 'igual'])

    def test_markup_and_what_is_read_are_both_kept(self):
        label = Gtk.Label(label='<b>uno</b>', use_markup=True)
        self.assertEqual(widget_texts(label), ['<b>uno</b>', 'uno'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
