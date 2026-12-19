"""render() gives up on a window that has stopped drawing (#229).

``packaging/screenshots.py`` has been seen refusing two of its five
captures::

    nothing to paint in capturas/en/time-travel.png
    nothing to paint in capturas/en/search.png

Not a rendering bug in the app: with the script's own demo profile the
view was populated and ``rel`` and ``index`` were right, there were
more labels on screen than before, and only the offscreen painting
stopped. It also did not come back on its own, not with a redraw and
not by painting the root child instead; hiding and showing the window
did bring it back.

That failure is intermittent and could not be reproduced on demand, so
it is not what this suite measures. What it measures is the state the
script was left in, which has a deterministic equivalent: a window that
is not on screen produces no node either::

    visible      : False
    old render() : False
    new render() : True   (64426 bytes written)

So the old loop pumped the main loop four times and walked away, and
the new one tries hiding and showing the window, which is the only
thing measured to work. The last test keeps that honest in the other
direction: a window that paints must be captured without being hidden,
because doing it on every shot would cost a second and a half each and
disturb a window that was fine.
"""
import itertools
import sys
import tempfile
import time
import unittest
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, GdkPixbuf, Gio, GLib, Gtk   # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'packaging'))

import screenshots                                  # noqa: E402
from bitgnome.backend import Backend                # noqa: E402
from bitgnome.window import MainWindow              # noqa: E402

from helpers import isolated_home                   # noqa: E402

SIZE = (1160, 780)


def pump(seconds=0.5):
    context = GLib.MainContext.default()
    deadline = time.time() + seconds
    while time.time() < deadline:
        while context.iteration(False):
            pass
        time.sleep(0.01)


class CaptureToolingTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.out = Path(tempfile.mkdtemp(prefix='rewind-shot-test-'))
        self.app = Adw.Application(
            application_id=f'net.local.RewindShots{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.window.set_default_size(*SIZE)
        self.addCleanup(self.window.destroy)
        self.window.present()
        pump(1.0)

    def capture(self, name, widget=None):
        path = self.out / f'{name}.png'
        written = screenshots.render(widget or self.window, str(path), SIZE)
        return written, path

    def paints(self):
        """One snapshot attempt, done here rather than through the script.

        The script's own helper cannot be used: a version without it
        would fail this suite with an AttributeError instead of saying
        what is wrong with the captures.
        """
        paintable = Gtk.WidgetPaintable.new(self.window)
        snapshot = Gtk.Snapshot.new()
        paintable.snapshot(snapshot, *SIZE)
        return snapshot.to_node() is not None

    def off_screen(self):
        """A window that is not drawing, reached without any guesswork."""
        self.window.set_visible(False)
        pump(0.8)
        self.assertFalse(
            self.paints(),
            'a hidden window still snapshots, so this suite is no longer '
            'measuring a window that cannot be captured')

    def colours(self, path):
        """How many distinct colours the capture holds.

        A page that was never laid out is not blank, it is one flat
        gradient, so counting colours says more than counting bytes.
        """
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
        pixels = pixbuf.get_pixels()
        stride = pixbuf.get_rowstride()
        channels = pixbuf.get_n_channels()
        seen = set()
        for y in range(0, pixbuf.get_height(), 7):
            for x in range(0, pixbuf.get_width(), 7):
                start = y * stride + x * channels
                seen.add(bytes(pixels[start:start + 3]))
        return len(seen)

    def test_a_window_that_paints_is_captured(self):
        """The floor: the retry must not break the ordinary case."""
        written, path = self.capture('fresh')
        self.assertTrue(written, 'the script can no longer capture a window '
                                 'that was painting fine')
        self.assertTrue(path.exists(),
                        'render() reported a capture it did not write')

    def test_a_window_that_stopped_drawing_is_still_captured(self):
        self.off_screen()
        written, path = self.capture('asleep')
        self.assertTrue(
            written,
            'nothing to paint: render() still gives up on a window that '
            'stopped drawing, which is how captures go missing')
        self.assertTrue(path.exists(), 'no file where the capture should be')

    def test_the_recovered_capture_is_not_a_blank_page(self):
        """Writing a PNG is not the same as writing the window."""
        self.off_screen()
        written, path = self.capture('content')
        self.assertTrue(written, 'nothing to paint')
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
        self.assertEqual((pixbuf.get_width(), pixbuf.get_height()), SIZE,
                         'the capture is not the size that was asked for')
        found = self.colours(path)
        self.assertGreater(
            found, 40,
            f'the capture holds {found} distinct colours, which is a '
            f'background and little else: the window was painted before it '
            f'was laid out')

    def test_the_window_is_left_usable(self):
        """The next capture in the run has to work too."""
        self.off_screen()
        self.capture('first')
        self.assertTrue(
            self.window.get_visible(),
            'the window was left hidden, so every later capture in the run '
            'depends on it being woken again')
        self.assertEqual(
            (self.window.get_allocated_width(),
             self.window.get_allocated_height()), SIZE,
            'the window came back a different size, so the captures would '
            'not match each other')
        written, _path = self.capture('second')
        self.assertTrue(written, 'the capture after a recovered one fails')

    def test_a_healthy_window_is_not_disturbed(self):
        """Hiding and showing is a remedy, not a ritual."""
        changes = []
        self.window.connect('notify::visible',
                            lambda *_a: changes.append(True))
        written, _path = self.capture('untouched')
        self.assertTrue(written, 'nothing to paint')
        self.assertEqual(
            changes, [],
            'a window that was painting fine was hidden and shown anyway, '
            'which costs over a second a shot for nothing')

    def test_an_unparented_widget_does_not_crash_the_run(self):
        """render() is handed widgets, and not all of them have a window."""
        orphan = Gtk.Label(label='no window here')
        try:
            self.capture('orphan', widget=orphan)
        except Exception as error:          # noqa: BLE001
            self.fail(f'capturing an unparented widget raised {error!r}, so '
                      f'one bad shot takes down the whole run')
        self.assertTrue(self.window.get_visible(),
                        'capturing an unparented widget disturbed the window')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SCREENSHOT_TOOLING_TESTS_PASSED')
    else:
        raise SystemExit(1)
