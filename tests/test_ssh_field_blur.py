"""Leaving an SSH field must write that field, not the last one.

The four fields are built in a loop. The closure took its setter, getter
and port flag as defaults, so `apply` itself was right, but the 'leave'
lambda bound only the entry and then referred to the **name** `apply`,
which the loop rebinds. By the time a field lost the focus that name
pointed at the closure of the last field, `Ruta remota`.

Filling the form the way forms are filled in - type, Tab, type, Tab - wrote
server, port and user one after the other into `snapshots.ssh.path`, saved
the configuration each time, and stored none of the three. The remote path
is where the backup writes, so the profile ended up pointing at a directory
named after a hostname or a port number.

The port field was worse: the closure that ran had `port=False`, so the
1..65535 check never happened on blur. tests/test_ssh_fields.py did not
catch any of this because it drives the entries with 'activate' (Enter),
which binds the function object and was always correct.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Gtk', '4.0')
from gi.repository import Gtk  # noqa: E402

from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


def find_entry(widget, tooltip):
    """An entry by its accessible label, kept as the tooltip by ui.a11y.

    A collapsed Gtk.Expander does not expose its child through the sibling
    chain, so the SSH fields are only reachable through get_child().
    """
    try:
        if (widget.get_tooltip_text() == tooltip
                and hasattr(widget, 'get_text')
                and hasattr(widget, 'set_text')):
            return widget
    except (AttributeError, TypeError):
        pass
    children = []
    if isinstance(widget, Gtk.Expander):
        children.append(widget.get_child())
    child = widget.get_first_child()
    while child is not None:
        children.append(child)
        child = child.get_next_sibling()
    for item in children:
        if item is None:
            continue
        found = find_entry(item, tooltip)
        if found is not None:
            return found
    return None


class SshBlurTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.cfg = self.app.backend.cfg
        if self.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg.setSshHost('guardado.example')
        self.cfg.setSshPort(2222)
        self.cfg.setSshUser('guardado')
        self.cfg.setSshSnapshotsPath('/guardado')
        self.sheet = SettingsSheet(self.app)
        self.addCleanup(self.sheet.destroy)
        self.fields = {}
        for name in ('Servidor', 'Puerto', 'Usuario', 'Ruta remota'):
            entry = find_entry(self.sheet.body, name)
            self.assertIsNotNone(entry, f'the {name} entry was not found')
            self.fields[name] = entry

    def blur(self, entry, text=None):
        """Type ``text`` and emit 'leave' on the field's focus controller.

        The controller is driven directly: moving the real focus needs a
        mapped window, and what is under test is the handler, not GTK.
        """
        if text is not None:
            entry.set_text(text)
        controllers = entry.observe_controllers()
        for i in range(controllers.get_n_items()):
            controller = controllers.get_item(i)
            if isinstance(controller, Gtk.EventControllerFocus):
                controller.emit('leave')
                return
        raise AssertionError('the field has no focus controller')

    def stored(self):
        return {'host': self.cfg.sshHost(), 'port': self.cfg.sshPort(),
                'user': self.cfg.sshUser(),
                'path': self.cfg.sshSnapshotsPath()}

    # ------------------------------------------------- one field at a time
    def test_leaving_the_server_stores_the_server(self):
        self.blur(self.fields['Servidor'], 'servidor.example')
        self.assertEqual(self.stored()['host'], 'servidor.example')

    def test_leaving_the_server_does_not_touch_the_remote_path(self):
        self.blur(self.fields['Servidor'], 'servidor.example')
        self.assertEqual(
            self.stored()['path'], '/guardado',
            'the server was written into the remote path, which is where '
            'the backup goes')

    def test_leaving_the_user_stores_the_user(self):
        self.blur(self.fields['Usuario'], 'otro')
        after = self.stored()
        self.assertEqual(after['user'], 'otro')
        self.assertEqual(after['path'], '/guardado')

    def test_leaving_the_port_stores_the_port(self):
        self.blur(self.fields['Puerto'], '2022')
        after = self.stored()
        self.assertEqual(after['port'], 2022)
        self.assertEqual(after['path'], '/guardado')

    def test_leaving_the_remote_path_stores_the_remote_path(self):
        self.blur(self.fields['Ruta remota'], '/nuevo')
        after = self.stored()
        self.assertEqual(after['path'], '/nuevo')
        self.assertEqual(after['host'], 'guardado.example')

    # ---------------------------------------------------- the port is safe
    def test_an_invalid_port_is_rejected_on_blur_too(self):
        self.blur(self.fields['Puerto'], 'abc')
        after = self.stored()
        self.assertEqual(after['port'], 2222,
                         'a non-numeric port was accepted on blur')
        self.assertEqual(after['path'], '/guardado',
                         'the port text was written into the remote path')

    def test_a_port_out_of_range_is_rejected_on_blur_too(self):
        self.blur(self.fields['Puerto'], '70000')
        self.assertEqual(self.stored()['port'], 2222)

    def test_the_rejected_port_is_put_back_on_screen(self):
        self.blur(self.fields['Puerto'], 'abc')
        self.assertEqual(self.fields['Puerto'].get_text(), '2222')

    # ------------------------------------------------------- the whole form
    def test_filling_the_form_with_tab_stores_every_field(self):
        # Type, Tab, type, Tab: what a person does with a four-field form.
        self.blur(self.fields['Servidor'], 'nas.example')
        self.blur(self.fields['Puerto'], '2200')
        self.blur(self.fields['Usuario'], 'nacho')
        self.blur(self.fields['Ruta remota'], '/copias')
        self.assertEqual(self.stored(),
                         {'host': 'nas.example', 'port': 2200,
                          'user': 'nacho', 'path': '/copias'})

    def test_enter_still_works(self):
        # 'activate' was never affected: connect() took the function object.
        entry = self.fields['Servidor']
        entry.set_text('por-enter.example')
        entry.emit('activate')
        self.assertEqual(self.stored()['host'], 'por-enter.example')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SSH_FIELD_BLUR_TESTS_PASSED')
    else:
        raise SystemExit(1)
