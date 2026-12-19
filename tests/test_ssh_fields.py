"""The SSH fields of the settings sheet must validate before they save.

The port guard used to compare the bound setter with ``is``, which never
matches because every attribute access builds a new bound method object. The
validation was dead code, so any text reached the core and the next
``sshPort()`` raised ``ValueError`` during scheduled backups as well, not only
in the interface. These tests drive the entries the way the widgets do.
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
    """Find an entry by its accessible label, kept as the tooltip by ui.a11y.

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


class SshFieldTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        self.cfg = self.app.backend.cfg
        self.cfg.setSshPort(2222)
        self.sheet = SettingsSheet(self.app)
        self.port = find_entry(self.sheet.body, 'Puerto')
        self.host = find_entry(self.sheet.body, 'Servidor')

    def apply(self, entry, text):
        entry.set_text(text)
        entry.emit('activate')

    def test_the_port_entry_is_reachable(self):
        self.assertIsNotNone(self.port, 'the SSH port entry was not found')
        self.assertEqual(self.port.get_text(), '2222')

    def test_letters_are_rejected_and_the_port_is_kept(self):
        self.apply(self.port, 'abc')
        self.assertEqual(self.cfg.sshPort(), 2222)
        self.assertEqual(self.port.get_text(), '2222')

    def test_an_empty_port_is_rejected(self):
        # The core writes str(value) and reads it back with int(), so an
        # empty port is what breaks the scheduled backup, not just the GUI.
        self.apply(self.port, '')
        self.assertEqual(self.cfg.sshPort(), 2222)

    def test_a_port_out_of_range_is_rejected(self):
        self.apply(self.port, '70000')
        self.assertEqual(self.cfg.sshPort(), 2222)
        self.apply(self.port, '0')
        self.assertEqual(self.cfg.sshPort(), 2222)

    def test_a_valid_port_is_stored_as_a_number(self):
        self.apply(self.port, '2022')
        self.assertEqual(self.cfg.sshPort(), 2022)

    def test_the_host_field_is_not_treated_as_the_port(self):
        self.apply(self.host, 'example.org')
        self.assertEqual(self.cfg.sshHost(), 'example.org')
        self.assertEqual(self.cfg.sshPort(), 2222)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SSH_FIELD_TESTS_PASSED')
    else:
        raise SystemExit(1)
