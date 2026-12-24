"""The age policy must write its own switch, not the smart-remove one.

In ``_autoremove_page()`` the name ``sw`` was assigned twice in the same
scope: once for the age policy row and again, further down, for the smart
remove row. ``save_old`` reads that name *when it runs*, which is always
after the second binding, so every write of the age policy carried the
state of the smart remove switch (#512).

Measured, one process per case: turning automatic deletion off left the
switch off on screen and the engine still deleting, turning it on did not
turn it on, and adjusting the number of days flipped the policy in
whichever direction happened to be wrong. The engine is not at fault -
``setRemoveOldSnapshots()`` writes what it is given, which the premise
tests below pin.

Nothing in this file deletes a snapshot: the policy is read back from the
config, never applied.
"""
import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gtk  # noqa: E402

from bitgnome import ui as _ui  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402

from helpers import TestApp, first_child, isolated_home  # noqa: E402

DAY = 20
PACKAGE = Path(__file__).resolve().parents[1] / 'bitgnome'


def find_widget(widget, predicate):
    if predicate(widget):
        return widget
    child = first_child(widget)
    while child is not None:
        found = find_widget(child, predicate)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


# --------------------------------------------------------------- premise
class CoreBehaviourTests(unittest.TestCase):
    """The engine stores the flag it is handed.

    Without this the suite below could pass while blaming the frontend for
    something the core does, or fail for a reason that has nothing to do
    with the shadowed name.
    """

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg

    def test_the_engine_stores_an_enabled_policy(self):
        self.cfg.setRemoveOldSnapshots(True, 7, DAY)
        enabled, value, _unit = self.cfg.removeOldSnapshots()
        self.assertTrue(enabled, 'the core did not store an enabled policy')
        self.assertEqual(value, 7)

    def test_the_engine_stores_a_disabled_policy(self):
        self.cfg.setRemoveOldSnapshots(False, 7, DAY)
        enabled, _value, _unit = self.cfg.removeOldSnapshots()
        self.assertFalse(enabled, 'the core did not store a disabled policy')


class RowPremiseTests(unittest.TestCase):
    """The row shows what is stored, which is what made this invisible."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg

    def _open(self, age, smart):
        self.cfg.setRemoveOldSnapshots(age, 10, DAY)
        self.cfg.setSmartRemove(smart, 2, 7, 4, 12)
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    def test_the_age_switch_reflects_what_is_stored(self):
        for stored in (True, False):
            with self.subTest(stored=stored):
                window = self._open(age=stored, smart=not stored)
                switch, _spin, _drop = _controls(self, window)
                self.assertEqual(
                    switch.get_active(), stored,
                    'the age switch does not show the stored policy, so the '
                    'rest of this file would be measuring the wrong thing')

    def test_adjusting_the_days_writes_the_value(self):
        """Otherwise the two spin tests below assert over a dead control."""
        window = self._open(age=True, smart=False)
        _switch, spin, _drop = _controls(self, window)
        spin.set_value(7)
        _enabled, value, _unit = self.cfg.removeOldSnapshots()
        self.assertEqual(value, 7,
                         'the spin writes nothing, so measuring what it does '
                         'to the enabled flag proves nothing')

    def test_changing_the_unit_writes_the_unit(self):
        """Same for the dropdown: a dead control cannot flip a policy."""
        window = self._open(age=True, smart=False)
        _switch, _spin, drop = _controls(self, window)
        before = self.cfg.removeOldSnapshots()[2]
        drop.set_selected(0 if drop.get_selected() else 1)
        after = self.cfg.removeOldSnapshots()[2]
        self.assertNotEqual(
            int(getattr(after, 'value', after)),
            int(getattr(before, 'value', before)),
            'the unit dropdown writes nothing')

    def test_the_smart_switch_reflects_what_is_stored(self):
        """The neighbour row is pinned too, with the age policy opposite.

        Not "the two rows hold different widgets": measured, giving both
        rows the same switch makes GTK refuse the second parent, so that
        state cannot be reached and asserting it proves nothing.
        """
        for stored in (True, False):
            with self.subTest(stored=stored):
                window = self._open(age=not stored, smart=stored)
                self.assertEqual(
                    _smart_switch(self, window).get_active(), stored,
                    'the smart remove switch does not show the stored smart '
                    'policy')


def _row(case, window, title):
    row = find_widget(window, lambda w: isinstance(w, Adw.ActionRow)
                      and w.get_title() == title)
    case.assertIsNotNone(row, 'the %r row is not there' % title)
    return row


def _controls(case, window):
    row = _row(case, window, 'Eliminar instantáneas más antiguas de')
    return (find_widget(row, lambda w: isinstance(w, Gtk.Switch)),
            find_widget(row, lambda w: isinstance(w, Gtk.SpinButton)),
            find_widget(row, lambda w: isinstance(w, Gtk.DropDown)))


def _smart_switch(case, window):
    row = _row(case, window, 'Eliminación inteligente')
    return find_widget(row, lambda w: isinstance(w, Gtk.Switch))


# ---------------------------------------------------------- the defect
class AgeSwitchTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg

    def _open(self, age, smart):
        self.cfg.setRemoveOldSnapshots(age, 10, DAY)
        self.cfg.setSmartRemove(smart, 2, 7, 4, 12)
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    def _age_enabled(self):
        enabled, _value, _unit = self.cfg.removeOldSnapshots()
        return bool(enabled)

    # The default profile: age deletion on, smart remove off.
    def test_adjusting_the_days_does_not_turn_deletion_off(self):
        window = self._open(age=True, smart=False)
        _switch, spin, _drop = _controls(self, window)
        spin.set_value(7)
        self.assertTrue(
            self._age_enabled(),
            'changing the number of days switched automatic deletion off '
            'while the switch on screen stayed on')

    def test_adjusting_the_days_does_not_turn_deletion_on(self):
        window = self._open(age=False, smart=True)
        _switch, spin, _drop = _controls(self, window)
        spin.set_value(7)
        self.assertFalse(
            self._age_enabled(),
            'changing the number of days switched automatic deletion on, so '
            'snapshots start being removed under a policy nobody enabled')

    def test_changing_the_unit_does_not_turn_deletion_off(self):
        window = self._open(age=True, smart=False)
        _switch, _spin, drop = _controls(self, window)
        drop.set_selected(0 if drop.get_selected() else 1)
        self.assertTrue(
            self._age_enabled(),
            'picking another unit switched automatic deletion off')

    def test_the_switch_turns_deletion_on(self):
        window = self._open(age=False, smart=False)
        switch, _spin, _drop = _controls(self, window)
        switch.set_active(True)
        self.assertTrue(
            self._age_enabled(),
            'the switch was turned on and the policy stayed off: the engine '
            'deletes nothing while the window says it will')

    def test_the_switch_turns_deletion_off(self):
        window = self._open(age=True, smart=True)
        switch, _spin, _drop = _controls(self, window)
        switch.set_active(False)
        self.assertFalse(
            self._age_enabled(),
            'automatic deletion was switched off and the engine keeps '
            'deleting copies on every backup')

    # ------------------------------------------------- the neighbour row
    def test_the_smart_switch_still_writes_its_own_policy(self):
        # age=stored on purpose. With age opposite, a handler reading the
        # wrong switch writes the expected value by coincidence and the
        # test sees nothing - measured, that version passed with
        # save_smart reading the age switch.
        for stored in (True, False):
            with self.subTest(stored=stored):
                window = self._open(age=stored, smart=stored)
                _smart_switch(self, window).set_active(not stored)
                self.assertEqual(
                    bool(self.cfg.smartRemove()[0]), not stored,
                    'the smart remove switch stopped writing its own state')

    def test_touching_the_age_row_leaves_smart_remove_alone(self):
        window = self._open(age=True, smart=True)
        _switch, spin, _drop = _controls(self, window)
        spin.set_value(7)
        self.assertTrue(
            bool(self.cfg.smartRemove()[0]),
            'the age row wrote over the smart remove policy')


# ------------------------------------------------------- the shape of it
def _names_of(target):
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        names = []
        for element in target.elts:
            names.extend(_names_of(element))
        return names
    if isinstance(target, ast.Starred):
        return _names_of(target.value)
    return []


def _rebound_in_body(node):
    """Names assigned in ``node``'s own body, not inside its closures."""
    found = {}

    def walk(current):
        for child in ast.iter_child_nodes(current):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                                  ast.Lambda, ast.ClassDef)):
                continue
            if isinstance(child, ast.Assign):
                for target in child.targets:
                    for name in _names_of(target):
                        found.setdefault(name, []).append(child.lineno)
            elif isinstance(child, (ast.AugAssign, ast.AnnAssign)):
                for name in _names_of(child.target):
                    found.setdefault(name, []).append(child.lineno)
            walk(child)

    walk(node)
    return found


def _own_names(func):
    names = {a.arg for a in func.args.args}
    names |= {a.arg for a in func.args.kwonlyargs}
    if func.args.vararg:
        names.add(func.args.vararg.arg)
    if func.args.kwarg:
        names.add(func.args.kwarg.arg)
    for sub in ast.walk(func):
        if isinstance(sub, ast.Assign):
            for target in sub.targets:
                names.update(_names_of(target))
        elif isinstance(sub, (ast.AugAssign, ast.AnnAssign)):
            names.update(_names_of(sub.target))
        elif isinstance(sub, (ast.For, ast.AsyncFor, ast.comprehension)):
            names.update(_names_of(sub.target))
        elif isinstance(sub, (ast.Global, ast.Nonlocal)):
            names.update(sub.names)
        elif isinstance(sub, ast.ExceptHandler) and sub.name:
            names.add(sub.name)
        elif isinstance(sub, (ast.With, ast.AsyncWith)):
            for item in sub.items:
                if item.optional_vars is not None:
                    names.update(_names_of(item.optional_vars))
    return names


def shadowed_reads(source, filename):
    """Closures reading a name their function rebinds after the ``def``.

    Exposed as a function so the gate can run it over a mutated copy of the
    source: with ``smart_sw`` renamed back to ``sw`` it answers exactly one
    entry, which is what makes a zero here worth asserting.
    """
    findings = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        rebound = _rebound_in_body(node)
        for sub in ast.walk(node):
            if sub is node or not isinstance(sub, ast.FunctionDef):
                continue
            own = _own_names(sub)
            for name in {n.id for n in ast.walk(sub)
                         if isinstance(n, ast.Name)
                         and isinstance(n.ctx, ast.Load)}:
                if name in own or name not in rebound:
                    continue
                later = [ln for ln in rebound[name] if ln > sub.lineno]
                if later:
                    findings.append('%s: %s -> %s (line %d) reads %r, '
                                    'rebound at %s'
                                    % (filename, node.name, sub.name,
                                       sub.lineno, name, later))
    return findings


class ClosureShadowTests(unittest.TestCase):
    """No handler may read a name its function rebinds further down.

    The fix is one rename, so without this the next person to add a second
    switch, spin or row to a page reintroduces it. Measured over the whole
    package rather than one function: with the fix in place there are no
    other cases, so the budget is zero and not a list of exceptions.
    """

    def test_no_handler_reads_a_name_rebound_later(self):
        findings = []
        for path in sorted(PACKAGE.glob('*.py')):
            findings.extend(shadowed_reads(path.read_text(), path.name))
        self.assertEqual(
            findings, [],
            'a nested handler reads a name its function assigns again '
            'later, so at runtime it reads the second one:\n  '
            + '\n  '.join(findings))

    def test_the_check_catches_the_defect_it_was_written_for(self):
        source = (PACKAGE / 'prefs.py').read_text()
        self.assertIn('smart_sw', source,
                      'the smart remove switch was renamed; this premise '
                      'test needs updating')
        findings = shadowed_reads(source.replace('smart_sw', 'sw'),
                                  'prefs.py')
        self.assertEqual(
            len(findings), 1,
            'the check no longer sees #512 when it is put back, so a zero '
            'from it means nothing: %r' % (findings,))
        self.assertIn('save_old', findings[0])


if __name__ == '__main__':
    unittest.main(verbosity=0)
