"""The pycairo bridge has to be present where the tests run (#348).

tests/test_packaging_deps.py already checks that every package definition
declares it, because no packaging system installs it on its own: on Arch
``python-cairo`` is merely an optdepend of ``python-gobject``. What was
not checked is the environment the suite itself runs in, and CI was
missing it. Measured on run 50884948070:

    48 x TypeError: Couldn't find foreign struct converter for
                    'cairo.Context'
    ...and the suite reported OK for every group that produced them.

So the one failure mode #236 was about - the timeline the whole
interface is built around goes blank, the app carries on, the traceback
goes to a terminal nobody reads - was happening on every CI run, in the
only place nobody looks.

A draw function that raises cannot fail a test by itself: GTK swallows
it. These tests make the absence loud instead, and they are the reason
the draw functions can be exercised at all.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import gi  # noqa: E402
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gdk  # noqa: E402

try:
    import cairo
except ImportError as exc:  # pragma: no cover - that is what is measured
    cairo = None
    CAIRO_IMPORT_ERROR = exc
else:
    CAIRO_IMPORT_ERROR = None


class BridgeTests(unittest.TestCase):
    """Without these two, everything below is unwritable."""

    def test_pycairo_is_importable(self):
        self.assertIsNone(
            CAIRO_IMPORT_ERROR,
            'pycairo is not installed here, so every Gtk.DrawingArea in '
            'the app raises on draw and the window shows blank widgets. '
            'Install python-cairo (Arch), python3-gi-cairo (Debian) or '
            'python3-cairo (Fedora): %s' % CAIRO_IMPORT_ERROR)

    def test_gi_can_convert_a_cairo_context(self):
        """Importable is not enough; the foreign struct converter is.

        This is the exact call shape that failed on CI: a GI function
        handed a cairo.Context. The error there named the converter, not
        the import, which is why checking that `import cairo` works would
        not have caught it.
        """
        if cairo is None:
            self.skipTest('pycairo is not installed; see the test above')
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8)
        context = cairo.Context(surface)
        try:
            Gdk.cairo_set_source_rgba(context, Gdk.RGBA())
        except TypeError as exc:
            self.fail('GI cannot convert a cairo.Context, so every draw '
                      'function in the app fails at runtime: %s' % exc)


class DrawFunctionTests(unittest.TestCase):
    """The app's own draw function, rendered into a real surface.

    tests/test_timeline_geometry.py covers the arithmetic - _position,
    _x_of, _index_from_x - and stops at the point where cairo begins. The
    draw function itself had no test, and a failure in it is invisible:
    GTK prints the traceback and paints nothing, so the bar the interface
    is built around is simply empty while the app keeps working.
    """

    def setUp(self):
        if cairo is None:
            self.skipTest('pycairo is not installed; see BridgeTests')
        from bitgnome.timeline import Timeline
        self.Timeline = Timeline
        self.surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 380, 40)

    def test_it_draws_at_every_snapshot_count_in_both_themes(self):
        """Zero and one are the interesting ones: they divide.

        _position_of divides by (count - 1) in the general case, so a
        single snapshot and an empty profile are the shapes that reach
        the arithmetic differently, and both are states the app shows on
        first run.
        """
        for count in (0, 1, 2, 50):
            for time_mode in (False, True):
                bar = self.Timeline()
                bar.set_count(count)
                bar.set_time_mode(time_mode)
                with self.subTest(count=count, time_mode=time_mode):
                    try:
                        bar._draw(bar, cairo.Context(self.surface), 380, 40)
                    except Exception as exc:  # noqa: BLE001
                        self.fail('the timeline failed to draw with %d '
                                  'snapshots (time mode %s), which shows '
                                  'as an empty bar and no error: %s: %s'
                                  % (count, time_mode, type(exc).__name__,
                                     exc))

    def test_a_zero_width_area_is_not_drawn_into(self):
        """The guard at the top of _draw, which is load-bearing.

        A DrawingArea gets a draw call before it has been allocated, and
        the geometry divides by the width.
        """
        bar = self.Timeline()
        bar.set_count(4)
        try:
            bar._draw(bar, cairo.Context(self.surface), 0, 40)
        except Exception as exc:  # noqa: BLE001
            self.fail('drawing an unallocated area raised: %s' % exc)

    def test_the_gradient_helper_really_builds_a_gradient(self):
        """_linear_gradient imports cairo lazily, inside the draw call.

        That lazy import is why the missing bridge never showed up as an
        ImportError at startup: nothing touches cairo until the first
        frame, by which time GTK is the one catching the error.
        """
        from bitgnome import timeline as timeline_module
        # It takes the context first and does not use it, which is how the
        # call site reads; passing a real one anyway rather than None, so
        # this keeps working if it ever starts using it.
        gradient = timeline_module._linear_gradient(
            cairo.Context(self.surface), 0, 0, 10, 0)
        self.assertIsInstance(gradient, cairo.LinearGradient)


class WorkflowTests(unittest.TestCase):
    """The condition, tied where it cannot be skipped.

    A comment in the workflow would not have stopped this: the bridge was
    declared in all three package definitions and the runner still ran
    without it for as long as the workflow existed.
    """

    def test_the_test_workflow_installs_the_bridge(self):
        text = (ROOT / '.github/workflows/tests.yml').read_text()
        install = re.search(r'pacman -Sy[^\n]*(\n[^\n]*\\\n)*[^\n]*', text)
        self.assertIsNotNone(install, 'the install step changed shape')
        self.assertIn(
            'python-cairo', install.group(0),
            'the suite would run without the pycairo bridge again, which '
            'is green and wrong: the draw functions fail and nothing '
            'counts it')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('CAIRO_BRIDGE_TESTS_PASSED')
    else:
        raise SystemExit(1)
