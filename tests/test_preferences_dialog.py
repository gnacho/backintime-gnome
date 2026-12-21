"""Preferences is an Adw.Dialog where libadwaita has one (#316).

Third and last family of the dialog port. This one is a base class, which
makes it different from the other two in a way that matters: a class
statement runs at import time, so there is no later moment at which the
base could be chosen. ``bitgnome.prefs`` picks it once, and a test that
wants the other branch has to reload the module.

It is also the family with the most call sites by far - twenty test files
construct it - and the one where the differences are least like a rename:

    PreferencesWindow          PreferencesDialog
    -----------------          -----------------
    Gtk.Window                 not a window
    transient_for=             present(parent)
    default-width/height       content-width/height
    get_application()          does not have it

The size properties are the good kind of difference: each class refuses
the other's spelling with a TypeError, so that one cannot be shipped by
accident. The two below can.
"""
import ast
import importlib
import sys
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, GLib, Gtk  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ui_floor  # noqa: E402
from bitgnome import prefs as prefs_module  # noqa: E402
from bitgnome import ui as ui_module  # noqa: E402


def pump(iterations=150):
    context = GLib.MainContext.default()
    for _ in range(iterations):
        context.iteration(False)


def source(name):
    return (ROOT / 'bitgnome' / name).read_text()


class WhichBaseIsUsedTests(unittest.TestCase):
    """The dialog where it exists, the window where it does not."""

    def setUp(self):
        self.real = ui_module.Adw

    def tearDown(self):
        ui_module.Adw = self.real
        # Put the module back the way the rest of the file expects it.
        importlib.reload(prefs_module)

    def test_it_picks_the_dialog_on_a_libadwaita_that_has_one(self):
        self.assertIs(ui_module.preferences_base(), Adw.PreferencesDialog)

    def test_the_class_really_is_built_on_what_the_adapter_answered(self):
        """Not just the adapter in isolation: the class that ships."""
        self.assertTrue(
            issubclass(prefs_module.PreferencesWindow,
                       Adw.PreferencesDialog),
            'PreferencesWindow is not an Adw.PreferencesDialog here, so '
            'the deprecated window is what users of libadwaita 1.6 and '
            'newer get')

    def test_reloading_against_a_1_2_libadwaita_gives_the_window(self):
        """Debian 12 has no PreferencesDialog, and this is that branch.

        Reloaded rather than patched: the base class was already chosen
        when this module was imported, so patching after the fact would
        measure nothing. That is also why the adapter cannot be asked
        again later the way alert_class() is.
        """
        ui_module.Adw = SimpleNamespace(
            PreferencesWindow=Adw.PreferencesWindow)
        self.assertIs(ui_module.preferences_base(), Adw.PreferencesWindow)

        reloaded = importlib.reload(prefs_module)
        self.assertTrue(
            issubclass(reloaded.PreferencesWindow, Adw.PreferencesWindow),
            'the class did not follow the adapter on a libadwaita without '
            'PreferencesDialog, so bookworm gets an import error instead '
            'of a window')


class HowTheSizeIsAskedForTests(unittest.TestCase):
    """default-width on a window, content-width on a dialog."""

    def test_each_class_is_given_the_spelling_it_has(self):
        self.assertEqual(
            ui_module.size_kwargs(Adw.PreferencesWindow, 820, 640),
            {'default_width': 820, 'default_height': 640})
        self.assertEqual(
            ui_module.size_kwargs(Adw.PreferencesDialog, 820, 640),
            {'content_width': 820, 'content_height': 640})

    def test_the_properties_it_names_exist_on_the_class_it_names(self):
        """Spelled from memory once, which is why this is measured."""
        for cls in (Adw.PreferencesWindow, Adw.PreferencesDialog):
            have = {p.name for p in cls.list_properties()}
            for key in ui_module.size_kwargs(cls, 1, 1):
                with self.subTest(cls=cls.__name__, key=key):
                    self.assertIn(key.replace('_', '-'), have)

    def test_neither_class_would_accept_the_other_spelling(self):
        """The reassuring half of this port: a TypeError, not silence."""
        with self.assertRaises(TypeError):
            Adw.PreferencesDialog(title='p', default_width=820)
        with self.assertRaises(TypeError):
            Adw.PreferencesWindow(title='p', content_width=820)

    def test_the_window_that_ships_is_the_size_it_asked_to_be(self):
        """End to end, through whichever base this machine resolved."""
        window = prefs_module.PreferencesWindow(
            SimpleNamespace(backend=SimpleNamespace(cfg=None, error=''),
                            get_active_window=lambda: None))
        self.addCleanup(ui_module.dismiss, window)
        if isinstance(window, Gtk.Window):
            self.assertEqual(tuple(window.get_default_size()), (820, 640))
        else:
            self.assertEqual(
                (window.get_content_width(), window.get_content_height()),
                (820, 640))


class TakingItAwayTests(unittest.TestCase):
    """ui.dismiss() has to cope with a dialog that has no response."""

    def test_a_dialog_with_no_response_signal_is_closed_anyway(self):
        """Adw.PreferencesDialog has no response signal at all.

        ui.dismiss() blocks that signal before closing, which is what
        keeps an alert from answering itself on the way out. Looking it up
        here returns zero. Blocking by an id of zero is harmless as it
        happens - measured, it neither raises nor warns - so the check in
        dismiss() is there to say what is meant, and this test is about
        the dialog going away either way.
        """
        from gi.repository import GObject
        dialog = Adw.PreferencesDialog(title='p')
        self.assertEqual(
            GObject.signal_lookup('response', type(dialog)), 0,
            'Adw.PreferencesDialog grew a response signal, so dismiss() '
            'can block it like the alerts and the branch under test here '
            'is no longer the one being taken')
        parent = Adw.Window()
        parent.present()
        pump()
        dialog.present(parent)
        pump()
        self.assertIsNotNone(parent.get_visible_dialog())

        ui_module.dismiss(dialog)
        pump()

        self.assertIsNone(
            parent.get_visible_dialog(),
            'the preferences dialog is still presented, so the window it '
            'is inside can never close')

    def test_visibility_is_not_how_you_ask_whether_it_is_on_screen(self):
        """Pinned because it is a trap, not because the app relies on it.

        Measured on this machine:

            Adw.PreferencesWindow     Adw.PreferencesDialog
              constructed  False        constructed  True
              presented    True         presented    True
              closed       False        closed       True

        get_visible() is a Gtk.Widget property and means "not hidden", not
        "on screen". Anything using it to mean "preferences is open"
        becomes a test that passes unconditionally - including the
        assertion that it closed. The question to ask is the parent's
        get_visible_dialog(), the same one the alerts needed.
        """
        dialog = Adw.PreferencesDialog(title='p')
        self.assertTrue(
            dialog.get_visible(),
            'an unpresented Adw.Dialog now reports itself invisible; if '
            'libadwaita fixed this, the warning in this test and in the '
            'suites around it can be relaxed')
        parent = Adw.Window()
        parent.present()
        pump()
        dialog.present(parent)
        pump()
        ui_module.dismiss(dialog)
        pump()
        self.assertTrue(
            dialog.get_visible(),
            'a closed Adw.Dialog now reports itself invisible; see above')


class TheParentOfSomethingThatStillWantsAWindowTests(unittest.TestCase):
    """Not everything downstream of Preferences became a dialog.

    The file choosers are Gtk, and the guided encryption setup is an
    Adw.Window this application defines itself. Both really do want a
    Gtk.Window and say so:

        TypeError: argument self: Expected Gtk.Window, but got
                   bitgnome.prefs.PreferencesWindow

    which is what choosing a destination from Preferences raised once
    Preferences stopped being a window. It was not found by reading the
    call sites - nothing there mentions a window - but by running the
    suite, which is the argument for doing this family last.
    """

    def test_a_window_is_its_own_answer(self):
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        self.assertIs(ui_module.window_for(window), window)

    def test_a_presented_dialog_answers_with_the_window_it_is_in(self):
        parent = Adw.Window()
        parent.present()
        pump()
        dialog = Adw.PreferencesDialog(title='p')
        dialog.present(parent)
        pump()
        self.addCleanup(ui_module.dismiss, dialog)
        self.assertIs(ui_module.window_for(dialog), parent)

    def test_an_unpresented_dialog_says_it_has_no_window(self):
        """None, which the choosers accept and means unparented.

        Honest rather than convenient: a dialog that is not on screen is
        not inside anything, and inventing a parent here would put the
        chooser on a window the user is not looking at.
        """
        self.assertIsNone(
            ui_module.window_for(Adw.PreferencesDialog(title='p')))
        self.assertIsNone(ui_module.window_for(None))

    def test_gtk_really_refuses_a_dialog_as_a_chooser_parent(self):
        """The premise, on both shapes of chooser.

        Worth measuring rather than asserting from the traceback: this is
        the reason window_for() exists, and if some future GTK accepts a
        widget here then the resolution is merely tidy rather than
        load-bearing.
        """
        dialog = Adw.PreferencesDialog(title='p')
        with self.assertRaises(TypeError):
            Gtk.FileChooserNative(title='t', transient_for=dialog)
        if hasattr(Gtk, 'FileDialog'):
            with self.assertRaises(TypeError):
                Gtk.FileDialog(title='t').select_folder(
                    dialog, None, lambda *a: None)

    def test_a_chooser_opened_from_preferences_is_given_a_window(self):
        """What the call site hands over, without opening anything.

        No suite covered this: the ones that exercise the destination
        chooser stub it out above this line, so removing the resolution
        left them green while the real path raised. Measured by standing
        in for Gtk.FileDialog and reading the parent it is given.
        """
        seen = []

        class FakeFileDialog:
            def __init__(self, **kwargs):
                pass

            def select_folder(self, parent, cancellable, callback):
                seen.append(parent)

            def select_folder_finish(self, result):
                return None

        with mock.patch.object(ui_module.Gtk, 'FileDialog', FakeFileDialog):
            dialog = Adw.PreferencesDialog(title='p')
            ui_module.choose_folder(dialog, 'Elegir', lambda path: None)
            self.assertEqual(
                seen, [None],
                'an unpresented dialog was handed to the chooser as a '
                'parent, which GTK refuses with a TypeError')

            seen.clear()
            parent = Adw.Window()
            parent.present()
            pump()
            dialog = Adw.PreferencesDialog(title='p')
            dialog.present(parent)
            pump()
            self.addCleanup(ui_module.dismiss, dialog)
            ui_module.choose_folder(dialog, 'Elegir', lambda path: None)
            self.assertEqual(
                seen, [parent],
                'the chooser was not given the window Preferences is '
                'inside, so it opens detached from it')

    def test_the_choosers_resolve_the_parent_instead_of_passing_it_on(self):
        text = source('ui.py')
        self.assertIn('    parent = window_for(parent)', text)

    def test_the_guided_setup_resolves_its_parent_too(self):
        self.assertIn('transient_for=ui.window_for(parent)',
                      source('encryption.py'))


class TheThreeFamiliesMoveTogetherTests(unittest.TestCase):
    """The combination that would break cannot happen, and here is why.

    Preferences opens four alerts of its own, so one of these is a real
    pairing rather than a tidy one:

        Adw.MessageDialog(transient_for=Adw.PreferencesDialog(...))
        TypeError: argument self: Expected Gtk.Window

    An old alert cannot sit inside a new Preferences. It never has to,
    because Adw.AlertDialog, Adw.AboutDialog and Adw.PreferencesDialog all
    arrived in libadwaita 1.5 - the same release - so the three adapters
    always answer from the same side of the fence. That is a fact about
    libadwaita rather than about this code, which is exactly why it is
    worth pinning: nothing in ui.py enforces it.
    """

    def test_the_old_alert_really_cannot_live_in_the_new_preferences(self):
        with self.assertRaises(TypeError):
            Adw.MessageDialog(transient_for=Adw.PreferencesDialog(title='p'),
                              heading='h', body='b')

    def test_all_three_new_classes_appeared_in_the_same_release(self):
        gir = ui_floor.read_gir('Adw')
        if gir is None:
            self.skipTest('the libadwaita GIR is not installed here')
        versions = {name: gir[name][0]
                    for name in ('AlertDialog', 'AboutDialog',
                                 'PreferencesDialog')}
        self.assertEqual(
            set(versions.values()), {'1.5'},
            f'the three dialog classes no longer share a since version: '
            f'{versions}. The adapters answer independently, so a '
            'libadwaita with one and not another would pair an old alert '
            'with a new Preferences, which GTK refuses')

    def test_the_adapters_all_agree_on_this_machine(self):
        """Measured rather than reasoned: same side, whichever side.

        On libadwaita 1.2 all three answer with the deprecated class; on
        1.5 and newer all three answer with the new one. A mixture is the
        broken state and this says which one is in force.
        """
        new = (issubclass(ui_module.preferences_base(), Gtk.Window),
               issubclass(ui_module.alert_class(), Gtk.Window),
               issubclass(ui_module.about_class(), Gtk.Window))
        self.assertEqual(
            len(set(new)), 1,
            'the adapters disagree about which libadwaita this is: '
            f'preferences/alert/about are windows: {new}')


class TheCallSiteTests(unittest.TestCase):
    """app.py is the only place in the application that opens it."""

    def test_it_is_not_presented_without_a_parent(self):
        tree = ast.parse(source('app.py'))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef) or \
                    node.name != '_advanced_preferences':
                continue
            body = ast.unparse(node)
            self.assertIn(
                'present_dialog(', body,
                'preferences is presented directly, so the parent is '
                'either passed twice or not at all')
            self.assertNotIn(
                'PreferencesWindow(self).present()', body,
                'present() with no argument leaves the dialog unparented, '
                'and says nothing about it')
            return
        self.fail('app.py no longer has _advanced_preferences')

    def test_the_constructor_is_not_given_a_parent_or_a_modal_flag(self):
        """Adw.PreferencesDialog has neither property.

        Unlike the size, these two are not refused - they are simply not
        there, and GObject would raise only because they are unknown. The
        window accepted both, so this is the line of the old constructor
        that had to move rather than be translated.
        """
        tree = ast.parse(source('prefs.py'))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or \
                    node.name != 'PreferencesWindow':
                continue
            for call in ast.walk(node):
                if not isinstance(call, ast.Call):
                    continue
                func = call.func
                if not (isinstance(func, ast.Name) and func.id == 'super') \
                        and not (isinstance(func, ast.Attribute)
                                 and isinstance(func.value, ast.Call)):
                    continue
            init = ast.unparse(node)
            self.assertNotIn('transient_for=', init)
            self.assertNotIn('modal=True', init)
            return
        self.fail('prefs.py no longer defines PreferencesWindow')

    def test_the_base_is_resolved_once_and_reused_for_the_size(self):
        """The same object answers both questions, or they can disagree.

        Asking the adapter twice - once for the base, once for which
        spelling of the size to use - would be two chances to get a
        different answer, and the failure mode is a TypeError in the
        constructor on whichever machine disagreed.
        """
        text = source('prefs.py')
        self.assertIn('_BASE = ui.preferences_base()', text)
        self.assertIn('class PreferencesWindow(_BASE)', text)
        self.assertIn('ui.size_kwargs(_BASE,', text)


class TheGuardKeepsTheFloorTests(unittest.TestCase):
    """This is the family that would have dropped bookworm outright."""

    def guarded(self):
        return ui_floor.guarded_names(ast.parse(source('ui.py')))

    def test_the_preferences_dialog_is_asked_for_and_not_assumed(self):
        self.assertIn(
            'Adw.PreferencesDialog', self.guarded(),
            'ui.py names Adw.PreferencesDialog unguarded, so the '
            'libadwaita floor is 1.5 and Debian 12 cannot import prefs.py '
            'at all - not a deprecation warning, an ImportError at start')

    def test_the_declared_floor_did_not_move(self):
        self.assertEqual(ui_floor.floor(ui_floor.read_lock())['Adw'], '1.2')

    def test_the_fallback_class_is_reached_without_a_guard(self):
        """Unguarded on purpose: it is the 1.2 path.

        Unlike Adw.AboutWindow and Adw.MessageDialog this one does not
        appear in the lock, and that is correct rather than a gap - the
        GIR gives it no `version` attribute at all, so it has existed
        since libadwaita 1.0 and cannot raise a floor of 1.2:

            AboutWindow        since 1.2   deprecated 1.6
            MessageDialog      since 1.2   deprecated 1.6
            PreferencesDialog  since 1.5
            PreferencesWindow  since -     deprecated 1.6

        What matters here is that it is still named, and named outside a
        guard, because that is the branch bookworm takes.
        """
        self.assertNotIn('Adw.PreferencesWindow', self.guarded())
        self.assertIn('Adw.PreferencesWindow', source('ui.py'))

    def test_no_deprecated_dialog_class_is_used_outside_the_adapter(self):
        """All three families, in one place, now that they are done.

        Read with ast rather than as text: the modules are allowed to
        explain in a comment which class they end up with, and one of them
        does. What is not allowed is reaching for it.
        """
        old = {'MessageDialog', 'AboutWindow', 'PreferencesWindow'}
        for path in sorted((ROOT / 'bitgnome').glob('*.py')):
            if path.name == 'ui.py':
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, ast.Attribute):
                    continue
                if node.attr not in old:
                    continue
                if isinstance(node.value, ast.Name) and \
                        node.value.id == 'Adw':
                    self.fail(
                        f'{path.name}:{node.lineno} uses Adw.{node.attr}, '
                        'deprecated since libadwaita 1.6; the guarded '
                        'adapters in ui.py are how the old classes are '
                        'reached')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PREFERENCES_DIALOG_TESTS_PASSED')
    else:
        raise SystemExit(1)
