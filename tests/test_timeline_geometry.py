"""The newest snapshot sits at the end of the rail, whatever the count.

_position(i, n) divided by n, so the newest point landed at
((n-1)/n)**1.35 * 0.94: with twelve snapshots that is 0.836, close enough,
but with two it is 0.369 and with one it is 0.0.

With a single backup the only point was painted on top of the start of the
rail, the progress fill was skipped because `pos > 0` was false, and the
handle covered the tick at the far left, so there was nothing to tell the
selected point from the beginning of the control.

The right end of the rail is "Now" (the live files, index None): clicks
past 0.965 mean that, which is why the snapshots end at 0.94 rather than
at 1.0.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Gtk', '4.0')

from bitgnome import timeline as timeline_module  # noqa: E402
from bitgnome.timeline import Timeline  # noqa: E402

NEWEST = getattr(timeline_module, 'NEWEST', 0.94)


def positions(count):
    bar = Timeline()
    bar.set_count(count)
    return list(bar._points)


class GeometryTests(unittest.TestCase):
    def test_one_snapshot_is_not_at_the_start_of_the_rail(self):
        self.assertAlmostEqual(
            positions(1)[0], NEWEST, places=6,
            msg='the only point sits on top of the start of the rail')

    def test_two_snapshots_reach_the_end(self):
        points = positions(2)
        self.assertAlmostEqual(points[0], 0.0, places=6)
        self.assertAlmostEqual(
            points[-1], NEWEST, places=6,
            msg='the newest of two points leaves most of the rail empty')

    def test_the_newest_is_always_at_the_end(self):
        for count in (1, 2, 3, 5, 12, 60, 400):
            with self.subTest(count=count):
                self.assertAlmostEqual(
                    positions(count)[-1], NEWEST, places=6)

    def test_the_oldest_is_always_at_the_start(self):
        for count in (2, 3, 12, 400):
            with self.subTest(count=count):
                self.assertAlmostEqual(positions(count)[0], 0.0, places=6)

    def test_the_points_stay_in_order(self):
        for count in (2, 3, 7, 50):
            with self.subTest(count=count):
                points = positions(count)
                self.assertEqual(points, sorted(points))
                self.assertEqual(len(set(points)), len(points),
                                 'two snapshots share a position')

    def test_nothing_reaches_the_zone_that_means_now(self):
        # _index_from_x() answers None past 0.965, so a point there would be
        # unselectable by clicking on it.
        for count in (1, 2, 3, 12, 400):
            with self.subTest(count=count):
                self.assertLess(max(positions(count)), 0.965)

    def test_no_snapshots_means_no_points(self):
        self.assertEqual(positions(0), [])

    def test_the_recent_end_still_has_more_room_than_the_old_one(self):
        # The 1.35 exponent is the reason the newest snapshots are easier to
        # hit than a year-old one; a linear rail would lose that.
        points = positions(20)
        first_gap = points[1] - points[0]
        last_gap = points[-1] - points[-2]
        self.assertGreater(last_gap, first_gap * 2)


class RenderTests(unittest.TestCase):
    """What the single-snapshot case looked like on screen."""

    def setUp(self):
        self.bar = Timeline()
        self.addCleanup(self.bar.unparent)

    def test_the_fill_is_drawn_for_a_single_snapshot(self):
        self.bar.set_count(1)
        self.bar.set_current(0)
        # The fill is skipped when the position is 0, which is exactly what
        # a single snapshot used to be.
        self.assertGreater(
            self.bar._position_of(0), 0,
            'the progress fill is skipped, so the rail looks empty')

    def test_the_handle_is_not_on_top_of_the_first_tick(self):
        self.bar.set_count(1)
        self.bar.set_current(0)
        width = 400
        handle = self.bar._x_of(self.bar._position_of(0), width)
        start = self.bar._x_of(0.0, width)
        self.assertGreater(
            handle - start, 18,
            'the handle covers the start of the rail, so the selected '
            'point cannot be told from the beginning')

    def test_a_click_past_the_end_still_means_now(self):
        self.bar.set_count(3)
        # _index_from_x() reads get_width(), which is 0 before the widget is
        # allocated, so the width is shadowed rather than requested.
        self.bar.get_width = lambda: 400
        self.assertIsNone(self.bar._index_from_x(10 + 0.99 * 380))

    def test_a_click_on_the_newest_point_selects_it(self):
        self.bar.set_count(3)
        self.bar.get_width = lambda: 400
        x = 10 + self.bar._points[-1] * 380
        self.assertEqual(self.bar._index_from_x(x), 2)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('TIMELINE_GEOMETRY_TESTS_PASSED')
    else:
        raise SystemExit(1)
