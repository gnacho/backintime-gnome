"""What the first real run through the assistant got wrong (#582 to #585).

Retention could not be chosen and replaced the one a profile had, the folder
for an encrypted copy had to be made by hand, an exFAT disk was taken without
a word, and every refused click added one more copy of the same message.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk  # noqa: E402

from bitgnome import backend as _backend  # noqa: E402
from bitgnome import retention  # noqa: E402
from bitgnome.encryption import encrypted_folder_for  # noqa: E402
from bitgnome.wizard import FirstRunWizard  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


def labels(widget):
    found = []
    if isinstance(widget, Gtk.Label):
        found.append(widget.get_text())
    child = widget.get_first_child()
    while child is not None:
        found += labels(child)
        child = child.get_next_sibling()
    return found


class WizardCase(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg
        self.app.backend.apply_automation = lambda: True
        self.root = Path(self.home.name)
        self.source = self.root / 'datos'
        self.source.mkdir(exist_ok=True)
        self.disk = self.root / f'disco-{self.id().rsplit(".", 1)[-1]}'
        self.disk.mkdir()
        # One Config outlives each test, so every one starts from a profile
        # with nowhere to copy to.
        self.app.backend.set_destination_path('')

    def wizard(self, step=3, destination=None):
        wizard = FirstRunWizard(self.app)
        self.addCleanup(wizard.destroy)
        wizard.folders = {str(self.source)}
        if destination is not None:
            wizard.destination = str(destination)
        wizard.frequency = 'none'
        wizard._frequency_ready = True
        wizard.step = step
        wizard._render()
        return wizard

    def stored(self):
        on, value, unit = self.cfg.removeOldSnapshots()
        return on, value, _backend.retention_unit_name(unit)


class RetentionTests(WizardCase):
    def existing(self, *policy):
        self.app.backend.set_destination_path(str(self.disk))
        self.cfg.setRemoveOldSnapshots(*policy)

    def test_a_new_profile_starts_at_two_years(self):
        wizard = self.wizard(destination=self.disk)
        self.assertEqual('2y', wizard.retention)
        self.assertTrue(wizard._apply())
        self.assertEqual((True, 2, 'YEAR'), self.stored())

    def test_what_was_chosen_is_shown_and_written(self):
        wizard = self.wizard(step=2, destination=self.disk)
        self.assertIn('2 semanas', labels(wizard.card))
        wizard._on_retention('2w')
        wizard.step = 4
        wizard._render()
        self.assertIn('2 semanas', labels(wizard.card))
        self.assertTrue(wizard._apply())
        self.assertEqual((True, 2, 'WEEK'), self.stored())

    def test_always_switches_the_cleanup_off(self):
        wizard = self.wizard(destination=self.disk)
        wizard._on_retention('forever')
        self.assertTrue(wizard._apply())
        self.assertFalse(self.stored()[0])

    def test_an_existing_age_survives_the_assistant(self):
        self.existing(True, 5, _backend.retention_unit_for('YEAR'))
        wizard = self.wizard(step=2)
        self.assertEqual('custom', wizard.retention)
        self.assertIn('Ahora: 5 años', labels(wizard.card))
        wizard.step = 4
        wizard._render()
        self.assertIn('5 años', labels(wizard.card))
        self.assertTrue(wizard._apply())
        self.assertEqual((True, 5, 'YEAR'), self.stored())

    def test_an_age_that_cannot_be_read_is_not_replaced(self):
        self.existing(True, 5, _backend.retention_unit_for('YEAR'))
        with mock.patch.object(type(self.cfg), 'removeOldSnapshots',
                               side_effect=ValueError('roto')):
            wizard = self.wizard(step=2)
            self.assertIsNone(wizard.retention)
            self.assertTrue(wizard._apply())
        self.assertEqual((True, 5, 'YEAR'), self.stored())

    def test_the_encrypted_way_writes_it_too(self):
        wizard = self.wizard(destination=self.disk)
        wizard._on_retention('1y')
        wizard.encrypt = True
        wizard._apply_password = 'x'
        with mock.patch.object(self.app.backend, 'setup_local_gocryptfs'):
            self.assertTrue(wizard._apply_encrypted())
        self.assertEqual((True, 1, 'YEAR'), self.stored())

    def test_every_choice_reads_back_as_itself(self):
        for key, _label in retention.CHOICES:
            retention.store_choice(self.cfg, key)
            self.assertEqual(
                key, retention.choice_for(self.cfg.removeOldSnapshots()))


class EncryptedFolderTests(WizardCase):
    def setUp(self):
        super().setUp()
        (self.disk / 'fotos').mkdir()
        self.inside = self.disk / 'backintime-encrypted'

    def encrypting(self):
        wizard = self.wizard(destination=self.disk)
        wizard.encrypt = True
        wizard._render()
        wizard.password_entry.set_text('clave')
        wizard.password_confirm.set_text('clave')
        return wizard

    def test_a_new_folder_inside_is_proposed_and_nothing_made_yet(self):
        wizard = self.encrypting()
        self.assertTrue(
            any(str(self.inside) in text for text in labels(wizard.card)),
            'the page does not say where the copy will go')
        wizard._go(4)
        self.assertEqual(4, wizard.step)
        self.assertIn(str(self.inside), labels(wizard.card))
        self.assertEqual(['fotos'], os.listdir(self.disk))

    def test_that_folder_is_the_one_set_up(self):
        wizard = self.encrypting()
        wizard._apply_password = 'clave'
        with mock.patch.object(self.app.backend,
                               'setup_local_gocryptfs') as setup:
            wizard._apply_encrypted()
        self.assertEqual(str(self.inside), setup.call_args[0][0])

    def test_without_encryption_the_chosen_folder_stays(self):
        self.assertEqual(str(self.disk),
                         self.wizard(destination=self.disk)._target())

    def test_a_folder_in_use_is_left_alone(self):
        self.inside.mkdir()
        self.assertEqual(str(self.inside), encrypted_folder_for(str(self.disk)))
        (self.inside / 'algo').write_text('x')
        self.assertEqual(str(self.inside) + '-2',
                         encrypted_folder_for(str(self.disk)))

    def test_a_link_to_nowhere_is_not_followed(self):
        self.inside.symlink_to(self.disk / 'no-existe')
        self.assertEqual(str(self.inside) + '-2',
                         encrypted_folder_for(str(self.disk)))

    def test_an_empty_folder_is_used_as_it_is(self):
        self.assertEqual(str(self.disk / 'fotos'),
                         encrypted_folder_for(str(self.disk / 'fotos')))

    def test_a_bad_password_is_said_on_the_page_that_asks_for_it(self):
        wizard = self.encrypting()
        wizard.password_confirm.set_text('otra')
        wizard._go(4)
        self.assertEqual(3, wizard.step)
        self.assertIn('Las contraseñas no coinciden', labels(wizard.card))
        wizard.password_confirm.set_text('clave')
        self.assertNotIn('Las contraseñas no coinciden', labels(wizard.card))


class FatDiskTests(WizardCase):
    def on(self, kind):
        return mock.patch.object(_backend, 'filesystem_type',
                                 return_value=kind)

    def test_it_is_refused_by_name(self):
        for kind, name in (('exfat', 'exFAT'), ('vfat', 'FAT')):
            with self.on(kind):
                self.assertIn(name, _backend.destination_write_problem(
                    str(self.disk)))
        with self.on('ext4'):
            self.assertEqual('', _backend.destination_write_problem(
                str(self.disk)))

    def test_the_assistant_stops_there_encrypted_or_not(self):
        for encrypt in (False, True):
            wizard = self.wizard(destination=self.disk)
            wizard.encrypt = encrypt
            wizard._render()
            with self.on('exfat'):
                wizard._go(4)
            self.assertEqual(3, wizard.step)
            self.assertIn('exFAT', ' '.join(labels(wizard.card)))

    def test_the_encrypted_setup_refuses_a_new_store(self):
        if not _backend.can_set_up_gocryptfs():
            self.skipTest('no encryption on this engine')
        with self.on('exfat'), self.assertRaisesRegex(RuntimeError, 'exFAT'):
            self.app.backend.setup_local_gocryptfs(str(self.disk), 'clave')
        self.assertEqual([], os.listdir(self.disk))

    def test_the_mount_table_is_read_right(self):
        disk = os.path.realpath(self.disk)
        spaced = Path(disk) / 'mi disco'
        spaced.mkdir()
        table = self.root / 'mounts'
        table.write_text(
            '/dev/a / ext4 rw 0 0\n'
            f'auto {disk} autofs rw 0 0\n'
            f'/dev/b {disk} exfat rw 0 0\n'
            f'/dev/c {disk}/mi\\040disco vfat rw 0 0\n')
        for path, kind in ((disk, 'exfat'), (disk + '/no/existe', 'exfat'),
                           (disk + '-otro', 'ext4'), (spaced, 'vfat')):
            self.assertEqual(kind, _backend.filesystem_type(path, str(table)))
        self.assertEqual('', _backend.filesystem_type(disk, '/no/existe'))


class OneMessageTests(WizardCase):
    def test_refused_clicks_do_not_pile_up(self):
        wizard = self.wizard()
        wizard.destination = ''
        for _n in range(3):
            wizard._go(4)
        said = 'Elige un destino para las copias'
        self.assertEqual(1, labels(wizard.card).count(said))
        wizard._toast('otra cosa')
        self.assertNotIn(said, labels(wizard.card))
        wizard._go(2)
        self.assertNotIn('otra cosa', labels(wizard.card))


if __name__ == '__main__':
    unittest.main()
