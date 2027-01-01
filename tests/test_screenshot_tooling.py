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
import struct
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, GLib, Gtk   # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'packaging'))

import screenshots                                  # noqa: E402
from bitgnome.backend import Backend                # noqa: E402
from bitgnome.window import MainWindow              # noqa: E402

from helpers import isolated_home                   # noqa: E402

SIZE = (1160, 780)


def read_png(path):
    """The pixels of a PNG, without an image library. (width, height, rows)

    GdkPixbuf is the obvious way and cannot be used here. It delegates to
    glycin, which decodes inside ``bwrap --unshare-all``, and a container
    without privileges cannot create those namespaces, so the loader dies
    before it reads anything: "Loader process exited early with status 1".
    The file is fine, and the capture that wrote it never goes through
    glycin, so only reading it back was broken.

    What the tests ask of a capture is its size and how varied it is, and
    neither needs a decoder in the general case. GTK writes 8-bit
    non-interlaced RGBA, which is the easy corner of the format: inflate
    the IDAT chunks and undo the per-row filter. Anything else raises
    rather than guessing, so this stays honest if that ever changes.
    """
    data = Path(path).read_bytes()
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError(f'{path} is not a PNG')
    at, idat, header = 8, bytearray(), None
    while at < len(data):
        length, kind = struct.unpack('>I4s', data[at:at + 8])
        body = data[at + 8:at + 8 + length]
        if kind == b'IHDR':
            header = struct.unpack('>IIBBBBB', body)
        elif kind == b'IDAT':
            idat += body
        elif kind == b'IEND':
            break
        at += length + 12
    width, height, depth, colour, _compression, _filter, interlace = header
    if depth != 8 or interlace or colour not in (2, 6):
        raise ValueError(
            f'{path} is not 8-bit non-interlaced RGB(A): depth={depth} '
            f'colour type={colour} interlace={interlace}')
    channels = 4 if colour == 6 else 3
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    rows, previous, at = [], bytearray(stride), 0
    for _y in range(height):
        how = raw[at]
        row = bytearray(raw[at + 1:at + 1 + stride])
        at += 1 + stride
        for x in range(stride):
            left = row[x - channels] if x >= channels else 0
            above = previous[x]
            above_left = previous[x - channels] if x >= channels else 0
            if how == 1:                              # Sub
                row[x] = (row[x] + left) & 0xFF
            elif how == 2:                            # Up
                row[x] = (row[x] + above) & 0xFF
            elif how == 3:                            # Average
                row[x] = (row[x] + ((left + above) >> 1)) & 0xFF
            elif how == 4:                            # Paeth
                estimate = left + above - above_left
                to_left = abs(estimate - left)
                to_above = abs(estimate - above)
                to_corner = abs(estimate - above_left)
                if to_left <= to_above and to_left <= to_corner:
                    nearest = left
                elif to_above <= to_corner:
                    nearest = above
                else:
                    nearest = above_left
                row[x] = (row[x] + nearest) & 0xFF
            elif how:                                 # 0 is None
                raise ValueError(f'{path} uses PNG filter {how}')
        rows.append(bytes(row))
        previous = row
    return width, height, channels, rows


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
        self.out = Path(tempfile.mkdtemp(prefix='bitgnome-shot-test-'))
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeShots{next(self._ids)}',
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
        width, height, channels, rows = read_png(path)
        seen = set()
        for y in range(0, height, 7):
            row = rows[y]
            for x in range(0, width, 7):
                start = x * channels
                seen.add(row[start:start + 3])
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
        width, height, _channels, _rows = read_png(path)
        self.assertEqual((width, height), SIZE,
                         'the capture is not the size that was asked for')
        found = self.colours(path)
        self.assertGreater(
            found, 40,
            f'the capture holds {found} distinct colours, which is a '
            f'background and little else: the window was painted before it '
            f'was laid out')

    def allocation(self):
        return (self.window.get_width(), self.window.get_height())

    def test_the_window_is_left_usable(self):
        """The next capture in the run has to work too."""
        before = self.allocation()
        self.off_screen()
        self.capture('first')
        self.assertTrue(
            self.window.get_visible(),
            'the window was left hidden, so every later capture in the run '
            'depends on it being woken again')
        # Against what it measured before being hidden, not against SIZE.
        # SIZE is what set_default_size asked for, and a window does not get
        # to keep that on a virtual screen smaller than it: the runner hands
        # back 767x480 and the suite failed there while passing here. What
        # this is checking is in the message, that the window came back as it
        # was, and that holds on any screen.
        self.assertEqual(
            self.allocation(), before,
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
