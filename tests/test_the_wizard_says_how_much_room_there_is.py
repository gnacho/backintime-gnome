"""#497: the wizard asked for a destination and never said its free space."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome import backend as _backend  # noqa: E402
from bitgnome import ui, wizard as _wizard  # noqa: E402

from helpers import TestApp, isolated_home, pump_until  # noqa: E402

GIB = 1024 ** 3


class RoomAtTests(unittest.TestCase):
    def test_it_measures_the_disk_of_that_path(self):
        for path in ('/', '/dev/shm'):
            if not os.path.isdir(path):
                continue
            with self.subTest(path=path):
                usage = os.statvfs(path)
                self.assertEqual(_backend.room_at(path)[1],
                                 usage.f_blocks * usage.f_frsize)

    def test_a_path_that_is_not_there_has_no_figure(self):
        self.assertEqual(_backend.room_at('/no/existe'), (None, None))
        self.assertEqual(_backend.room_at(None), (None, None))


class WizardRoomTests(unittest.TestCase):
    def setUp(self):
        home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.backend.cfg.setSnapshotsMode('local')
        self.usb = Path(home.name) / 'usb'
        self.usb.mkdir()
        self.rooms = {str(self.usb): (469 * GIB, 1777 * GIB)}
        self.patch(_backend, 'room_at',
                   lambda path: self.rooms.get(path, (1, 2 * GIB)))
        # Measurements are held here and answered by the test.
        self.pending = []
        self.patch(_wizard, 'Worker',
                   lambda work, done: self.pending.append((work, done)))
        self.patch(ui, 'choose_folder',
                   lambda _parent, _title, on_path: on_path(self.picked))
        self.wizard = _wizard.FirstRunWizard(self.app)
        self.addCleanup(self.wizard.destroy)
        self.wizard.folders = set()
        self.wizard.destination = ''
        self.wizard.step = 3
        self.wizard._render()
        self.pending.clear()

    def patch(self, owner, name, value):
        self.addCleanup(setattr, owner, name, getattr(owner, name))
        setattr(owner, name, value)

    def pick(self, path):
        from gi.repository import Gtk
        self.picked = str(path)
        self.wizard._choose_destination(Gtk.Button())

    def measure(self):
        for work, done in self.pending:
            done(work(), None)
        self.pending.clear()

    def note(self):
        return self.wizard.destination_note.get_text()

    def test_the_chosen_destination_says_its_room(self):
        self.pick(self.usb)
        self.assertEqual(self.note(), 'Destino actual: %s' % self.usb)
        self.measure()
        self.assertEqual(
            self.note(),
            'Destino actual: %s · 469 GiB libres de 1.7 TiB' % self.usb)

    def test_the_stored_destination_says_it_too(self):
        self.wizard.destination = str(self.usb)
        self.wizard._render()
        self.measure()
        self.assertIn('469 GiB libres', self.note())

    def test_nothing_is_measured_without_a_destination(self):
        self.wizard._render()
        self.assertEqual(self.pending, [])

    def test_no_figure_when_it_cannot_be_measured(self):
        self.rooms[str(self.usb)] = (None, None)
        self.pick(self.usb)
        self.measure()
        self.assertEqual(self.note(), 'Destino actual: %s' % self.usb)

    def test_a_late_answer_does_not_cover_a_refusal(self):
        self.pick(self.usb)
        self.pick('/no/existe')
        refusal = self.note()
        self.assertNotIn(str(self.usb), refusal, 'premise: it was refused')
        self.measure()
        self.assertEqual(self.note(), refusal)

    def test_with_the_real_worker(self):
        self.patch(_wizard, 'Worker', _backend.Worker)
        self.pick(self.usb)
        pump_until(lambda: 'libres' in self.note())
        self.assertIn('469 GiB libres', self.note())


if __name__ == '__main__':
    unittest.main(verbosity=2)
