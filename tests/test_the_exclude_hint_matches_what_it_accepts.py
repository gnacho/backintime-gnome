"""The exclude entry may not suggest a format it does not accept.

The placeholder read «*/node_modules, *.tmp…», which reads as a format -
two patterns, separated by a comma - and add_pattern() stores the whole
string as one pattern, with no splitting anywhere.

Measured with the engine's own rsync invocation:

    sin-exclusion          rsync=0  copiados=['basura.tmp','a.js','normal.txt']
    dos patrones           rsync=0  copiados=['normal.txt']
    uno con coma           rsync=0  copiados=['basura.tmp','a.js','normal.txt']

So following the app's own example excludes exactly what no pattern at all
excludes: rsync exits 0, the backup succeeds and the entry sits in the
list looking as if it were in force - the same silent no-op as #477, this
time reached by copying the hint (#479).

Splitting on commas was the other option and is worse: a comma is legal in
a filename, so «informe,final.pdf» is a pattern somebody may need, and
splitting would quietly turn it into two that match nothing.

The rsync test is the premise: without it, asserting that a hint has no
comma in it is a rule about punctuation rather than about backups.
"""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Gtk  # noqa: E402

from bitgnome.settings_sheet import SettingsSheet  # noqa: E402

from helpers import TestApp, first_child, isolated_home  # noqa: E402


def placeholders(widget, found=None):
    """Every placeholder text under ``widget``.

    Walked rather than read off an attribute the sheet does not keep: the
    point is what is on screen, and adding an attribute for the test would
    leave the real entry untested.

    The expander's child is walked explicitly. Measured: a collapsed
    Gtk.Expander keeps its child OUT of the widget tree entirely -

        colapsado -> box.get_parent(): None
        colapsado -> exp.get_first_child(): Box   (the title)
        colapsado -> exp.get_child(): Box
        expandido -> box.get_parent(): Box

    - so get_first_child() answers the title rather than None, and
    helpers.first_child(), which only falls back to get_child() when
    get_first_child() is None, walks past everything inside. The exclude
    entry lives in one of those five expanders, which is why the premise
    test above exists at all: the first version of this walk found nothing
    and would have passed the assertion on an empty list.
    """
    found = [] if found is None else found
    if isinstance(widget, Gtk.Entry):
        text = widget.get_placeholder_text()
        if text:
            found.append(text)
    seen = []
    child = first_child(widget)
    while child is not None:
        seen.append(child)
        child = child.get_next_sibling()
    if isinstance(widget, Gtk.Expander):
        inner = widget.get_child()
        if inner is not None and inner not in seen:
            seen.append(inner)
    for child in seen:
        placeholders(child, found)
    return found


class CommaPatternIsANoOpTests(unittest.TestCase):
    """The premise: what a comma-joined pattern actually excludes."""

    def setUp(self):
        if shutil.which('rsync') is None:
            self.skipTest('rsync is not installed')
        self.root = Path(isolated_home(self).name)
        source = self.root / 'casa' / 'Documentos'
        (source / 'node_modules').mkdir(parents=True)
        (source / 'node_modules' / 'a.js').write_text('x')
        (source / 'basura.tmp').write_text('y')
        (source / 'normal.txt').write_text('z')

    def _copied(self, patterns, name):
        """File names surviving an exclusion, built the way the engine does.

        The --include chain per path component plus --exclude=* at the end,
        as rsyncSuffix() assembles it, with the root relocated to a
        temporary directory.
        """
        destination = self.root / ('destino-' + name)
        destination.mkdir()
        command = (['rsync', '-rtH', '--links', '--no-p', '--no-o', '--no-g',
                    '--delete', '--delete-excluded',
                    '--include=/casa/Documentos/', '--include=/casa/']
                   + ['--exclude=%s' % p for p in patterns]
                   + ['--include=/casa/Documentos/**', '--exclude=*',
                      str(self.root) + '/', str(destination) + '/'])
        subprocess.run(command, capture_output=True, text=True)
        return sorted(p.name for p in destination.rglob('*') if p.is_file())

    def test_the_harness_copies_what_is_not_excluded(self):
        self.assertEqual(['a.js', 'basura.tmp', 'normal.txt'],
                         self._copied([], 'control'),
                         'the harness copies nothing even with no exclusion')

    def test_two_separate_patterns_exclude_both_things(self):
        self.assertEqual(['normal.txt'],
                         self._copied(['*/node_modules', '*.tmp'], 'dos'),
                         'not even two valid patterns exclude in this '
                         'harness, so it is not measuring the engine')

    def test_the_same_two_joined_by_a_comma_exclude_nothing(self):
        self.assertEqual(
            ['a.js', 'basura.tmp', 'normal.txt'],
            self._copied(['*/node_modules, *.tmp'], 'coma'),
            'a comma-joined pattern excluded something, so suggesting that '
            'format would be harmless and there is nothing to fix')


class ExcludeHintTests(unittest.TestCase):
    """The hint itself, which is what invited the mistake."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.sheet = SettingsSheet(self.app)
        self.addCleanup(self.sheet.destroy)

    # ------------------------------------------------------------ premise
    def test_the_walk_finds_the_exclude_hint_at_all(self):
        found = placeholders(self.sheet)
        self.assertTrue(
            any('node_modules' in text for text in found),
            'the walk never reaches the exclude entry, so the assertion '
            'below passes on an empty list')

    # ----------------------------------------------------------- behaviour
    def test_no_hint_suggests_a_list(self):
        for text in placeholders(self.sheet):
            self.assertNotIn(
                ',', text,
                'a hint suggests several patterns separated by commas, '
                'which this entry stores as one pattern that rsync matches '
                'against nothing')


if __name__ == '__main__':
    unittest.main(verbosity=2)
