"""A check that promises to reject line breaks has to reject all of them.

``profile_name_problem()`` rejected ``'\\n'``, ``'='``, ``'['`` and ``']'``
and said so: «El nombre no puede llevar «=», «[», «]» ni saltos de línea».
A carriage return is a line break and went through, came back from the
config file as the ``'\\n'`` the check exists to keep out, and the name was
then drawn on two lines, so the row was twice as tall as its neighbours -
measured:

    normal       leido='Trabajo de oficina'
       label 'Trabajo de oficina' alto=18 lineas=1
    con retorno  leido='Trabajo\\nde oficina'
       label 'Trabajo\\nde oficina' alto=36 lineas=2

Which characters really split it was measured one by one, because both
obvious answers are wrong: ``'\\n'`` alone misses ``'\\r'``, U+2028 and
U+2029, and ``str.splitlines()`` also reports ``'\\v'``, ``'\\f'``, FS, GS,
RS and NEL, none of which split anything here. So the rule is the three
measured characters, and the tests below hold it to both halves of that:
the breakers are rejected and the harmless ones are not (#525).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gtk  # noqa: E402

from bitgnome import backend as backend_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402

from helpers import TestApp, isolated_home, pump  # noqa: E402

# Measured: these are drawn on two lines.
BREAKERS = ('\n', '\r', '\u2028', '\u2029')
# Measured: these are not, however much str.splitlines() says otherwise.
HARMLESS = ('\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', '\t')


class NameCheckTestCase(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.backend = self.app.backend
        self.backend.cfg.setSnapshotsMode('local')
        self.backend.cfg.save()
        self.path = Path(self.backend.config_path())
        self.clean = self.path.read_text()

    def fresh(self):
        """A backend reading the config as it is on disk right now."""
        self.path.write_text(self.clean)
        backend = Backend()
        if backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        return backend


# --------------------------------------------------------------- premise
class PremiseTests(NameCheckTestCase):
    def test_pango_splits_on_every_breaker(self):
        """Without this the rule below is a guess about the toolkit."""
        for char in BREAKERS:
            label = Gtk.Label(label='Tra' + char + 'bajo')
            pump(1)
            self.assertEqual(
                label.get_layout().get_line_count(), 2,
                'Pango does not split on %r, so rejecting it would be a '
                'rule about nothing' % char)

    def test_pango_does_not_split_on_the_harmless_ones(self):
        for char in HARMLESS:
            label = Gtk.Label(label='Tra' + char + 'bajo')
            pump(1)
            self.assertEqual(
                label.get_layout().get_line_count(), 1,
                'Pango splits on %r after all, so it belongs in the '
                'rejected set' % char)

    def test_splitlines_is_not_the_rule(self):
        """The shortcut rejects six characters that change nothing.

        The tab is not one of them - ``splitlines()`` leaves it alone - so
        it is not part of this claim, only of the one above.
        """
        for char in [c for c in HARMLESS if c != '\t']:
            self.assertGreater(
                len(('Tra' + char + 'bajo').splitlines()), 1,
                'str.splitlines() no longer over-reports %r, so the comment '
                'explaining why it is not used needs revisiting' % char)

    def test_a_text_field_does_not_filter_the_character(self):
        """If GTK dropped it, the defect would not be reachable at all."""
        row = Adw.EntryRow(title='Nombre')
        row.set_text('Tra\rbajo')
        pump(1)
        self.assertEqual(row.get_text(), 'Tra\rbajo',
                         'the toolkit filters the character, so nothing can '
                         'reach the check this way')
        entry = Gtk.Entry()
        entry.get_buffer().insert_text(0, 'Tra\rbajo', 8)
        pump(1)
        self.assertEqual(entry.get_text(), 'Tra\rbajo',
                         'a paste cannot carry the character after all')


# ------------------------------------------------------------ the check
class CheckTests(NameCheckTestCase):
    def test_every_breaker_is_rejected(self):
        for char in BREAKERS:
            self.assertIsNotNone(
                self.backend.profile_name_problem('Tra' + char + 'bajo'),
                'a name containing %r is accepted, and it is drawn on two '
                'lines' % char)

    def test_the_breakers_share_one_message(self):
        """One sentence for the lot, so no new catalogue entry."""
        said = {self.backend.profile_name_problem('Tra' + c + 'bajo')
                for c in BREAKERS}
        self.assertEqual(len(said), 1,
                         'the line breaks are reported with %d different '
                         'sentences' % len(said))
        # Asked before the sentence is read: with nothing rejected the set
        # is {None}, and assertIn() on that raises TypeError, which turns a
        # measured defect into an error the gate cannot read.
        sentence = said.pop()
        self.assertIsNotNone(sentence, 'nothing is rejected at all')
        self.assertIn('salto', sentence)

    def test_the_harmless_ones_are_still_accepted(self):
        for char in HARMLESS:
            self.assertIsNone(
                self.backend.profile_name_problem('Tra' + char + 'bajo'),
                'a name containing %r is rejected, and that character '
                'changes nothing on screen' % char)

    def test_the_old_rejections_still_hold(self):
        for name in ('con=igual', 'con[corchete', 'corchete]', '',
                     '   ', 'A' * 65):
            self.assertIsNotNone(self.backend.profile_name_problem(name),
                                 'name %r is accepted now' % name)

    def test_ordinary_names_still_pass(self):
        """Including the ones that only look dangerous: measured, all of
        these survive the round trip through the config unchanged."""
        for name in ('Trabajo', '100% lleno', '%(profile1.name)s',
                     '# Trabajo', '; Trabajo', 'C:backup', 'Año 2026'):
            self.assertIsNone(self.backend.profile_name_problem(name),
                              'name %r is rejected' % name)

    def test_a_trailing_break_is_stripped_rather_than_rejected(self):
        """It is whitespace at the end, and the name is stripped first, so
        this is not a reason to refuse what the user typed."""
        self.assertIsNone(self.backend.profile_name_problem('Trabajo\r'))
        self.assertIsNone(self.backend.profile_name_problem('\nTrabajo'))

    def test_the_set_is_the_measured_one(self):
        self.assertEqual(set(backend_module.LINE_BREAKS), set(BREAKERS),
                         'the rejected set and the measured set differ')


# ------------------------------------------------------- what it prevents
class WritingTests(NameCheckTestCase):
    def test_creating_is_refused(self):
        backend = self.fresh()
        with self.assertRaises(ValueError):
            backend.create_profile('Trabajo\rde oficina')
        self.assertEqual([p for p, _n in backend.profiles()], ['1'],
                         'a profile was created anyway')

    def test_renaming_is_refused(self):
        backend = self.fresh()
        pid = backend.create_profile('Trabajo')
        with self.assertRaises(ValueError):
            backend.rename_profile(pid, 'Trabajo\u2028de oficina')
        names = dict((str(p), n) for p, n in backend.profiles())
        self.assertEqual(names[pid], 'Trabajo',
                         'the name was changed anyway')

    def test_the_config_never_gets_a_name_it_cannot_return(self):
        """The round trip is the point: a '\\r' came back as a '\\n'."""
        backend = self.fresh()
        try:
            backend.create_profile('Trabajo\rde oficina')
        except ValueError:
            pass
        backend.cfg.save()
        reread = Backend()
        if reread.cfg is None:
            self.skipTest('the Back In Time core is not available')
        for _pid, name in reread.profiles():
            self.assertEqual(
                name, name.replace('\n', ''),
                'the config holds a profile name with a newline in it')


if __name__ == '__main__':
    unittest.main(verbosity=0)
