"""UI acceptance tests for guided encrypted profiles."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.prefs import PreferencesWindow
from bitgnome.settings_sheet import SettingsSheet
from bitgnome.wizard import FirstRunWizard

from unittest import mock

from helpers import (TestApp, find_widget_by_label, isolated_home, pump_until,
                     widget_texts)


def inline_worker(fn, done):
    """Run the wizard's worker synchronously so the test can assert after."""
    try:
        result, error = fn(), None
    except Exception as exc:  # noqa: BLE001
        result, error = None, exc
    done(result, error)


class EncryptionUiTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.wizard = FirstRunWizard(self.app)
        self.wizard.step = 3
        self.wizard._render()

    def source(self):
        """A folder to back up that does not contain the destination."""
        folder = Path(self.home.name, 'datos')
        folder.mkdir(exist_ok=True)
        return str(folder)

    def test_destination_offers_an_encryption_choice(self):
        texts = ' '.join(widget_texts(self.wizard.card)).lower()
        self.assertIn('cifrar', texts)

    def test_enabling_encryption_requests_password_and_confirmation(self):
        toggle = find_widget_by_label(self.wizard.card, 'Cifrar la copia')
        self.assertIsNotNone(toggle)
        toggle.set_active(True)
        texts = ' '.join(widget_texts(self.wizard.card)).lower()
        self.assertIn('contraseña', texts)
        self.assertIn('confirmar contraseña', texts)
        self.assertIn('gocryptfs', texts)

    def test_mismatched_passwords_stop_apply(self):
        toggle = find_widget_by_label(self.wizard.card, 'Cifrar la copia')
        toggle.set_active(True)
        # A real folder that does not contain the destination: '/tmp'
        # did, because the isolated home lives there, and the wizard
        # now refuses a destination inside a backed up folder.
        self.wizard.folders = {self.source()}
        self.wizard.destination = self.home.name + '/destination'
        self.wizard.password_entry.set_text('first-secret')
        self.wizard.password_confirm.set_text('different-secret')
        self.app.backend.apply_automation = lambda: True
        self.assertFalse(self.wizard._apply())
        texts = ' '.join(widget_texts(self.wizard.card)).lower()
        self.assertIn('no coinciden', texts)

    def test_wizard_keeps_encryption_fields_when_navigating_back(self):
        toggle = find_widget_by_label(self.wizard.card, 'Cifrar la copia')
        toggle.set_active(True)
        self.wizard.password_entry.set_text('keep-secret')
        self.wizard.password_confirm.set_text('keep-secret')
        self.wizard.step = 4
        self.wizard._render()
        self.wizard.step = 3
        self.wizard._render()
        self.assertEqual(self.wizard.password_entry.get_text(), 'keep-secret')
        self.assertEqual(self.wizard.password_confirm.get_text(), 'keep-secret')

    def test_wizard_applies_the_guided_encrypted_profile(self):
        toggle = find_widget_by_label(self.wizard.card, 'Cifrar la copia')
        toggle.set_active(True)
        # A real folder that does not contain the destination: '/tmp'
        # did, because the isolated home lives there, and the wizard
        # now refuses a destination inside a backed up folder.
        self.wizard.folders = {self.source()}
        self.wizard.destination = self.home.name + '/new-encrypted'
        self.wizard.password_entry.set_text('same-secret')
        self.wizard.password_confirm.set_text('same-secret')
        calls = []

        def setup(destination, password, **options):
            calls.append((destination, password, options))

        self.app.backend.setup_local_gocryptfs = setup
        self.app.backend.apply_automation = lambda: True
        with mock.patch('bitgnome.wizard.Worker', inline_worker):
            self.assertTrue(self.wizard._apply())
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], self.wizard.destination)
        self.assertEqual(calls[0][1], 'same-secret')
        self.assertTrue(self.wizard._applied)

    def test_profile_with_snapshots_is_not_silently_switched_to_encryption(self):
        toggle = find_widget_by_label(self.wizard.card, 'Cifrar la copia')
        toggle.set_active(True)
        # A real folder that does not contain the destination: '/tmp'
        # did, because the isolated home lives there, and the wizard
        # now refuses a destination inside a backed up folder.
        self.wizard.folders = {self.source()}
        self.wizard.destination = self.home.name + '/new-encrypted'
        self.wizard.password_entry.set_text('same-secret')
        self.wizard.password_confirm.set_text('same-secret')
        # The guard reads the destination strictly, so that an unreadable
        # destination is not taken for an empty one.
        self.app.backend.list_snapshots = lambda: [object()]
        self.app.backend.list_snapshots_strict = lambda: [object()]
        original = self.app.backend.profile_mode()
        with mock.patch('bitgnome.wizard.Worker', inline_worker):
            self.wizard._apply()
        self.assertFalse(self.wizard._applied)
        self.assertEqual(self.app.backend.profile_mode(), original)
        self.assertIn('perfil nuevo',
                      ' '.join(widget_texts(self.wizard.card)).lower())

    def test_a_destination_filled_meanwhile_is_rejected(self):
        """The folder inside was free when shown and is not any more."""
        toggle = find_widget_by_label(self.wizard.card, 'Cifrar la copia')
        toggle.set_active(True)
        destination = self.home.name + '/existing'
        os.mkdir(destination)
        Path(destination, 'snapshot').write_text('keep me')
        # A real folder that does not contain the destination: '/tmp'
        # did, because the isolated home lives there, and the wizard
        # now refuses a destination inside a backed up folder.
        self.wizard.folders = {self.source()}
        self.wizard.destination = destination
        self.wizard.password_entry.set_text('same-secret')
        self.wizard.password_confirm.set_text('same-secret')
        self.app.backend.apply_automation = lambda: True
        inside = Path(self.wizard._target())
        self.assertEqual(Path(destination), inside.parent)
        inside.mkdir()
        (inside / 'other').write_text('keep me too')
        self.assertFalse(self.wizard._apply())
        self.assertTrue(Path(destination, 'snapshot').exists())
        self.assertEqual(['other'], os.listdir(inside))
        texts = ' '.join(widget_texts(self.wizard.card)).lower()
        self.assertIn('vacía', texts)

    def test_summary_shows_the_encryption_backend(self):
        toggle = find_widget_by_label(self.wizard.card, 'Cifrar la copia')
        toggle.set_active(True)
        self.wizard.step = 4
        self.wizard._render()
        texts = ' '.join(widget_texts(self.wizard.card)).lower()
        self.assertIn('cifrado', texts)
        self.assertIn('gocryptfs', texts)

    def test_settings_offers_encryption_setup(self):
        settings = SettingsSheet(self.app)
        texts = ' '.join(widget_texts(settings.body)).lower()
        self.assertIn('cifrar', texts)

    def test_encryption_warns_that_the_password_is_required_for_restore(self):
        toggle = find_widget_by_label(self.wizard.card, 'Cifrar la copia')
        toggle.set_active(True)
        texts = ' '.join(widget_texts(self.wizard.card)).lower()
        self.assertIn('sin ella no podrás restaurar', texts)

    def test_advanced_editor_routes_encrypted_mode_through_guided_setup(self):
        original = self.app.backend.profile_mode()
        window = PreferencesWindow(self.app)
        # Per window now, so the index comes from the window's own list.
        window.mode_row.set_selected(
            window._modes.index('local_gocryptfs'))
        window._on_mode_changed(window.mode_row)
        self.assertEqual(self.app.backend.profile_mode(), original)
        dialog = getattr(window, 'encryption_dialog', None)
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.get_visible())

    def test_settings_lets_an_ssh_encrypted_profile_be_configured(self):
        """It used to send the user to the profile manager instead (#29).

        The guided setup now covers ssh_gocryptfs, so the button opens it
        rather than being greyed out with an explanation.
        """
        self.app.backend.profile_mode = lambda: 'ssh_gocryptfs'
        self.app.backend.profile_summary = lambda: (
            'ssh_gocryptfs', '/remote/encrypted')
        settings = SettingsSheet(self.app)
        button = find_widget_by_label(settings.body, 'Configurar cifrado…')
        self.assertTrue(button.get_sensitive())
        self.assertIn('ssh',
                      ' '.join(widget_texts(settings.body)).lower())

    def test_wizard_does_not_offer_local_encryption_for_ssh_profile(self):
        self.app.backend.profile_mode = lambda: 'ssh_gocryptfs'
        wizard = FirstRunWizard(self.app)
        wizard.step = 3
        wizard._render()
        self.assertIsNone(find_widget_by_label(wizard.card, 'Cifrar la copia'))

    def test_settings_shows_an_active_encrypted_profile(self):
        self.app.backend.profile_mode = lambda: 'local_gocryptfs'
        self.app.backend.profile_summary = lambda: (
            'local_gocryptfs', '/tmp/encrypted')
        settings = SettingsSheet(self.app)
        texts = ' '.join(widget_texts(settings.body)).lower()
        self.assertIn('cifrado activo', texts)
        self.assertIn('gocryptfs', texts)

    def test_encrypted_settings_use_guided_destination_instead_of_plain_picker(self):
        self.app.backend.profile_mode = lambda: 'local_gocryptfs'
        self.app.backend.profile_summary = lambda: (
            'local_gocryptfs', '/tmp/encrypted')
        settings = SettingsSheet(self.app)
        change = find_widget_by_label(settings.destination_row, 'Cambiar…')
        self.assertFalse(change.get_sensitive())

    def test_existing_encrypted_profile_can_keep_its_password(self):
        self.app.backend.profile_mode = lambda: 'local_gocryptfs'
        self.app.backend.profile_summary = lambda: (
            'local_gocryptfs', '/tmp/encrypted')
        self.app.backend.destination_path = lambda: '/tmp/encrypted'
        settings = SettingsSheet(self.app)
        button = find_widget_by_label(settings.body, 'Configurar cifrado…')
        button.emit('clicked')
        dialog = settings.encryption_dialog
        self.assertEqual(dialog.destination, '/tmp/encrypted')
        self.assertFalse(dialog.destination_button.get_sensitive())
        calls = []

        def setup(destination, password, **options):
            calls.append((destination, password))

        self.app.backend.setup_local_gocryptfs = setup
        dialog.password_entry.set_text('')
        dialog.password_confirm.set_text('')
        find_widget_by_label(dialog, 'Activar cifrado').emit('clicked')
        # The setup runs on a worker, so asserting straight after the click
        # only passed while the thread happened to win the race.
        self.assertTrue(pump_until(lambda: bool(calls)),
                        'the setup was never reached')
        self.assertEqual(calls, [('/tmp/encrypted', '')])

    def test_settings_button_opens_guided_encryption_dialog(self):
        settings = SettingsSheet(self.app)
        button = find_widget_by_label(settings.body, 'Cifrar copia…')
        self.assertIsNotNone(button)
        button.emit('clicked')
        dialog = getattr(settings, 'encryption_dialog', None)
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.get_visible())
        texts = ' '.join(widget_texts(dialog)).lower()
        self.assertIn('contraseña', texts)
        self.assertIn('destino', texts)

    def _open_encryption_dialog(self):
        settings = SettingsSheet(self.app)
        settings._open_encryption_setup(None)
        return settings, settings.encryption_dialog

    def test_settings_dialog_rejects_mismatched_passwords(self):
        _settings, dialog = self._open_encryption_dialog()
        dialog.destination = self.home.name + '/guided'
        dialog.password_entry.set_text('first-secret')
        dialog.password_confirm.set_text('different-secret')
        calls = []
        self.app.backend.setup_local_gocryptfs = (
            lambda *args, **kwargs: calls.append((args, kwargs)))
        find_widget_by_label(dialog, 'Activar cifrado').emit('clicked')
        self.assertEqual(calls, [])
        self.assertIn('no coinciden',
                      ' '.join(widget_texts(dialog)).lower())

    def test_settings_dialog_applies_valid_encryption(self):
        _settings, dialog = self._open_encryption_dialog()
        dialog.destination = self.home.name + '/guided'
        dialog.password_entry.set_text('same-secret')
        dialog.password_confirm.set_text('same-secret')
        calls = []

        def setup(destination, password, **options):
            calls.append((destination, password, options))

        self.app.backend.setup_local_gocryptfs = setup
        find_widget_by_label(dialog, 'Activar cifrado').emit('clicked')
        # The setup runs in a worker now, so the dialog closes from the
        # callback, not from the click handler.
        self.assertTrue(pump_until(lambda: not dialog.get_visible()))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], dialog.destination)
        self.assertEqual(calls[0][1], 'same-secret')
        self.assertFalse(dialog.get_visible())


class EncryptionFailureTests(unittest.TestCase):
    """A destination that vanished must be named as such."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = TestApp().backend

    def test_write_probe_succeeds_on_a_normal_folder(self):
        from bitgnome.encryption import write_probe

        target = Path(self.home.name) / 'destino'
        ok, message = write_probe(target)
        self.assertTrue(ok, message)
        self.assertFalse((target / '.backintime-gnome-write-probe').exists())

    def test_a_probe_left_by_an_older_version_does_not_lock_the_disk(self):
        from bitgnome.encryption import (
            destination_is_empty_or_initialized, write_probe)

        target = Path(self.home.name) / 'destino'
        target.mkdir()
        for name in ('.rewind-write-probe', '.rewind-write-probe.probe'):
            (target / name).write_bytes(b'probe')
        self.assertTrue(destination_is_empty_or_initialized(target))
        self.assertTrue(write_probe(target)[0])
        self.assertEqual(list(target.iterdir()), [])

    def test_a_probe_that_fails_mid_write_leaves_nothing_behind(self):
        # The probe is there for the disk dropping off the bus during the
        # fsync, so that is exactly when the file used to survive and lock
        # the destination for every later attempt.
        from bitgnome import encryption

        target = Path(self.home.name) / 'destino-fsync'
        with mock.patch.object(encryption.os, 'fsync',
                               side_effect=OSError(5, 'Input/output error')):
            ok, message = encryption.write_probe(target)
        self.assertFalse(ok, message)
        self.assertEqual(sorted(p.name for p in target.iterdir()), [])

    def test_a_probe_that_fails_on_the_rename_leaves_nothing_behind(self):
        from bitgnome import encryption

        target = Path(self.home.name) / 'destino-rename'
        with mock.patch.object(encryption.os, 'rename',
                               side_effect=OSError(5, 'Input/output error')):
            ok, _message = encryption.write_probe(target)
        self.assertFalse(ok)
        self.assertEqual(sorted(p.name for p in target.iterdir()), [])

    def test_a_leftover_probe_does_not_lock_the_destination(self):
        # Older versions could leave the file behind; the folder is still
        # offered as empty instead of "pick a new or empty folder" forever.
        from bitgnome.encryption import (PROBE_NAMES,
                                         destination_is_empty_or_initialized)

        for name in PROBE_NAMES:
            target = Path(self.home.name) / f'destino-{name.strip(".")}'
            target.mkdir()
            (target / name).write_bytes(b'probe')
            self.assertTrue(destination_is_empty_or_initialized(str(target)),
                            f'{name} locked the destination')

    def test_real_content_still_rejects_the_destination(self):
        from bitgnome.encryption import destination_is_empty_or_initialized

        target = Path(self.home.name) / 'con-datos'
        target.mkdir()
        (target / 'informe.odt').write_bytes(b'x')
        self.assertFalse(destination_is_empty_or_initialized(str(target)))

    def test_write_probe_reports_a_read_only_destination(self):
        from bitgnome.encryption import write_probe

        target = Path(self.home.name) / 'solo-lectura'
        target.mkdir()
        os.chmod(target, 0o500)
        self.addCleanup(os.chmod, target, 0o700)
        ok, message = write_probe(target)
        self.assertFalse(ok)
        self.assertIn('permisos', message.lower())

    def test_gocryptfs_failure_about_a_gone_device_is_explained(self):
        from bitgnome.encryption import device_problem_text

        raw = ('gocryptfs -init ... Warning: fsync failed: sync '
               '/run/media/x/gocryptfs.conf.tmp: no such device | rename ... '
               'input/output error | Return code: 24')
        text = device_problem_text(raw)
        self.assertIn('disco', text.lower())
        self.assertIn('reintentar', text.lower())

    def test_encryption_setup_refuses_a_read_only_destination(self):
        target = Path(self.home.name) / 'ro'
        target.mkdir()
        os.chmod(target, 0o500)
        self.addCleanup(os.chmod, target, 0o700)
        mode_before = self.backend.profile_mode()
        with self.assertRaises(RuntimeError) as caught:
            self.backend.setup_local_gocryptfs(str(target), 'secreto',
                                               save_in_keyring=False)
        self.assertIn('permisos', str(caught.exception).lower())
        self.assertEqual(self.backend.profile_mode(), mode_before)

if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ENCRYPTION_UI_TESTS_PASSED')
    else:
        raise SystemExit(1)
