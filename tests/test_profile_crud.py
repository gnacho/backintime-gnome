"""Profiles have to be creatable, renameable and deletable from the app.

The window has been called "Gestionar perfiles" since the first version and
managed exactly none of them: it showed the settings of whichever profile
was active, and the only thing the whole app could do to a profile was
switch to one that already existed. ``addProfile`` had one use, the
fallback in ``_load_config`` that makes the first profile. A second profile
had to be created with the Qt interface or by hand in the config file.

What the core gives and what it does not, all measured against 2.0.0-rc2:

- ``Config.addProfile(name)`` works and rejects a duplicate name, with
  ``ValueError('Profile name need to be unique, but "{name}" already
  exists.')``: the placeholder is never formatted, so it cannot be shown.
- ``removeProfile()`` and ``setProfileName()`` are gone with
  ``configfile.py``, and the replacement the core does ship,
  ``konfig.Profile.remove()``, raises ``AttributeError: 'Konfig' object has
  no attribute 'keys'``. Removing is done through ``Config.the_dict()``.
- whatever is written that way, the name-to-id map ``Konfig`` caches does
  not see, so a deleted profile keeps being listed and a changed name keeps
  being reserved until the config is read again.
- ``currentProfile()`` raises ``ValueError('Profile not found')`` the moment
  its own profile is deleted.
- profile ids are recycled, and the snapshots live in
  ``backintime/<host>/<user>/<profile_id>``.
"""
import itertools
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import ui as ui_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import isolated_home  # noqa: E402


def _call(backend, name, *args):
    """Call a backend method, or say what is missing as an assertion."""
    method = getattr(backend, name, None)
    if method is None:
        raise AssertionError(
            f'there is no backend.{name}(): a profile cannot be created, '
            'renamed or deleted from the app at all')
    return method(*args)


def main_profile_name(backend):
    """What the core calls the first profile, in the reader's language.

    ``config.py`` builds it as ``_('Main profile')``, so it reads "Perfil
    principal" on a Spanish desktop and "Main profile" anywhere without a
    Spanish locale. Writing either one into an assertion makes the test
    about the translation rather than about the profile, and the test then
    passes for the author and fails for everyone else.

    So the name is asked for instead of repeated. The assertions that use
    it still compare the app against the core: what is checked is that the
    list and the rows agree with the profile the core made, not what that
    profile happens to be called this week.
    """
    return backend.cfg.default_profile_name


def create(backend, name):
    return _call(backend, 'create_profile', name)


def rename(backend, pid, name):
    return _call(backend, 'rename_profile', pid, name)


def delete(backend, pid):
    return _call(backend, 'delete_profile', pid)


def name_problem(backend, name, pid=None):
    return _call(backend, 'profile_name_problem', name, pid)


def delete_problem(backend, pid):
    return _call(backend, 'delete_profile_problem', pid)


def ask_name(*args):
    """ui.ask_name(), or say that the shared name prompt does not exist."""
    prompt = getattr(ui_module, 'ask_name', None)
    if prompt is None:
        raise AssertionError(
            'there is no ui.ask_name(): nothing in the app asks for a '
            'profile name')
    return prompt(*args)


def handler(prefs, name, *args):
    """Call a preferences handler, or say what is missing."""
    method = getattr(prefs, name, None)
    if method is None:
        raise AssertionError(
            f'the preferences window has no {name}(): the window named '
            '"Gestionar perfiles" manages no profiles')
    return method(*args)


class BackendProfileTests(unittest.TestCase):
    """Against the real core, in a temporary HOME."""

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()

    def _config_path(self):
        import bitbase
        return str(bitbase.context['--config'])

    def names(self):
        return [name for _pid, name in self.backend.profiles()]

    def stored(self):
        """The profile lines of the config file as written to disk."""
        return sorted(line for line in
                      Path(self._config_path()).read_text(encoding='utf-8')
                      .splitlines() if line.startswith('profile'))

    # ------------------------------------------------------------ create
    def test_a_second_profile_can_be_created(self):
        pid = create(self.backend, 'Portátil')
        self.assertIn('Portátil', self.names())
        self.assertIn(f'profile{pid}.name=Portátil', self.stored(),
                      'the profile was not written to the config file')

    def test_the_new_profile_is_not_switched_to(self):
        """Creating is not switching: the active profile stays put.

        Switching mounts, releases and reloads, which must not happen
        behind the back of an app that is pointing at a snapshot.
        """
        before = self.backend.current_profile()
        create(self.backend, 'Portátil')
        self.assertEqual(self.backend.current_profile(), before)

    def test_a_duplicate_name_is_refused_with_a_sentence(self):
        create(self.backend, 'Portátil')
        problem = name_problem(self.backend, 'Portátil')
        self.assertTrue(problem, 'a duplicate name was accepted')
        self.assertNotIn('{name}', problem,
                         "the core's unformatted placeholder was shown")
        self.assertIn('Portátil', problem)

    def test_a_name_that_would_break_the_config_is_refused(self):
        # The config is an INI file written by ConfigParser: a '=' or a
        # newline in the value makes a file the core cannot read back.
        for bad in ('', '   ', 'a=b', 'a\nb', '[main]', 'x' * 200):
            self.assertTrue(name_problem(self.backend, bad),
                            f'{bad!r} was accepted as a profile name')

    def test_creating_raises_what_it_refuses(self):
        create(self.backend, 'Portátil')
        with self.assertRaises(ValueError):
            create(self.backend, 'Portátil')

    # ------------------------------------------------------------ rename
    def test_a_profile_can_be_renamed(self):
        pid = create(self.backend, 'Portátil')
        rename(self.backend, pid, 'Portátil nuevo')
        self.assertIn('Portátil nuevo', self.names())
        self.assertNotIn('Portátil', self.names())

    def test_the_old_name_is_free_again(self):
        """The cache the core keeps has to be refreshed after a rename.

        Konfig caches {name: id} and nothing rebuilds it when the name
        field is written, so without the reload the core refuses to create
        a profile called like one that no longer exists.
        """
        pid = create(self.backend, 'Portátil')
        rename(self.backend, pid, 'Portátil nuevo')
        other = create(self.backend, 'Portátil')
        self.assertNotEqual(str(other), str(pid))
        self.assertEqual(sorted(self.names()),
                         sorted([main_profile_name(self.backend), 'Portátil',
                                 'Portátil nuevo']))

    def test_renaming_the_active_profile_keeps_it_active(self):
        pid = create(self.backend, 'Portátil')
        self.backend.set_current_profile(pid)
        rename(self.backend, pid, 'Portátil nuevo')
        self.assertEqual(str(self.backend.current_profile()), str(pid))
        self.assertEqual(self.backend.cfg.profileName(pid), 'Portátil nuevo')

    def test_a_rename_onto_another_name_is_refused(self):
        first = create(self.backend, 'Portátil')
        create(self.backend, 'Oficina')
        with self.assertRaises(ValueError):
            rename(self.backend, first, 'Oficina')

    def test_renaming_a_profile_to_its_own_name_is_allowed(self):
        """Otherwise the dialog refuses a name the user did not change."""
        pid = create(self.backend, 'Portátil')
        self.assertIsNone(name_problem(self.backend, 'Portátil', pid))

    # ------------------------------------------------------------ delete
    def test_a_profile_can_be_deleted(self):
        pid = create(self.backend, 'Portátil')
        delete(self.backend, pid)
        self.assertNotIn('Portátil', self.names())
        self.assertEqual(
            [line for line in self.stored()
             if line.startswith(f'profile{pid}.')], [],
            'the profile keys stayed in the config file')

    def test_deleting_the_active_profile_leaves_a_usable_one(self):
        """currentProfile() raises as soon as its profile is gone.

        So the switch has to happen before the delete, not after: the app
        asks for the current profile on every reload.
        """
        pid = create(self.backend, 'Portátil')
        self.backend.set_current_profile(pid)
        delete(self.backend, pid)
        current = self.backend.current_profile()
        self.assertIsNotNone(current)
        self.assertNotEqual(str(current), str(pid))
        self.assertEqual(self.backend.cfg.profileName(current),
                         main_profile_name(self.backend))

    def test_the_main_profile_cannot_be_deleted(self):
        """Konfig.load() puts profile1.name back with its default value.

        So deleting profile 1 only wipes its destination, includes and
        schedule and hands back an empty profile with the same id, which is
        worse than refusing.
        """
        problem = delete_problem(self.backend, '1')
        self.assertTrue(problem, 'the main profile was offered for deletion')
        with self.assertRaises(ValueError):
            delete(self.backend, '1')

    def test_the_last_profile_cannot_be_deleted(self):
        self.assertEqual(len(self.backend.profiles()), 1)
        self.assertTrue(delete_problem(self.backend, '1'))

    def test_deleting_a_profile_keeps_its_snapshots(self):
        """Nothing here touches the destination folder.

        The snapshots of other profiles can be hard linked into the same
        tree, and the user asked to stop using a profile, not to throw away
        their backups.
        """
        pid = create(self.backend, 'Portátil')
        destination = Path(self.home.name, 'copias')
        snapshot = destination / 'backintime' / 'host' / 'user' / str(pid)
        snapshot.mkdir(parents=True)
        (snapshot / '20260101-000000-000').mkdir()
        delete(self.backend, pid)
        self.assertTrue((snapshot / '20260101-000000-000').exists(),
                        'deleting the profile took the snapshots with it')

    # ----------------------------------------------------------- premise
    def test_the_core_still_cannot_remove_a_profile_itself(self):
        """Why this is not three calls to the core.

        If the core grows a working removeProfile(), this starts skipping
        and the backend's own branch for it takes over.
        """
        cfg = self.backend.cfg
        if getattr(cfg, 'removeProfile', None) is not None:
            self.skipTest('the core grew removeProfile() again')
        pid = create(self.backend, 'Portátil')
        with self.assertRaises(AttributeError):
            cfg.get_profile(pid).remove()

    def test_the_core_has_no_name_setter_either(self):
        cfg = self.backend.cfg
        if getattr(cfg, 'setProfileName', None) is not None:
            self.skipTest('the core grew setProfileName() again')
        pid = create(self.backend, 'Portátil')
        with self.assertRaises(AttributeError):
            cfg.get_profile(pid).name = 'otro'


class PreferencesProfileTests(unittest.TestCase):
    """The window named after profiles has to manage them."""

    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=f'net.local.BitgnomeProfiles{next(self._ids)}',
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.backend = Backend()
        self.app.force_wizard = False
        self.app.register(None)
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)
        self.reopened = []
        self.app.activate_action = lambda name, _p=None: self.reopened.append(
            name)
        self.prefs = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.prefs)

    def rows(self):
        rows = getattr(self.prefs, '_profile_rows', None)
        if rows is None:
            raise AssertionError(
                'the "Gestionar perfiles" window lists no profiles: there '
                'is no way to create, rename or delete one')
        return rows

    def titles(self):
        return [row.get_title() for row in self.rows()]

    def row_of(self, name):
        for row in self.rows():
            if row.get_title() == name:
                return row
        raise AssertionError(f'no row for the profile {name!r}: '
                             f'{self.titles()}')

    def answer_name(self, text):
        """Make the next ui.ask_name() answer ``text`` straight away.

        Returns the list the problems land in, so a refused name is
        visible: ask_name re-presents itself with the problem as the body.
        """
        problems = []

        def fake(_parent, _heading, _body, _value, _label, on_name):
            problems.append(on_name(text))
            return None

        # create=True so a missing ask_name is reported by the
        # assertions and not by the patch itself.
        patch = mock.patch.object(ui_module, 'ask_name', fake,
                                  create=True)
        patch.start()
        self.addCleanup(patch.stop)
        return problems

    def accept_confirm(self):
        """Make the next ui.confirm() say yes."""
        def fake(_parent, _heading, _body, _label, on_confirm, **_kw):
            on_confirm()
            return None

        patch = mock.patch.object(ui_module, 'confirm', fake)
        patch.start()
        self.addCleanup(patch.stop)

    # --------------------------------------------------------------- list
    def test_every_profile_has_a_row(self):
        create(self.app.backend, 'Portátil')
        handler(self.prefs, '_profiles_changed')
        self.assertEqual(sorted(self.titles()),
                         sorted([main_profile_name(self.app.backend),
                                 'Portátil']))

    def test_the_row_says_where_that_profile_copies_to(self):
        row = self.row_of(main_profile_name(self.app.backend))
        self.assertTrue(row.get_subtitle(),
                        'the row does not say anything about the profile')
        self.assertNotIn('local ·', row.get_subtitle(),
                         'the raw config value was shown instead of the '
                         'label the mode combo uses')

    def test_the_main_profile_cannot_be_deleted_from_the_list(self):
        row = self.row_of(main_profile_name(self.app.backend))
        button = getattr(row, 'bit_delete_btn', None)
        self.assertIsNotNone(button, 'the row has no delete button')
        self.assertFalse(button.get_sensitive(),
                         'the main profile was offered for deletion, and '
                         'the core recreates it empty')
        self.assertTrue(button.get_tooltip_text(),
                        'the button is dead and does not say why')

    # ------------------------------------------------------------- create
    def test_a_profile_can_be_created_from_the_window(self):
        problems = self.answer_name('Portátil')
        handler(self.prefs, '_on_profile_add')
        self.assertEqual(problems, [None], f'it refused the name: {problems}')
        self.assertIn('Portátil', self.titles(),
                      'the new profile is not in the list')

    def test_a_refused_name_comes_back_with_the_reason(self):
        create(self.app.backend, 'Portátil')
        handler(self.prefs, '_profiles_changed')
        problems = self.answer_name('Portátil')
        handler(self.prefs, '_on_profile_add')
        self.assertTrue(problems[0], 'the duplicate name was accepted')
        self.assertIn('Portátil', problems[0])

    # ------------------------------------------------------------- rename
    def test_a_profile_can_be_renamed_from_the_window(self):
        pid = create(self.app.backend, 'Portátil')
        handler(self.prefs, '_profiles_changed')
        problems = self.answer_name('Portátil nuevo')
        handler(self.prefs, '_on_profile_rename', None, pid, 'Portátil')
        self.assertEqual(problems, [None])
        self.assertIn('Portátil nuevo', self.titles())

    # ------------------------------------------------------------- delete
    def test_a_profile_can_be_deleted_from_the_window(self):
        pid = create(self.app.backend, 'Portátil')
        handler(self.prefs, '_profiles_changed')
        self.accept_confirm()
        handler(self.prefs, '_on_profile_delete', None, pid, 'Portátil')
        self.assertNotIn('Portátil', self.titles())

    def test_deleting_asks_first_and_says_the_snapshots_stay(self):
        pid = create(self.app.backend, 'Portátil')
        handler(self.prefs, '_profiles_changed')
        asked = {}

        def fake(_parent, heading, body, _label, _on_confirm, **_kw):
            asked['heading'] = heading
            asked['body'] = body
            return None                   # nobody said yes

        patch = mock.patch.object(ui_module, 'confirm', fake)
        patch.start()
        self.addCleanup(patch.stop)
        handler(self.prefs, '_on_profile_delete', None, pid, 'Portátil')
        self.assertIn('body', asked, 'the profile was deleted without asking')
        self.assertIn('Portátil', asked['heading'])
        self.assertIn('NO se borran', asked['body'],
                      'nothing says the snapshots stay on disk')
        self.assertIn('Portátil', self.titles(),
                      'the profile went away although nobody confirmed')

    def test_nothing_is_deleted_while_a_copy_is_running(self):
        pid = create(self.app.backend, 'Portátil')
        handler(self.prefs, '_profiles_changed')
        self.window._snap_worker_running = True
        self.app.main_window = lambda: self.window
        self.accept_confirm()
        handler(self.prefs, '_on_profile_delete', None, pid, 'Portátil')
        self.assertIn('Portátil', self.titles(),
                      'a profile was deleted from under a running backup')

    def test_switching_profile_reopens_the_window_on_the_new_one(self):
        """Every other page was built from the profile that was active.

        Leaving it on screen would show one profile's destination under
        another profile's name.
        """
        pid = create(self.app.backend, 'Portátil')
        handler(self.prefs, '_profiles_changed')
        self.app.main_window = lambda: self.window
        handler(self.prefs, '_on_profile_use', None, pid)
        self.assertEqual(str(self.app.backend.current_profile()), str(pid))
        self.assertIn('advanced-preferences', self.reopened,
                      'the window stayed on the old profile')


class AskNameTests(unittest.TestCase):
    """The shared name prompt keeps what was typed when it is refused."""

    def setUp(self):
        self.home = isolated_home(self)
        self.dialogs = []
        test = self

        class FakeDialog:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.responses = {}
                self.extra = None
                self.closed = False
                self.handler = None
                test.dialogs.append(self)

            def add_response(self, key, label):
                self.responses[key] = label

            def set_response_appearance(self, *_a):
                pass

            def set_default_response(self, *_a):
                pass

            def set_close_response(self, *_a):
                pass

            def set_extra_child(self, child):
                self.extra = child

            def connect(self, _signal, handler):
                self.handler = handler

            def present(self, parent=None):
                # Optional because Adw.AlertDialog takes the parent here
                # and Adw.MessageDialog took it in the constructor (#316).
                self.parent = parent

            def close(self):
                self.closed = True

        # Both names: ui.alert_class() answers AlertDialog on libadwaita
        # 1.5 and newer and MessageDialog on Debian 12, so patching only
        # one leaves the suite opening real dialogs on whichever machine
        # has the other.
        for name in ('MessageDialog', 'AlertDialog'):
            patch = mock.patch.object(ui_module.Adw, name, FakeDialog,
                                      create=True)
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_refused_name_is_asked_again_with_the_text_kept(self):
        seen = []

        def on_name(text):
            seen.append(text)
            return 'ese nombre no vale' if len(seen) == 1 else None

        ask_name(None, 'Renombrar', 'cuerpo', 'viejo', 'Vale', on_name)
        first = self.dialogs[0]
        first.extra.set_text('nuevo')
        first.handler(first, 'accept')
        self.assertEqual(seen, ['nuevo'])
        self.assertEqual(len(self.dialogs), 2,
                         'the refused name was dropped on the floor')
        second = self.dialogs[1]
        self.assertEqual(second.extra.get_text(), 'nuevo',
                         'the user has to type the whole name again')
        self.assertEqual(second.kwargs.get('body'), 'ese nombre no vale',
                         'the dialog does not say why it came back')

    def test_cancelling_does_nothing(self):
        called = []
        ask_name(None, 'Renombrar', 'cuerpo', 'viejo', 'Vale',
                 lambda text: called.append(text))
        dialog = self.dialogs[0]
        dialog.handler(dialog, 'cancel')
        self.assertEqual(called, [])
        self.assertTrue(dialog.closed)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PROFILE_CRUD_TESTS_PASSED')
    else:
        raise SystemExit(1)
