"""Dialogs use the libadwaita 1.5 classes without dropping Debian 12 (#316).

libadwaita 1.5 replaced the dialog windows with ``Adw.Dialog``, and 1.6
deprecated the ones it replaced. The replacements are not windows: they
have neither transient-for nor modal, and they take the parent in
``present()``. So the port is not a rename of a class - it moves the
parent at every call site.

Declaring libadwaita 1.5 would have dropped Debian 12, which ships 1.2 and
has none of the new classes. Shipping a package to a system where the
application cannot start is the bug #324 was about, a day old at the time
of writing, so instead the class is asked for and the old one is used
where it is missing - the same thing ui.py already does for
``Gtk.FileDialog`` on GTK 4.8.

These tests pin the adapter and the fact that the guard keeps the floor
where it is, because removing the guard is a one-line change that would
quietly take bookworm out of the supported set again.
"""
import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ui_floor  # noqa: E402
from bitgnome import ui as ui_module  # noqa: E402


class FakeDialog:
    """A dialog that is not a Gtk.Window, like the libadwaita 1.5 ones."""

    def __init__(self):
        self.presented = 0
        self.parent = 'never set'

    def present(self, parent=None):
        self.presented += 1
        self.parent = parent


class WhichClassIsUsedTests(unittest.TestCase):
    """The new class where it exists, the old one where it does not."""

    def setUp(self):
        self.real = ui_module.Adw

    def tearDown(self):
        ui_module.Adw = self.real

    def test_it_picks_the_dialog_on_a_libadwaita_that_has_one(self):
        if not hasattr(Adw, 'AboutDialog'):
            self.skipTest('this libadwaita is older than 1.5')
        self.assertIs(ui_module.about_class(), Adw.AboutDialog)

    def test_it_falls_back_to_the_window_where_the_dialog_is_missing(self):
        """The Debian 12 case, on a machine that has libadwaita 1.10.

        Not simulated by deleting the attribute: gi.repository modules
        resolve names out of the typelib on demand, so ``del
        Adw.AboutDialog`` is undone by the next lookup. Measured instead
        by giving ui.py a namespace that genuinely lacks the class, which
        is what 1.2 looks like from inside the function.
        """
        ui_module.Adw = SimpleNamespace(AboutWindow=Adw.AboutWindow)
        self.assertIs(ui_module.about_class(), Adw.AboutWindow)

    def test_deleting_the_attribute_would_not_have_proved_anything(self):
        """Pins the reason the test above is written the way it is.

        Somebody simplifying it back to a del would get a green test that
        measures nothing, which is worse than no test: it would report
        the fallback as working on a tree where it had been deleted.
        """
        if not hasattr(Adw, 'AboutDialog'):
            self.skipTest('this libadwaita is older than 1.5')
        try:
            del Adw.AboutDialog
        except AttributeError:
            pass
        self.assertTrue(
            hasattr(Adw, 'AboutDialog'),
            'gi stopped re-resolving deleted names, so the fallback test '
            'could now be written the obvious way')

    def test_whatever_it_returns_can_be_built_and_told_the_debug_info(self):
        """Both classes have to answer the same calls the app makes.

        Otherwise the fallback is a class that exists and then fails on
        the next line, which is worse than not having one.
        """
        dialog = ui_module.about_class()(application_name='Back In Time',
                                         version='0',
                                         license_type=Gtk.License.GPL_2_0)
        dialog.set_debug_info('a path and a version')
        self.assertEqual(dialog.get_debug_info(), 'a path and a version')
        self.assertEqual(dialog.get_application_name(), 'Back In Time')


class HowTheParentIsHandedOverTests(unittest.TestCase):
    """One function, two shapes, decided by what the object is."""

    def test_a_window_gets_the_parent_through_transient_for(self):
        parent = Gtk.Window()
        dialog = Adw.AboutWindow()
        ui_module.present_dialog(dialog, parent)
        self.assertIs(dialog.get_transient_for(), parent)
        self.assertTrue(dialog.get_modal())
        dialog.close()

    def test_a_dialog_gets_the_parent_through_present(self):
        parent = Gtk.Window()
        dialog = FakeDialog()
        ui_module.present_dialog(dialog, parent)
        self.assertEqual(dialog.presented, 1)
        self.assertIs(dialog.parent, parent,
                      'the parent never reached present(), so the new '
                      'dialog would appear detached from its window')

    def test_a_dialog_is_not_asked_for_a_modal_property_it_lacks(self):
        """Adw.Dialog has no modal at all: setting one would raise.

        The point of deciding by isinstance rather than by version is
        exactly this - the branch is chosen by what the object can do.
        """
        self.assertNotIn(
            'modal', {p.name for p in Adw.AboutDialog.list_properties()}
            if hasattr(Adw, 'AboutDialog') else {'modal'},
            'this libadwaita grew a modal property on dialogs, so the '
            'adapter should be reconsidered')

    def test_not_modal_stays_not_modal(self):
        """About was never modal, and Troubleshooting is read while working.

        A sweep that made every dialog modal would be a behaviour change
        hiding inside a deprecation fix.
        """
        parent = Gtk.Window()
        dialog = Adw.AboutWindow()
        ui_module.present_dialog(dialog, parent, modal=False)
        self.assertFalse(dialog.get_modal())
        dialog.close()

    def test_no_parent_is_not_an_error(self):
        """get_active_window() answers None before a window is mapped."""
        dialog = FakeDialog()
        ui_module.present_dialog(dialog, None)
        self.assertEqual(dialog.presented, 1)
        self.assertIsNone(dialog.parent)

    def test_it_returns_the_dialog_so_a_caller_can_keep_it(self):
        dialog = FakeDialog()
        self.assertIs(ui_module.present_dialog(dialog, None), dialog)


class TheCallSiteTests(unittest.TestCase):
    """app.py must not construct the About box the old way any more."""

    def source(self):
        return (ROOT / 'bitgnome' / 'app.py').read_text()

    def test_the_about_box_is_not_built_from_the_deprecated_class(self):
        self.assertNotIn(
            'Adw.AboutWindow(', self.source(),
            'app.py builds Adw.AboutWindow directly, so users on '
            'libadwaita 1.5 and newer get the deprecated widget')

    def test_the_about_box_does_not_pass_a_parent_to_the_constructor(self):
        """transient_for= there is silently ignored by the new class.

        Which is the trap in this port: the code keeps running, the
        argument does nothing, and the dialog shows up unparented.
        """
        tree = ast.parse(self.source())
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef) or node.name != '_about':
                continue
            for call in ast.walk(node):
                if not isinstance(call, ast.Call):
                    continue
                # present_dialog takes modal= on purpose: it is the thing
                # that knows which of the two shapes it is talking to.
                if isinstance(call.func, ast.Attribute) and \
                        call.func.attr == 'present_dialog':
                    continue
                names = [kw.arg for kw in call.keywords]
                self.assertNotIn(
                    'transient_for', names,
                    '_about still passes transient_for to a constructor, '
                    'and Adw.AboutDialog has no such property')
                self.assertNotIn('modal', names)
            return
        self.fail('app.py no longer has an _about method')

    def test_the_about_box_is_presented_through_the_adapter(self):
        self.assertIn(
            'present_dialog(', self.source(),
            'the About box is presented directly, so it cannot be '
            'handing the parent over both ways')


class TheGuardKeepsTheFloorTests(unittest.TestCase):
    """Removing the guard drops Debian 12, so it is checked here.

    tests/ui_floor.py from #324 ignores guarded names when it computes the
    floor. That is what lets the new classes be used without raising the
    declared minimum - and it means the guard is load-bearing for which
    distributions can install this at all.
    """

    def guarded(self):
        source = (ROOT / 'bitgnome' / 'ui.py').read_text()
        return ui_floor.guarded_names(ast.parse(source))

    def test_the_about_dialog_is_asked_for_and_not_assumed(self):
        self.assertIn(
            'Adw.AboutDialog', self.guarded(),
            'ui.py uses Adw.AboutDialog without checking for it, so the '
            'libadwaita floor is now 1.5 and Debian 12 cannot run this')

    def test_the_declared_floor_did_not_move(self):
        """Still 1.2, which is the whole point of doing it this way."""
        self.assertEqual(ui_floor.floor(ui_floor.read_lock())['Adw'], '1.2')

    def test_the_fallback_class_is_still_what_the_lock_measures(self):
        """Adw.AboutWindow is unguarded on purpose: it is the 1.2 path.

        If it ever disappears from the lock, the fallback has been
        deleted and the guard is decorative.
        """
        self.assertIn('Adw.AboutWindow', ui_floor.read_lock()['Adw'])


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DIALOG_PRESENTATION_TESTS_PASSED')
    else:
        raise SystemExit(1)
