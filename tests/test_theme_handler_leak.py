"""A closed window is let go of (#224).

``ui.apply_theme()`` connected a closure to the **global**
``Adw.StyleManager`` and disconnected it on the window's ``destroy``.
The closure held the window, so the manager held the window, so the
window was never finalised, so GTK never emitted ``destroy``, so the
handler was never disconnected: a cleanup that depended on the very
thing it prevented.

Measured with a bare window, closed and dropped::

    plain Adw.Window     destroy emitted=True  finalised=True
    plain + apply_theme  destroy emitted=False finalised=False

Ten windows call ``apply_theme()``, so every Settings sheet, restore
dialog, password prompt and profile manager a session opened stayed in
memory with its whole widget tree, and every theme change ran the
callback on all of them.

What this does **not** claim: that real dialogs are now freed. A window
that wires a child widget to one of its own methods is held by that
connection, which lives on the C side where Python's collector cannot
see the cycle, so it is never finalised either. Measured with a bare
subclass that does nothing else::

    nothing wired                   freed=True
    a button wired to self._pressed freed=False

That is PyGObject's behaviour rather than this app's and it applies to
every window here. It is also cheap: opening and closing the encryption
dialog thirty times grew RSS by 588 kB, about 19.6 kB each, so
disconnecting every handler of every window by hand would be a lot of
ceremony for kilobytes. Left alone on purpose, measured rather than
assumed.

The tests below therefore measure the one hold this app put there
itself: a window must not be kept alive by the global style manager.
"""
import gc
import itertools
import sys
import time
import unittest
import weakref
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, GLib, Gtk       # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from bitgnome import ui                             # noqa: E402
from bitgnome.backend import Backend                # noqa: E402
from bitgnome.window import MainWindow              # noqa: E402

from helpers import isolated_home                   # noqa: E402


def pump(seconds=0.25):
    context = GLib.MainContext.default()
    deadline = time.time() + seconds
    while time.time() < deadline:
        while context.iteration(False):
            pass
        time.sleep(0.01)


class ThemeHandlerTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeLeak{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)
        manager = Adw.StyleManager.get_default()
        self.addCleanup(manager.set_color_scheme, Adw.ColorScheme.DEFAULT)
        pump(0.3)

    def bare(self):
        """A window with nothing of its own wired to it.

        Anything wired to a bound method is held by the C side and would
        never be finalised whatever apply_theme() does, so measuring the
        style manager's hold needs a window without one.
        """
        window = Adw.Window(transient_for=self.window, content=Gtk.Box(),
                            default_width=200, default_height=120)
        return window

    def round_trip(self, window):
        """Close, destroy and drop it; report whether it was let go of."""
        watch = weakref.ref(window)
        window.present()
        pump(0.2)
        window.close()
        pump(0.2)
        window.destroy()
        pump(0.2)
        del window
        gc.collect()
        pump(0.2)
        return watch() is None

    def test_a_window_without_the_theme_is_freed(self):
        """The floor: if this fails, the measurement below means nothing."""
        self.assertTrue(
            self.round_trip(self.bare()),
            'a window with nothing attached is not freed either, so this '
            'suite can no longer tell whether apply_theme() is the cause')

    def test_a_window_with_the_theme_is_freed_too(self):
        """It was not: the global style manager held it for the session."""
        # Passed inline on purpose: a local here would keep the window alive
        # in this frame and the measurement would always say "leaks".
        self.assertTrue(
            self.round_trip(ui.apply_theme(self.bare())),
            'the window is still alive after being closed and dropped, '
            'which is the global style manager holding it through the '
            'apply_theme() callback')

    def test_the_manager_lets_go_of_the_handler(self):
        window = ui.apply_theme(self.bare())
        handler = getattr(window, '_theme_handler', None)
        self.assertIsNotNone(
            handler,
            'apply_theme() stopped recording its handler, so this can no '
            'longer tell whether it was disconnected')
        manager = Adw.StyleManager.get_default()
        self.assertTrue(
            manager.handler_is_connected(handler),
            'apply_theme() never connected, so it no longer follows the '
            'desktop at all')
        window.present()
        pump(0.2)
        window.destroy()
        del window
        gc.collect()
        pump(0.2)
        self.assertFalse(
            manager.handler_is_connected(handler),
            'the style manager still holds a handler for a window that is '
            'gone, so every theme change runs on a dead window')

    def test_it_still_follows_the_desktop(self):
        """The hold was removed, not the feature."""
        window = ui.apply_theme(self.bare())
        self.addCleanup(window.destroy)
        manager = Adw.StyleManager.get_default()
        manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        pump(0.2)
        self.assertIn(
            'rw-dark', window.get_css_classes(),
            'the window no longer reacts to the desktop going dark')
        manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        pump(0.2)
        self.assertNotIn(
            'rw-dark', window.get_css_classes(),
            'the window no longer reacts to the desktop going light')

    def test_it_is_painted_before_anything_is_shown(self):
        """A window must not flash the wrong theme on its first frame."""
        manager = Adw.StyleManager.get_default()
        manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        pump(0.2)
        window = ui.apply_theme(self.bare())
        self.addCleanup(window.destroy)
        self.assertIn(
            'rw-dark', window.get_css_classes(),
            'apply_theme() no longer paints the window before it is shown')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('THEME_HANDLER_LEAK_TESTS_PASSED')
    else:
        raise SystemExit(1)
