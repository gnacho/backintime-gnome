"""A password setting that cannot be read answered «it is at hand» (#436).

`_password_at_hand()` consults `passwordUseCache()` and `passwordSave()`,
which on 2.0 reach `Konfig.to_bool()`::

    def to_bool(value: str) -> bool:
        return {'true': True, 'false': False}[value.lower()]

A dict lookup, so anything else is a KeyError - the shape of `copyLinks()`
in #430. `missing_password_ids()` caught it with ``return []  # unknown:
never block the mount on a guess`` and `password_available()` is `not
missing_password_ids()`, so "could not tell" came back as "yes".

Measured, one process per value, own HOME, on a profile that genuinely
does **not** have its password::

    == password.save=«false» ==       (healthy)
      _password_at_hand(1) -> False
      missing -> [1] | available -> False
    == password.save=«x» ==
      _password_at_hand(1) -> lanza KeyError: 'x'
      missing -> [] | available -> True       <<<
    == password.save=«» ==
      missing -> [] | available -> True       <<<
    == password.save=«TRUE» ==        (readable, really at hand)
      _password_at_hand(1) -> True
      missing -> [] | available -> True

So the unreadable value gave the same answer as a password that really is
at hand, while the truth was "unknown" and the safe answer is the one
`false` gives. The write survives the failed read, as in #412, #413, #415,
#420, #422, #425, #426, #430 and #434: `tras escribir True -> 'true'`.

What it cost: `password_available()` is the gate in front of mounting, so
a True answer skipped `_ask_password()` in `_prepare_profile()` and the
«El perfil cifrado necesita su contraseña» guard in `ensure_mounted()`.
Past that gate the core falls back to `getpass` on stdin - the freeze that
`password_available()`'s own docstring says it exists to prevent.

And asking is no use on its own, measured too::

    == modo ssh_gocryptfs, password.save=x ==
      set_profile_password -> lanza KeyError: 'x'

because the core reads both settings before storing a password
(password.py:356, `setPasswordDb` is line 362 and never runs), so the
dialog could only end in «No se pudo guardar la contraseña: 'x'». The
switches that repair it are in the advanced preferences, where an
unreadable switch already warns and writes a valid value when touched
(#420) - so the window says that instead of asking.

These values are written to a real config here, unlike #434's, because
loading one does not poison the process: `password.save` is not an enum,
so `get_config_and_select_profile` does not raise on it, and two
`Backend()` in a row were measured loading fine.
"""
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

import gi

gi.require_version('Adw', '1')
from gi.repository import Adw, Gio      # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import ui                                       # noqa: E402
from bitgnome.backend import Backend                          # noqa: E402
from bitgnome.window import MainWindow                        # noqa: E402

from helpers import isolated_home, pump_until                 # noqa: E402

CONFIG = '~/.config/backintime/config'
MODE = 'local_gocryptfs'
NOTE = 'no se pudo leer la configuración de contraseñas'

#: Every way the stored value fails to become a bool, and the one way an
#: engine that is not this one spells a true: `to_bool` lowercases, so
#: «TRUE» is readable and must not be reported as broken.
BROKEN = ('x', '', '1', 'yes')
READABLE = ('true', 'false', 'TRUE', 'False')


def poison(value, key='password.save', mode=MODE):
    path = Path(os.path.expanduser(CONFIG))
    full = f'profile1.snapshots.{mode}.{key}'
    raw = path.read_text()
    line = f'{full}={value}'
    if re.search(rf'^{re.escape(full)}=.*$', raw, re.M):
        raw = re.sub(rf'^{re.escape(full)}=.*$', line, raw, flags=re.M)
    else:
        raw = raw.rstrip('\n') + '\n' + line + '\n'
    path.write_text(raw)


def stored(key='password.save', mode=MODE):
    path = Path(os.path.expanduser(CONFIG))
    full = f'profile1.snapshots.{mode}.{key}'
    found = re.search(rf'^{re.escape(full)}=(.*)$', path.read_text(), re.M)
    return found.group(1) if found else None


class EncryptedProfileTestCase(unittest.TestCase):
    """An encrypted profile that really does not have its password."""

    def setUp(self):
        self.home = isolated_home(self)
        backend = Backend()
        if backend.cfg is None or backend.error:
            self.skipTest('core unavailable: %r' % (backend.error,))
        backend.cfg.setSnapshotsMode(MODE)
        backend.cfg.setPasswordSave(False)
        backend.cfg.setPasswordUseCache(False)
        ui.save(backend.cfg)
        self.backend = Backend()
        if self.backend.cfg is None or self.backend.error:
            self.skipTest('core unavailable: %r' % (self.backend.error,))
        # The premise of every check below: without the password, and with
        # the settings readable, the profile is correctly reported as
        # missing it. If this stops holding, nothing else here means
        # anything.
        self.assertEqual([1], self.backend.missing_password_ids(),
                         'the profile this file breaks already had its '
                         'password, so «at hand» would be the truth')

    def reload(self):
        backend = Backend()
        if backend.cfg is None or backend.error:
            self.skipTest('core unavailable: %r' % (backend.error,))
        return backend


class TheAnswerTests(EncryptedProfileTestCase):
    def test_it_does_not_say_the_password_is_at_hand(self):
        for value in BROKEN:
            with self.subTest(stored=value):
                poison(value)
                backend = self.reload()
                self.assertFalse(
                    backend.password_available(),
                    'a profile whose password settings could not be read '
                    'was reported as having its password, which is what '
                    'sends the core to getpass')

    def test_it_says_it_could_not_tell(self):
        poison('x')
        self.assertIsNone(
            self.reload().missing_password_ids(),
            'an empty list is not a refusal to guess, it is the most '
            'optimistic guess there is')

    def test_the_unreadable_setting_is_named_as_such(self):
        for value in BROKEN:
            with self.subTest(stored=value):
                poison(value)
                self.assertTrue(
                    self.reload().password_settings_unreadable())

    def test_the_other_setting_counts_too(self):
        """`passwordUseCache` is read first and raises the same way."""
        poison('x', key='password.use_cache')
        backend = self.reload()
        self.assertTrue(backend.password_settings_unreadable())
        self.assertFalse(backend.password_available())

    def test_a_readable_setting_is_not_reported_as_broken(self):
        for value in READABLE:
            with self.subTest(stored=value):
                poison(value)
                self.assertFalse(
                    self.reload().password_settings_unreadable(),
                    'to_bool() lowercases, so this one reads fine')

    def test_a_profile_that_really_misses_it_still_says_so(self):
        """None of this may turn into «unreadable» for everybody."""
        backend = self.reload()
        self.assertEqual([1], backend.missing_password_ids())
        self.assertFalse(backend.password_settings_unreadable())
        self.assertFalse(backend.password_available())

    def test_a_plain_profile_is_never_called_unreadable(self):
        """A profile with no encryption needs no password at all."""
        backend = self.reload()
        backend.cfg.setSnapshotsMode('local')
        ui.save(backend.cfg)
        self.assertEqual([], backend.missing_password_ids())
        self.assertFalse(backend.password_settings_unreadable())
        self.assertTrue(backend.password_available())

    def test_the_write_survives_the_failed_read(self):
        """Which is why the fix is to report it, not to repair it here."""
        poison('x')
        backend = self.reload()
        backend.cfg.setPasswordSave(True)
        ui.save(backend.cfg)
        self.assertEqual('true', stored())


class TheMountGateTests(EncryptedProfileTestCase):
    def test_it_refuses_to_mount(self):
        """Measured by what the core is asked to do, not by `ok`.

        A first version of this only asserted `ok is False`, and the gate
        caught it: with the defect put back, `ok` is **still** False here,
        because the mount then fails on its own (no destination, no
        gocryptfs on this machine) with «No se puede inicializar el
        cifrado porque el destino…». So that assertion passed for a
        reason that had nothing to do with the guard. What the guard
        promises is that nothing is attempted at all, and `ensure_mount_root`
        runs in every branch past it::

            con el arreglo:  ok=False  nucleo tocado -> []
            con el defecto:  ok=False  nucleo tocado -> ['mount_root']
        """
        poison('x')
        backend = self.reload()
        touched = []
        backend.ensure_mount_root = lambda *a, **k: touched.append('root')
        ok, _error = backend.ensure_mounted()
        self.assertFalse(ok, 'the destination was mounted for a profile '
                             'whose password nobody could check')
        self.assertEqual(
            [], touched,
            'the mount was attempted for a profile whose password nobody '
            'could check, which is how the core reaches getpass')

    def test_it_does_not_tell_the_user_to_unlock_it(self):
        """Advice that cannot be followed: there is nothing to unlock with
        until the setting is repaired, because the core reads it before
        storing a password."""
        poison('x')
        _ok, error = self.reload().ensure_mounted()
        self.assertIn(NOTE, (error or '').lower(), error)

    def test_a_profile_that_misses_its_password_still_gets_the_old_text(self):
        _ok, error = self.reload().ensure_mounted()
        self.assertIn('necesita su contraseña', (error or '').lower(), error)
        self.assertNotIn(NOTE, (error or '').lower(), error)


class TheWindowTests(EncryptedProfileTestCase):
    """What a user actually gets, which is the point of all of this."""

    _ids = __import__('itertools').count()

    def setUp(self):
        super().setUp()
        self.app = Adw.Application(
            application_id='net.local.BitgnomePasswordSettings%d'
                           % next(self._ids),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = self.backend
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)
        self.toasts = []
        patch = mock.patch.object(
            type(self.window), 'toast',
            lambda _self, message, *a, **k: self.toasts.append(message))
        patch.start()
        self.addCleanup(patch.stop)

    def prepare(self, broken=True):
        """One profile preparation, with the setting broken or not."""
        self.asked = []
        with mock.patch.object(type(self.window), '_ask_password',
                               lambda _self: self.asked.append(True)), \
             mock.patch.object(Backend, 'password_settings_unreadable',
                               lambda *a, **k: broken):
            self.window._prepare_profile()
            pump_until(lambda: not self.window._preparing, limit=10)

    def test_it_does_not_ask_for_a_password_it_cannot_store(self):
        self.prepare()
        self.assertFalse(
            self.asked,
            'the dialog could only have ended in «No se pudo guardar la '
            'contraseña: KeyError», because the core reads the setting '
            'before it writes the password')

    def test_it_says_what_is_wrong(self):
        self.prepare()
        self.assertIn(NOTE, ' '.join(self.toasts).lower(),
                      'nothing on screen said why the profile would not '
                      'open: %r' % (self.toasts,))

    def test_a_profile_that_only_misses_its_password_is_still_asked(self):
        self.prepare(broken=False)
        self.assertTrue(self.asked, 'the password dialog is gone for the '
                                    'case it was written for')
        self.assertNotIn(NOTE, ' '.join(self.toasts).lower())

    def test_the_toast_offers_the_screen_that_repairs_it(self):
        """A button, because the switch that fixes it is two clicks away
        and already writes a valid value when touched (#420)."""
        seen = []
        with mock.patch.object(
                type(self.window), 'toast',
                lambda _self, message, label=None, action=None:
                seen.append((message, label, action))):
            self.window._password_settings_problem()
        self.assertEqual(1, len(seen), seen)
        _message, label, action = seen[0]
        self.assertEqual('Preferencias', label)
        self.assertTrue(callable(action), 'the button does nothing')

    def test_the_button_opens_the_advanced_preferences(self):
        """Named, because the switches are not on the simple sheet."""
        actions = []
        with mock.patch.object(type(self.app), 'activate_action',
                               lambda _self, name, _data: actions.append(name)):
            self.window._open_advanced_preferences()
        self.assertEqual(['advanced-preferences'], actions)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PASSWORD_SETTINGS_TESTS_PASSED')
    else:
        raise SystemExit(1)
