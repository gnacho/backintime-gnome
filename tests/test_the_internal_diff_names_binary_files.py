"""A photo is not compared line by line.

Pressing «Cambios» on a retouched photo showed thousands of lines of
replacement characters. Measured with a real JPEG header plus 60 KB of
random bytes in each snapshot:

    caracteres mostrados: 78453
    lineas mostradas:     2851
    menciona "binario":   False
    caracteres de reemplazo (\\ufffd): 33668

read() opened everything with errors='replace', so nothing refused a binary
file: it became some 16.000 "lines" of mojibake and went straight into
difflib (#493).

Two hypotheses about this were measured and are false, which is why nothing
here moves work off the UI thread:

    texto 2 MB, todas las lineas distintas    0.01 s   52003 lineas
    binario 2 MB, aleatorio                   0.04 s   32647 lineas
    pintar 52003 lineas en el TextBuffer      0.18 s

So there was no performance problem. The defect was only what the window
said, and these tests are about that.

Detection is a NUL byte in the first 8 KB, which is what grep and git do: an
extension is not evidence, a .txt can be binary and a .bin can be text. The
known cost of that choice is pinned below - UTF-16 text counts as binary,
the same way git calls it binary - because a limitation nobody wrote down
turns into a bug report later.
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402
gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk  # noqa: E402

from bitgnome.dialogs import DiffDialog  # noqa: E402

from helpers import children, isolated_home  # noqa: E402

JPEG_HEAD = bytes.fromhex('ffd8ffe000104a46494600010100000100010000')


class _Sid:
    """A snapshot that is just a path, which is all DiffDialog asks of it."""

    def __init__(self, path):
        self._path = path

    def pathBackup(self, rel=''):
        return self._path

    def __str__(self):
        return os.path.basename(self._path)


class _Base(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.parent = Gtk.Window()
        self.addCleanup(self.parent.destroy)

    def _file(self, name, data):
        path = Path(self.home.name, name)
        mode = 'wb' if isinstance(data, bytes) else 'w'
        with open(path, mode) as handle:
            handle.write(data)
        return str(path)

    def _binary(self, name, size=60000):
        return self._file(name, JPEG_HEAD + os.urandom(size))

    def _shown(self, new, old, rel='archivo', prev=True):
        dialog = DiffDialog(self.parent, _Sid(new), rel,
                            _Sid(old) if prev else None)
        self.addCleanup(dialog.destroy)
        found = []

        def walk(widget):
            if isinstance(widget, Gtk.TextView):
                buf = widget.get_buffer()
                found.append(buf.get_text(buf.get_start_iter(),
                                          buf.get_end_iter(), False))
            for child in children(widget):
                walk(child)

        walk(dialog.get_content() or dialog)
        return '\n'.join(found)


class ThePremiseTests(_Base):
    def test_the_fixture_really_is_binary(self):
        with open(self._binary('premisa.jpg'), 'rb') as handle:
            self.assertIn(b'\x00', handle.read(8192),
                          'the fixture has no NUL byte in its head, so it '
                          'is not the kind of file this is about')

    def test_the_fixture_really_would_produce_mojibake(self):
        """Without this, "says binario" could be true of a harmless file."""
        with open(self._binary('premisa2.jpg'), encoding='utf-8',
                  errors='replace') as handle:
            text = handle.read()
        self.assertGreater(
            text.count('\ufffd'), 1000,
            'read as text this fixture is clean, so the old behaviour it '
            'stands for was not the one reported')

    def test_a_text_file_still_gets_a_real_diff(self):
        """The important premise: the fix refuses binaries, not everything."""
        old = self._file('a.txt', 'uno\ndos\ntres\n')
        new = self._file('b.txt', 'uno\nDOS\ntres\n')
        shown = self._shown(new, old)
        self.assertIn('-dos', shown)
        self.assertIn('+DOS', shown)
        self.assertNotIn('binario', shown.lower())


class TheBinaryAnswerTests(_Base):
    def test_a_changed_photo_is_named_rather_than_diffed(self):
        shown = self._shown(self._binary('nueva.jpg'),
                            self._binary('vieja.jpg'))
        self.assertIn('binario', shown.lower())
        self.assertEqual(
            0, shown.count('\ufffd'),
            'the window still shows replacement characters, so the mojibake '
            'reached the buffer anyway')

    def test_the_sizes_are_offered(self):
        """The one honest thing left to say about the change."""
        shown = self._shown(self._binary('nueva.jpg', 60000),
                            self._binary('vieja.jpg', 30000))
        self.assertIn('KiB', shown)
        self.assertIn('58', shown)   # 60000 bytes
        self.assertIn('29', shown)   # 30000 bytes

    def test_text_replaced_by_a_photo_is_named_too(self):
        shown = self._shown(self._binary('ahora.jpg'),
                            self._file('antes.txt', 'uno\ndos\n'))
        self.assertIn('binario', shown.lower())

    def test_a_photo_replaced_by_text_is_named_too(self):
        shown = self._shown(self._file('ahora.txt', 'uno\ndos\n'),
                            self._binary('antes.jpg'))
        self.assertIn('binario', shown.lower())

    def test_accented_text_is_not_called_binary(self):
        """A false positive here would refuse ordinary Spanish files."""
        old = self._file('a.txt', 'año\nmañana\n')
        new = self._file('b.txt', 'año\npasado mañana\n')
        shown = self._shown(new, old)
        self.assertNotIn('binario', shown.lower())
        self.assertIn('mañana', shown)

    def test_utf16_counts_as_binary_and_that_is_the_known_cost(self):
        """Written down on purpose: git says the same about UTF-16.

        NUL bytes are what the detection looks for, and UTF-16 is full of
        them. Refusing to pin it would leave the project discovering it
        through a bug report instead of through this line.
        """
        old = self._file('a.txt', 'uno\ndos\n'.encode('utf-16'))
        new = self._file('b.txt', 'uno\nDOS\n'.encode('utf-16'))
        self.assertIn('binario', self._shown(new, old).lower())


class ThePrecedenceTests(_Base):
    """More specific answers win: "binary" is the last thing said."""

    def test_the_oldest_snapshot_is_still_told_it_is_the_oldest(self):
        shown = self._shown(self._binary('sola.jpg'),
                            self._binary('ignorada.jpg'), prev=False)
        self.assertIn('más antiguo', shown)
        self.assertNotIn('binario', shown.lower())

    def test_a_new_file_is_still_told_it_is_new(self):
        missing = str(Path(self.home.name, 'no-esta.jpg'))
        shown = self._shown(self._binary('nueva.jpg'), missing)
        self.assertIn('no existía', shown)
        self.assertNotIn('binario', shown.lower())

    def test_a_file_over_the_limit_is_still_told_it_is_too_big(self):
        big = self._file('grande.bin', JPEG_HEAD + os.urandom(2 * 1024 * 1024))
        shown = self._shown(big, self._binary('vieja.jpg'))
        self.assertIn('demasiado grande', shown)
        self.assertNotIn('binario', shown.lower())


if __name__ == '__main__':
    unittest.main(verbosity=2)
