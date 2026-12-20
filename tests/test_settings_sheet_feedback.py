"""The settings sheet must not claim a setting it did not write.

Three silent no-ops, all of them in handlers that mark the widget before
doing the work:

- _on_retention_changed() wrapped everything in `except Exception: pass`.
  Any failure in setRemoveOldSnapshots() left the pill on the retention
  that was clicked with nothing said, so the sheet showed a setting that
  the next open would silently undo. (It also used to look up
  `bitbase.TimeUnit` and refuse when it was absent. #307 removed that:
  handing the engine the member was itself the bug, the number is written
  now, and it does not come from bitbase at all.)

- _on_profile_chosen() returned without restoring the ToggleButton, which
  marks itself on click. Reachable today: with a copy running
  _parent_busy() refuses the change, and the list was left pointing at a
  profile the engine never switched to.

- The SSH fields save on 'leave', which fires on every focus change, so
  tabbing through the four fields wrote the configuration four times over
  with values nobody touched.

The widgets are reached through the tree rather than through the
attributes the fix adds, so the assertions run against the old code
instead of dying with AttributeError.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Gtk', '4.0')

from gi.repository import Gtk  # noqa: E402

from bitgnome import settings_sheet as sheet_module  # noqa: E402
from bitgnome import ui as ui_module  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class BusyParent:
    def __init__(self):
        self.reason = None

    def busy_reason(self):
        return self.reason


def walk(widget):
    """Every widget in the tree, the root first."""
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from walk(child)
        child = child.get_next_sibling()


def toggles_labelled(root, labels):
    """The ToggleButtons whose labels are exactly ``labels``.

    Used to find a control by what it says instead of by an attribute, so
    the test does not depend on the fix having stored it anywhere.
    """
    found = {}
    for widget in walk(root):
        if isinstance(widget, Gtk.ToggleButton) and widget.get_label() in labels:
            found.setdefault(widget.get_label(), widget)
    return found


def expander_labelled(root, needle):
    for widget in walk(root):
        if isinstance(widget, Gtk.Expander) and needle in (widget.get_label() or ''):
            return widget
    return None


def active_labels(buttons):
    return sorted(label for label, btn in buttons.items() if btn.get_active())


class SheetTestCase(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.events = []

    def build(self):
        sheet = SettingsSheet(self.app,
                              on_change=lambda **kw: self.events.append(kw))
        self.addCleanup(sheet.destroy)
        self.parent = BusyParent()
        sheet.get_transient_for = lambda: self.parent
        return sheet

    def error_text(self, sheet):
        label = getattr(sheet, '_error_label', None)
        if label is None:
            raise AssertionError('the sheet has no error label')
        return label.get_text()


RETENTION_LABELS = ('2 semanas', '1 año', '2 años', 'Siempre')


class RetentionFeedbackTests(SheetTestCase):
    """A retention that cannot be written must not stay on screen."""

    def _pills(self, sheet):
        pills = toggles_labelled(sheet, RETENTION_LABELS)
        self.assertEqual(len(pills), 4, 'the retention pills are not there')
        return pills

    def _click_an_inactive_one(self, pills):
        for label, btn in pills.items():
            if not btn.get_active():
                btn.emit('clicked')     # flips the state like a real click
                return label
        raise AssertionError('every pill was already active')

    def test_a_failed_change_is_reported(self):
        sheet = self.build()
        sheet.cfg.setRemoveOldSnapshots = self._boom
        self._click_an_inactive_one(self._pills(sheet))
        self.assertTrue(
            self.error_text(sheet),
            'the retention could not be written and nothing was said')

    def test_a_failed_change_is_undone_on_screen(self):
        sheet = self.build()
        pills = self._pills(sheet)
        before = active_labels(pills)
        sheet.cfg.setRemoveOldSnapshots = self._boom
        clicked = self._click_an_inactive_one(pills)
        self.assertEqual(
            active_labels(pills), before,
            f'the sheet still shows {clicked!r}, which was never written')

    def test_a_core_without_timeunit_can_still_set_the_retention(self):
        """Inverted by #307, on purpose: it no longer needs TimeUnit.

        This used to assert that the sheet declines when bitbase has no
        TimeUnit, which was the right behaviour for a sheet that handed
        the engine an enum member. Handing it the member was the bug: on
        1.5.5 it reaches an int setter that stores str() of it, so the
        config file held unit=TimeUnit.WEEK and the retention read back
        as the default of a year. The number is written now, which every
        engine stores, so an engine without TimeUnit is no longer a
        reason to refuse - and refusing was never necessary, since the
        number does not come from bitbase.

        Reporting a write that failed is still covered, by the two tests
        above: those break the write itself rather than the lookup.
        """
        sheet = self.build()
        original = sheet_module._backend.bitbase_module
        sheet_module._backend.bitbase_module = None
        self.addCleanup(setattr, sheet_module._backend, 'bitbase_module',
                        original)
        pills = self._pills(sheet)
        clicked = self._click_an_inactive_one(pills)
        self.assertFalse(
            self.error_text(sheet),
            'the retention was refused for a missing name that is no '
            'longer asked for')
        self.assertEqual(
            active_labels(pills), [clicked],
            'the retention was written and the sheet does not show it')

    def test_a_change_that_works_is_kept_and_notified(self):
        sheet = self.build()
        pills = self._pills(sheet)
        clicked = self._click_an_inactive_one(pills)
        self.assertEqual(active_labels(pills), [clicked])
        self.assertEqual(self.error_text(sheet), '')
        self.assertIn({'retention': True}, self.events)

    @staticmethod
    def _boom(*_args, **_kwargs):
        raise RuntimeError('the core refused')


class ProfileFeedbackTests(SheetTestCase):
    """The profile list must mark the profile that is actually active."""

    def setUp(self):
        super().setUp()
        cfg = self.app.backend.cfg
        existing = {name for _pid, name in self.app.backend.profiles()}
        if 'segundo' not in existing:
            cfg.addProfile('segundo')
        self.profiles = self.app.backend.profiles()
        if len(self.profiles) < 2:
            self.skipTest('a second profile could not be created')
        self.names = tuple(name for _pid, name in self.profiles)

    def _buttons(self, sheet):
        expander = expander_labelled(sheet, 'Perfiles')
        self.assertIsNotNone(expander, 'no profiles expander')
        expander.set_expanded(True)
        buttons = toggles_labelled(expander, self.names)
        self.assertEqual(len(buttons), len(self.names),
                         'not every profile has a button')
        return buttons

    def _click_the_other_one(self, sheet, buttons):
        current = sheet.backend.current_profile()
        name = dict(self.profiles)[current]
        for label, btn in buttons.items():
            if label != name:
                btn.emit('clicked')
                return label
        raise AssertionError('there is no other profile to click')

    def test_a_refused_change_leaves_the_right_profile_marked(self):
        sheet = self.build()
        buttons = self._buttons(sheet)
        before = active_labels(buttons)
        self.parent.reason = 'Copia en curso'
        clicked = self._click_the_other_one(sheet, buttons)
        self.assertEqual(
            active_labels(buttons), before,
            f'{clicked!r} is marked although the engine did not switch')

    def test_a_refused_change_still_says_why(self):
        sheet = self.build()
        buttons = self._buttons(sheet)
        self.parent.reason = 'Copia en curso'
        self._click_the_other_one(sheet, buttons)
        self.assertIn('Copia en curso', self.error_text(sheet))

    def test_a_failed_switch_is_reported_and_undone(self):
        sheet = self.build()
        buttons = self._buttons(sheet)
        before = active_labels(buttons)

        def boom(_pid):
            raise RuntimeError('the mount did not release')

        sheet.backend.set_current_profile = boom
        clicked = self._click_the_other_one(sheet, buttons)
        self.assertTrue(self.error_text(sheet),
                        'the profile switch failed and nothing was said')
        self.assertEqual(
            active_labels(buttons), before,
            f'{clicked!r} is marked although the switch raised')


class SshBlurTests(SheetTestCase):
    """Losing the focus is not a reason to rewrite the configuration."""

    def setUp(self):
        super().setUp()
        self.saves = []
        self.original_save = ui_module.save

        def counting_save(cfg):
            self.saves.append(cfg)
            return self.original_save(cfg)

        ui_module.save = counting_save
        self.addCleanup(setattr, ui_module, 'save', self.original_save)

    def _entries(self, sheet):
        expander = expander_labelled(sheet, 'SSH')
        self.assertIsNotNone(expander, 'no SSH expander')
        expander.set_expanded(True)
        entries = [w for w in walk(expander) if isinstance(w, Gtk.Entry)]
        self.assertGreaterEqual(len(entries), 4,
                                'the SSH fields are not there')
        return entries

    @staticmethod
    def _blur(entry):
        """Emit 'leave' on the focus controller the field carries."""
        controllers = entry.observe_controllers()
        for i in range(controllers.get_n_items()):
            controller = controllers.get_item(i)
            if isinstance(controller, Gtk.EventControllerFocus):
                controller.emit('leave')
                return
        raise AssertionError('the field has no focus controller')

    def test_tabbing_through_the_fields_writes_nothing(self):
        sheet = self.build()
        entries = self._entries(sheet)
        del self.saves[:]
        for entry in entries:
            self._blur(entry)
        self.assertEqual(
            len(self.saves), 0,
            'the configuration was written %d times without a change'
            % len(self.saves))

    def test_leaving_the_same_field_twice_writes_nothing(self):
        sheet = self.build()
        entry = self._entries(sheet)[0]
        del self.saves[:]
        self._blur(entry)
        self._blur(entry)
        self.assertEqual(len(self.saves), 0)

    def test_an_actual_change_is_still_saved(self):
        sheet = self.build()
        entries = self._entries(sheet)
        host = entries[0]
        del self.saves[:]
        host.set_text('nuevo.example')
        self._blur(host)
        self.assertEqual(len(self.saves), 1,
                         'a changed field was not saved')
        self.assertEqual(sheet.cfg.sshHost(), 'nuevo.example')

    def test_a_changed_field_is_saved_once_per_change(self):
        sheet = self.build()
        host = self._entries(sheet)[0]
        host.set_text('otro.example')
        self._blur(host)
        del self.saves[:]
        self._blur(host)
        self._blur(host)
        self.assertEqual(len(self.saves), 0,
                         'the same value was written again on every blur')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SETTINGS_SHEET_FEEDBACK_TESTS_PASSED')
    else:
        raise SystemExit(1)
