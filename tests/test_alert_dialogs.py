"""The sixteen alerts use Adw.AlertDialog where it exists (#316).

Second family of the dialog port, after the About box. These are the
confirmations: deleting a snapshot, restoring over files, quitting with a
backup running, trusting an SSH host key. The old ``Adw.MessageDialog``
was deprecated in libadwaita 1.6 in favour of ``Adw.AlertDialog``, which
arrived in 1.5 and is not a window.

The API is identical - same ``response`` signal, same ``add_response``,
``set_response_appearance``, ``set_close_response``,
``set_default_response``, ``set_extra_child``. What differs is everything
around it, and each difference below was measured rather than read off the
documentation:

    MessageDialog     AlertDialog
    -------------     -----------
    Gtk.Window        not a window: never a toplevel
    transient_for=    present(parent)
    modal=            modal within its parent, no property
    destroy()         force_close()        - the name
    emits nothing     emits the close response  - the behaviour
    response('x')     no emitter at all

The last two are the ones that bite. A sweep that renamed the class and
moved the parent would still have shipped an ``AttributeError`` on
``destroy()`` and a spurious ``cancel`` delivered to a handler, both on
the path where someone quits while a backup is running, and both only on
libadwaita 1.5 and newer - which is every supported system except Debian
12, the one this repository goes out of its way to keep.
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

from helpers import pump  # noqa: E402

# Every module that puts an alert on screen, with how many it puts there.
# The count is part of the test: a new alert built the deprecated way
# would otherwise pass unnoticed, since nothing here would look at it.
CALL_SITES = {
    'dialogs.py': 1,
    'encryption.py': 1,
    'prefs.py': 4,
    # 4 since #449: ask_host_key() builds a second, different alert for the
    # case where there is no fingerprint to compare, which offers no way to
    # trust the server.
    'ui.py': 4,
    'window.py': 6,
    'wizard.py': 1,
}




def source(name):
    return (ROOT / 'bitgnome' / name).read_text()


class WhichClassIsUsedTests(unittest.TestCase):
    """The new class where it exists, the old one where it does not."""

    def setUp(self):
        self.real = ui_module.Adw

    def tearDown(self):
        ui_module.Adw = self.real

    def test_it_picks_the_alert_dialog_where_libadwaita_has_one(self):
        self.assertIs(ui_module.alert_class(), Adw.AlertDialog)

    def test_it_falls_back_to_the_message_dialog_on_bookworm(self):
        """Debian 12 ships libadwaita 1.2.2, which has no AlertDialog.

        Substituting the module the way a 1.2 install would look, rather
        than deleting the attribute: gi.repository re-resolves names from
        the typelib, so ``del Adw.AlertDialog`` does not stay deleted.
        """
        ui_module.Adw = SimpleNamespace(MessageDialog=Adw.MessageDialog)
        self.assertIs(ui_module.alert_class(), Adw.MessageDialog)

    def test_it_is_asked_each_time_and_not_frozen_at_import(self):
        """A module constant could not be intercepted after import.

        Sixteen call sites share this, so if it were resolved once at
        import time no suite could pretend to be an older libadwaita, and
        the 1.2 path would never be exercised anywhere.
        """
        ui_module.Adw = SimpleNamespace(MessageDialog=Adw.MessageDialog)
        first = ui_module.alert_class()
        ui_module.Adw = self.real
        self.assertIsNot(first, ui_module.alert_class())


class TakingADialogAwayTests(unittest.TestCase):
    """ui.dismiss() must be silent on both classes.

    This is the asymmetry that a rename would have missed. Both branches
    run here: the old class exists on this machine - deprecated is not
    removed - so the claim about ``destroy()`` is measured and not
    assumed.
    """

    def test_the_new_dialog_is_closed_without_being_answered(self):
        window = Adw.Window()
        window.present()
        pump()
        dialog = Adw.AlertDialog(heading='h', body='b')
        dialog.add_response('cancel', 'C')
        dialog.set_close_response('cancel')
        heard = []
        dialog.connect('response', lambda _d, r: heard.append(r))
        dialog.present(window)
        pump()

        ui_module.dismiss(dialog)
        pump()

        self.assertEqual(
            heard, [],
            'taking the dialog off the screen answered it as well, so a '
            'backup finishing while the quit question is up would deliver '
            'a cancel and undo the quit the user asked for')
        self.assertIsNone(
            window.get_visible_dialog(),
            'the dialog is still presented, so the window it is inside '
            'can never close')

    def test_the_old_dialog_is_torn_down_the_way_it_has_to_be(self):
        """Adw.AlertDialog has no destroy() and Adw.MessageDialog has it.

            AttributeError: 'AlertDialog' object has no attribute 'destroy'
        """
        self.assertFalse(hasattr(Adw.AlertDialog, 'destroy'))
        self.assertFalse(hasattr(Adw.MessageDialog, 'force_close'))

        window = Gtk.Window()
        window.present()
        pump()
        dialog = Adw.MessageDialog(transient_for=window, modal=True,
                                   heading='h', body='b')
        dialog.add_response('cancel', 'C')
        dialog.set_close_response('cancel')
        heard = []
        dialog.connect('response', lambda _d, r: heard.append(r))
        dialog.present()
        pump()

        ui_module.dismiss(dialog)
        pump()

        self.assertEqual(heard, [])
        self.assertFalse(dialog.get_visible())

    def test_a_dialog_can_still_be_answered_after_being_dismissed(self):
        """The response is blocked for the call, not for good.

        Blocking handlers and forgetting to unblock them would leave a
        dialog that cannot be answered, which is worse than the bug this
        avoids and invisible to every other test here.
        """
        window = Adw.Window()
        window.present()
        pump()
        dialog = Adw.AlertDialog(heading='h', body='b')
        dialog.add_response('ok', 'OK')
        dialog.set_close_response('ok')
        heard = []
        dialog.connect('response', lambda _d, r: heard.append(r))
        dialog.present(window)
        pump()
        ui_module.dismiss(dialog)
        pump()

        dialog.emit('response', 'ok')
        self.assertEqual(
            heard, ['ok'],
            'the response handlers were left blocked, so this dialog is '
            'now deaf to the user')

    def test_it_does_not_care_which_class_it_was_handed(self):
        """Asked of the object, not worked out from a version number."""
        calls = []
        old = SimpleNamespace(destroy=lambda: calls.append('destroy'))
        ui_module.dismiss(old)
        self.assertEqual(calls, ['destroy'])


class TheCallSitesTests(unittest.TestCase):
    """None of the sixteen may build or present the deprecated shape."""

    def test_no_module_builds_the_deprecated_class_directly(self):
        for name in CALL_SITES:
            with self.subTest(module=name):
                self.assertNotIn(
                    'Adw.MessageDialog(', source(name),
                    f'{name} builds Adw.MessageDialog directly, so users '
                    'on libadwaita 1.6 and newer get a deprecated widget')

    def test_every_alert_still_goes_through_the_adapter(self):
        for name, expected in CALL_SITES.items():
            with self.subTest(module=name):
                found = source(name).count('alert_class()(')
                self.assertEqual(
                    found, expected,
                    f'{name} has {found} alerts and this test expects '
                    f'{expected}: either one was added the old way or the '
                    'count here is stale')

    def test_no_alert_is_given_a_parent_in_its_constructor(self):
        """transient_for= and modal= are ignored by Adw.AlertDialog.

        Silently: the code keeps running, the dialog shows up unparented,
        and on a toolkit that enforced it the restore confirmation would
        appear detached from the window that asked the question.
        """
        for name in CALL_SITES:
            tree = ast.parse(source(name))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                # alert_class()(...) - a call whose callee is itself a call
                callee = node.func
                if not isinstance(callee, ast.Call):
                    continue
                inner = callee.func
                attr = getattr(inner, 'attr', getattr(inner, 'id', None))
                if attr != 'alert_class':
                    continue
                names = [kw.arg for kw in node.keywords]
                with self.subTest(module=name, line=node.lineno):
                    self.assertNotIn('transient_for', names)
                    self.assertNotIn('modal', names)

    def test_no_alert_is_presented_without_a_parent(self):
        """present() with no arguments is an unparented dialog.

        The old class took the parent in the constructor, so a bare
        ``dialog.present()`` used to be correct and reads as correct
        still. This is the shape of the mistake that would survive a
        search-and-replace of the class name.
        """
        for name in CALL_SITES:
            tree = ast.parse(source(name))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef,
                                         ast.AsyncFunctionDef)):
                    continue
                body = ast.unparse(node)
                if 'alert_class()' not in body:
                    continue
                for call in ast.walk(node):
                    if not isinstance(call, ast.Call):
                        continue
                    func = call.func
                    if not isinstance(func, ast.Attribute):
                        continue
                    if func.attr != 'present' or call.args or call.keywords:
                        continue
                    # Only local names: self.something.present() is a real
                    # Adw.Window being shown - EncryptionSetupDialog in
                    # prefs.py - which takes no parent here and is not
                    # part of this family.
                    if not isinstance(func.value, ast.Name):
                        continue
                    self.fail(
                        f'{name}:{call.lineno} in {node.name}() presents a '
                        'dialog with no parent, next to an alert built '
                        'through the adapter')

    def test_the_schedule_notice_is_still_not_modal(self):
        """The one of the sixteen that was never modal.

        It shows the automatic backup schedule, read while looking at the
        window behind it. Making it modal would be a behaviour change
        smuggled in behind a deprecation fix, and the new classes are
        modal unless told otherwise.
        """
        tree = ast.parse(source('window.py'))
        found = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and \
                    func.attr == 'present_dialog':
                for kw in node.keywords:
                    if kw.arg == 'modal':
                        found.append(ast.literal_eval(kw.value))
        self.assertIn(
            False, found,
            'no dialog in window.py is presented with modal=False any '
            'more, so the automatic backup notice now blocks the window '
            'it is there to be read against')

    def test_nothing_tears_a_dialog_down_by_hand(self):
        """destroy() is a Gtk.Window method, so it goes through dismiss().

        Four call sites used it before this change, all of them on
        alerts. Keeping the count at zero is coarse - a legitimate
        destroy() on something else would trip it - but it is the check
        that would have caught the AttributeError this port introduced.

        ui.py is excluded because the one surviving destroy() lives
        inside dismiss(), which is the Debian 12 branch itself.
        """
        for path in sorted((ROOT / 'bitgnome').glob('*.py')):
            if path.name == 'ui.py':
                continue
            with self.subTest(module=path.name):
                self.assertNotIn(
                    '.destroy()', path.read_text(),
                    f'{path.name} destroys a widget directly; if it is a '
                    'dialog, Adw.AlertDialog has no destroy() and this is '
                    'an AttributeError on libadwaita 1.5 and newer')


class TheGuardKeepsTheFloorTests(unittest.TestCase):
    """Removing the guard drops Debian 12, so it is pinned here."""

    def guarded(self):
        return ui_floor.guarded_names(ast.parse(source('ui.py')))

    def test_the_alert_dialog_is_asked_for_and_not_assumed(self):
        self.assertIn(
            'Adw.AlertDialog', self.guarded(),
            'ui.py uses Adw.AlertDialog unguarded, so the libadwaita '
            'floor is now 1.5 and Debian 12 cannot run this')

    def test_the_declared_floor_did_not_move(self):
        self.assertEqual(ui_floor.floor(ui_floor.read_lock())['Adw'], '1.2')

    def test_the_fallback_class_is_still_what_the_lock_measures(self):
        """Adw.MessageDialog is unguarded on purpose: it is the 1.2 path.

        If it leaves the lock, the fallback has been deleted and the
        guard is decorative.
        """
        self.assertIn('Adw.MessageDialog', ui_floor.read_lock()['Adw'])

    def test_force_close_did_not_raise_the_floor_either(self):
        """It is 1.5 as well, reached through getattr for the same reason."""
        self.assertNotIn(
            'Adw.AlertDialog.force_close()', ui_floor.read_lock()['Adw'])


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ALERT_DIALOG_TESTS_PASSED')
    else:
        raise SystemExit(1)
