"""Changing the destination must be refused while a copy is running.

_change_destination() checked busy_reason() before opening the folder
chooser and never again. The chooser is asynchronous, so a scheduled copy
or one started from the window can begin while it is open: the new
destination was then written mid-copy, and the window refused the reload
afterwards, leaving the engine on one destination and the list on another.
The failure path was also the only `except Exception: pass` in the file.

The second half is the double notification: _save() emitted on_change()
and the two callers that follow it with on_change(reload=True) or
on_change(retention=True) made the window do two full passes of
_refresh_cron() + _update_hero() + render_files(), the first with the old
destination still in place.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import ui as ui_module  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class BusyParent:
    """Stands in for the main window: busy or not, on demand."""

    def __init__(self):
        self.reason = None

    def busy_reason(self):
        return self.reason


class SettingsSheetGuardTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')

        self.events = []
        self.sheet = SettingsSheet(
            self.app, on_change=lambda **kw: self.events.append(kw))
        self.addCleanup(self.sheet.destroy)

        self.parent = BusyParent()
        self.sheet.get_transient_for = lambda: self.parent

        # The folder chooser is captured so the test can answer it late,
        # which is the whole point: the answer arrives after the check.
        self.chosen = []
        self.original_chooser = ui_module.choose_folder
        ui_module.choose_folder = (
            lambda _parent, _title, callback: self.chosen.append(callback))
        self.addCleanup(self._restore)

        self.destination = str(Path(self.home.name, 'nuevo-destino'))
        Path(self.destination).mkdir(parents=True, exist_ok=True)

    def _restore(self):
        ui_module.choose_folder = self.original_chooser

    def _answer_chooser(self):
        self.assertTrue(self.chosen, 'the folder chooser never opened')
        self.chosen[-1](self.destination)

    def test_a_copy_started_while_choosing_stops_the_change(self):
        before = self.app.backend.destination_path()
        self.sheet._change_destination(None)
        # The copy starts while the chooser is open.
        self.parent.reason = 'Espera a que termine la operación en curso'
        self._answer_chooser()
        self.assertEqual(
            self.app.backend.destination_path(), before,
            'the destination was repointed in the middle of a copy')

    def test_the_change_goes_through_when_nothing_is_running(self):
        self.sheet._change_destination(None)
        self._answer_chooser()
        self.assertEqual(self.app.backend.destination_path(),
                         self.destination)

    def test_the_window_is_told_once_not_twice(self):
        self.sheet._change_destination(None)
        self.events.clear()
        self._answer_chooser()
        self.assertEqual(
            self.events, [{'reload': True}],
            'the window repainted twice, the first time with the old '
            'destination')

    def test_a_refusal_is_shown_and_not_swallowed(self):
        self.sheet._change_destination(None)
        failing = Path(self.home.name, 'no-escribible')
        # The folder exists and is outside the include list, so the refusal
        # comes from the setter: the destination itself is now checked for
        # existence and write access first.
        failing.mkdir()

        def refuse(_path):
            raise RuntimeError('destino de solo lectura')
        self.app.backend.set_destination_path = refuse
        self.destination = str(failing)
        self._answer_chooser()
        label = getattr(self.sheet, '_error_label', None)
        self.assertIsNotNone(label, 'the sheet has no error label any more')
        self.assertIn('destino de solo lectura', label.get_text())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SETTINGS_SHEET_GUARD_TESTS_PASSED')
    else:
        raise SystemExit(1)
