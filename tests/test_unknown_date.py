"""A point with an unreadable date must not wear the previous one's.

backend.snapshot_label() answers None for a snapshot whose name cannot be
parsed and for any failure reading it. _apply_mode() only filled the header
when the label was a datetime, with no else branch, so date_big, date_rel,
tl_label and tl_sub kept the text of the point shown before: the window
offered to restore one moment while naming another one, which is the worst
possible lie in a backup tool.
"""
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
from gi.repository import Adw, Gio  # noqa: E402

import bitgnome.window as window_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class FakeSid:
    """A point in time, with a date the core can or cannot read."""

    def __init__(self, name, date):
        self.displayName = name
        self.date = date

    def path(self, *_args, **_kwargs):
        return f'/destino/{self.displayName}'


class SilentWorker:
    def __init__(self, work, done=None, *args, **kwargs):
        self.work = work
        self.done = done

    def start(self):
        return None


class UnknownDateTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.original_worker = window_module.Worker
        window_module.Worker = SilentWorker
        self.addCleanup(self._restore)

        UnknownDateTests.serial += 1
        self.app = Adw.Application(
            application_id=f'org.test.BitGnomeDate{UnknownDateTests.serial}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)

        readable = FakeSid('20261105-090000-123',
                           datetime.datetime(2026, 11, 5, 9, 0, 0))
        broken = FakeSid('copia-sin-fecha', 'no-es-una-fecha')
        self.win.chrono = [broken, readable]

    def _restore(self):
        window_module.Worker = self.original_worker

    def test_the_premise_holds(self):
        # snapshot_label() really does answer None for this one.
        self.assertIsNone(
            self.app.backend.snapshot_label(self.win.chrono[0]))
        self.assertIsNotNone(
            self.app.backend.snapshot_label(self.win.chrono[1]))

    def test_an_unreadable_date_does_not_inherit_the_previous_one(self):
        self.win.index = 1              # the readable point
        self.win._apply_mode()
        shown = self.win.date_big.get_text()
        self.assertTrue(shown, 'the readable point showed no date at all')

        self.win.index = 0              # the one with no readable date
        self.win._apply_mode()
        self.assertNotEqual(
            self.win.date_big.get_text(), shown,
            'the header kept the date of the point shown before')

    def test_the_header_says_the_date_is_unknown(self):
        self.win.index = 0
        self.win._apply_mode()
        self.assertIn('desconocida', self.win.date_big.get_text().lower())
        self.assertIn('no se pudo leer',
                      self.win.date_rel.get_text().lower())

    def test_the_timeline_names_the_snapshot_it_is_showing(self):
        self.win.index = 1
        self.win._apply_mode()
        self.win.index = 0
        self.win._apply_mode()
        self.assertIn('copia-sin-fecha', self.win.tl_label.get_text())
        self.assertIn('punto 1 de 2', self.win.tl_sub.get_text())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('UNKNOWN_DATE_TESTS_PASSED')
    else:
        raise SystemExit(1)
