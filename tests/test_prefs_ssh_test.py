"""The connection test has to probe what the dialog shows.

An Adw.EntryRow writes to the configuration on 'apply' (Enter, or the apply
icon), not on every keystroke, so a server, user or remote path just typed
is on screen and nowhere else. _check_ssh() read the stored configuration
while its own docstring claimed otherwise, so the result belonged to a
destination the user was not looking at: a green "all set" for the old
server while the new one is wrong, or a failure for a host already
corrected.

The port is a SpinButton that saves on value-changed, so it was already in
sync; this suite pins that too, so nobody "fixes" it back.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome import prefs as prefs_module  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, first_child, isolated_home  # noqa: E402


def find_widget(widget, predicate):
    """First widget in the tree matching ``predicate``.

    The rows are reached through the widget tree rather than through the
    attributes this fix adds, so the assertions below run against the old
    code too instead of dying with AttributeError, which would prove
    nothing.
    """
    if predicate(widget):
        return widget
    child = first_child(widget)
    while child is not None:
        found = find_widget(child, predicate)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def row_titled(window, title):
    import gi
    gi.require_version('Adw', '1')
    from gi.repository import Adw
    return find_widget(window, lambda w: isinstance(w, Adw.EntryRow)
                       and w.get_title() == title)


def the_spin_button(window):
    import gi
    gi.require_version('Gtk', '4.0')
    from gi.repository import Gtk
    return find_widget(window, lambda w: isinstance(w, Gtk.SpinButton))


class CapturingWorker:
    """Captures the probe instead of reaching the network."""

    calls = []

    def __init__(self, work, done=None, *args, **kwargs):
        CapturingWorker.calls.append(work)
        self.work = work
        self.done = done

    def start(self):
        return None


class SshProbeTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        cfg = self.app.backend.cfg
        cfg.setSshHost('guardado.example')
        cfg.setSshUser('guardado')
        cfg.setSshSnapshotsPath('/guardado')
        cfg.setSshPort('22')

        self.original_worker = prefs_module._backend.Worker
        prefs_module._backend.Worker = CapturingWorker
        CapturingWorker.calls = []
        self.addCleanup(self._restore)

        self.window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, self.window)

        self.probed = []
        self.window.backend.check_ssh_destination = (
            lambda host, port, user, path: self.probed.append(
                (host, port, user, path)) or (True, 'ok'))

    def _restore(self):
        prefs_module._backend.Worker = self.original_worker

    def _probe(self):
        """Press the test button and run what the worker was given."""
        self.window._check_ssh()
        self.assertTrue(CapturingWorker.calls, 'no probe was started')
        CapturingWorker.calls[-1]()
        return self.probed[-1]

    def test_the_probe_uses_the_stored_values_when_nothing_was_typed(self):
        host, port, user, path = self._probe()
        self.assertEqual((host, user, path),
                         ('guardado.example', 'guardado', '/guardado'))
        self.assertEqual(port, 22)

    def test_text_typed_but_not_applied_is_what_gets_probed(self):
        # Exactly what a user does: type the new server and press the test
        # button without pressing Enter first.
        row_titled(self.window, 'Servidor').set_text('nuevo.example')
        row_titled(self.window, 'Usuario').set_text('nacho')
        row_titled(self.window, 'Ruta remota').set_text('/copias')
        host, _port, user, path = self._probe()
        self.assertEqual(
            (host, user, path), ('nuevo.example', 'nacho', '/copias'),
            'the test probed the saved destination, not the one on screen')

    def test_surrounding_spaces_do_not_reach_the_probe(self):
        row_titled(self.window, 'Servidor').set_text('  copia.example  ')
        host, _port, _user, _path = self._probe()
        self.assertEqual(host, 'copia.example')

    def test_the_port_comes_from_the_spin_button(self):
        the_spin_button(self.window).set_value(2222)
        _host, port, _user, _path = self._probe()
        self.assertEqual(port, 2222)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('PREFS_SSH_TEST_PASSED')
    else:
        raise SystemExit(1)
