"""Wizard text classes stay readable off the wizard (#220).

``.rw-wiz-title``, ``.rw-wiz-sub``, ``.rw-choice`` and ``.rw-choice-sub``
were written for the wizard's dark gradient and hard-coded ``#f2eefc``.
The encryption dialog borrowed them on an ordinary window, and so did one
label in Preferences. Measured by asking GTK for the colour it resolves
and for the colour behind it::

                          .rw-wiz-title   .rw-wiz-sub
    light (250,250,251)        1.09           1.06
    dark  (34,34,38)          13.90           6.84

WCAG asks 3.0 for large text and 4.5 for body text. At 1.06 the text is
not hard to read, it is not there: white on white. The worst of them is
``error_label``, which is where the encryption dialog reports every
failure, so a setup that refused to do anything looked like a setup that
did nothing.

The pale colours now apply only inside ``.rw-wizard``. These tests check
both halves: readable on a plain window in either scheme, and still pale
on the wizard's own dark card.
"""
import itertools
import sys
import unittest
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, GLib, Gtk    # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend                  # noqa: E402
from bitgnome.encryption import EncryptionSetupDialog  # noqa: E402
from bitgnome.window import MainWindow                # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import isolated_home, pump_until          # noqa: E402

# The floor for body text. The large title clears this too, so there is
# no reason to test it against the looser 3.0.
FLOOR = 4.5


def _channel(value):
    value = value / 255
    return (value / 12.92 if value <= 0.03928
            else ((value + 0.055) / 1.055) ** 2.4)


def luminance(colour):
    red, green, blue = colour[:3]
    return (0.2126 * _channel(red) + 0.7152 * _channel(green)
            + 0.0722 * _channel(blue))


def flatten(front, back):
    """``front`` painted over ``back``, since GTK gives us the alpha."""
    alpha = front[3]
    return tuple(front[index] * alpha + back[index] * (1 - alpha)
                 for index in range(3)) + (1.0,)


def contrast(front, back):
    high, low = sorted((luminance(flatten(front, back)), luminance(back)),
                       reverse=True)
    return round((high + 0.05) / (low + 0.05), 2)


def as_tuple(colour):
    return (colour.red * 255, colour.green * 255, colour.blue * 255,
            colour.alpha)


def colour_of(widget):
    """The colour GTK resolves for this widget, alpha included."""
    getter = getattr(widget, 'get_color', None)
    if getter is not None:
        return as_tuple(getter())
    return as_tuple(widget.get_style_context().get_color())


def named_colour(widget, name, fallback=(250, 250, 251, 1.0)):
    found = widget.get_style_context().lookup_color(name)
    if not found[0]:
        return fallback
    return as_tuple(found[1])


def labelled(root, css_class):
    """Walk the tree for the one widget carrying ``css_class``."""
    pending = [root]
    while pending:
        widget = pending.pop()
        if css_class in widget.get_css_classes():
            return widget
        child = widget.get_first_child()
        while child is not None:
            pending.append(child)
            child = child.get_next_sibling()
    return None


class ContrastBase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeContrast{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)
        self.addCleanup(Adw.StyleManager.get_default().set_color_scheme,
                        Adw.ColorScheme.DEFAULT)

    def scheme(self, dark):
        Adw.StyleManager.get_default().set_color_scheme(
            Adw.ColorScheme.FORCE_DARK if dark else
            Adw.ColorScheme.FORCE_LIGHT)
        context = GLib.MainContext.default()
        for _round in range(50):
            while context.iteration(False):
                pass

    def dialog(self):
        dialog = EncryptionSetupDialog(self.window, remote=True)
        self.addCleanup(dialog.destroy)
        dialog.present()
        pump_until(dialog.get_mapped, limit=5)
        return dialog

    def readable(self, widget, behind, what):
        """Assert this text can be seen at all, and say how badly if not."""
        if widget is None:
            raise AssertionError(
                f'{what} is not in the dialog any more, so this stopped '
                f'measuring anything')
        front = colour_of(widget)
        measured = contrast(front, behind)
        self.assertGreaterEqual(
            measured, FLOOR,
            f'{what}: {measured} of contrast against the window, which is '
            f'under the {FLOOR} WCAG asks for body text. The colour '
            f'resolved to {tuple(round(v, 2) for v in front)} over '
            f'{tuple(round(v, 2) for v in behind)}')


class EncryptionDialogTests(ContrastBase):
    """The dialog that borrowed the wizard's classes."""

    def check_everything(self, dark):
        self.scheme(dark)
        dialog = self.dialog()
        behind = named_colour(dialog, 'window_bg_color')
        title = labelled(dialog.get_content(), 'rw-wiz-title')
        self.readable(title, behind, 'the dialog title')
        self.readable(dialog.error_label, behind,
                      'error_label, where this dialog reports every failure')
        self.readable(dialog.destination_button, behind,
                      'the destination button')

    def test_it_is_readable_on_a_light_window(self):
        """This is the one that was white on white."""
        self.check_everything(dark=False)

    def test_it_is_readable_on_a_dark_window(self):
        self.check_everything(dark=True)

    def test_the_warning_about_the_password_is_readable(self):
        """Losing the password loses the backups; it has to be legible."""
        self.scheme(dark=False)
        dialog = self.dialog()
        behind = named_colour(dialog, 'window_bg_color')
        subs = []
        pending = [dialog.get_content()]
        while pending:
            widget = pending.pop()
            if 'rw-wiz-sub' in widget.get_css_classes():
                subs.append(widget)
            child = widget.get_first_child()
            while child is not None:
                pending.append(child)
                child = child.get_next_sibling()
        self.assertGreaterEqual(
            len(subs), 2,
            'the dialog stopped using .rw-wiz-sub, so this measures nothing')
        for index, widget in enumerate(subs):
            self.readable(widget, behind, f'the .rw-wiz-sub label {index}')


class WizardStillDarkTests(ContrastBase):
    """The wizard keeps its pale text: that is where it belongs."""

    def test_the_pale_colours_still_apply_inside_the_wizard(self):
        self.scheme(dark=False)
        label = Gtk.Label(label='x')
        label.add_css_class('rw-wiz-title')
        root = Gtk.Box()
        root.add_css_class('rw-wizard')
        root.append(label)
        holder = Adw.Window(transient_for=self.window, content=root)
        self.addCleanup(holder.destroy)
        holder.present()
        pump_until(holder.get_mapped, limit=5)
        front = colour_of(label)
        self.assertGreater(
            luminance(front[:3] + (1.0,)), 0.8,
            'the wizard title is no longer pale, so it is now dark text on '
            'the wizard\'s dark gradient')

    def test_it_is_readable_on_the_wizard_gradient(self):
        """Measured against the top of the gradient, its darkest point."""
        self.scheme(dark=False)
        label = Gtk.Label(label='x')
        label.add_css_class('rw-wiz-sub')
        root = Gtk.Box()
        root.add_css_class('rw-wizard')
        root.append(label)
        holder = Adw.Window(transient_for=self.window, content=root)
        self.addCleanup(holder.destroy)
        holder.present()
        pump_until(holder.get_mapped, limit=5)
        gradient_top = (13, 7, 33, 1.0)
        measured = contrast(colour_of(label), gradient_top)
        self.assertGreaterEqual(
            measured, FLOOR,
            f'the wizard subtitle is at {measured} on its own background')


class PreferencesLabelTests(ContrastBase):
    """One label in Preferences used the same class (prefs.py:642).

    The schedule error is how a bad custom schedule is explained, and it
    was the same invisible pale text.
    """

    def test_the_custom_schedule_error_is_readable(self):
        from bitgnome.prefs import PreferencesWindow
        self.scheme(dark=False)
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        window.present()
        pump_until(window.get_mapped, limit=5)
        label = getattr(window, 'schedule_custom_error', None)
        behind = named_colour(window, 'window_bg_color')
        self.readable(label, behind, 'the custom schedule error')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('WIZARD_TEXT_CONTRAST_TESTS_PASSED')
    else:
        raise SystemExit(1)
