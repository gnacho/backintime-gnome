"""The destination must not land inside a folder being backed up unnoticed.

None of the three choosers (wizard, settings sheet, preferences) looked at
where the chosen folder sits, whether it exists, or whether it can be
written to: ``write_probe`` only ran on the encrypted path. So the backups
could be put inside the very tree they protect, and a read-only destination
was only found out when the first backup failed, hours later.

It does not recurse for ever: the core passes ``--exclude`` for its own
snapshot path, measured below against the installed 2.0 core. The damage is
the other one: every snapshot lives on the same disk as the originals, so
one failure loses both copies, and a restore puts the store back inside
itself.

The widgets are reached through the real handlers and ``ui.choose_folder``
is replaced by a capture, so the assertions describe what the user gets and
fail against the previous code instead of dying on a missing attribute.
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome import backend as _backend  # noqa: E402
from bitgnome import prefs as prefs_module  # noqa: E402
from bitgnome import settings_sheet as sheet_module  # noqa: E402
from bitgnome import wizard as wizard_module  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402
from bitgnome.wizard import FirstRunWizard  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402

CORE_SNAPSHOTS = '/usr/share/backintime/common/snapshots.py'


def inside(path, includes):
    """Call the check, saying what is missing when there is no check."""
    fn = getattr(_backend, 'destination_inside_include', None)
    assert fn is not None, \
        'the backend cannot tell that a destination sits inside an include'
    return fn(path, includes)


def write_problem(path):
    fn = getattr(_backend, 'destination_write_problem', None)
    assert fn is not None, \
        'the backend cannot tell that a destination cannot be written to'
    return fn(path)


class CoreBehaviourTests(unittest.TestCase):
    """The premise of the issue: no infinite recursion, so this is a warning."""

    def test_the_core_excludes_its_own_snapshot_path(self):
        body = Path(CORE_SNAPSHOTS)
        if not body.is_file():
            self.skipTest('the Back In Time core is not installed')
        text = body.read_text(errors='replace')
        self.assertIn('encode.exclude(self.config.snapshotsPath())', text,
                      'the core no longer excludes its own store: a '
                      'destination inside an include would recurse and this '
                      'would be a refusal, not a warning')


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'documentos').mkdir()
        (self.root / 'otro').mkdir()

    def test_a_folder_inside_an_include_is_found(self):
        destination = self.root / 'documentos' / 'copias'
        destination.mkdir()
        self.assertEqual(
            inside(str(destination), [(str(self.root / 'documentos'), 0)]),
            str(self.root / 'documentos'))

    def test_the_include_itself_is_found(self):
        source = str(self.root / 'documentos')
        self.assertEqual(inside(source, [(source, 0)]), source)

    def test_a_folder_outside_is_not(self):
        self.assertIsNone(
            inside(str(self.root / 'otro'),
                   [(str(self.root / 'documentos'), 0)]))

    def test_a_sibling_with_a_shared_prefix_is_not(self):
        # /home/nacho/documentos-viejos does not sit inside
        # /home/nacho/documentos, which naive string matching gets wrong.
        (self.root / 'documentos-viejos').mkdir()
        self.assertIsNone(
            inside(str(self.root / 'documentos-viejos'),
                   [(str(self.root / 'documentos'), 0)]))

    def test_a_trailing_slash_does_not_hide_the_overlap(self):
        destination = self.root / 'documentos' / 'copias'
        destination.mkdir()
        self.assertIsNotNone(
            inside(str(destination) + '/',
                   [(str(self.root / 'documentos') + '/', 0)]))

    def test_a_symlinked_source_does_not_hide_the_overlap(self):
        link = self.root / 'enlace'
        link.symlink_to(self.root / 'documentos')
        destination = self.root / 'documentos' / 'copias'
        destination.mkdir()
        self.assertIsNotNone(inside(str(destination), [(str(link), 0)]),
                             'a symlinked include hid the overlap')

    def test_an_included_file_is_skipped(self):
        # ftype 1 is a single file: nothing can sit inside it.
        target = self.root / 'documentos' / 'carta.odt'
        target.write_text('x')
        self.assertIsNone(inside(str(self.root / 'documentos' / 'copias'),
                                 [(str(target), 1)]))

    def test_an_empty_include_list_is_fine(self):
        self.assertIsNone(inside(str(self.root / 'otro'), []))
        self.assertIsNone(inside(str(self.root / 'otro'), None))

    def test_a_writable_folder_has_no_problem(self):
        self.assertEqual(write_problem(str(self.root / 'otro')), '')

    def test_a_missing_folder_is_reported(self):
        problem = write_problem(str(self.root / 'no-existe'))
        self.assertTrue(problem, 'a destination that does not exist passed')
        self.assertIn('no-existe', problem)

    def test_a_missing_folder_is_not_created(self):
        write_problem(str(self.root / 'no-existe'))
        self.assertFalse((self.root / 'no-existe').exists(),
                         'a typo was turned into a new folder')

    def test_a_read_only_folder_is_reported(self):
        locked = self.root / 'solo-lectura'
        locked.mkdir(mode=0o500)
        self.addCleanup(locked.chmod, 0o700)
        self.assertTrue(write_problem(str(locked)),
                        'a destination that cannot be written to passed')

    def test_the_probe_leaves_nothing_behind(self):
        folder = self.root / 'otro'
        write_problem(str(folder))
        self.assertEqual(list(folder.iterdir()), [])


class ChooserTestCase(unittest.TestCase):
    """Shared plumbing: an isolated home and a capture for choose_folder."""

    module = None

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.backend = self.app.backend
        self.cfg = self.backend.cfg
        if self.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.root = Path(self.home.name, 'datos')
        (self.root / 'copias').mkdir(parents=True)
        self.source = str(self.root)
        self.destination = str(self.root / 'copias')
        self.outside = str(Path(self.home.name, 'fuera'))
        Path(self.outside).mkdir()
        self.cfg.setInclude([(self.source, 0)])
        self.written = []
        self.backend.set_destination_path = self.written.append
        self.confirmations = []
        self.cancels = []
        self.chosen = []

    def capture_chooser(self, module):
        original = module.ui.choose_folder
        module.ui.choose_folder = \
            lambda _p, _t, on_path: self.chosen.append(on_path)
        self.addCleanup(setattr, module.ui, 'choose_folder', original)

    def capture_confirm(self, module):
        # Installed even when ui has no confirm() at all, so the tests below
        # fail on what the user gets instead of on a missing attribute.
        missing = object()
        original = getattr(module.ui, 'confirm', missing)

        def fake(_parent, _heading, body, _label, on_confirm,
                 on_cancel=None):
            self.confirmations.append((body, on_confirm))
            self.cancels.append(on_cancel)
            return None

        def restore():
            if original is missing:
                delattr(module.ui, 'confirm')
            else:
                module.ui.confirm = original

        module.ui.confirm = fake
        self.addCleanup(restore)

    def confirm_now(self):
        self.assertTrue(self.confirmations,
                        'the user was never asked, so there is nothing to '
                        'confirm')
        self.confirmations[-1][1]()

    def choose(self, path):
        self.assertTrue(self.chosen, 'the folder chooser was never opened')
        self.chosen[-1](path)


class SettingsSheetTests(ChooserTestCase):
    def sheet(self):
        sheet = SettingsSheet(self.app)
        self.addCleanup(sheet.destroy)
        sheet._save = lambda *a, **kw: True
        self.errors = []
        sheet._show_error = self.errors.append
        return sheet

    def setUp(self):
        super().setUp()
        self.capture_chooser(sheet_module)
        self.capture_confirm(sheet_module)

    def test_a_destination_inside_the_copy_is_not_written_silently(self):
        sheet = self.sheet()
        sheet._change_destination(None)
        self.choose(self.destination)
        self.assertEqual(
            self.written, [],
            'the destination inside a backed up folder was written with '
            'nothing said')
        self.assertTrue(self.confirmations,
                        'the user was never warned nor asked')

    def test_the_warning_names_the_folder(self):
        sheet = self.sheet()
        sheet._change_destination(None)
        self.choose(self.destination)
        self.assertTrue(self.confirmations, 'the user was never asked')
        self.assertIn(self.source, self.confirmations[-1][0])

    def test_confirming_writes_it(self):
        sheet = self.sheet()
        sheet._change_destination(None)
        self.choose(self.destination)
        self.confirm_now()
        self.assertEqual(self.written, [self.destination])

    def test_a_folder_outside_is_written_with_no_question(self):
        sheet = self.sheet()
        sheet._change_destination(None)
        self.choose(self.outside)
        self.assertEqual(self.written, [self.outside])
        self.assertEqual(self.confirmations, [])

    def test_a_read_only_destination_is_refused(self):
        locked = Path(self.home.name, 'bloqueada')
        locked.mkdir(mode=0o500)
        self.addCleanup(locked.chmod, 0o700)
        sheet = self.sheet()
        sheet._change_destination(None)
        self.choose(str(locked))
        self.assertEqual(self.written, [],
                         'a destination that cannot be written to was taken')
        self.assertTrue(self.errors, 'nothing was said about the read only '
                                     'destination')


class PreferencesTests(ChooserTestCase):
    def setUp(self):
        super().setUp()
        self.capture_confirm(prefs_module)
        self.backend.profile_mode = lambda: 'local'

    def prefs(self):
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        self.problems = []
        window._destination_problem = self.problems.append
        window._save = lambda *a, **kw: True
        return window

    def test_a_typed_destination_inside_the_copy_is_not_written(self):
        window = self.prefs()
        window.path_entry.set_text(self.destination)
        window.path_entry.emit('activate')
        self.assertEqual(self.written, [],
                         'preferences wrote a destination inside the copy')
        self.assertTrue(self.confirmations, 'the user was never asked')

    def test_confirming_in_preferences_writes_it(self):
        window = self.prefs()
        window.path_entry.set_text(self.destination)
        window.path_entry.emit('activate')
        self.confirm_now()
        self.assertEqual(self.written, [self.destination])

    def test_a_typed_folder_that_does_not_exist_is_refused(self):
        window = self.prefs()
        window.path_entry.set_text(str(Path(self.home.name, 'no-existe')))
        window.path_entry.emit('activate')
        self.assertEqual(self.written, [],
                         'preferences took a destination that does not exist')
        self.assertTrue(self.problems, 'nothing was said about it')

    def test_saying_no_puts_the_entry_back(self):
        # Leaving the entry on a path that was refused is the same mistake
        # as writing it: the screen shows a destination that is not stored.
        window = self.prefs()
        window.path_entry.set_text(self.destination)
        window.path_entry.emit('activate')
        self.assertTrue(self.confirmations, 'the user was never asked')
        cancel = self.cancels[-1]
        self.assertIsNotNone(cancel, 'saying no did nothing at all')
        cancel()
        self.assertEqual(window.path_entry.get_text(),
                         self.cfg.snapshotsPath(),
                         'the entry kept the destination that was refused')

    def test_a_folder_that_does_not_exist_puts_the_entry_back(self):
        window = self.prefs()
        window.path_entry.set_text(str(Path(self.home.name, 'no-existe')))
        window.path_entry.emit('activate')
        self.assertEqual(window.path_entry.get_text(),
                         self.cfg.snapshotsPath())

    def test_a_folder_outside_is_written(self):
        window = self.prefs()
        window.path_entry.set_text(self.outside)
        window.path_entry.emit('activate')
        self.assertEqual(self.written, [self.outside])


class WizardTests(ChooserTestCase):
    def setUp(self):
        super().setUp()
        self.capture_chooser(wizard_module)
        self.capture_confirm(wizard_module)
        self.backend.profile_mode = lambda: 'local'

    def wizard(self):
        wiz = FirstRunWizard(self.app, on_done=lambda *_a: None)
        self.addCleanup(wiz.destroy)
        wiz.folders = {self.source}
        wiz.step = 3        # the destination step
        wiz._render()
        return wiz

    def test_the_wizard_asks_before_taking_it(self):
        wiz = self.wizard()
        wiz._choose_destination(wiz_button(wiz))
        self.choose(self.destination)
        self.assertEqual(wiz.destination, '',
                         'the wizard took the destination inside the copy')
        self.assertTrue(self.confirmations, 'the wizard asked nothing')

    def test_confirming_in_the_wizard_takes_it(self):
        wiz = self.wizard()
        wiz._choose_destination(wiz_button(wiz))
        self.choose(self.destination)
        self.confirm_now()
        self.assertEqual(wiz.destination, self.destination)

    def test_a_folder_outside_needs_no_question(self):
        wiz = self.wizard()
        wiz._choose_destination(wiz_button(wiz))
        self.choose(self.outside)
        self.assertEqual(wiz.destination, self.outside)
        self.assertEqual(self.confirmations, [])

    def test_adding_the_parent_afterwards_is_caught_before_applying(self):
        # The folder list can be changed after the destination was chosen by
        # going back a step: the overlap appears with nobody looking.
        wiz = self.wizard()
        wiz.folders = {self.outside}
        wiz._choose_destination(wiz_button(wiz))
        self.choose(self.destination)
        self.assertEqual(wiz.destination, self.destination)
        wiz.folders = {self.source}
        # The crontab write at the end of the plain apply is not this
        # suite's business, and against the previous code the apply would
        # have reached it.
        self.backend.apply_automation = lambda: None
        self.assertFalse(wiz._apply(),
                         'the wizard applied a destination inside the copy')
        self.assertEqual(self.written, [],
                         'the apply went through and wrote the destination')


def wiz_button(wiz):
    """A button for _choose_destination to relabel."""
    from gi.repository import Gtk
    return Gtk.Button()


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DESTINATION_INSIDE_SOURCE_TESTS_PASSED')
    else:
        raise SystemExit(1)
