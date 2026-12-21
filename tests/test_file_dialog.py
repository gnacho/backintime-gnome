"""Picking a path goes through Gtk.FileDialog, not the deprecated chooser.

``Gtk.FileChooserNative`` has been deprecated since GTK 4.10 and this tree
runs against 4.24. Four call sites used it: the two helpers in ui.py plus two
dialogs prefs.py built by hand, which is also why the same twenty lines
existed three times.

The dialogs cannot be opened for real here, so the tests substitute
``Gtk.FileDialog`` with a double that records how it was driven, and replace
``Gtk.FileChooserNative`` with a sentinel that fails loudly: a call site that
goes back to the deprecated class is reported as such instead of opening a
window in the middle of the suite.
"""
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import GLib, Gtk  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bitgnome import prefs as prefs_module  # noqa: E402
from bitgnome import ui as ui_module  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402
from tests.helpers import TestApp, isolated_home  # noqa: E402

GIR = Path('/usr/share/gir-1.0/Gtk-4.0.gir')


class FakeFile:
    def __init__(self, path):
        self._path = path

    def get_path(self):
        return self._path


class FakeDialog:
    """Stands in for Gtk.FileDialog: records the call, answers on demand."""

    built = []

    def __init__(self, **props):
        self.props = props
        self.picked = None
        self.answer = None
        self.error = None
        FakeDialog.built.append(self)

    def _run(self, name, parent, cancellable, callback):
        self.picked = name
        self.parent = parent
        self.cancellable = cancellable
        self.callback = callback

    def select_folder(self, parent, cancellable, callback):
        self._run('select_folder', parent, cancellable, callback)

    def open(self, parent, cancellable, callback):
        self._run('open', parent, cancellable, callback)

    def select_folder_finish(self, _result):
        return self._finish()

    def open_finish(self, _result):
        return self._finish()

    def _finish(self):
        if self.error is not None:
            raise self.error
        return self.answer

    def reply(self, path):
        self.answer = FakeFile(path)
        self.callback(self, object())

    def dismiss(self):
        # What GTK does when the window is closed: GTK_DIALOG_ERROR_DISMISSED
        # arrives as a raised GLib.Error, not as a None result.
        self.error = GLib.Error.new_literal(
            GLib.quark_from_string('gtk-dialog-error-quark'), 'Dismissed', 2)
        self.callback(self, object())


def no_native(*_args, **_kwargs):
    raise AssertionError('a deprecated Gtk.FileChooserNative was built')


def ask_for_a_file(*args):
    """ui.choose_file(), or a sentence saying why there is none.

    Without this the test would stop on an AttributeError, which says what
    is missing in the test rather than what is missing for the user.
    """
    helper = getattr(ui_module, 'choose_file', None)
    if helper is None:
        raise AssertionError(
            'there is no ui.choose_file(): every caller that needs a file '
            'builds a deprecated chooser of its own')
    return helper(*args)


class DialogBase(unittest.TestCase):
    def setUp(self):
        FakeDialog.built = []
        for name, double in (('FileDialog', FakeDialog),
                             ('FileChooserNative', no_native)):
            original = getattr(Gtk, name)
            setattr(Gtk, name, double)
            self.addCleanup(setattr, Gtk, name, original)
        self.paths = []

    def last(self):
        self.assertTrue(FakeDialog.built, 'no dialog was opened')
        return FakeDialog.built[-1]


class HelperTests(DialogBase):
    def test_a_folder_is_asked_for_with_select_folder(self):
        ui_module.choose_folder(None, 'Elegir carpeta', self.paths.append)
        dialog = self.last()
        self.assertEqual(dialog.picked, 'select_folder')
        self.assertEqual(dialog.props.get('title'), 'Elegir carpeta')
        dialog.reply('/tmp/elegida')
        self.assertEqual(self.paths, ['/tmp/elegida'])

    def test_a_file_is_asked_for_with_open(self):
        ask_for_a_file(None, 'Añadir archivo', self.paths.append)
        dialog = self.last()
        self.assertEqual(dialog.picked, 'open')
        dialog.reply('/tmp/un-archivo')
        self.assertEqual(self.paths, ['/tmp/un-archivo'])

    def test_the_dialog_is_modal(self):
        ui_module.choose_folder(None, 'Elegir carpeta', self.paths.append)
        self.assertTrue(self.last().props.get('modal'))

    def test_closing_it_changes_nothing_and_raises_nothing(self):
        ui_module.choose_folder(None, 'Elegir carpeta', self.paths.append)
        self.last().dismiss()
        self.assertEqual(self.paths, [],
                         'cancelling the chooser was taken as a choice')

    def test_a_location_with_no_local_path_is_not_used(self):
        """A remote GFile answers None to get_path().

        The old code called on_path(folder.get_path()) as soon as there was
        a file, so a location without a local path reached the setters as
        None and failed much further away from here.
        """
        ui_module.choose_folder(None, 'Elegir carpeta', self.paths.append)
        dialog = self.last()
        dialog.answer = FakeFile(None)
        dialog.callback(dialog, object())
        self.assertEqual(self.paths, [])


class PrefsRoutingTests(DialogBase):
    """The preferences window must not build its own chooser any more."""

    def setUp(self):
        super().setUp()
        self.home = isolated_home(self)
        self.app = TestApp()
        self.window = prefs_module.PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)

    def test_the_destination_button_opens_a_file_dialog(self):
        self.window._choose_snapshot_path()
        self.assertEqual(self.last().picked, 'select_folder')

    def test_the_chosen_destination_reaches_the_entry(self):
        destination = Path(self.home.name, 'destino')
        destination.mkdir()
        self.window._choose_snapshot_path()
        self.last().reply(str(destination))
        self.assertEqual(self.window.path_entry.get_text(), str(destination))

    def test_adding_a_folder_asks_for_a_folder(self):
        self.window._add_include(None, 0)
        self.assertEqual(self.last().picked, 'select_folder')

    def test_adding_a_file_asks_for_a_file(self):
        self.window._add_include(None, 1)
        self.assertEqual(self.last().picked, 'open')

    def test_what_is_added_keeps_the_type_of_the_button(self):
        """The type used to be derived from the dialog's action.

        It was ``0 if action == SELECT_FOLDER else 1``, so the button and
        the stored type were two decisions that had to agree; now the
        button carries the type the core stores and the dialog follows
        from it.
        """
        folder = Path(self.home.name, 'datos')
        folder.mkdir()
        self.window._add_include(None, 0)
        self.last().reply(str(folder))
        stored = dict(self.window.cfg.include())
        self.assertEqual(stored.get(str(folder)), 0,
                         'a folder was stored as if it were a file')


class DeprecationTests(unittest.TestCase):
    """The premise of the issue, measured against the installed GTK."""

    def test_the_class_really_is_deprecated(self):
        if not GIR.is_file():
            self.skipTest('the GTK introspection data is not installed')
        root = ET.parse(GIR).getroot()
        namespace = '{http://www.gtk.org/introspection/core/1.0}'
        found = [node for node in root.iter(f'{namespace}class')
                 if node.get('name') == 'FileChooserNative']
        self.assertTrue(found, 'GTK no longer ships FileChooserNative')
        self.assertEqual(found[0].get('deprecated'), '1')
        self.assertEqual(found[0].get('deprecated-version'), '4.10')

    def test_the_replacement_exists_here(self):
        self.assertTrue(hasattr(Gtk, 'FileDialog'),
                        f'GTK {Gtk.get_major_version()}.'
                        f'{Gtk.get_minor_version()} has no FileDialog')


class SourceTests(unittest.TestCase):
    def test_only_the_gtk_48_fallback_mentions_the_old_class(self):
        """One fallback, in one place, for the stated 4.8 baseline.

        Every other module has to go through the helpers: a call site of
        its own is how the deprecated class survived in three places.
        """
        for name in ('prefs.py', 'wizard.py', 'settings_sheet.py',
                     'encryption.py', 'window.py'):
            body = (ROOT / 'bitgnome' / name).read_text(errors='replace')
            self.assertNotIn(
                'FileChooserNative', body,
                f'{name} builds a deprecated chooser instead of calling '
                'ui.choose_folder() or ui.choose_file()')
        helpers = (ROOT / 'bitgnome' / 'ui.py').read_text(errors='replace')
        built = [line for line in helpers.splitlines()
                 if 'Gtk.FileChooserNative(' in line]
        self.assertEqual(len(built), 1, built)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('FILE_DIALOG_TESTS_PASSED')
    else:
        raise SystemExit(1)
