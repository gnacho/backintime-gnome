"""The app honoured a protection the user could not switch on.

retention.py already reads dontRemoveNamedSnapshots(), so a named snapshot
is excluded from the removal plan, but the SID.name setter had zero uses in
bitgnome/: naming is the only mechanism the engine offers to pin a specific
point in time against retention, and there was no way to do it.

The menu entry is looked up in the real Gio.Menu and the action in the real
Gio.Application, not through the attributes this adds, so those assertions
also run against the old code.
"""
import itertools
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Gio  # noqa: E402

from bitgnome import retention  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class FakeSid:
    """A snapshot whose name is stored where the core would store it."""

    def __init__(self, path, name=''):
        self.path_file = Path(path)
        self.sid = '20261219-090000-123'
        self.date = '20261219-090000'
        self._name = name

    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, value):
        self._name = value


class RefusingSid(FakeSid):
    """A read-only destination: the core logs and moves on."""

    @FakeSid.name.setter
    def name(self, value):
        # SID.name swallows every failure into a logger.debug, so the write
        # simply does not happen and nothing is raised.
        return


class BackendNameTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = TestApp().backend
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')

    def _call(self, method, *args):
        fn = getattr(self.backend, method, None)
        if fn is None:
            raise AssertionError(
                f'the backend has no {method}(), so a snapshot cannot be '
                'named at all')
        return fn(*args)

    def test_a_name_is_written(self):
        sid = FakeSid(self.home.name)
        self._call('set_snapshot_name', sid, 'antes de la mudanza')
        self.assertEqual(sid.name, 'antes de la mudanza')

    def test_a_name_is_read_back(self):
        sid = FakeSid(self.home.name, 'antes de la mudanza')
        self.assertEqual(self._call('snapshot_name', sid),
                         'antes de la mudanza')

    def test_an_unnamed_snapshot_reads_as_empty(self):
        self.assertEqual(self._call('snapshot_name', FakeSid(self.home.name)),
                         '')

    def test_surrounding_spaces_are_dropped(self):
        sid = FakeSid(self.home.name)
        self._call('set_snapshot_name', sid, '  con espacios  ')
        self.assertEqual(sid.name, 'con espacios')

    def test_an_empty_name_removes_the_protection(self):
        sid = FakeSid(self.home.name, 'ya tenia nombre')
        self._call('set_snapshot_name', sid, '')
        self.assertEqual(sid.name, '')

    def test_a_name_that_did_not_stick_is_reported(self):
        # The core's setter returns nothing either way, so "no exception"
        # was never evidence that the name was saved.
        sid = RefusingSid(self.home.name)
        with self.assertRaises(RuntimeError):
            self._call('set_snapshot_name', sid, 'no se va a guardar')


class RetentionTests(unittest.TestCase):
    """What the name is for, measured rather than assumed."""

    def test_retention_already_spares_a_named_snapshot(self):
        import datetime

        # plan() walks from the oldest, so the list is newest first.
        newest = FakeSid('/c', '')
        newest.date = '20261218-090000'
        named = FakeSid('/b', 'protegido')
        named.date = '20200101-090000'
        plain = FakeSid('/a', '')
        plain.date = '20200102-090000'
        cutoff = datetime.date(2026, 1, 1)
        doomed, kept = retention.plan([newest, plain, named],
                                      cutoff, keep_named=True)
        self.assertIn(named, kept,
                      'the premise of the issue does not hold any more')
        self.assertIn(plain, doomed)

    def test_without_the_setting_the_name_does_not_save_it(self):
        import datetime

        named = FakeSid('/b', 'protegido')
        named.date = '20200101-090000'
        newest = FakeSid('/c', '')
        newest.date = '20261218-090000'
        doomed, _kept = retention.plan([newest, named],
                                       datetime.date(2026, 1, 1),
                                       keep_named=False)
        self.assertIn(named, doomed,
                      'dontRemoveNamedSnapshots is being ignored')


class MenuTests(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        from bitgnome.app import BackInTimeApp
        from bitgnome.window import MainWindow
        self.home = isolated_home(self)
        # Registering the real application id twice in one process collides
        # on the session bus, so each test gets its own.
        self.app = BackInTimeApp()
        self.app.set_application_id(
            f'net.local.BitgnomeName{next(self._ids)}')
        self.app.set_flags(self.app.get_flags()
                           | Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.window = MainWindow(self.app)
        self.addCleanup(self.window.destroy)

    def _menu_targets(self, model):
        targets = []
        for i in range(model.get_n_items()):
            value = model.get_item_attribute_value(
                i, Gio.MENU_ATTRIBUTE_ACTION, None)
            if value is not None:
                targets.append(value.get_string())
            for link in ('section', 'submenu'):
                child = model.get_item_link(i, link)
                if child is not None:
                    targets.extend(self._menu_targets(child))
        return targets

    def test_the_action_exists(self):
        self.assertIn(
            'name-snapshot', list(self.app.list_actions()),
            'nothing can name a snapshot')

    def test_the_menu_offers_it(self):
        self.assertIn(
            'app.name-snapshot', self._menu_targets(self.window.menu),
            'the action is not reachable from the menu')

    def test_naming_with_no_point_selected_is_not_a_crash(self):
        self.window.index = None
        self.window.name_current_snapshot()      # must not raise

    def test_the_name_is_shown_on_the_selected_point(self):
        self.window.chrono = [FakeSid(self.home.name, 'antes de la mudanza')]
        self.window.index = 0
        subtitle = self.window._point_subtitle(self.window.chrono[0])
        self.assertIn(
            'antes de la mudanza', subtitle,
            'a protected point looks exactly like one about to be removed')

    def test_an_unnamed_point_says_nothing_extra(self):
        self.window.chrono = [FakeSid(self.home.name)]
        self.window.index = 0
        self.assertEqual(self.window._point_subtitle(self.window.chrono[0]),
                         'punto 1 de 1')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SNAPSHOT_NAME_TESTS_PASSED')
    else:
        raise SystemExit(1)
