"""#522: saving reverted what another program had written to the config.

The engine writes the whole file from memory. Measured with Preferences
open: another program stored two exclusion keys, a switch was touched on a
different page, and both keys were gone.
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

from helpers import isolated_home, pump  # noqa: E402

THEIRS = ('profile1.snapshots.exclude.1.value=/externo\n'
          'profile1.snapshots.exclude.size=1\n')


class ConfigTestCase(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        if self.backend.config_path() is None:
            self.skipTest('this engine does not say where its config is')
        self.cfg = self.backend.cfg
        self.cfg.setSnapshotsMode('local')
        self.cfg.setNotify(True)
        self.assertTrue(ui.save(self.cfg), 'premise: a plain save works')
        self.file = Path(self.backend.config_path())

    def they_write(self):
        kept = [line for line in self.file.read_text().splitlines(True)
                if '.exclude.' not in line]
        self.file.write_text(''.join(kept) + THEIRS)


class TheFileTests(ConfigTestCase):
    def test_what_they_wrote_survives_our_save(self):
        self.they_write()
        self.cfg.setNotify(False)
        self.assertFalse(ui.save(self.cfg))
        self.assertIn('/externo', self.file.read_text())
        self.assertTrue(self.backend.config_conflict)

    def test_our_own_saves_are_not_somebody_else(self):
        for value in (False, True, False):
            self.cfg.setNotify(value)
            self.assertTrue(ui.save(self.cfg))
        self.assertFalse(self.backend.config_conflict)

    def test_the_same_text_with_another_date_is_no_conflict(self):
        os.utime(self.file, (1, 1))
        self.assertTrue(ui.save(self.cfg))

    def test_a_conflict_that_went_away_is_forgotten(self):
        ours = self.file.read_bytes()
        self.they_write()
        self.assertFalse(ui.save(self.cfg))
        self.file.write_bytes(ours)
        self.assertTrue(ui.save(self.cfg))
        self.assertFalse(self.backend.config_conflict)

    def test_a_file_that_is_gone_is_written_again(self):
        self.file.unlink()
        self.assertTrue(ui.save(self.cfg))
        self.assertTrue(self.file.exists())

    def test_reading_it_again_takes_theirs_and_saves_work(self):
        self.they_write()
        self.cfg.setNotify(False)
        ui.save(self.cfg)
        self.assertTrue(self.backend.adopt_config())
        self.assertEqual(list(self.cfg.exclude()), ['/externo'])
        self.assertTrue(self.cfg.notify(), 'the refused change came back')
        self.cfg.setNotify(False)
        self.assertTrue(ui.save(self.cfg))
        self.assertIn('/externo', self.file.read_text())

    def test_the_profile_in_use_may_have_been_deleted(self):
        pid = self.backend.create_profile('Trabajo')
        self.backend.set_current_profile(pid)
        self.file.write_text(''.join(
            line for line in self.file.read_text().splitlines(True)
            if not line.startswith('profile%s.' % pid)))
        self.assertTrue(self.backend.adopt_config())
        self.assertEqual(str(self.backend.current_profile()), '1')

    def test_a_new_profile_says_the_real_reason(self):
        self.they_write()
        with self.assertRaises(RuntimeError) as caught:
            self.backend.create_profile('Trabajo')
        self.assertIn('Otro programa', str(caught.exception))
        self.assertIn('/externo', self.file.read_text())


class TheWindowTests(ConfigTestCase):
    _ids = itertools.count()

    def setUp(self):
        super().setUp()
        self.app = Adw.Application(
            application_id='org.test.BitGnomeConflict%d' % next(self._ids),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = self.backend
        self.app.force_wizard = False
        self.cfg.setInclude([(str(Path(self.home.name)), 0)])
        ui.save(self.cfg)

        from bitgnome.prefs import PreferencesWindow
        from bitgnome.window import MainWindow
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        self.said = []
        self.win.toast = lambda text, *_a, **_k: self.said.append(text)
        pump(20)
        self.prefs = self.app.preferences = PreferencesWindow(self.app)
        self.closed = []
        self.prefs.close = lambda: self.closed.append(True)
        self.shown = []
        original = ui.present_dialog
        ui.present_dialog = lambda dialog, *_a, **_k: self.shown.append(dialog)
        self.addCleanup(setattr, ui, 'present_dialog', original)

    def conflict(self):
        self.they_write()
        self.cfg.setNotify(False)
        self.assertFalse(self.prefs._save())
        pump(20)

    def test_it_is_explained_once_and_not_blamed_on_the_engine(self):
        self.conflict()
        self.prefs._save()
        pump(20)
        self.assertEqual([d.get_heading() for d in self.shown],
                         ['Otro programa ha cambiado la configuración'])

    def test_reloading_shows_theirs(self):
        self.conflict()
        self.shown[0].emit('response', 'reload')
        self.assertEqual(list(self.cfg.exclude()), ['/externo'])
        self.assertEqual(self.closed, [True])
        self.assertIn('Configuración recargada', self.said)

    def test_not_now_keeps_their_file_and_asks_again(self):
        self.conflict()
        self.shown[0].emit('response', 'later')
        self.assertEqual(self.closed, [])
        self.prefs._save()
        pump(20)
        self.assertEqual(len(self.shown), 2)
        self.assertIn('/externo', self.file.read_text())

    def test_it_waits_for_a_copy_that_is_running(self):
        self.conflict()
        self.backend.busy_backup = True
        self.addCleanup(setattr, self.backend, 'busy_backup', False)
        self.shown[0].emit('response', 'reload')
        self.assertTrue(self.backend.config_conflict)
        self.assertEqual(self.closed, [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
