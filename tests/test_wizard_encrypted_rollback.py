"""A failed encrypted setup must leave the configuration alone.

wizard.py promises that "nothing is written until _apply()", but
_apply_encrypted wrote setInclude, setScheduleMode and setRemoveOldSnapshots
before calling setup_local_gocryptfs, and never called ui.save(). When the
setup refused (not a local profile, a profile with snapshots, a non empty
destination, gocryptfs missing, a failed write probe), its rollback only
restored mode, path and password: includes, schedule and retention stayed
changed in the in-memory Config, so the next save by any other screen
persisted folders and a schedule the user never confirmed.
"""
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import GLib  # noqa: E402

from bitgnome.wizard import FirstRunWizard  # noqa: E402

from helpers import TestApp, find_widget_by_label, isolated_home  # noqa: E402


def pump_until(predicate, limit=5):
    """Turn the GTK loop until the worker's callback has landed."""
    context = GLib.MainContext.default()
    deadline = time.monotonic() + limit
    while not predicate() and time.monotonic() < deadline:
        context.iteration(False)
        time.sleep(0.01)
    return predicate()


class WizardEncryptedRollbackTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.cfg = self.app.backend.cfg
        self.wizard = FirstRunWizard(self.app)
        self.addCleanup(self.wizard.destroy)
        self.wizard.step = 3
        self.wizard._render()
        find_widget_by_label(self.wizard.card, 'Cifrar la copia').set_active(
            True)
        # A real folder that does not contain the destination: '/tmp'
        # did, because the isolated home lives there, and the wizard
        # now refuses a destination inside a backed up folder.
        self.source = Path(self.home.name) / 'datos'
        self.source.mkdir()
        self.wizard.folders = {str(self.source)}
        self.wizard.destination = str(Path(self.home.name) / 'cifrado')
        self.wizard.password_entry.set_text('secreto')
        self.wizard.password_confirm.set_text('secreto')
        self.wizard.step = 4
        self.wizard._render()
        # A profile the user has not touched from the wizard yet.
        self.cfg.setInclude([('/home/usuario/Documentos', 0)])
        self.cfg.setScheduleMode(self.cfg.NONE)
        self.before = list(self.cfg.include())
        self.calls = []

    def fail_with(self, error):
        def setup(destination, password, **options):
            self.calls.append(threading.current_thread())
            raise error

        self.app.backend.setup_local_gocryptfs = setup

    def test_a_refused_setup_does_not_touch_the_includes(self):
        self.fail_with(RuntimeError(
            'El perfil actual ya tiene copias. Crea un perfil nuevo'))
        self.wizard._apply()
        self.assertTrue(pump_until(lambda: bool(self.calls)))
        self.assertEqual(list(self.cfg.include()), self.before,
                         'the folders were written anyway')

    def test_a_refused_setup_does_not_touch_the_schedule(self):
        self.fail_with(RuntimeError('Gocryptfs no está instalado'))
        self.wizard._apply()
        self.assertTrue(pump_until(lambda: bool(self.calls)))
        self.assertEqual(self.cfg.scheduleMode(), self.cfg.NONE,
                         'the schedule was written anyway')

    def test_the_wizard_is_not_marked_as_applied(self):
        self.fail_with(RuntimeError('Gocryptfs no está instalado'))
        self.wizard._apply()
        self.assertTrue(pump_until(lambda: not self.wizard._applying))
        self.assertFalse(self.wizard._applied)

    def test_a_successful_setup_writes_and_saves_the_choices(self):
        saved = []

        def setup(destination, password, **options):
            self.calls.append(destination)

        self.app.backend.setup_local_gocryptfs = setup
        self.app.backend.apply_automation = lambda: True
        import bitgnome.wizard as wizard_module
        original_save = wizard_module.ui.save

        def save(cfg):
            saved.append(cfg)
            return True

        wizard_module.ui.save = save
        self.addCleanup(setattr, wizard_module.ui, 'save', original_save)
        self.wizard._apply()
        self.assertTrue(pump_until(lambda: self.wizard._applied))
        self.assertEqual([e[0] for e in self.cfg.include()],
                         [str(self.source)])
        self.assertTrue(saved, 'the encrypted branch never saved the config')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('WIZARD_ROLLBACK_TESTS_PASSED')
    else:
        raise SystemExit(1)
