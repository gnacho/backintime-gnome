"""#527: renaming a watched folder away changed nothing on any screen.

Measured before the fix, three folders stored and one of them removed from
disk::

    == tras borrar una de las tres del disco
       existe Fotos: False
       '... | 3 carpetas vigiladas · 2 puntos en el tiempo'
       titulo: 'Todo protegido'
       anillo: 'ok'

Two folders were being copied, the first screen said three, under «Todo
protegido» and a green ring. The Preferences list drew the dead folder with
the same «carpeta» subtitle as the live ones, so the page the user opens to
check confirmed something untrue.

Same lie as #417 with the count going the other way: there it said 0 with
three folders stored, here it says 3 with one gone, because both read
len(includes) - how many entries are written down, not how many folders are
there.

The one trap, measured with rsync 3.5.2: a dangling symlink reports
exists()=False and is *copied* anyway (exit 0, the link lands in the
destination), so the test has to be lexists() or the app would accuse an
entry it is in fact backing up.
"""
import itertools
import os
import sys
import time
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
    """Enough of a snapshot for the front page to get past «sin copias»."""

    def __init__(self, name):
        self.name = name
        self.displayName = name
        self.failed = False

    def path(self, *_args, **_kwargs):
        return '/destino/%s/backup' % self.name


class DetectorTests(unittest.TestCase):
    """What counts as missing, which is the whole question."""

    def setUp(self):
        self.home = isolated_home(self)
        self.root = Path(self.home.name)
        self.live = self.root / 'Documentos'
        self.live.mkdir(parents=True, exist_ok=True)
        (self.live / 'a.txt').write_text('a')
        self.gone = self.root / 'Fotos'
        self.dangling = self.root / 'enlace-roto'
        self.dangling.symlink_to(self.root / 'no-existe')
        self.good_link = self.root / 'enlace-bueno'
        self.good_link.symlink_to(self.live)

    def test_a_folder_that_is_not_there_is_reported(self):
        self.assertEqual(
            Backend.missing_includes([(str(self.live), 0),
                                      (str(self.gone), 0)]),
            [str(self.gone)])

    def test_a_dangling_symlink_is_not_missing(self):
        # os.path.exists() says False for this one and rsync copies it
        # anyway: measured rc=0, link present in the destination. Calling
        # it missing would be a false claim about something being backed
        # up, which is the defect this file is about.
        self.assertFalse(os.path.exists(self.dangling))
        self.assertTrue(os.path.lexists(self.dangling))
        self.assertEqual(
            Backend.missing_includes([(str(self.dangling), 0)]), [])

    def test_a_symlink_that_resolves_is_not_missing(self):
        self.assertEqual(
            Backend.missing_includes([(str(self.good_link), 0)]), [])

    def test_a_file_is_checked_like_a_folder(self):
        note = self.root / 'notas.txt'
        note.write_text('x')
        self.assertEqual(
            Backend.missing_includes([(str(note), 1),
                                      (str(self.root / 'nada.txt'), 1)]),
            [str(self.root / 'nada.txt')])

    def test_the_order_is_the_stored_one(self):
        # The caller names them on screen, so the order has to survive.
        first = self.root / 'Aaa'
        last = self.root / 'Zzz'
        self.assertEqual(
            Backend.missing_includes([(str(first), 0), (str(self.live), 0),
                                      (str(last), 0)]),
            [str(first), str(last)])

    def test_nothing_stored_is_nothing_missing(self):
        for empty in ([], None, ()):
            self.assertEqual(Backend.missing_includes(empty), [])

    def test_an_unparseable_entry_is_not_called_missing(self):
        # A list that cannot be read is a different warning with its own
        # sentence (#415, #417). Reporting its entries as missing folders
        # would stack a second, wrong claim on top of it.
        self.assertEqual(
            Backend.missing_includes([None, 42, (), (str(self.gone), 0)]),
            [str(self.gone)])

    def test_a_path_that_cannot_exist_is_reported_without_raising(self):
        # Written first expecting ValueError out of lexists() for a null
        # byte, and measured otherwise: it answers False, for the null byte
        # and for a name of 5000 characters alike. Both answers are true,
        # neither path can be on disk, so reporting them is honest - and
        # the detector must not blow up on a config edited by hand.
        impossible = ['/tmp/na\x00da', '/tmp/' + 'x' * 5000]
        self.assertEqual(
            Backend.missing_includes([(p, 0) for p in impossible]),
            impossible)


class HeroTests(unittest.TestCase):
    """The front page, which is the screen that answers \"am I covered\"."""

    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeMissing%d'
                            % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        cfg = self.app.backend.cfg
        cfg.setSnapshotsMode('local')

        self.root = Path(self.home.name)
        self.live = self.root / 'Documentos'
        self.second = self.root / 'Imágenes'
        self.doomed = self.root / 'Fotos'
        for folder in (self.live, self.second, self.doomed):
            folder.mkdir(parents=True, exist_ok=True)
        (self.live / 'a.txt').write_text('a')
        cfg.setInclude([(str(self.live), 0), (str(self.second), 0),
                        (str(self.doomed), 0)])
        ui.save(cfg)

        from bitgnome.window import MainWindow
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        pump(20)
        self.win.chrono = [FakeSid('20261201-000000'),
                           FakeSid('20261220-000000')]
        self.win.sids = list(reversed(self.win.chrono))

    def settle(self):
        """Repaint until the off-thread answer has landed."""
        # The answer expires rather than being cached on the stored list,
        # because what changes is the disk and not the list. Reset the
        # clock instead of sleeping five seconds in a test.
        self.win._missing_asked = 0.0
        self.win._update_hero()
        # Waiting on a fixed number of iterations is the #432 mistake: the
        # answer comes from a thread through GLib.idle_add, and between the
        # call returning and that thread reaching the queue there is a
        # window where nothing is pending at all. Written that way first,
        # and it did exactly what #432 describes - test_one_folder_gone
        # passed while test_the_folder_is_named, same setup, read «Todo
        # protegido». Wait for the work, not for an empty queue.
        self.assertTrue(pump_until(lambda: self.win._missing_pending is None),
                        'the answer never arrived')
        self.win._update_hero()
        pump(2)

    def test_all_the_folders_there_is_still_everything_protected(self):
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(), 'Todo protegido')
        self.assertEqual(self.win.ring_state, 'ok')
        self.assertEqual(self.win._missing_includes, [])

    def test_one_folder_gone_is_said_on_the_front_page(self):
        self.doomed.rmdir()
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(),
                         'Falta una carpeta de la copia')
        self.assertEqual(self.win.ring_state, 'warn')

    def test_the_folder_is_named_and_not_only_counted(self):
        self.doomed.rmdir()
        self.settle()
        # A profile with eight folders cannot act on a number, and this is
        # the screen the user is already looking at.
        self.assertIn(str(self.doomed), self.win.hero_sub.get_text())

    def test_two_gone_say_two(self):
        self.doomed.rmdir()
        self.second.rmdir()
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(),
                         'Faltan 2 carpetas de la copia')
        text = self.win.hero_sub.get_text()
        self.assertIn(str(self.second), text)
        self.assertIn(str(self.doomed), text)

    def test_more_than_two_are_summarised_instead_of_filling_the_screen(self):
        (self.live / 'a.txt').unlink()
        for folder in (self.live, self.second, self.doomed):
            folder.rmdir()
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(),
                         'Faltan 3 carpetas de la copia')
        self.assertIn('y 1 más', self.win.hero_sub.get_text())

    def test_the_count_is_not_silently_wrong_anymore(self):
        # The sentence that said «3 carpetas vigiladas» with one gone is
        # replaced, not merely appended to: the number must not still be
        # on screen claiming three.
        self.doomed.rmdir()
        self.settle()
        self.assertNotIn('3 carpetas vigiladas', self.win.hero_sub.get_text())

    def test_an_unreadable_destination_still_wins(self):
        # Ordered on purpose: an unreachable destination makes every
        # source look fine or missing depending on nothing.
        self.doomed.rmdir()
        self.win.backend.destination_problem = 'No se puede leer el destino'
        self.addCleanup(setattr, self.win.backend, 'destination_problem',
                        None)
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(),
                         'No se puede leer el destino')

    def test_no_snapshots_yet_still_wins(self):
        self.doomed.rmdir()
        self.win.chrono = []
        self.win.sids = []
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(),
                         'Sin copias todavía')

    def test_a_failed_copy_still_wins(self):
        self.doomed.rmdir()
        self.win.chrono[-1].failed = True
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(),
                         'Última copia con errores')

    def test_an_unreadable_list_claims_nothing(self):
        # Nobody could list the folders, so no claim is made about them:
        # neither "three are missing" nor "none are".
        self.win._schedule_missing_includes(None)
        pump(20)
        self.assertIsNone(self.win._missing_includes)

    def test_a_question_that_failed_does_not_clear_the_warning(self):
        # [] on failure would be the claim "every folder is there", made
        # out of a question that was never answered - the same shape as
        # #415 and #417, where an empty list stood in for an unread one.
        # Asked with a warning already on screen, because asking from the
        # initial state proves nothing: the answer there is [] either way,
        # which is how this test was written first.
        self.doomed.rmdir()
        self.settle()
        self.assertEqual(self.win.hero_title.get_text(),
                         'Falta una carpeta de la copia')

        def boom(_entries):
            raise OSError('nope')

        self.win.backend.missing_includes = boom
        self.addCleanup(lambda: self.win.backend.__dict__.pop(
            'missing_includes', None))
        self.win._missing_asked = 0.0
        self.win._update_hero()
        self.assertTrue(pump_until(lambda: self.win._missing_pending is None),
                        'the worker never came back')
        self.assertEqual(self.win._missing_includes, [str(self.doomed)])
        self.assertEqual(self.win.hero_title.get_text(),
                         'Falta una carpeta de la copia')

    def test_the_answer_is_not_cached_on_the_stored_list(self):
        # The first version keyed the cache on the include list, which
        # does not change when a folder is renamed away: the answer was
        # computed once and never again, so the front page kept saying
        # «Todo protegido» - the defect itself, reintroduced by the fix.
        self.settle()
        self.assertEqual(self.win._missing_includes, [])
        self.doomed.rmdir()
        self.win._missing_asked = time.time() - 60
        self.win._update_hero()
        self.assertTrue(pump_until(lambda: self.win._missing_pending is None),
                        'the answer never arrived')
        self.assertEqual(self.win._missing_includes, [str(self.doomed)])

    def test_repeated_repaints_do_not_ask_again_immediately(self):
        # One event produces a burst of repaints and each would be a stat
        # per entry, which #381 measured at 41-85 us over sshfs.
        self.settle()
        asked = []
        # Patched on the instance, not on the class: reading a staticmethod
        # off the class hands back a plain function, and assigning that
        # back turns it into an ordinary method. Written that way first,
        # and the restore left every later test in this file reading None
        # - the four that ran after it failed, which is a test file
        # breaking its own neighbours rather than a defect in the app.
        real = self.win.backend.missing_includes
        self.win.backend.missing_includes = (
            lambda entries: asked.append(1) or real(entries))
        try:
            for _ in range(5):
                self.win._update_hero()
                pump(6)
        finally:
            del self.win.backend.missing_includes
        self.assertEqual(asked, [], 'asked %d times in a row' % len(asked))
        self.assertEqual(self.win.backend.missing_includes([('/nada', 0)]),
                         ['/nada'], 'the patch was not undone')


class PreferencesTests(unittest.TestCase):
    """The page the user opens to check what is being copied."""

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
        self.live = self.root / 'Documentos'
        self.gone = self.root / 'Fotos'
        for folder in (self.live, self.gone):
            folder.mkdir(parents=True, exist_ok=True)
        (self.live / 'a.txt').write_text('a')
        self.note = self.root / 'notas.txt'
        self.note.write_text('x')
        app.backend.cfg.setInclude([(str(self.live), 0), (str(self.gone), 0),
                                   (str(self.note), 1)], None)
        app.backend.cfg.save()
        self.gone.rmdir()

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

    def test_the_missing_folder_says_so(self):
        subtitle, warned = self.found()[str(self.gone)]
        self.assertIn('Ya no está en el disco', subtitle)
        self.assertTrue(warned)

    def test_the_folders_that_are_there_are_left_alone(self):
        # Warning on everything is the same as warning on nothing.
        self.assertEqual(self.found()[str(self.live)], ('carpeta', False))
        self.assertEqual(self.found()[str(self.note)], ('archivo', False))

    def test_every_stored_entry_is_still_listed(self):
        # A missing folder is still part of the configuration and must
        # stay removable from this page.
        self.assertEqual(len(self.found()), 3)


if __name__ == '__main__':
    unittest.main(verbosity=2)
