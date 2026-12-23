"""The sentence that scopes the report cannot be narrower than its heading.

RetentionDialog._space_rules() builds three things in a row: the heading
«El motor borra además por estas reglas», one bullet per rule with smart
removal among them, and a closing note that said the engine «puede borrar
más instantáneas para liberar espacio o inodos».

That note is the sentence telling the reader the count above is incomplete,
and its list was narrower than the heading three labels up: smart removal
is neither space nor inodes, and it deletes snapshots the count does not
include. A reader taking the note as the authoritative scope concludes the
extra deletions are only about a destination running low (#484).

The bullet itself is phrased as retention rather than deletion - «Borrado
inteligente: conserva todas 2 días…» - so the heading was the only place in
the dialog connecting smart removal to more deletions than the number shown.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw  # noqa: E402

from bitgnome import retention  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.dialogs import RetentionDialog  # noqa: E402

from helpers import isolated_home, widget_texts  # noqa: E402

NOTE = 'solo analiza la regla de antigüedad'
SMART = 'borrado inteligente'


class FakeSid:
    """A snapshot the audit can look at without a destination."""

    def __init__(self, sid='20260101-120000'):
        self.sid = sid
        self.name = ''


class ScopeNoteTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        self.cfg = self.backend.cfg
        if self.cfg is None:
            self.skipTest('the Back In Time core is not available')

    def _texts(self):
        parent = Adw.Window()
        self.addCleanup(parent.destroy)
        result = retention.audit(self.cfg, [FakeSid()])
        self.assertIsNotNone(result, 'the audit reported nothing at all')
        dialog = RetentionDialog(parent, result)
        self.addCleanup(dialog.destroy)
        return ' '.join(widget_texts(dialog)).lower()

    # ------------------------------------------------------------ premise
    def test_the_dialog_shows_the_scope_note_at_all(self):
        self.assertIn(
            NOTE, self._texts(),
            'the note is not on screen, so every assertion about its '
            'wording below passes on text that is not there')

    def test_a_profile_with_the_policy_on_lists_it_as_a_rule(self):
        self.cfg.smartRemove = lambda *_a, **_k: (True, 2, 7, 4, 24)
        self.assertIn(
            SMART, self._texts(),
            'the bullet for smart removal is missing, so the note has '
            'nothing to be inconsistent with')

    # ----------------------------------------------------------- behaviour
    def test_the_note_names_smart_removal_when_the_profile_has_it(self):
        self.cfg.smartRemove = lambda *_a, **_k: (True, 2, 7, 4, 24)
        texts = self._texts()
        head, _sep, tail = texts.partition(NOTE)
        self.assertIn(
            SMART, tail,
            'the sentence that scopes the report names only space and '
            'inodes, while the heading above it covers smart removal too')
        self.assertIn(SMART, head, 'the bullet itself went missing')

    def test_the_note_leaves_it_out_when_the_policy_is_off(self):
        self.cfg.smartRemove = lambda *_a, **_k: (False, 2, 7, 4, 24)
        _head, _sep, tail = self._texts().partition(NOTE)
        self.assertNotIn(
            SMART, tail,
            'a policy that is switched off is named as if it deleted '
            'snapshots in the same pass')

    def test_an_unreadable_policy_is_named_too(self):
        def boom(*_a, **_k):
            raise RuntimeError('unreadable')

        self.cfg.smartRemove = boom
        _head, _sep, tail = self._texts().partition(NOTE)
        self.assertIn(
            SMART, tail,
            'a policy that could not be read is left out of the scope '
            'note, so not knowing whether it deletes is reported as '
            'knowing that it does not')


if __name__ == '__main__':
    unittest.main(verbosity=2)
