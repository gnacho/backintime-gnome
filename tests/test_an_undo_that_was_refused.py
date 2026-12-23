"""An undo that was refused is not left half done, and is not silent (#458).

The two «Deshacer» actions that put a folder or a file back into the backup
both ended like this::

    try:
        self.cfg.setInclude(entries)
        if ui.save(self.cfg):
            self.toast(_('Vuelve a estar protegida'))
            self.reload_snapshots()
        else:
            self.toast(_('No se pudo guardar el cambio'))
    except Exception:  # noqa: BLE001
        pass

and only one of the two put the list back. _undo_exclude() rolls the
in-memory list back when the save is refused; _undo_remove_include()
announced the failure and left the folder in the configuration the app is
holding, while the file on disk did not have it.

That list is not inert: _include_roots_state() reads self.cfg.include() and
feeds the folder list, the breadcrumbs and the search, so after a refused
undo the app navigated and searched a folder the next backup was not going
to copy, and said the search covered it.

Measured, with a config whose save() returns False and raises nothing:

    _undo_remove_include([(folder, 0)])   said «No se pudo guardar el cambio»
                                          list afterwards ['/.../Documentos']
    _undo_exclude(file)                   said the same, list rolled back

and with setInclude() raising, _undo_remove_include() said '' - the user
pressed «Deshacer» and the app did not react at all.

Both `else` branches became reachable only with #455: on the engines that
refuse a write by return value ui.save() always answered True, so the
asymmetry could not show. The exception path was always reachable.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import window as window_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402

FOLDER = '/home/alguien/Documentos'
OTHER = '/home/alguien/Imágenes'
FILE = '/home/alguien/Documentos/secreto.txt'


class UndoTestCase(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.original_worker = window_module.Worker

        class CapturedWorker:
            def __init__(self, work, done=None, *args, **kwargs):
                return None

            def start(self):
                return None

        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore)

        UndoTestCase.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeRefusedUndo%d'
                            % UndoTestCase.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)

        self.said = []
        self.win.toast = lambda text, *a, **k: self.said.append(text)
        self.win.reload_snapshots = lambda *a, **kw: None
        # The undo lives in a toast and checks for a running backup; none
        # of that is what is being measured here.
        self.win._busy_guard = lambda *a, **kw: False

    def _restore(self):
        window_module.Worker = self.original_worker

    def refuse(self):
        self.win.cfg.save = lambda *a, **kw: False

    def included(self):
        return [path for path, _ftype in self.win.cfg.include()]

    def excluded(self):
        return list(self.win.cfg.exclude())


class PuttingAFolderBackTests(UndoTestCase):
    """The one that did not roll back."""

    def test_a_refused_undo_does_not_leave_the_folder_in_the_list(self):
        self.win.cfg.setInclude([(OTHER, 0)])
        self.refuse()
        self.win._undo_remove_include([(OTHER, 0), (FOLDER, 0)])
        self.assertEqual(
            [OTHER], self.included(),
            'the undo was refused and the folder was left in the list the '
            'app navigates and searches, while the file on disk does not '
            'have it')

    def test_a_refused_undo_says_so(self):
        self.win.cfg.setInclude([(OTHER, 0)])
        self.refuse()
        self.said.clear()
        self.win._undo_remove_include([(OTHER, 0), (FOLDER, 0)])
        self.assertTrue(self.said, 'the undo failed and nothing was said')
        self.assertNotIn(
            'Vuelve a estar protegida', ' | '.join(self.said),
            'a folder that was not put back was announced as protected')

    def test_an_undo_that_raised_is_not_silent(self):
        def explode(*_args, **_kwargs):
            raise RuntimeError('el núcleo dijo que no')

        self.win.cfg.setInclude = explode
        self.said.clear()
        self.win._undo_remove_include([(FOLDER, 0)])
        self.assertTrue(
            self.said,
            'the button did nothing and said nothing: except Exception: '
            'pass swallowed it')

    def test_the_reason_reaches_the_user(self):
        def explode(*_args, **_kwargs):
            raise RuntimeError('el núcleo dijo que no')

        self.win.cfg.setInclude = explode
        self.said.clear()
        self.win._undo_remove_include([(FOLDER, 0)])
        self.assertIn('el núcleo dijo que no', ' | '.join(self.said),
                      'the failure was announced without saying what it was')

    def test_an_undo_that_worked_still_says_so(self):
        self.win.cfg.setInclude([(OTHER, 0)])
        self.said.clear()
        self.win._undo_remove_include([(OTHER, 0), (FOLDER, 0)])
        self.assertIn('Vuelve a estar protegida', ' | '.join(self.said),
                      'control: the ordinary case must keep working')
        self.assertEqual(
            [OTHER, FOLDER], self.included(),
            'control: and the folder really is back in the list')

    def test_the_two_outcomes_do_not_say_the_same_thing(self):
        self.win.cfg.setInclude([(OTHER, 0)])
        self.said.clear()
        self.win._undo_remove_include([(OTHER, 0), (FOLDER, 0)])
        worked = ' | '.join(self.said)

        self.win.cfg.setInclude([(OTHER, 0)])
        self.refuse()
        self.said.clear()
        self.win._undo_remove_include([(OTHER, 0), (FOLDER, 0)])
        refused = ' | '.join(self.said)

        self.assertNotEqual(worked, refused,
                            'an undo that worked and one that was refused '
                            'are announced with the same sentence')


class PuttingAFileBackTests(UndoTestCase):
    """The one that already rolled back, pinned so it stays that way."""

    def test_a_refused_undo_keeps_the_exclusion(self):
        self.win.cfg.setExclude([FILE])
        self.refuse()
        self.win._undo_exclude(FILE)
        self.assertEqual(
            [FILE], self.excluded(),
            'the undo was refused and the exclusion was dropped in memory '
            'while the file on disk still has it')

    def test_a_refused_undo_says_so(self):
        self.win.cfg.setExclude([FILE])
        self.refuse()
        self.said.clear()
        self.win._undo_exclude(FILE)
        self.assertTrue(self.said, 'the undo failed and nothing was said')
        self.assertNotIn('Sigue protegido', ' | '.join(self.said),
                         'a file that is still excluded was announced as '
                         'protected')

    def test_an_undo_that_raised_is_not_silent(self):
        def explode(*_args, **_kwargs):
            raise RuntimeError('el núcleo dijo que no')

        self.win.cfg.setExclude = explode
        self.said.clear()
        self.win._undo_exclude(FILE)
        self.assertTrue(self.said,
                        'the button did nothing and said nothing')

    def test_an_undo_that_worked_still_says_so(self):
        self.win.cfg.setExclude([FILE])
        self.said.clear()
        self.win._undo_exclude(FILE)
        self.assertIn('Sigue protegido', ' | '.join(self.said),
                      'control: the ordinary case must keep working')
        self.assertEqual([], self.excluded(),
                         'control: and the exclusion really is gone')


class NothingIsSwallowedTests(UndoTestCase):
    """The shape, so the next `pass` does not come back unnoticed.

    Read from the source rather than run: an `except` that swallows is
    invisible from the outside in exactly the cases nobody thought of, so
    what is pinned is that these two functions have none.
    """

    def source_of(self, name):
        path = (Path(__file__).resolve().parents[1]
                / 'bitgnome' / 'window.py')
        text = path.read_text(encoding='utf-8')
        start = text.find('    def %s(' % name)
        self.assertGreater(start, -1, 'window.py has no %s()' % name)
        end = text.find('\n    def ', start + 1)
        self.assertGreater(end, -1, '%s() has no end' % name)
        # Comments cut out, trailing ones included: a structural check that
        # reads comments can be satisfied by writing about the code instead
        # of writing it.
        return '\n'.join(line.split('#', 1)[0]
                         for line in text[start:end].splitlines())

    def test_neither_undo_swallows_its_failure(self):
        for name in ('_undo_remove_include', '_undo_exclude'):
            # Whole lines, not a substring: 'pass' also lives inside
            # 'passphrase' and 'bypass', and a check that matches those
            # would fail for a reason that has nothing to do with this.
            lines = [line.strip() for line in self.source_of(name).split('\n')]
            self.assertNotIn(
                'pass', lines,
                '%s() swallows its own failure again, so the button can do '
                'nothing and say nothing' % name)

    def test_both_undos_still_catch_it(self):
        # Without this the test above would pass over a function that lets
        # the exception reach the GTK main loop, where it is a traceback on
        # a terminal nobody is reading.
        for name in ('_undo_remove_include', '_undo_exclude'):
            body = self.source_of(name)
            self.assertIn('except Exception', body,
                          '%s() no longer catches its own failure' % name)
            self.assertIn('self.toast(', body,
                          '%s() no longer has anything to say' % name)


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=2)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
