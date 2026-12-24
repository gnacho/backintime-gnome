"""Clearing a number field and clicking away must not change what is stored.

Emptying a spin button is what people do in order to type a different number,
and before #501 GTK turned the blank text into the field's lower bound and the
app wrote that down. Measured in Preferences, seven of the eleven fields moved
and the config file moved with them:

    Excluir archivos mayores de      antes=   500  vacio->     1
    Conservar una al mes durante     antes=    24  vacio->     0
    smartRemove en disco: (False, 2, 7, 4, 24) -> (False, 2, 7, 4, 0)

These tests assert on the stored value and, where it exists, on the config
file read back from disk, not on what the entry happens to be showing: a fix
that only repainted the text would otherwise pass while the file still held
the zero.

Three of the four obvious fixes do not work, so the harness has to pin the
behaviour rather than the mechanism. IF_VALID rescues 'abc' but not '', the
`input` signal cannot refuse the empty text, and by the time `value-changed`
runs GTK has already rewritten the text to '0'. Only `leave` still sees the
field as the user left it.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk  # noqa: E402

from helpers import TestApp, children, isolated_home, pump  # noqa: E402

from bitgnome import ui  # noqa: E402

# The ones that moved before the fix, by the upper bound of their adjustment,
# which is how they can be told apart without leaning on their visible titles.
SIZE_LIMIT = 999999
PORT = 65535
OLDER_THAN = 9999
SMART_KEEP = 999


def walk(widget, out=None):
    """Every widget under this one, the dialog included."""
    out = [] if out is None else out
    out.append(widget)
    for child in children(widget):
        walk(child, out)
    return out


def spins_of(window):
    return [w for w in walk(window) if isinstance(w, Gtk.SpinButton)]


def spin_with_upper(window, upper, value=None):
    for spin in spins_of(window):
        if int(spin.get_adjustment().get_upper()) != upper:
            continue
        if value is None or spin.get_value_as_int() == value:
            return spin
    return None


class EmptiedFieldTests(unittest.TestCase):
    """Preferences, which is where the seven affected fields live."""

    def setUp(self):
        self.home = isolated_home(self)
        from bitgnome.prefs import PreferencesWindow
        self.app = TestApp()
        self.app.backend.cfg.setSnapshotsMode('local')
        self.app.backend.cfg.save()
        self.window = PreferencesWindow(self.app)
        self.window.present()
        pump(16)
        self.spins = spins_of(self.window)

    def tearDown(self):
        self.window.close()
        pump(8)

    # -- the premise of every other test in this file ---------------------

    def test_the_focus_can_be_moved_between_two_fields(self):
        """Without a real focus change there is nothing here to measure.

        Preferences is an Adw.Dialog, so the window-level set_focus() does
        not reach its widgets; grab_focus() does, and the focus lands on the
        Text inside the spin button rather than on the spin itself.
        """
        self.assertGreaterEqual(len(self.spins), 2,
                                'Preferences should still have number fields')
        first, second = self.spins[0], self.spins[1]
        self.assertTrue(first.grab_focus(), 'the first field refused focus')
        pump(8)
        focused = self.window.get_focus()
        self.assertIsNotNone(focused, 'nothing holds the focus')
        self.assertTrue(
            focused is first or focused.get_ancestor(Gtk.SpinButton) is first,
            'the focus did not land inside the first field')
        self.assertTrue(second.grab_focus(), 'the second field refused focus')
        pump(8)
        moved = self.window.get_focus()
        self.assertTrue(
            moved is second or moved.get_ancestor(Gtk.SpinButton) is second,
            'the focus did not move to the second field')

    def test_leaving_a_field_still_sees_the_text_the_user_left(self):
        """The distinction the fix depends on, asserted rather than assumed.

        `leave` arrives before GTK converts the text, `value-changed` after:

            leave          texto=''     valor=24
            value-changed  texto='0'    valor=0
        """
        spin = self.spins[0]
        seen = []
        controller = Gtk.EventControllerFocus()
        controller.connect(
            'leave', lambda *_a: seen.append(('leave', spin.get_text())))
        spin.add_controller(controller)
        spin.grab_focus()
        pump(6)
        spin.set_text('')
        pump(4)
        self.spins[1].grab_focus()
        pump(10)
        self.assertTrue(seen, 'leaving the field told nobody')
        self.assertEqual(
            seen[0][1].strip(), '',
            'by the time leave ran, the blank text was already gone')

    # -- the field that changes what gets backed up ------------------------

    def _empty_and_leave(self, spin):
        """Clear a field and move on, which is the way into the defect."""
        other = next(s for s in self.spins if s is not spin)
        spin.grab_focus()
        pump(6)
        spin.set_text('')
        pump(4)
        other.grab_focus()
        pump(10)
        return spin.get_value_as_int()

    def test_emptying_the_size_limit_keeps_its_megabytes(self):
        spin = spin_with_upper(self.window, SIZE_LIMIT)
        self.assertIsNotNone(spin, 'the size limit field is gone')
        before = spin.get_value_as_int()
        self.assertEqual(before, 500, 'the default limit is no longer 500 MB')
        self.assertEqual(
            self._empty_and_leave(spin), before,
            'an emptied size limit fell to 1 MB, which excludes almost '
            'everything in a home directory')

    def test_emptying_the_port_keeps_it(self):
        spin = spin_with_upper(self.window, PORT)
        self.assertIsNotNone(spin, 'the SSH port field is gone')
        before = spin.get_value_as_int()
        self.assertEqual(self._empty_and_leave(spin), before,
                         'an emptied port fell to 1')

    def test_emptying_the_expiry_field_keeps_it(self):
        spin = spin_with_upper(self.window, OLDER_THAN)
        self.assertIsNotNone(spin, 'the expiry field is gone')
        before = spin.get_value_as_int()
        self.assertEqual(self._empty_and_leave(spin), before,
                         'an emptied expiry period fell to 0')

    # -- the config file, which is what the scheduled backup reads ---------

    def _on_disk(self):
        from bitgnome.backend import Backend
        cfg = Backend().cfg
        return cfg.smartRemove(), cfg.removeOldSnapshots()

    def test_emptying_a_retention_field_leaves_the_config_file_alone(self):
        """The one that matters: the value has to not reach the disk.

        Emptying only «Conservar una al mes durante», which is what happens
        when the 24 is deleted in order to type 36, used to write
        (False, 2, 7, 4, 0) over (False, 2, 7, 4, 24).
        """
        spin = spin_with_upper(self.window, SMART_KEEP, value=24)
        self.assertIsNotNone(spin, 'the monthly retention field is gone')
        before = self._on_disk()
        self.assertEqual(before[0][4], 24,
                         'the monthly default is no longer 24')
        self._empty_and_leave(spin)
        pump(10)
        self.assertEqual(
            self._on_disk(), before,
            'emptying a retention field rewrote the config file')

    def test_no_field_in_preferences_changes_when_it_is_emptied(self):
        """All eleven, so the next field added inherits the guard.

        Seven of them moved before the fix, and the four that did not were
        only spared because their value already equalled their lower bound.
        """
        before_disk = self._on_disk()
        moved = []
        for index, spin in enumerate(self.spins):
            other = self.spins[(index + 1) % len(self.spins)]
            before = spin.get_value_as_int()
            spin.grab_focus()
            pump(6)
            spin.set_text('')
            pump(4)
            other.grab_focus()
            pump(8)
            after = spin.get_value_as_int()
            if after != before:
                moved.append('field #%d: %d -> %d' % (index, before, after))
        self.assertEqual(moved, [],
                         'emptied fields changed value: %s' % '; '.join(moved))
        pump(10)
        self.assertEqual(self._on_disk(), before_disk,
                         'emptying the fields rewrote the config file')

    # -- and none of the above at the cost of what does work ---------------

    def test_a_zero_typed_on_purpose_is_still_accepted(self):
        """The guard refuses blank text, not the number zero.

        A deliberate zero arrives as the text '0', so it is still a value the
        user chose and it still has to go through.
        """
        spin = spin_with_upper(self.window, SMART_KEEP, value=24)
        self.assertIsNotNone(spin, 'the monthly retention field is gone')
        other = next(s for s in self.spins if s is not spin)
        spin.grab_focus()
        pump(6)
        spin.set_text('0')
        pump(4)
        other.grab_focus()
        pump(10)
        self.assertEqual(spin.get_value_as_int(), 0,
                         'a zero the user typed was thrown away')

    def test_a_number_typed_normally_is_still_saved(self):
        spin = spin_with_upper(self.window, SMART_KEEP, value=24)
        self.assertIsNotNone(spin, 'the monthly retention field is gone')
        other = next(s for s in self.spins if s is not spin)
        spin.grab_focus()
        pump(6)
        spin.set_text('36')
        pump(4)
        other.grab_focus()
        pump(10)
        self.assertEqual(spin.get_value_as_int(), 36,
                         'a number typed into the field never arrived')


class GuardTests(unittest.TestCase):
    """The guard on its own, where the edge cases are cheap to reach."""

    def setUp(self):
        self.home = isolated_home(self)
        self.window = Gtk.Window()
        box = Gtk.Box()
        self.spin = Gtk.SpinButton(
            adjustment=Gtk.Adjustment(value=24, lower=0, upper=999,
                                      step_increment=1))
        ui.keep_number_when_emptied(self.spin)
        self.other = Gtk.Entry()
        box.append(self.spin)
        box.append(self.other)
        self.window.set_child(box)
        self.window.present()
        pump(16)

    def tearDown(self):
        self.window.close()
        pump(8)

    def _type_and_leave(self, text):
        self.spin.set_value(24)
        self.window.set_focus(self.spin)
        pump(8)
        self.spin.set_text(text)
        pump(6)
        self.window.set_focus(self.other)
        pump(10)
        return self.spin.get_value_as_int()

    def test_a_blank_field_keeps_the_value(self):
        self.assertEqual(self._type_and_leave(''), 24)

    def test_a_field_with_only_spaces_keeps_the_value(self):
        self.assertEqual(self._type_and_leave('   '), 24)

    def test_a_number_still_gets_through(self):
        self.assertEqual(self._type_and_leave('36'), 36)

    def test_a_deliberate_zero_still_gets_through(self):
        self.assertEqual(self._type_and_leave('0'), 0)

    def test_a_number_past_the_maximum_is_still_clamped(self):
        """IF_VALID would have broken this, which is why it was rejected."""
        self.assertEqual(self._type_and_leave('999999'), 999)

    def test_an_unguarded_field_is_the_one_that_loses_the_value(self):
        """The premise, on the same widget, so the guard is what differs.

        Without this the harness cannot tell «the guard works» from «GTK
        stopped doing the thing», and every assertion above would keep
        passing if the defect quietly went away on its own.
        """
        bare = Gtk.SpinButton(adjustment=Gtk.Adjustment(
            value=24, lower=0, upper=999, step_increment=1))
        other = Gtk.Entry()
        box = Gtk.Box()
        box.append(bare)
        box.append(other)
        window = Gtk.Window()
        window.set_child(box)
        window.present()
        pump(16)
        bare.set_value(24)
        window.set_focus(bare)
        pump(8)
        bare.set_text('')
        pump(6)
        window.set_focus(other)
        pump(10)
        self.assertEqual(
            bare.get_value_as_int(), 0,
            'GTK no longer turns a blank field into the lower bound, so the '
            'guard is pinning behaviour that nothing needs any more')
        window.close()
        pump(8)


if __name__ == '__main__':
    unittest.main(verbosity=2)
