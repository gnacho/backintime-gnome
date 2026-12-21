"""The packages must not promise to run where the app cannot start (#324).

Measured with the published 0.5.9 .deb, which installs cleanly and then
crashes in _build_ui, before any window appears:

    Debian 12 bookworm   GTK 4.8.3, libadwaita 1.2.2
    Ubuntu 22.04 LTS     GTK 4.6,   libadwaita 1.1.7

      AttributeError: 'SearchEntry' object has no attribute
                      'set_placeholder_text'

Both satisfied what was declared - GTK >= 4.6 and libadwaita >= 1.1 -
while the code needs 4.10 and 1.2. gi.require_version pins the ABI and
not the minor version, so nothing complains at import and the failure
lands on whoever has the older library, which is nobody on the three
distributions this is tested against.

So the floor is checked here rather than remembered. It is computed from
the GIRs, where every class, enum and method carries the version it
arrived in, and kept in ui-floor.lock so the suite still has an answer on
a machine with no development files installed.
"""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ui_floor  # noqa: E402


class WhatThePackagesPromiseTests(unittest.TestCase):
    """Declared floor >= needed floor, for every package that versions it."""

    def setUp(self):
        self.needed = ui_floor.floor(ui_floor.read_lock())
        self.declared = ui_floor.declared()

    def test_both_namespaces_have_a_floor_at_all(self):
        self.assertEqual(sorted(self.needed), ['Adw', 'Gtk'],
                         'the lock no longer answers for both namespaces')

    def test_every_package_declares_a_floor(self):
        for namespace, places in sorted(self.declared.items()):
            for relative, version in sorted(places.items()):
                with self.subTest(namespace=namespace, package=relative):
                    self.assertIsNotNone(
                        version,
                        f'{relative} no longer declares a {namespace} '
                        f'version, so it would install anywhere and crash '
                        f'on whoever has an older one')

    def test_no_package_promises_a_version_that_is_too_old(self):
        for namespace, places in sorted(self.declared.items()):
            needed = self.needed[namespace]
            for relative, version in sorted(places.items()):
                with self.subTest(namespace=namespace, package=relative):
                    self.assertGreaterEqual(
                        ui_floor.as_tuple(version),
                        ui_floor.as_tuple(needed),
                        f'{relative} says {namespace} >= {version} is '
                        f'enough, and the code needs {needed}. Someone on '
                        f'{version} installs it and the app dies in '
                        f'_build_ui with an AttributeError. Either declare '
                        f'{needed} or stop using what needs it - run '
                        f'python3 tests/ui_floor.py to see the symbols')

    def test_declaring_more_than_the_floor_is_allowed(self):
        """The check is "at least", deliberately.

        The floor is what the code cannot do without; the declaration is
        what has actually been run. GTK 4.8 is stated as the baseline in
        both READMEs and is the oldest version the packages have been
        started on, while the measured floor is 4.6 - nothing here should
        push anybody to lower the declaration to a version that has never
        been tried.
        """
        for namespace, places in sorted(self.declared.items()):
            for relative, version in sorted(places.items()):
                with self.subTest(namespace=namespace, package=relative):
                    self.assertGreaterEqual(
                        ui_floor.as_tuple(version),
                        ui_floor.as_tuple(self.needed[namespace]))

    def test_the_two_packages_agree(self):
        """A floor fixed in one package and not the other is half a fix."""
        for namespace, places in sorted(self.declared.items()):
            versions = {ui_floor.as_tuple(v) for v in places.values() if v}
            with self.subTest(namespace=namespace):
                self.assertEqual(
                    len(versions), 1,
                    f'the deb and the rpm declare different {namespace} '
                    f'floors: {places}')


class WhatTheReadmesPromiseTests(unittest.TestCase):
    """Both READMEs state a baseline, and it has to be the declared one.

    This is not pedantry about documentation: the baseline in the README
    is why the FileDialog guard exists and why the SearchEntry setter was
    a bug rather than a choice. A README promising 4.8 over packages
    demanding 4.10 is how somebody spends an evening finding out that the
    guard they wrote was pointless.
    """

    PATTERNS = (
        (r'GTK (\d+\.\d+)\+ (?:and|y) libadwaita (\d+\.\d+)\+', 'requirements'),
        (r'\*\*(?:Base )?GTK (\d+\.\d+) / libadwaita (\d+\.\d+)', 'baseline'),
    )

    def readmes(self):
        root = Path(__file__).resolve().parents[1]
        return {name: (root / name).read_text()
                for name in ('README.md', 'README.es.md')}

    def test_both_readmes_state_the_same_baseline(self):
        import re
        seen = {}
        for name, text in sorted(self.readmes().items()):
            for pattern, where in self.PATTERNS:
                match = re.search(pattern, text)
                with self.subTest(readme=name, section=where):
                    self.assertIsNotNone(
                        match,
                        f'{name} no longer states a {where} baseline in the '
                        f'shape this checks, so nothing ties it to the '
                        f'packages')
                    seen.setdefault((match.group(1), match.group(2)),
                                    []).append(f'{name}:{where}')
        self.assertEqual(
            len(seen), 1,
            f'the READMEs state more than one baseline: '
            f'{ {k: v for k, v in seen.items()} }')

    def test_the_readme_baseline_is_what_the_packages_declare(self):
        import re
        declared = ui_floor.declared()
        text = self.readmes()['README.md']
        match = re.search(self.PATTERNS[0][0], text)
        self.assertIsNotNone(match)
        stated = {'Gtk': match.group(1), 'Adw': match.group(2)}
        for namespace, version in sorted(stated.items()):
            for relative, package_version in sorted(
                    declared[namespace].items()):
                with self.subTest(namespace=namespace, package=relative):
                    self.assertEqual(
                        ui_floor.as_tuple(package_version),
                        ui_floor.as_tuple(version),
                        f'the README says {namespace} {version} and '
                        f'{relative} declares {package_version}')

    def test_the_stated_baseline_covers_what_the_code_needs(self):
        import re
        needed = ui_floor.floor(ui_floor.read_lock())
        match = re.search(self.PATTERNS[0][0], self.readmes()['README.md'])
        for namespace, version in (('Gtk', match.group(1)),
                                   ('Adw', match.group(2))):
            with self.subTest(namespace=namespace):
                self.assertGreaterEqual(
                    ui_floor.as_tuple(version),
                    ui_floor.as_tuple(needed[namespace]),
                    f'the README promises {namespace} {version} and the '
                    f'code needs {needed[namespace]}')


class WhatTheCodeNeedsTests(unittest.TestCase):
    """The lock has to still describe the code.

    Without this the lock is a snapshot of the day it was written, and a
    newly used widget from a future release raises the real floor while
    the packages keep promising the old one - which is #324 exactly.
    """

    def test_the_lock_covers_every_symbol_the_code_uses(self):
        pinned = ui_floor.read_lock()
        used = ui_floor.used_symbols()
        for namespace, symbols in sorted(used.items()):
            gir = ui_floor.read_gir(namespace)
            for symbol in sorted(symbols):
                if symbol in pinned.get(namespace, {}):
                    continue
                with self.subTest(symbol=symbol):
                    if gir is None:
                        self.fail(
                            f'{symbol} is used in '
                            f'{sorted(set(symbols[symbol]))} and is not in '
                            f'ui-floor.lock, and {ui_floor.GIRS[namespace]} '
                            f'is not installed, so the version it needs '
                            f'cannot be checked here. Install the '
                            f'development files and run python3 '
                            f'tests/ui_floor.py --refresh')
                    since = ui_floor.version_of(gir, symbol)
                    self.assertIn(
                        since, (None, ''),
                        f'{symbol} arrived in {since} and is not in the '
                        f'lock, so nothing is checking that the packages '
                        f'declare it. Run python3 tests/ui_floor.py '
                        f'--refresh')

    def test_the_lock_has_nothing_the_code_stopped_using(self):
        """A stale entry can only hold the floor too high.

        Harmless for users and misleading for whoever reads it, which is
        how an exception list turns into noise.
        """
        pinned = ui_floor.read_lock()
        used = ui_floor.used_symbols()
        for namespace, symbols in sorted(pinned.items()):
            stale = sorted(set(symbols) - set(used.get(namespace, {})))
            with self.subTest(namespace=namespace):
                self.assertEqual(
                    stale, [],
                    f'the lock pins {namespace} symbols the code no longer '
                    f'uses: {stale}. Run python3 tests/ui_floor.py '
                    f'--refresh')

    def test_the_lock_agrees_with_the_girs_where_they_are_installed(self):
        """A pinned version that the GIR contradicts is worse than none."""
        pinned = ui_floor.read_lock()
        checked = 0
        for namespace, symbols in sorted(pinned.items()):
            gir = ui_floor.read_gir(namespace)
            if gir is None:
                continue
            for symbol, version in sorted(symbols.items()):
                with self.subTest(symbol=symbol):
                    self.assertEqual(
                        ui_floor.version_of(gir, symbol), version,
                        f'the lock says {symbol} arrived in {version} and '
                        f'the installed GIR disagrees')
                    checked += 1
        if not checked:
            self.skipTest('no GIRs installed to check the lock against')


class TheMeasurementItselfTests(unittest.TestCase):
    """The walk has to see a method on a widget, not just a class name.

    The crash in #324 was SearchEntry.set_placeholder_text(), a line with
    nothing in it naming GTK, so a check that only looked at Gtk.* names
    would have passed through it.
    """

    def symbols(self, source):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'sample.py').write_text(source)
            return ui_floor.used_symbols(folder)

    def test_it_sees_a_method_called_on_a_constructed_widget(self):
        found = self.symbols(
            'self.search = Gtk.SearchEntry()\n'
            'self.search.set_placeholder_text("x")\n')
        self.assertIn('SearchEntry.set_placeholder_text()', found['Gtk'])

    def test_it_sees_the_class_itself(self):
        found = self.symbols('dialog = Adw.MessageDialog(modal=True)\n')
        self.assertIn('Adw.MessageDialog', found['Adw'])

    def test_it_does_not_credit_a_method_to_the_wrong_class(self):
        found = self.symbols(
            'a = Gtk.SearchEntry()\n'
            'b = Gtk.Label()\n'
            'b.set_placeholder_text("x")\n')
        self.assertIn('Label.set_placeholder_text()', found['Gtk'])
        self.assertNotIn('SearchEntry.set_placeholder_text()', found['Gtk'])

    def test_a_guarded_symbol_is_not_a_floor(self):
        """hasattr with both branches written is the author having coped.

        This is the real case: ui.py asks for Gtk.FileDialog, which
        arrived in 4.10, and falls back to Gtk.FileChooserNative when it
        is absent. Counting it reported 4.10 as required while the 4.8
        path sat right underneath, which would have excluded Debian 12
        from the packages for no reason at all.
        """
        found = self.symbols(
            'if not hasattr(Gtk, "FileDialog"):\n'
            '    dialog = Gtk.FileChooserNative(title="t")\n'
            '    return dialog\n'
            'dialog = Gtk.FileDialog(title="t")\n')
        self.assertNotIn('Gtk.FileDialog', found['Gtk'])
        self.assertIn('Gtk.FileChooserNative', found['Gtk'])

    def test_a_guard_does_not_hide_its_methods_either(self):
        """The class is guarded, so what is called on it cannot count.

        Otherwise the floor would come back through the back door, as the
        version of a method on a class the code already knows may be
        missing.
        """
        found = self.symbols(
            'if hasattr(Adw, "AlertDialog"):\n'
            '    d = Adw.AlertDialog()\n'
            '    d.set_prefer_wide_layout(True)\n')
        self.assertNotIn('Adw.AlertDialog', found['Adw'])
        self.assertNotIn('AlertDialog.set_prefer_wide_layout()', found['Adw'])

    def test_an_unguarded_symbol_in_the_same_file_still_counts(self):
        """A guard on one name is not a licence for the rest of the file."""
        found = self.symbols(
            'if hasattr(Gtk, "FileDialog"):\n'
            '    pass\n'
            'entry = Gtk.SearchEntry()\n'
            'entry.set_placeholder_text("x")\n')
        self.assertIn('SearchEntry.set_placeholder_text()', found['Gtk'])

    def test_the_real_package_guards_the_file_dialog(self):
        """Measured against the shipped code, not against a sample.

        If this guard is ever removed, the floor jumps to 4.10 and the
        packaging check above is what should fail - but this says so in
        one line rather than leaving it to be inferred from a version.
        """
        import ast as ast_module
        source = (Path(__file__).resolve().parents[1] /
                  'bitgnome' / 'ui.py').read_text()
        self.assertIn(
            'Gtk.FileDialog',
            ui_floor.guarded_names(ast_module.parse(source)),
            'ui.py no longer checks for Gtk.FileDialog before using it, so '
            'the GTK floor is now 4.10 and Debian 12 cannot run this')

    def test_it_ignores_anything_outside_the_two_namespaces(self):
        found = self.symbols('x = Gio.Settings()\nx.get_boolean("k")\n')
        self.assertEqual(found['Gtk'], {})
        self.assertEqual(found['Adw'], {})

    def test_the_version_of_a_symbol_present_since_the_first_release(self):
        """'' rather than None: the GIR omits the attribute, it is not absent.

        Conflating the two would either drop a real symbol or pin
        everything at 4.0, and the difference is what lets the lock stay
        short.
        """
        gir = ui_floor.read_gir('Gtk')
        if gir is None:
            self.skipTest('no Gtk GIR installed')
        self.assertEqual(ui_floor.version_of(gir, 'Gtk.Label'), '')
        self.assertIsNone(ui_floor.version_of(gir, 'Gtk.NotAWidgetAtAll'))

    def test_a_newer_version_sorts_above_an_older_one(self):
        """4.10 > 4.6, which string comparison gets backwards.

        This is not hypothetical: '4.10' < '4.6' as text, and the whole
        check is a comparison between two of these.
        """
        self.assertGreater(ui_floor.as_tuple('4.10'), ui_floor.as_tuple('4.6'))
        self.assertGreater(ui_floor.as_tuple('1.10'), ui_floor.as_tuple('1.2'))


class TheRefreshIsByHandTests(unittest.TestCase):
    """A floor that recomputes itself pins nothing."""

    def test_the_suite_does_not_refresh_the_lock(self):
        text = (Path(__file__).resolve().parent / 'run_checks.py').read_text()
        self.assertNotIn(
            '--refresh', text,
            'run_checks.py refreshes the lock, so it would adopt whatever '
            'the local libraries offer and never fail')

    def test_the_lock_is_what_the_girs_say_right_now(self):
        """Running --refresh must not change the committed lock.

        Checked by running it in a copy rather than by reasoning, which
        also exercises the regenerator itself.
        """
        if any(ui_floor.read_gir(name) is None for name in ui_floor.GIRS):
            self.skipTest('no GIRs installed to regenerate from')
        before = ui_floor.LOCK.read_text()
        result = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parent /
                                 'ui_floor.py'), '--refresh'],
            capture_output=True, text=True)
        after = ui_floor.LOCK.read_text()
        if after != before:
            ui_floor.LOCK.write_text(before)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            after, before,
            'the committed lock is not what the installed GIRs say, so '
            'either it was edited by hand or the libraries moved')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('UI_FLOOR_TESTS_PASSED')
    else:
        raise SystemExit(1)
