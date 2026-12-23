"""An exclude pattern written with ~ has to become a real path.

The exclude list is free text - «Nuevo patrón o ruta…» in Preferences and
the same entry in the settings sheet - and both stored whatever was typed.
The engine hands it to rsync as --exclude=<pattern> (rsyncExclude(),
snapshots.py 2460) and rsync is not a shell: nothing expands a tilde. The
transfer root is `encode.chroot`, which is / for a local profile, so an
absolute pattern anchors and works while ~/Descargas anchors nowhere.

Measured against a rebuild of the engine's own invocation - the --include
chain per path component plus --exclude=* at the end, the way
rsyncSuffix() builds it:

    control sin exclusion: lo privado se copio: True
    patron absoluto:       lo privado se copio: False
    patron con tilde:      lo privado se copio: True   <- rsync salio 0

So the exclusion silently did nothing, the backup was reported as
successful, and the pattern sat in the list looking as if it were in
force (#477).

A relative pattern is legitimate here, unlike the destination (#476):
*.tmp and node_modules are meaningful rsync patterns. Only the tilde is
broken, so only the tilde is touched.

The first test runs real rsync rather than trusting any of this: without
it, every assertion below is about a string and says nothing about
whether the resulting pattern excludes anything at all.
"""
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome import backend as _backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, isolated_home  # noqa: E402


class ExcludePatternReachesRsyncTests(unittest.TestCase):
    """The premise, measured with rsync instead of assumed."""

    def setUp(self):
        if shutil.which('rsync') is None:
            self.skipTest('rsync is not installed')
        self.root = Path(isolated_home(self).name)
        self.included = self.root / 'casa' / 'nacho' / 'Documentos'
        (self.included / 'privado').mkdir(parents=True)
        (self.included / 'privado' / 'secreto.txt').write_text('x')
        (self.included / 'normal.txt').write_text('y')
        self.anchor = '/casa/nacho/Documentos'

    def _copied_private(self, pattern, name):
        """Whether the private folder survived an exclusion of ``pattern``.

        Built the way rsyncSuffix() builds it, with the root relocated to a
        temporary directory: that relocation is the only difference, and
        the patterns are anchored to it the same way.
        """
        destination = self.root / ('destino-' + name)
        destination.mkdir()
        before = ['--include=/casa/nacho/Documentos/', '--include=/casa/nacho/',
                  '--include=/casa/']
        command = (['rsync', '-rtH', '--links', '--no-p', '--no-o', '--no-g',
                    '--delete', '--delete-excluded']
                   + before
                   + (['--exclude=%s' % pattern] if pattern else [])
                   + ['--include=%s/**' % self.anchor, '--exclude=*',
                      str(self.root) + '/', str(destination) + '/'])
        subprocess.run(command, capture_output=True, text=True)
        return (destination / 'casa' / 'nacho' / 'Documentos' / 'privado'
                / 'secreto.txt').exists()

    def test_the_harness_copies_what_is_not_excluded(self):
        self.assertTrue(self._copied_private(None, 'control'),
                        'the harness copies nothing even with no exclusion, '
                        'so an empty destination proves nothing below')

    def test_an_absolute_pattern_really_excludes(self):
        self.assertFalse(
            self._copied_private(self.anchor + '/privado', 'absoluto'),
            'not even an absolute pattern excludes in this harness, so it '
            'is not measuring the engine')

    def test_the_expanded_pattern_is_the_one_that_works(self):
        """What the fix produces has to be the shape that excludes.

        The tilde form is measured beside it, so this fails loudly if some
        future rsync starts expanding tildes by itself.
        """
        typed = '~/Documentos/privado'
        home = str(self.root / 'casa' / 'nacho')
        os.environ['HOME'] = home
        self.addCleanup(os.environ.__setitem__, 'HOME',
                        os.path.expanduser('~'))
        expanded = _backend.expanded_pattern(typed)
        self.assertEqual(home + '/Documentos/privado', expanded,
                         'the pattern was not expanded against the home')
        self.assertTrue(self._copied_private(typed, 'tilde'),
                        'the tilde form excluded something, so there was '
                        'nothing to fix')
        self.assertFalse(
            self._copied_private('/casa/nacho/Documentos/privado', 'arreglado'),
            'the expanded shape does not exclude either')


class ExpandedPatternTests(unittest.TestCase):
    """Which patterns are touched and which are left exactly as typed."""

    def setUp(self):
        self.home = isolated_home(self).name
        os.environ['HOME'] = self.home
        self.addCleanup(os.environ.__setitem__, 'HOME',
                        os.path.expanduser('~'))

    def test_a_tilde_path_is_expanded(self):
        self.assertEqual(self.home + '/Descargas',
                         _backend.expanded_pattern('~/Descargas'))

    def test_another_users_home_is_expanded_too(self):
        self.assertEqual('/root/x', _backend.expanded_pattern('~root/x'))

    def test_a_bare_tilde_is_left_alone(self):
        """Expanding it would exclude the entire home, in silence.

        Nobody typing a single character means «do not back up anything I
        asked you to back up», which is what the expansion would say.
        """
        self.assertEqual('~', _backend.expanded_pattern('~'))

    def test_a_relative_pattern_is_left_alone(self):
        for pattern in ('*.tmp', 'node_modules', '*/node_modules', '.cache'):
            self.assertEqual(pattern, _backend.expanded_pattern(pattern),
                             'a valid rsync pattern was rewritten')

    def test_an_absolute_pattern_is_left_alone(self):
        self.assertEqual('/casa/privado',
                         _backend.expanded_pattern('/casa/privado'))

    def test_a_tilde_that_is_not_leading_is_left_alone(self):
        """Backup files really are called that, and are excluded on purpose."""
        for pattern in ('*~', 'copia~/x', 'notas~.txt'):
            self.assertEqual(pattern, _backend.expanded_pattern(pattern))


class ExcludeListTests(unittest.TestCase):
    """The list itself, where this is typed."""

    def setUp(self):
        self.home = isolated_home(self).name
        os.environ['HOME'] = self.home
        self.addCleanup(os.environ.__setitem__, 'HOME',
                        os.path.expanduser('~'))
        self.app = TestApp()
        self.stored = []
        self.app.backend.profile_mode = lambda: 'local'

    def _prefs(self):
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        window.cfg.setExclude([])
        original = window.cfg.setExclude

        def capture(entries):
            self.stored.append(list(entries))
            return original(entries)

        window.cfg.setExclude = capture
        return window

    def _add(self, window, text):
        """What the entry row hands _add_exclude() when it is applied.

        Built rather than driven through Adw.EntryRow.emit('apply'), which
        needs the row realised: the point here is the value that reaches
        the configuration, not the signal.
        """
        row = type('Row', (), {'get_text': lambda _s, t=text: t,
                               'set_text': lambda _s, _t: None})()
        window._add_exclude(row)

    # ------------------------------------------------------------ premise
    def test_the_harness_sees_what_is_stored(self):
        window = self._prefs()
        self._add(window, '*.tmp')
        self.assertEqual([['*.tmp']], self.stored,
                         'the harness never sees the exclude list, so the '
                         'test below is not about the list')

    # ----------------------------------------------------------- behaviour
    def test_a_typed_tilde_is_stored_as_a_real_path(self):
        window = self._prefs()
        self._add(window, '~/Descargas')
        self.assertEqual([[self.home + '/Descargas']], self.stored,
                         'the tilde was stored as typed, where rsync '
                         'matches it against nothing')

    def test_the_same_folder_is_not_added_twice_through_the_tilde(self):
        entries, added = _backend.with_pattern(
            [self.home + '/Descargas'], '~/Descargas')
        self.assertFalse(added, 'the same exclusion was stored twice, once '
                                'per spelling')
        self.assertEqual([self.home + '/Descargas'], entries)


if __name__ == '__main__':
    unittest.main(verbosity=2)
