"""A walk through a window has to reach inside its expanders.

helpers.first_child() exists because Adw.Dialog hides its content from
get_first_child(), and its docstring says why that matters: without it the
walks reach nothing and pass every assertion phrased as "this text is
absent".

A collapsed Gtk.Expander fails the same way and was not covered. Measured:

    colapsado -> box.get_parent():      None
    colapsado -> exp.get_first_child(): Box   (the title)
    colapsado -> exp.get_child():       Box
    expandido -> box.get_parent():      Box

The child is out of the widget tree entirely until the expander is opened,
and get_first_child() answers the title rather than None, so first_child()'s
fallback never fires. On the settings sheet, which holds the only five
expanders in the app, 34 texts were visible with them closed against 69 with
them open: the retention panel, the SSH fields, the rsync options, the log
level, the profile list and the exclude entry, none of them reachable (#481).

No test passed for the wrong reason when this was found - Preferences and
the wizard have no expanders, and every sheet-wide assertion was a presence
one that passed - so these tests are what keeps the next absence assertion
from being vacuous.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Gtk  # noqa: E402

from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import (TestApp, children, find_widget_by_label,  # noqa: E402
                     first_child, isolated_home, widget_texts)

INSIDE = 'lo de dentro'
TITLE = 'el título'


def _expander(expanded=False):
    expander = Gtk.Expander(label=TITLE)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    box.append(Gtk.Label(label=INSIDE))
    box.append(Gtk.Button(label='Añadir'))
    expander.set_child(box)
    expander.set_expanded(expanded)
    return expander, box


def _siblings_only(widget, found=None):
    """The old walk: the sibling chain and nothing else."""
    found = [] if found is None else found
    for method in ('get_label', 'get_text'):
        try:
            value = getattr(widget, method)()
        except (AttributeError, TypeError):
            continue
        if value:
            found.append(str(value))
    child = first_child(widget)
    while child is not None:
        _siblings_only(child, found)
        child = child.get_next_sibling()
    return found


class WhatACollapsedExpanderHidesTests(unittest.TestCase):
    """The premise, asked of GTK rather than assumed."""

    def test_the_child_is_out_of_the_tree_until_it_is_opened(self):
        expander, box = _expander()
        self.assertIsNone(
            box.get_parent(),
            'a collapsed expander now parents its child, so the walk no '
            'longer needs to be told about it')
        expander.set_expanded(True)
        self.assertIsNotNone(
            box.get_parent(),
            'an expanded expander does not parent its child either, so the '
            'measurement in helpers.children() is out of date')

    def test_get_first_child_answers_the_title_not_none(self):
        expander, box = _expander()
        self.assertIsNotNone(
            expander.get_first_child(),
            'get_first_child() is None, which first_child() already falls '
            'back on: nothing would have been missed')
        self.assertIsNot(
            expander.get_first_child(), box,
            'get_first_child() is the child itself, so the sibling chain '
            'already reaches inside')

    def test_the_old_walk_really_missed_everything_inside(self):
        expander, _box = _expander()
        found = _siblings_only(expander)
        self.assertIn(TITLE, found, 'the old walk missed even the title')
        self.assertNotIn(
            INSIDE, found,
            'the sibling chain already reported the contents, so there is '
            'nothing for children() to add')


class WhatTheSharedWalkReachesTests(unittest.TestCase):
    def test_widget_texts_reports_what_is_inside(self):
        expander, _box = _expander()
        self.assertIn(INSIDE, widget_texts(expander))

    def test_the_title_is_still_reported(self):
        expander, _box = _expander()
        self.assertIn(
            TITLE, widget_texts(expander),
            'reaching inside cost the sibling chain, so the expander lost '
            'its own label')

    def test_find_widget_by_label_reaches_a_button_inside(self):
        expander, _box = _expander()
        self.assertIsNotNone(
            find_widget_by_label(expander, 'Añadir'),
            'a widget inside a collapsed expander cannot be found, so no '
            'suite can click one')

    def test_an_open_expander_reports_the_same_as_a_closed_one(self):
        """Reaching inside must not also visit the contents twice.

        An expanded expander does carry its child, but *below* the title
        widget rather than beside it, so asking whether get_child() is
        already in the sibling chain answers no in both states. Appending
        it regardless reported everything inside an open expander twice,
        and this is the assertion that caught it.

        Written as an equality between the two states rather than as a
        count of one word, because widget_texts() reports every Gtk.Label
        twice on its own - get_label() and get_text() both answer the same
        string - so counting measures that instead of this.
        """
        closed, _a = _expander()
        opened, _b = _expander(expanded=True)
        self.assertEqual(
            widget_texts(closed), widget_texts(opened),
            'opening an expander changes what the walk reports, so one of '
            'the two states is either missing the contents or counting '
            'them twice')

    def test_the_contents_are_visited_once_when_it_is_open(self):
        """The same thing on widget identity, where no text can hide it."""
        expander, box = _expander(expanded=True)
        seen = []

        def walk(widget):
            for child in children(widget):
                seen.append(child)
                walk(child)

        walk(expander)
        self.assertEqual(
            1, len([w for w in seen if w is box]),
            'the contents of an open expander are visited more than once, '
            'so every assertion counting them is off')

    def test_children_of_a_plain_box_are_unchanged(self):
        box = Gtk.Box()
        first = Gtk.Label(label='uno')
        second = Gtk.Label(label='dos')
        box.append(first)
        box.append(second)
        self.assertEqual([first, second], children(box))


class TheSettingsSheetIsWalkableTests(unittest.TestCase):
    """The reason this matters, on the screen that has the expanders."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.sheet = SettingsSheet(self.app)
        self.addCleanup(self.sheet.destroy)

    def test_texts_inside_the_expanders_are_now_visible(self):
        texts = widget_texts(self.sheet)
        for text in ('Conservar todas durante', 'Servidor', 'Nivel de '
                     'registro', 'Añadir'):
            self.assertIn(
                text, texts,
                'a text inside an expander is still unreachable, so an '
                'assertion that it is absent would pass on nothing')

    def test_the_sheet_outside_the_expanders_is_still_walked(self):
        # Upper case because ui.group_title() builds its label with
        # text.upper(), and this walks what is on screen rather than what
        # the source says.
        self.assertIn(
            'AVANZADO', widget_texts(self.sheet),
            'the walk lost the body of the sheet while gaining the '
            'expanders')


if __name__ == '__main__':
    unittest.main(verbosity=2)
