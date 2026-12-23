"""The free space on the front page belongs to the destination in force (#469).

``_refresh_disk_usage()`` measures off-thread and caches for 30 seconds::

    if self._disk_checked and now - self._disk_checked < 30:
        return

and nothing invalidated that when the destination changed.
``profiles_changed()`` goes to ``_on_settings_changed(reload=True)``, which
resets the index, the selection, the retention result and the delta cache -
but ``_disk_free``, ``_disk_total`` and ``_disk_checked`` survived, and the
cache stopped the new destination from being measured. Measured:

    == con el destino grande (900 GB libres de 1000) ==
       portada: 'Destino · 900 GiB libres (90%)'
    == tras cambiar al perfil con el destino pequeno (1 GB) ==
       portada: 'Destino · 900 GiB libres (90%)'
       la portada ensena el disco ANTERIOR: True

This is the figure a person reads before pressing «Copiar ahora», so 900
GiB free where there is 1 GiB is the answer to "does this fit", given
confidently about the wrong disk.

statvfs is answered per path here: two real temporary folders share a
filesystem and would give the same figure, so a test built on real folders
would distinguish nothing.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests'))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import backend as _backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402
from helpers import isolated_home, pump_until  # noqa: E402

GRANDE_FREE = 900 * 1024 ** 3
PEQUENO_FREE = 1 * 1024 ** 3
TOTAL = 1000 * 1024 ** 3


class FakeStat:
    def __init__(self, free, total):
        self.f_frsize = 1
        self.f_bavail = free
        self.f_blocks = total


class FreeSpaceFollowsDestinationTests(unittest.TestCase):

    def setUp(self):
        isolated_home(self)
        self.big = tempfile.mkdtemp(prefix='destino-grande-')
        self.small = tempfile.mkdtemp(prefix='destino-pequeno-')
        self.addCleanup(os.rmdir, self.big)
        self.addCleanup(os.rmdir, self.small)
        self.space = {
            self.big: FakeStat(GRANDE_FREE, TOTAL),
            self.small: FakeStat(PEQUENO_FREE, TOTAL),
        }

        self.real_statvfs = os.statvfs
        self.real_isdir = os.path.isdir
        self.addCleanup(setattr, os, 'statvfs', self.real_statvfs)
        self.addCleanup(setattr, os.path, 'isdir', self.real_isdir)
        os.statvfs = self._statvfs
        os.path.isdir = self._isdir

        self.app = Adw.Application(
            application_id='org.test.space%d' % os.getpid(),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = _backend.Backend()
        self.app.force_wizard = False
        self.destination = [self.big]
        self.app.backend.destination_path = lambda *a, **kw: self.destination[0]
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)

    def _statvfs(self, path):
        answer = self.space.get(str(path))
        if answer is None:
            return self.real_statvfs(path)
        return answer

    def _isdir(self, path):
        return str(path) in self.space or self.real_isdir(path)

    # ------------------------------------------------------------ helpers

    def shown(self):
        label = getattr(self.window, 'meta_dest', None)
        self.assertIsNotNone(label, 'the front page has no destination label')
        return label.get_text()

    def settle(self, seconds=2.0):
        pump_until(lambda: self.window._disk_free is not None, seconds)
        self.window._update_hero()

    def figure_on_screen(self):
        """The first number in the destination line, or None."""
        text = self.shown()
        for word in text.replace('·', ' ').split():
            cleaned = word.replace('.', '').replace(',', '')
            if cleaned.isdigit():
                return int(cleaned)
        return None

    # ------------------------------------------------------------ premise

    def test_the_figure_really_gets_on_screen(self):
        # Without this every assertion below would pass over a front page
        # that never shows a number at all.
        self.window._update_hero()
        self.settle()
        self.assertEqual(
            900, self.figure_on_screen(),
            'the free space of the destination is not on the front page, so '
            'nothing here is being measured: %r' % self.shown())

    def test_the_two_destinations_are_told_apart(self):
        self.window._update_hero()
        self.settle()
        self.assertEqual(GRANDE_FREE, self.window._disk_free)
        self.destination[0] = self.small
        self.window._disk_free = None
        self.window._disk_total = None
        self.window._disk_checked = 0.0
        self.window._update_hero()
        self.settle()
        self.assertEqual(
            PEQUENO_FREE, self.window._disk_free,
            'the harness cannot tell the two destinations apart, so the '
            'tests below would pass on a window that never re-measures')

    # ------------------------------------------------------- the defect

    def test_a_profile_switch_does_not_keep_the_other_disk(self):
        self.window._update_hero()
        self.settle()
        self.assertEqual(900, self.figure_on_screen(), 'premise lost')
        self.destination[0] = self.small
        self.window.profiles_changed()
        self.settle()
        self.assertNotEqual(
            900, self.figure_on_screen(),
            'the front page of the profile just activated states the free '
            'space of the disk the previous one used: %r' % self.shown())

    def test_the_figure_shown_after_the_switch_is_the_right_one(self):
        self.window._update_hero()
        self.settle()
        self.destination[0] = self.small
        self.window.profiles_changed()
        self.settle()
        # The figure itself, not just "no longer the wrong one". Dropping
        # the measurement without clearing the cache stamp leaves the page
        # showing the destination's name instead, which does not lie but
        # says nothing for up to 30 seconds - while the person is deciding
        # whether the copy fits. Measured as a gate, where that version
        # passed.
        self.assertEqual(
            1, self.figure_on_screen(),
            'the free space of the destination now in force never arrived: '
            '%r' % self.shown())

    def test_a_destination_change_inside_one_profile_is_the_same(self):
        # settings_sheet calls on_change(reload=True), which lands in the
        # same _on_settings_changed.
        self.window._update_hero()
        self.settle()
        self.destination[0] = self.small
        self.window._on_settings_changed(reload=True)
        self.settle()
        self.assertNotEqual(
            900, self.figure_on_screen(),
            'changing the destination of this profile left the previous '
            'disk on the front page: %r' % self.shown())

    def test_a_settings_change_that_does_not_reload_also_re_measures(self):
        # reload=False repaints the hero straight away, so a figure that is
        # no longer about the destination in force is painted by it too.
        self.window._update_hero()
        self.settle()
        self.destination[0] = self.small
        self.window._on_settings_changed(reload=False)
        self.settle()
        self.assertNotEqual(
            900, self.figure_on_screen(),
            'a settings change repainted the page with the free space of '
            'the previous destination: %r' % self.shown())

    def test_a_worker_for_the_old_destination_cannot_land_afterwards(self):
        """A measurement already in flight still finishes afterwards.

        Really in flight, not simulated by setting ``_disk_worker``: with
        no worker actually blocked there is nobody to write the old answer,
        and the assertion passes over a window that was never at risk.
        Measured as a gate, where faking it did not fail.

        Without a token that answer is written over the new destination and
        sets ``_disk_checked``, locking the wrong figure in for another 30
        seconds.
        """
        import threading
        self.window._update_hero()
        self.settle()

        held = threading.Event()
        measuring = threading.Event()
        plain = self._statvfs

        def blocking(path):
            if str(path) == self.big:
                measuring.set()
                held.wait(10)
            return plain(path)

        os.statvfs = blocking
        self.window._disk_checked = 0.0
        self.window._refresh_disk_usage()
        self.assertTrue(measuring.wait(5),
                        'no measurement was started, so nothing is in flight')

        self.destination[0] = self.small
        self.window.profiles_changed()
        held.set()
        pump_until(lambda: not self.window._disk_worker, 5.0)
        self.settle()
        self.assertNotEqual(
            GRANDE_FREE, self.window._disk_free,
            'an answer about the previous destination landed after the '
            'profile changed, and set the cache stamp with it')

    def test_nothing_is_measured_on_the_main_thread(self):
        # The reason the cache exists: statvfs hangs indefinitely on a dead
        # sshfs mount, and _update_hero runs on the main thread.
        # Asked by thread, not by timing: the worker starts immediately and
        # can have measured before the assertion runs, so a list that is
        # still empty proves nothing.
        import threading
        here = threading.get_ident()
        threads = []
        os.statvfs = lambda path: (threads.append(threading.get_ident())
                                   or self._statvfs(path))
        self.window._disk_free = None
        self.window._disk_checked = 0.0
        self.window._update_hero()
        self.settle()
        self.assertNotIn(
            here, threads,
            'the destination was measured from the main thread, where '
            'statvfs hangs indefinitely on a dead sshfs mount: %r' % threads)
        self.assertTrue(
            threads, 'nothing measured at all, so this asserts nothing')


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=2)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
