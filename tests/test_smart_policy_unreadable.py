"""A smart-remove policy we could not read is not the user's policy.

Both places that draw it fell back to the core's defaults and said
nothing: `prefs.py` `_autoremove_page()` and `settings_sheet.py`
`_smart()`. The controls then write all five values on the first touch,
so the invented numbers landed on top of the stored ones.

Measured in the real page, with the real core raising the way it does on a
stored value it cannot parse:

    == la politica que el usuario eligio: (True, 5, 30, 12, 60) ==
      avisos de lectura fallida: 0
      numeros en pantalla: [10, 2, 7, 4, 24]
    == abrir la pagina, sin tocar nada ==
      politica en el perfil: (True, 5, 30, 12, 60)   <- abrir no escribe
    == UN toque en el ultimo spin (el de meses) ==
      politica tras el toque: (False, 2, 7, 4, 25)

One touch and the stored policy is gone, switch included. This is the
policy that decides which snapshots get deleted after every backup.

The proof that this was a mistake rather than a decision is twelve lines
up in the same function. The age group already does the right thing, with
the reason written out:

      # Not (True, 10, 80). That drew a switch that was on, a spin at
      # 10 and "años", indistinguishable from a profile really set
      # that way ... (#402)
      enabled, value, unit = False, 10, 80
      unreadable = True

#402 fixed the sentence, not the distinction, so the group next door kept
the defect - and so did the settings sheet, which is why both are pinned
here.

Writing on touch is kept on purpose: an advised user has to be able to
write a fresh policy, which is the only way to repair an unparseable value
from inside the app. What changes is that the row now says the numbers on
screen are not the stored ones.

What is pinned here is the distinction, not the wording.
"""
import itertools
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import isolated_home  # noqa: E402

MINE = (True, 5, 30, 12, 60)
INVENTED = (False, 2, 7, 4, 24)


def pump():
    ctx = GLib.MainContext.default()
    for _ in range(50):
        while ctx.pending():
            ctx.iteration(False)


def _collect(widget, kind, out):
    child = widget.get_first_child() if hasattr(widget, 'get_first_child') \
        else None
    while child is not None:
        if isinstance(child, kind):
            out.append(child)
        _collect(child, kind, out)
        child = child.get_next_sibling()
    return out


def said(widget):
    """Every bit of text on a page, labels and row subtitles alike."""
    out = [w.get_text() for w in _collect(widget, Gtk.Label, [])
           if w.get_text()]
    for row in _collect(widget, Adw.ActionRow, []):
        out.extend([row.get_title() or '', row.get_subtitle() or ''])
    return [t for t in out if t]


def switch_of(widget, title):
    """The switch belonging to the row with this title, or None."""
    for row in _collect(widget, Adw.ActionRow, []):
        if (row.get_title() or '') == title:
            found = _collect(row, Gtk.Switch, [])
            return found[0] if found else None
    return None


class Wrapped:
    """A cfg with one answer replaced, everything else the real thing."""

    def __init__(self, wrapped):
        self._wrapped = wrapped

    def __getattr__(self, name):
        return getattr(self._wrapped, name)


class SmartUnreadable(Wrapped):
    """What the core raises on a stored value it cannot parse.

    Measured against the real config file with keep_all=cinco:
    ValueError: invalid literal for int() with base 10: 'cinco'
    """

    def smartRemove(self):
        raise ValueError("invalid literal for int() with base 10: 'cinco'")


class ReallyThoseNumbers(Wrapped):
    """A profile genuinely set to exactly what the fallback invents."""

    def smartRemove(self):
        return INVENTED


class TheUsersPolicy(Wrapped):
    def smartRemove(self):
        return MINE


class SmartPolicyTestCase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeSmartPolicy%d'
                            % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.real = self.app.backend.cfg

    def page(self, wrapper=None):
        """The Autoeliminar page of Preferences, built as the app builds it."""
        self.app.backend.cfg = self.real if wrapper is None \
            else wrapper(self.real)
        try:
            prefs = PreferencesWindow(self.app)
            page = prefs._autoremove_page()
            pump()
            return page
        finally:
            self.app.backend.cfg = self.real

    def sheet(self, wrapper=None):
        self.app.backend.cfg = self.real if wrapper is None \
            else wrapper(self.real)
        try:
            sheet = SettingsSheet(self.app)
            self.addCleanup(sheet.destroy)
            pump()
            # Smart removal lives inside a Gtk.Expander, and a collapsed
            # expander does not hand its child to this walk. Opened the way
            # the user opens it, so what is asserted on is text that is
            # actually on screen rather than a widget nobody can see.
            for expander in _collect(sheet, Gtk.Expander, []):
                expander.set_expanded(True)
            pump()
            return sheet
        finally:
            self.app.backend.cfg = self.real

    def warnings(self, widget):
        return [t for t in said(widget) if 'no se pudo leer' in t.lower()]

    def numbers(self, widget):
        return [int(s.get_value()) for s in _collect(widget, Gtk.SpinButton,
                                                     [])]


class ThePolicyWeCouldNotReadTests(SmartPolicyTestCase):
    def test_the_page_says_the_numbers_are_not_the_stored_ones(self):
        """The defect, as the user met it: nothing said a word."""
        warned = self.warnings(self.page(SmartUnreadable))
        self.assertTrue(
            warned,
            'the smart-remove policy could not be read and the page drew '
            'the core defaults as if they were the stored ones, with the '
            'controls wired to write them on the first touch')

    def test_it_does_not_look_like_a_profile_really_set_that_way(self):
        """The distinction itself, which is the whole of #413."""
        unreadable = said(self.page(SmartUnreadable))
        genuine = said(self.page(ReallyThoseNumbers))
        self.assertNotEqual(
            genuine, unreadable,
            'a policy that could not be read and a profile really set to '
            'those numbers drew the same page, so nothing on screen could '
            'tell them apart')

    def test_the_sheet_says_it_too(self):
        """The same defect in the settings sheet, which #402 also missed."""
        warned = self.warnings(self.sheet(SmartUnreadable))
        self.assertTrue(
            warned,
            'the settings sheet still passes the core defaults off as the '
            'stored policy')

    def test_the_sheet_does_not_look_like_a_profile_set_that_way(self):
        self.assertNotEqual(
            said(self.sheet(ReallyThoseNumbers)),
            said(self.sheet(SmartUnreadable)),
            'in the settings sheet the two states still draw alike')

    def test_the_switch_falls_to_the_side_that_deletes_nothing(self):
        """Already true, and worth keeping: a stray touch should not arm it.

        Asked of this group's own switch rather than of the page: there is
        another switch next to it, so `False in switches` would have passed
        with this one armed.
        """
        switch = switch_of(self.page(SmartUnreadable),
                           'Eliminación inteligente')
        self.assertIsNotNone(
            switch, 'the smart removal row is no longer named this way, so '
                    'this check is measuring nothing')
        self.assertFalse(
            switch.get_active(),
            'with the policy unreadable the smart removal switch was drawn '
            'armed, so a stray touch would write a deletion rule nobody '
            'chose')


class TheHonestCasesTests(SmartPolicyTestCase):
    """The fix cannot be "always warn"."""

    def test_a_readable_policy_is_not_marked(self):
        self.assertEqual(
            [], self.warnings(self.page(TheUsersPolicy)),
            'a policy that was read fine was reported as unreadable')

    def test_a_readable_policy_shows_the_stored_numbers(self):
        numbers = self.numbers(self.page(TheUsersPolicy))
        for value in MINE[1:]:
            self.assertIn(
                value, numbers,
                'the page stopped showing the stored policy %r: %r'
                % (MINE, numbers))

    def test_the_sheet_shows_a_readable_policy_unmarked(self):
        self.assertEqual(
            [], self.warnings(self.sheet(TheUsersPolicy)),
            'the settings sheet reported a readable policy as unreadable')

    def test_the_age_group_still_warns(self):
        """#402 lives in the same function and must not be undone."""

        class AgeUnreadable(Wrapped):
            def removeOldSnapshots(self):
                raise RuntimeError('el motor no contesta')

        self.assertTrue(
            self.warnings(self.page(AgeUnreadable)),
            'the warning #402 added for the age rule is gone')


class ThePremiseTests(SmartPolicyTestCase):
    """The facts this file stands on."""

    def test_the_core_raises_on_a_stored_value_it_cannot_parse(self):
        """Why the fallback is ever reached: the file is plain text."""
        self.real.setSmartRemove(*MINE)
        ui.save(self.real)
        path = Path(os.path.expanduser('~/.config/backintime/config'))
        if not path.exists():
            self.skipTest('the core did not write a config file')
        raw = path.read_text()
        self.addCleanup(path.write_text, raw)
        key = 'profile1.snapshots.smart_remove.keep_all'
        if not re.search(rf'^{re.escape(key)}=.*$', raw, re.M):
            self.skipTest('the core does not store this key by name')
        path.write_text(re.sub(rf'^{re.escape(key)}=.*$', f'{key}=cinco',
                               raw, flags=re.M))
        fresh = Backend()
        if fresh.cfg is None:
            self.skipTest('the core would not load the edited config')
        with self.assertRaises(Exception):
            fresh.cfg.smartRemove()

    def test_opening_the_page_writes_nothing(self):
        """So the warning is about the touch, not about opening."""
        self.real.setSmartRemove(*MINE)
        self.page(SmartUnreadable)
        self.assertEqual(
            MINE, tuple(self.real.smartRemove()),
            'merely opening Preferences rewrote the stored policy')

    def test_one_touch_writes_what_is_on_screen(self):
        """Why drawing invented numbers is not a harmless placeholder."""
        self.real.setSmartRemove(*MINE)
        page = self.page(SmartUnreadable)
        spins = _collect(page, Gtk.SpinButton, [])
        if not spins:
            self.skipTest('no spin buttons were found on the page')
        self.app.backend.cfg = SmartUnreadable(self.real)
        try:
            spins[-1].set_value(spins[-1].get_value() + 1)
            pump()
        finally:
            self.app.backend.cfg = self.real
        self.assertNotEqual(
            MINE, tuple(self.real.smartRemove()),
            'one touch no longer writes, which is a bigger change than '
            '#413 asked for: check that repairing the policy by hand is '
            'still possible')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SMART_POLICY_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
