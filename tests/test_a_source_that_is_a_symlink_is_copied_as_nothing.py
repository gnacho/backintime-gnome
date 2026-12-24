"""#530: a source that is a symlink put none of the user's bytes in the backup.

Measured with the engine's own recipe - it copies from ``/`` with
``--include``/``--exclude`` and passes ``--links`` unless ``copyLinks()`` is
on, and ``snapshots.copy_links`` defaults to ``'false'``::

    == CONTROL con una carpeta real (rc=0)
       copiada: factura.pdf
    == como ftype 0 (carpeta), con --links
       Documentos   rc=0  >>> NADA, ni el enlace, 0 bytes
    == como ftype 1 (archivo), con --links
       real.txt     rc=0  FICHERO de 10 bytes
       factura.pdf  rc=0  ENLACE -> ~/datos/factura.pdf
       colgante     rc=0  ENLACE -> ~/datos/no-existe
    == y con --copy-links
       factura.pdf  rc=0  FICHERO de 20 bytes
       Documentos   rc=0  CARPETA con contrato.pdf notas.txt

A linked folder leaves nothing in the destination, not even the link: the
include is ``/path/`` plus ``/path/**`` and a symlink matches neither, so it
falls through to ``--exclude=*``. A linked file leaves the link without the
bytes behind it. Meanwhile the row read «carpeta», the front page counted it
and the title said «Todo protegido».

The control is part of the measurement, not decoration: the first two runs
reported zero bytes for every mode, and both times that was the recipe being
wrong rather than the link.
"""
import itertools
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home, pump, pump_until  # noqa: E402


def rows(widget, acc=None):
    if acc is None:
        acc = []
    child = widget.get_first_child()
    while child is not None:
        acc.append(child)
        rows(child, acc)
        child = child.get_next_sibling()
    return acc


class FakeSid:
    def __init__(self, name):
        self.name = name
        self.displayName = name
        self.failed = False

    def path(self, *_args, **_kwargs):
        return '/destino/%s/backup' % self.name


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.root = Path(self.home.name)
        self.real = self.root / 'datos'
        self.real.mkdir(parents=True, exist_ok=True)
        (self.real / 'contrato.pdf').write_text('x')
        self.link = self.root / 'Documentos'
        self.link.symlink_to(self.real)
        self.file = self.root / 'notas.txt'
        self.file.write_text('x')
        self.file_link = self.root / 'atajo.txt'
        self.file_link.symlink_to(self.file)
        self.dangling = self.root / 'colgante'
        self.dangling.symlink_to(self.root / 'no-existe')

    def test_a_linked_folder_is_reported(self):
        self.assertEqual(
            self.backend.linked_includes([(str(self.real), 0),
                                          (str(self.link), 0)]),
            [str(self.link)])

    def test_a_linked_file_is_reported_too(self):
        # rsync copies the link and leaves the bytes out, which is still
        # the user's data missing from the backup.
        self.assertEqual(
            self.backend.linked_includes([(str(self.file), 1),
                                          (str(self.file_link), 1)]),
            [str(self.file_link)])

    def test_a_dangling_link_is_reported(self):
        # Not in the missing set by design (#527) and not copied either,
        # so this is the warning that covers it.
        self.assertEqual(
            self.backend.linked_includes([(str(self.dangling), 0)]),
            [str(self.dangling)])

    def test_nothing_is_said_when_the_engine_follows_links(self):
        # With copy_links on the contents are copied, measured: there is
        # nothing left to warn about and warning anyway would be noise.
        self.backend.cfg.setCopyLinks(True)
        self.assertEqual(
            self.backend.linked_includes([(str(self.link), 0)]), [])

    def test_the_order_is_the_stored_one(self):
        self.assertEqual(
            self.backend.linked_includes(
                [(str(self.file_link), 1), (str(self.real), 0),
                 (str(self.link), 0)]),
            [str(self.file_link), str(self.link)])

    def test_an_unreadable_setting_claims_nothing(self):
        # #430: Konfig.to_bool is a dictionary lookup and an unreadable
        # value raises. [] here would be «no links», from a question that
        # was never answered.
        def boom(*_args, **_kwargs):
            raise KeyError('x')

        self.backend.cfg.copyLinks = boom
        self.assertIsNone(
            self.backend.linked_includes([(str(self.link), 0)]))

    def test_nothing_stored_is_nothing_linked(self):
        for empty in ([], None, ()):
            self.assertEqual(self.backend.linked_includes(empty), [])

    def test_an_unparseable_entry_is_skipped(self):
        self.assertEqual(
            self.backend.linked_includes([None, 42, (), (str(self.link), 0)]),
            [str(self.link)])


class HeroTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeLinked%d' % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        cfg = self.app.backend.cfg
        cfg.setSnapshotsMode('local')

        self.root = Path(self.home.name)
        self.live = self.root / 'Imágenes'
        self.live.mkdir(parents=True, exist_ok=True)
        (self.live / 'a.txt').write_text('a')
        self.target = self.root / 'datos'
        self.target.mkdir(parents=True, exist_ok=True)
        (self.target / 'contrato.pdf').write_text('x')
        self.link = self.root / 'Documentos'
        self.link.symlink_to(self.target)
        cfg.setInclude([(str(self.live), 0), (str(self.link), 0)])
        ui.save(cfg)

        from bitgnome.window import MainWindow
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        pump(20)
        self.win.chrono = [FakeSid('20261220-000000')]
        self.win.sids = list(self.win.chrono)

    def settle(self):
        self.win._missing_asked = 0.0
        self.win._update_hero()
        self.assertTrue(pump_until(lambda: self.win._missing_pending is None),
                        'the answer never arrived')
        self.win._update_hero()
        pump(2)

    def test_the_front_page_says_the_contents_are_not_copied(self):
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(),
                         'El contenido de un enlace no se copia')
        self.assertEqual(self.win.ring_state, 'warn')

    def test_the_link_is_named(self):
        self.settle()
        self.assertIn(str(self.link), self.win.hero_sub.get_text())

    def test_the_setting_that_fixes_it_is_named(self):
        # Unlike a renamed folder this one is repaired from inside the
        # app, so the sentence that reports it says where.
        self.settle()
        self.assertIn('Copiar enlaces simbólicos',
                      self.win.hero_sub.get_text())

    def test_two_links_say_two(self):
        second = self.root / 'Escritorio'
        second.symlink_to(self.target)
        self.win.cfg.setInclude([(str(self.live), 0), (str(self.link), 0),
                                 (str(second), 0)])
        ui.save(self.win.cfg)
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(),
                         'El contenido de 2 enlaces no se copia')

    def test_following_links_takes_the_warning_away(self):
        self.win.cfg.setCopyLinks(True)
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(), 'Todo protegido')
        self.assertEqual(self.win.ring_state, 'ok')

    def test_a_missing_folder_is_the_worse_news(self):
        # A folder that is not there cannot be copied at all, while a link
        # has data that could be. Both warnings are true at once here and
        # only one line is available.
        self.live.joinpath('a.txt').unlink()
        self.live.rmdir()
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(),
                         'Falta una carpeta de la copia')

    def test_a_link_is_not_counted_as_missing(self):
        self.settle()
        self.assertEqual(self.win._missing_includes, [])
        self.assertEqual(self.win._linked_includes, [str(self.link)])

    def test_an_unreadable_list_claims_nothing(self):
        self.win._schedule_missing_includes(None)
        pump(20)
        self.assertIsNone(self.win._linked_includes)

    def test_both_answers_come_from_one_pass(self):
        # One stat per entry is the cost; asking twice doubles it for no
        # new information (#381).
        self.settle()
        jobs = []
        real = self.win.backend.missing_includes
        self.win.backend.missing_includes = (
            lambda entries: jobs.append(1) or real(entries))
        try:
            self.win._missing_asked = 0.0
            self.win._update_hero()
            self.assertTrue(
                pump_until(lambda: self.win._missing_pending is None),
                'the answer never arrived')
        finally:
            del self.win.backend.missing_includes
        self.assertEqual(len(jobs), 1,
                         'the list was walked %d times' % len(jobs))


class PreferencesTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        from bitgnome.prefs import PreferencesWindow

        class TestApp:
            def __init__(self):
                self.backend = Backend()

            @staticmethod
            def get_active_window():
                return None

            @staticmethod
            def activate_action(_name, _parameter):
                return None

        app = TestApp()
        if app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        app.backend.cfg.setSnapshotsMode('local')

        self.root = Path(self.home.name)
        self.live = self.root / 'Imágenes'
        self.live.mkdir(parents=True, exist_ok=True)
        self.target = self.root / 'datos'
        self.target.mkdir(parents=True, exist_ok=True)
        (self.target / 'contrato.pdf').write_text('x')
        self.folder_link = self.root / 'Documentos'
        self.folder_link.symlink_to(self.target)
        self.file = self.root / 'notas.txt'
        self.file.write_text('x')
        self.file_link = self.root / 'atajo.txt'
        self.file_link.symlink_to(self.file)
        app.backend.cfg.setInclude([(str(self.live), 0),
                                    (str(self.folder_link), 0),
                                    (str(self.file), 1),
                                    (str(self.file_link), 1)], None)
        app.backend.cfg.save()

        app.backend = Backend()
        self.win = PreferencesWindow(app)
        self.addCleanup(self.win.close)
        self.win.present()
        pump(16)
        self.win._exclude_page()
        pump(4)

    def found(self):
        out = {}
        for widget in rows(self.win):
            if not isinstance(widget, Adw.ActionRow):
                continue
            title = widget.get_title() or ''
            if str(self.root) not in title:
                continue
            out[title] = (widget.get_subtitle() or '',
                          widget.has_css_class('warning'))
        return out

    def test_a_linked_folder_row_says_nothing_is_kept(self):
        subtitle, warned = self.found()[str(self.folder_link)]
        self.assertEqual(
            subtitle, 'Es un enlace: la copia no guarda nada de esta carpeta')
        self.assertTrue(warned)

    def test_a_linked_file_row_says_the_link_is_kept(self):
        # Different sentence because rsync does a different thing, and
        # saying the folder one here would be inventing detail.
        subtitle, warned = self.found()[str(self.file_link)]
        self.assertEqual(
            subtitle,
            'Es un enlace: la copia guarda el enlace, no el archivo al que '
            'apunta')
        self.assertTrue(warned)

    def test_the_rows_that_are_fine_are_left_alone(self):
        self.assertEqual(self.found()[str(self.live)], ('carpeta', False))
        self.assertEqual(self.found()[str(self.file)], ('archivo', False))

    def test_islink_is_the_question_and_not_realpath(self):
        # A path whose *parent* is a link is copied normally: rsync walks
        # the resolved path and the include matches. Warning on it would
        # be a false alarm on, say, a whole linked home.
        inside = self.folder_link / 'contrato.pdf'
        self.assertTrue(os.path.exists(inside))
        self.assertFalse(os.path.islink(inside))
        self.assertEqual(
            self.win.backend.linked_includes([(str(inside), 1)]), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
