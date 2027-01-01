"""A destination we cannot read is not a profile without copies (#358).

The window showed «Sin copias todavía - Crea la primera copia para
empezar a viajar en el tiempo» over a destination holding snapshots,
because every layer below it reported the failure as emptiness:

    ensure_mounted()         -> True, destination_problem None
    list_snapshots_strict()  -> [] without raising
    _update_hero()           -> elif count == 0

That is not a stale label on a backup tool, it is an instruction to
start over, and the user acts on it.

Reachable without anything unusual: a backup disk whose tree belongs to
another uid - which is what happens after reinstalling the system and
plugging the old disk back in, precisely the recovery the tool exists
for - or a filesystem root mounted without uid=/gid=.

The honest branch was already written at window.py:1280, with a comment
saying that claiming "no copies yet" over a full disk is a lie. It was
never reached because nothing populated destination_problem for this.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home  # noqa: E402


class UnreadableDestinationTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        if os.geteuid() == 0:
            self.skipTest('root can read a 0o000 directory')
        self.home = isolated_home(self)
        UnreadableDestinationTests.serial += 1
        self.app = Adw.Application(
            application_id='org.test.BitGnomeDestination%d'
                           % UnreadableDestinationTests.serial,
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.backend = self.backend
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        self.root = Path(tempfile.mkdtemp(prefix='bitgnome-destination-'))
        self.addCleanup(self._restore_permissions)
        self.backend.set_destination_path(str(self.root))
        # A working profile copies something: with an empty list the engine
        # refuses to run and the front page says so instead (#533).
        source = Path(self.home.name) / 'Documentos'
        source.mkdir(parents=True, exist_ok=True)
        self.backend.cfg.setInclude([(str(source), 0)])

    def _restore_permissions(self):
        os.chmod(self.root, 0o700)

    def _fill(self, count=2):
        """Snapshots in the shape the engine lists, so this is its view."""
        full = Path(self.backend.cfg.snapshotsFullPath())
        for n in range(count):
            stamp = '2026122%d-100000-12%d' % (n, n)
            (full / stamp / 'backup').mkdir(parents=True)
            (full / stamp / 'backup' / 'informe.odt').write_text('x')
            (full / stamp / 'info').write_text('[main]\n')
        return full

    def _hero(self):
        self.win._apply_snapshots(self.backend.list_snapshots())
        return self.win.hero_title.get_text()

    def test_a_full_destination_we_cannot_read_is_not_reported_as_empty(self):
        """The defect as the user met it, on the same disk twice."""
        self._fill()
        self.assertEqual(self._hero(), 'Todo protegido',
                         'the fixture does not reproduce a working profile')

        os.chmod(self.root, 0o000)
        self.assertEqual(
            self._hero(), 'No se puede leer el destino',
            'the window invites the user to create their first copy while '
            'looking at a disk that already holds snapshots')
        self.assertIn('destino', self.win.hero_sub.get_text())

    def test_the_warning_goes_away_when_the_destination_can_be_read(self):
        """The other half, and the first fix got this wrong.

        An alarm that never clears is the same lie pointing the other
        way: the snapshots came back and the window still refused to
        admit it.
        """
        self._fill()
        os.chmod(self.root, 0o000)
        self.assertEqual(self._hero(), 'No se puede leer el destino')

        os.chmod(self.root, 0o700)
        self.assertEqual(
            self._hero(), 'Todo protegido',
            'the destination is readable again and the window is still '
            'showing the warning')
        self.assertIsNone(self.backend.destination_problem,
                          'the problem was never cleared')

    def test_an_empty_destination_still_reads_as_no_copies_yet(self):
        """Do not turn every fresh profile into an alarm."""
        self.assertEqual(
            self._hero(), 'Sin copias todavía',
            'a new profile with nothing backed up yet now looks broken')

    def test_strict_listing_keeps_the_promise_in_its_docstring(self):
        """«Any guard that protects existing data has to tell them apart.»

        list_snapshots_strict() exists to raise instead of answering [],
        and is what the guards at backend.py:1241 and 1452 ask before
        switching a profile to encryption. For an unreadable destination
        it used to answer [] without raising, so `if existing:` did not
        fire and the flow continued past the guard - stopping further
        down only through a bare PermissionError out of
        destination_is_empty_or_initialized(), which is luck, not design.
        """
        self._fill(count=1)
        self.assertEqual(len(self.backend.list_snapshots_strict()), 1)

        os.chmod(self.root, 0o000)
        with self.assertRaises(OSError) as caught:
            self.backend.list_snapshots_strict()
        self.assertIn('destino', str(caught.exception),
                      'the message has to name the destination, it is what '
                      'the guard shows the user')

    def test_a_destination_that_does_not_exist_is_left_to_the_mount_check(self):
        """Not every failure belongs to this check.

        A destination that has yet to be created is an ordinary new
        profile. The mount validation already refuses the cases where a
        missing directory is the actual fault, and answering here as well
        would report every unconfigured profile as unreadable.
        """
        missing = self.root / 'todavia-no-existe'
        self.assertFalse(missing.exists())
        self.assertIsNone(
            self.backend._unreadable_destination(str(missing)),
            'a path that is simply not there was reported as unreadable')
        self.assertIsNone(self.backend._unreadable_destination(''),
                          'an unconfigured profile was reported as unreadable')

        # And the distinction is real, not an excuse to answer None
        # everywhere: the same call on an unreadable path does report.
        os.chmod(self.root, 0o000)
        self.assertIsNotNone(
            self.backend._unreadable_destination(str(self.root)),
            'nothing is reported as unreadable, so the check is inert')

    def test_the_reason_is_taken_from_the_error_and_not_guessed(self):
        os.chmod(self.root, 0o000)
        exc = self.backend._unreadable_destination(str(self.root))
        self.assertIsInstance(exc, OSError)
        self.assertEqual(exc.errno, 13, 'expected EACCES from the kernel')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('UNREADABLE_DESTINATION_TESTS_PASSED')
    else:
        raise SystemExit(1)
