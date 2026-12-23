"""One folder is not «1 carpetas».

Six sentences interpolate a figure straight into a plural noun, and every
one of them is reachable with that figure at 1. Measured against the real
window, before any of this was changed:

    portada, 1 carpeta y 1 punto en el tiempo
        'Última copia sin fecha · la próxima, sin copias automáticas\n
         1 carpetas vigiladas · 1 puntos en el tiempo'
    portada, 1 punto y la ultima con errores
        '1 puntos en el tiempo · revisa el registro'
    toasts de retencion
        '1 instantáneas fuera de retención: 1 archivos solo existen ahí'
        '1 instantáneas fuera de retención; no se pudo analizar todo el
         contenido'
    busqueda con UNA carpeta sin leer
        'Resultados (1); 1 carpetas sin leer'

The first one is the common case, not an edge: a profile that copies only
the user's home has one folder, and a fresh installation has one snapshot.
That sentence is the front page.

Two figures in the same sentence rule themselves out, and the measurement
is kept here so they are not re-guessed:

  * `{depth} niveles de carpetas` - `_search_tree` has one caller in the
    application and it takes the default, so depth is always 8.
  * `Primeros {count} resultados` and `Primeros {count} de {total}` - only
    printed once a cap is hit, 200 and 2000, so the figure is never 1.
  * ` · {count} con errores` has no noun after the figure at all.

What is pinned here is the distinction between one and more than one, in
both directions: nothing may become "always singular" either.
"""
import itertools
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio, GLib  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome import window as window_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


def pump():
    ctx = GLib.MainContext.default()
    for _ in range(50):
        while ctx.pending():
            ctx.iteration(False)


class FakeSid:
    """A snapshot the front page can count without touching a disk."""

    def __init__(self, name, failed=False):
        self.sid = name
        self.name = name
        self.failed = failed

    def path(self, *_args, **_kwargs):
        return f'/destino/{self.sid}/backup'


class NoWorker:
    """The front page starts background jobs these checks do not want."""

    def __init__(self, fn, done):
        pass


class PluralTestCase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomePlural%d' % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.original_worker = window_module.Worker
        window_module.Worker = NoWorker
        self.addCleanup(self._restore_worker)
        self.said = []

    def _restore_worker(self):
        window_module.Worker = self.original_worker

    def window(self, folders=1):
        """A window on a profile that copies `folders` directories."""
        paths = []
        for n in range(folders):
            path = Path(os.path.expanduser('~')) / ('Copiada%d' % n)
            path.mkdir(parents=True, exist_ok=True)
            paths.append((str(path), 0))
        cfg = self.app.backend.cfg
        cfg.setInclude(paths)
        ui.save(cfg)
        self.app.backend = Backend()
        win = MainWindow(self.app)
        self.addCleanup(win.destroy)
        # `_refresh_disk_usage` returns early while a job is in flight,
        # which is the guard production uses too.
        win._disk_worker = True
        win.sids = []
        win.index = None
        win.toast = lambda message, *a, **k: self.said.append(message)
        return win

    def hero(self, folders=1, points=1, failed=0):
        win = self.window(folders)
        # The front page asks `_last_sid()`, which is chrono[-1], so the
        # failed ones have to be the newest.
        win.chrono = [FakeSid('2026010%d-000000' % (n + 1),
                              failed=(n >= points - failed))
                      for n in range(points)]
        win._failed_count = failed
        win._update_hero()
        pump()
        return win.hero_sub.get_text()

    def hint(self, unreadable):
        win = self.window()
        win._show_results(
            [{'name': 'a', 'is_dir': False, 'rel': '/a', 'parent_rel': '',
              'size': None, 'mtime': 0}],
            'a',
            {'capped': False, 'deeper': False, 'unreadable': unreadable,
             'max_depth': 8, 'max_results': 200})
        pump()
        return win.section_hint.get_text()

    def retention(self, doomed=1, lost=1, complete=True):
        win = self.window()
        win._announce_retention({
            'doomed': ['2026010%d-000000' % (n + 1) for n in range(doomed)],
            'lost': ['archivo%d.txt' % n for n in range(lost)],
            'superseded': 0, 'complete': complete, 'label': 'x'})
        pump()
        self.assertTrue(self.said, 'no toast was shown, so this check '
                                   'measures nothing')
        return self.said[-1]


class TheFrontPageTests(PluralTestCase):
    """The sentence a fresh installation opens on."""

    def test_one_folder_is_not_several(self):
        said = self.hero(folders=1)
        self.assertNotIn('1 carpetas', said,
                         'a profile copying one folder was told it watches '
                         '«1 carpetas»: %r' % said)
        self.assertIn('1 carpeta', said,
                      'the figure and the noun are gone altogether: %r'
                      % said)

    def test_several_folders_still_are(self):
        said = self.hero(folders=3)
        self.assertIn('3 carpetas', said,
                      'the plural went missing for three folders: %r' % said)

    def test_one_snapshot_is_not_several(self):
        said = self.hero(points=1)
        self.assertNotIn('1 puntos', said,
                         'one snapshot was drawn as «1 puntos en el tiempo»: '
                         '%r' % said)
        self.assertIn('1 punto', said)

    def test_several_snapshots_still_are(self):
        said = self.hero(points=4)
        self.assertIn('4 puntos', said)

    def test_the_rest_of_the_sentence_survives(self):
        """The folders and the count sit inside one composed sentence."""
        said = self.hero(folders=1, points=1)
        for part in ('Última copia', 'la próxima', '·'):
            with self.subTest(part=part):
                self.assertIn(part, said)

    def test_one_snapshot_with_errors_is_not_several(self):
        said = self.hero(points=1, failed=1)
        self.assertIn('revisa el registro', said,
                      'this check did not reach the failed branch: %r' % said)
        self.assertNotIn('1 puntos', said)
        self.assertIn('1 punto', said)

    def test_several_snapshots_with_errors_still_are(self):
        said = self.hero(points=3, failed=1)
        self.assertIn('revisa el registro', said)
        self.assertIn('3 puntos', said)


class TheRetentionToastsTests(PluralTestCase):
    """The notice that asks whether snapshots may be deleted."""

    def test_one_doomed_snapshot_is_not_several(self):
        said = self.retention(doomed=1, lost=1)
        self.assertNotIn('1 instantáneas', said,
                         'one snapshot about to be deleted was announced as '
                         '«1 instantáneas»: %r' % said)
        self.assertIn('1 instantánea', said)

    def test_one_lost_file_is_not_several(self):
        said = self.retention(doomed=1, lost=1)
        self.assertNotIn('1 archivos', said,
                         'one file that exists nowhere else was announced as '
                         '«1 archivos»: %r' % said)
        self.assertIn('1 archivo', said)

    def test_the_two_figures_are_counted_separately(self):
        """One sentence, two numbers: neither may follow the other."""
        said = self.retention(doomed=1, lost=5)
        self.assertNotIn('1 instantáneas', said, said)
        self.assertIn('5 archivos', said, said)
        said = self.retention(doomed=4, lost=1)
        self.assertIn('4 instantáneas', said, said)
        self.assertNotIn('1 archivos', said, said)

    def test_the_incomplete_notice_counts_too(self):
        said = self.retention(doomed=1, lost=0, complete=False)
        self.assertIn('no se pudo', said,
                      'this check did not reach the incomplete branch: %r'
                      % said)
        self.assertNotIn('1 instantáneas', said)
        self.assertIn('1 instantánea', said)

    def test_the_incomplete_notice_still_pluralises(self):
        said = self.retention(doomed=6, lost=0, complete=False)
        self.assertIn('no se pudo', said)
        self.assertIn('6 instantáneas', said)


class TheSearchHintTests(PluralTestCase):
    def test_one_unreadable_folder_is_not_several(self):
        said = self.hint(1)
        self.assertNotIn('1 carpetas', said,
                         'one folder the search could not open was reported '
                         'as «1 carpetas sin leer»: %r' % said)
        self.assertIn('1 carpeta', said)

    def test_several_unreadable_folders_still_are(self):
        said = self.hint(7)
        self.assertIn('7 carpetas', said)

    def test_the_result_count_is_left_alone(self):
        """That figure has no noun after it, so there is nothing to agree."""
        self.assertIn('(1)', self.hint(1))


class ThePremiseTests(PluralTestCase):
    """The facts this file stands on, and what it deliberately leaves out."""

    def test_the_search_depth_can_never_be_one(self):
        source = (Path(__file__).resolve().parents[1]
                  / 'bitgnome/window.py').read_text()
        callers = [line.strip() for line in source.splitlines()
                   if '_search_tree(' in line and 'def ' not in line]
        self.assertEqual(
            ['return self._search_tree(text.lower())'], callers,
            'something now calls _search_tree with its own max_depth, so '
            '«{depth} niveles de carpetas» may be reachable with 1 after all')
        import inspect
        signature = inspect.signature(MainWindow._search_tree)
        self.assertEqual(8, signature.parameters['max_depth'].default)
        self.assertEqual(200, signature.parameters['max_results'].default)

    def test_the_rendered_cap_can_never_be_one(self):
        self.assertEqual(2000, window_module.MAX_RENDERED_ENTRIES,
                         'the cap on rendered entries is now small enough '
                         'that «Primeros {count} de {total}» could print 1')

    def test_the_front_page_sentence_is_one_string(self):
        """So pluralising the count cannot be done by splitting it.

        The folder phrase and the snapshot count share a sentence with the
        last and next copy, which is why the count is composed in rather
        than the whole sentence being duplicated.
        """
        said = self.hero(folders=2, points=2)
        self.assertIn('\n', said,
                      'the front page subtitle is no longer the two-line '
                      'sentence these checks assume')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PLURAL_COUNT_TESTS_PASSED')
    else:
        raise SystemExit(1)
