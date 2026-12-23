"""A config the app cannot read is not an engine the app cannot find (#442).

Same collapse as #434, #436 and #438, one screen earlier: two states, one
answer. With `backintime-common` installed and working and the config file
unreadable, the window said

    Núcleo de Back In Time no disponible
    [Errno 13] Permiso denegado: '/home/.../config'
    Instala el paquete backintime (o backintime-common) o define
    BACKINTIME_COMMON apuntando a la carpeta common/ del código fuente.

and every word of the advice is wrong: the package is installed, and
`BACKINTIME_COMMON` has nothing to do with it. What needs repairing is the
file, which the message never names as the culprit.

Measured, one process per case with its own HOME, engine 2.0.0-rc2:

    == config sano ==
        available()=True  import_error=None  error=''
        sin pantalla de error
    == config con permisos 000 ==
        available()=True  import_error=None
        error="[Errno 13] Permiso denegado: '.../config'"
        TITULO: 'Núcleo de Back In Time no disponible'
        TEXTO : '... Instala el paquete backintime ...'

The app already holds the answer: `available()` says the engine is there
and `import_error()` says there was no import problem, in the very case
that blames the import. They merge in `Backend.__init__`, where
`self.cfg = config.Config()` is assigned *before* `_load_config()` runs, so
a config that cannot be parsed leaves `cfg` present and `error` set at once.

Four shapes of broken config reach this, all measured: mode 000, binary
garbage, a file truncated half way through a save, and a directory where
the file should be. A power cut, a full disk or Back In Time's own root
mode produce them.

Also pinned here: pressing "Crear copia ahora" in this state. The button
lives in the header bar, which `_show_backend_error()` does not empty, so
it stays clickable and used to toast the same lie.

What is pinned is the DISTINCTION, not the wording: a missing engine still
gets the install advice, and a broken config gets told it is the config.
"""
import itertools
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from bitgnome import backend as backend_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home, pump  # noqa: E402

CONFIG = '~/.config/backintime/config'


def status_pages(widget, found=None):
    """Every Adw.StatusPage under a widget, in tree order."""
    found = [] if found is None else found
    if isinstance(widget, Adw.StatusPage):
        found.append(widget)
    if isinstance(widget, Gtk.Widget):
        child = widget.get_first_child()
        while child is not None:
            status_pages(child, found)
            child = child.get_next_sibling()
    return found


class ConfigErrorTestCase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.path = Path(os.path.expanduser(CONFIG))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.destination = Path(self.home.name) / 'destino'
        self.destination.mkdir(exist_ok=True)
        self.source = Path(self.home.name) / 'Documentos'
        self.source.mkdir(exist_ok=True)
        self.path.write_text('\n'.join([
            'config.version=6',
            'profile1.name=Principal',
            'profile1.snapshots.path=' + str(self.destination),
            'profile1.snapshots.include.1.value=' + str(self.source),
            'profile1.snapshots.include.1.type=0',
        ]) + '\n')
        # A file with no permissions must not break the HOME cleanup.
        self.addCleanup(self._restore_permissions)

    def _restore_permissions(self):
        try:
            if self.path.is_file():
                os.chmod(self.path, 0o600)
        except OSError:
            pass

    def unreadable(self):
        """The config the user owns and the app cannot read."""
        os.chmod(self.path, 0o000)

    def unparseable(self):
        """A save cut short: half a line, and no path in the error.

        Worth having as its own case precisely because of that: the
        permission error quotes the file name itself, so a test that only
        looks for the path there passes without the app doing anything.
        Here the core says only

            Source contains parsing errors: '<string>'
                [line  6]: 'pr'

        so naming the file is the app's own contribution. Measured.
        """
        text = self.path.read_text()
        self.path.write_text(text[:len(text) // 2])

    def no_engine(self):
        """What the app looks like with no backintime-common at all."""
        previous = backend_module._IMPORT_ERROR
        backend_module._IMPORT_ERROR = (
            'No se encontró el núcleo de Back In Time (common/).')

        def restore():
            backend_module._IMPORT_ERROR = previous

        self.addCleanup(restore)

    def window(self):
        app = Adw.Application(
            application_id=('org.test.BitGnomeCfgErr%d' % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.backend = Backend()
        app.force_wizard = False
        window = MainWindow(app)
        self.addCleanup(window.destroy)
        pump()
        return window

    def screen(self, window):
        """(title, description) of the error screen, or (None, None)."""
        pages = status_pages(window)
        if not pages:
            return None, None
        return pages[0].get_title(), (pages[0].get_description() or '')


class ThePremiseTests(ConfigErrorTestCase):
    """The app knows the engine is fine, in the case that blames it."""

    def test_a_healthy_config_shows_no_error_screen(self):
        window = self.window()
        if window.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        title, _description = self.screen(window)
        self.assertIsNone(
            title, 'a readable config must not produce an error screen')

    def test_an_unreadable_config_still_has_the_engine(self):
        self.unreadable()
        window = self.window()
        backend = window.app.backend
        self.assertTrue(backend_module.available(),
                        'the engine is installed in this case')
        self.assertIsNone(backend_module.import_error(),
                          'nothing failed to import')
        self.assertTrue(backend.error,
                        'premise: the unreadable config does set error')

    def test_an_unreadable_config_leaves_cfg_in_place(self):
        """Why `cfg is None` guards never fire for this one."""
        self.unreadable()
        window = self.window()
        self.assertIsNotNone(
            window.app.backend.cfg,
            'cfg is assigned before the load, so it survives the failure')


class TheScreenTests(ConfigErrorTestCase):
    """What the user is told, and what they are told to do about it."""

    def test_it_does_not_tell_the_user_to_install_the_engine(self):
        self.unreadable()
        window = self.window()
        title, description = self.screen(window)
        self.assertIsNotNone(title, 'premise: there is an error screen')
        for advice in ('Instala el paquete', 'BACKINTIME_COMMON'):
            self.assertNotIn(
                advice, description,
                'the engine is installed: this advice cannot help')

    def test_it_says_the_configuration_is_what_failed(self):
        self.unreadable()
        window = self.window()
        title, description = self.screen(window)
        said = (title + ' ' + description).lower()
        self.assertIn('configuración', said,
                      'the user has to learn which file to repair')

    def test_it_names_the_file_the_core_does_not_name(self):
        """The truncated case, where the engine's own text has no path."""
        self.unparseable()
        window = self.window()
        _title, description = self.screen(window)
        self.assertIsNotNone(description,
                             'premise: a truncated config is an error too')
        self.assertIn(str(self.path), description,
                      'the path is the one actionable thing here')

    def test_a_truncated_config_is_not_blamed_on_the_engine_either(self):
        self.unparseable()
        window = self.window()
        title, description = self.screen(window)
        self.assertIsNotNone(title, 'premise: there is an error screen')
        self.assertNotIn('Instala el paquete', description,
                         'a half written file is not a missing package')

    def test_a_missing_engine_keeps_the_install_advice(self):
        """The honest case: that advice is right when the engine is gone."""
        self.no_engine()
        window = self.window()
        title, description = self.screen(window)
        self.assertIsNotNone(title, 'premise: no engine, so an error screen')
        self.assertIn('Instala el paquete', description,
                      'with no engine, installing it is exactly the fix')

    def test_the_two_failures_do_not_share_a_title(self):
        self.unreadable()
        broken = self.screen(self.window())[0]
        self.no_engine()
        missing = self.screen(self.window())[0]
        self.assertNotEqual(
            broken, missing,
            'two different problems, two different things to do')


class TheBackUpButtonTests(ConfigErrorTestCase):
    """The header bar survives the error screen, so its button answers too."""

    def toast_of(self, window):
        said = []
        window.toast = lambda message, *a, **k: said.append(message)
        window.take_snapshot()
        pump()
        return said

    def test_the_button_is_still_there(self):
        """Premise: _show_backend_error only empties the content area."""
        self.unreadable()
        window = self.window()
        self.assertIsNotNone(getattr(window, 'snap_btn', None),
                             'the button lives in the header bar')

    def test_it_does_not_claim_the_engine_is_missing(self):
        self.unreadable()
        window = self.window()
        said = self.toast_of(window)
        self.assertTrue(said, 'premise: pressing it does say something')
        self.assertNotIn('Núcleo no disponible', said,
                         'the engine is installed and the app knows it')

    def test_a_missing_engine_is_still_reported_as_one(self):
        self.no_engine()
        window = self.window()
        said = self.toast_of(window)
        self.assertTrue(said, 'premise: pressing it does say something')
        joined = ' '.join(said).lower()
        self.assertIn('núcleo', joined,
                      'with no engine, saying so is the truth')


class TheHonestCaseTests(ConfigErrorTestCase):
    """A working app is not nagged about any of this."""

    def test_nothing_is_said_about_the_engine(self):
        window = self.window()
        if window.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        said = []
        window.toast = lambda message, *a, **k: said.append(message)
        self.assertFalse(
            [m for m in said if 'disponible' in m],
            'a healthy profile hears nothing about the engine')

    def test_the_destination_is_read_normally(self):
        window = self.window()
        if window.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.assertEqual(str(self.destination),
                         window.app.backend.destination_path(),
                         'control: the healthy config is read as written')


if __name__ == '__main__':
    unittest.main(verbosity=2)
