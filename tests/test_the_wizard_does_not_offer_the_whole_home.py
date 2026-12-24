"""The wizard offers folders, not the whole home directory.

Measured on this machine, whose ~/.config/user-dirs.dirs holds
XDG_DESKTOP_DIR="$HOME/" - legal, and what tends to happen where there is no
desktop-icons folder:

    casilla 'Documentos'   -> '/home/nacho/Documentos'
    casilla 'Fotos'        -> '/home/nacho/Fotos'
    casilla 'nacho'        -> '/home/nacho'            <-- el home entero
    casilla 'Descargas'    -> '/home/nacho/Descargas'

The label comes from basename(), so the row read «nacho» and looked like one
more folder while selecting:

    Documentos        12.90 s   977767 archivos   390 GiB
    nacho (el home)   20.00 s  2453978 archivos  1122 GiB  (sin terminar)

Caches, Steam and Flatpak data, VM images and build trees included. It also
made the other five boxes redundant, since every one of them lives inside it
(#495).

GLib.get_user_special_dir is stubbed here rather than writing a user-dirs.dirs
into the isolated home: GLib caches those on first use, so a file written
after any other test has asked would be read by nobody and the suite would
measure this machine's real configuration instead of the case under test.
The premise that the stub answers with the home is asserted before anything
depends on it.
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402
gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome import wizard as _wizard  # noqa: E402
from bitgnome.wizard import candidate_dirs  # noqa: E402

from helpers import isolated_home  # noqa: E402

DESKTOP = _wizard.GLib.UserDirectory.DIRECTORY_DESKTOP
DOCUMENTS = _wizard.GLib.UserDirectory.DIRECTORY_DOCUMENTS
PICTURES = _wizard.GLib.UserDirectory.DIRECTORY_PICTURES


class _Base(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        original = _wizard.GLib.get_user_special_dir
        self.addCleanup(setattr, _wizard.GLib, 'get_user_special_dir',
                        original)
        self.answers = {}
        _wizard.GLib.get_user_special_dir = lambda kind: self.answers.get(kind)

    def _folder(self, name):
        path = Path(self.home.name, name)
        path.mkdir(exist_ok=True)
        return str(path)

    def _paths(self):
        return [path for _label, path in candidate_dirs()]

    def _labels(self):
        return [label for label, _path in candidate_dirs()]


class ThePremiseTests(_Base):
    def test_the_stub_really_answers_with_the_home(self):
        self.answers[DESKTOP] = self.home.name
        self.assertEqual(
            self.home.name,
            _wizard.GLib.get_user_special_dir(DESKTOP),
            'the stub is not in place, so these tests are measuring this '
            'machine rather than the case under test')
        self.assertEqual(
            os.path.realpath(self.home.name),
            os.path.realpath(os.path.expanduser('~')),
            'the isolated home is not HOME, so "is this the home" cannot '
            'be asked at all here')

    def test_a_normal_folder_is_still_offered(self):
        """Without this, emptying the list entirely would pass everything."""
        self.answers[DOCUMENTS] = self._folder('Documentos')
        self.assertEqual([self.answers[DOCUMENTS]], self._paths())


class TheHomeIsNotAFolderTests(_Base):
    def test_the_home_is_not_offered(self):
        self.answers[DESKTOP] = self.home.name
        self.answers[DOCUMENTS] = self._folder('Documentos')
        paths = self._paths()
        self.assertNotIn(
            self.home.name, paths,
            'the whole home is offered as one of the standard folders, '
            'which is 2.4 million files behind a checkbox labelled with the '
            'user name')
        self.assertIn(self.answers[DOCUMENTS], paths,
                      'the real folders went away with it')

    def test_the_home_with_a_trailing_slash_is_not_offered_either(self):
        """The shape that is actually in user-dirs.dirs: "$HOME/"."""
        self.answers[DESKTOP] = self.home.name + '/'
        self.answers[DOCUMENTS] = self._folder('Documentos')
        self.assertEqual([self.answers[DOCUMENTS]], self._paths())

    def test_a_symlink_to_the_home_is_not_offered_either(self):
        link = Path(self.home.name, 'atajo')
        try:
            link.symlink_to(self.home.name)
        except OSError:
            self.skipTest('symlinks are not available here')
        self.answers[DESKTOP] = str(link)
        self.assertEqual([], self._paths())

    def test_two_xdg_entries_pointing_home_are_both_refused(self):
        """XDG_PUBLICSHARE_DIR="$HOME/" is set here as well."""
        self.answers[DESKTOP] = self.home.name
        self.answers[PICTURES] = self.home.name + '/'
        self.assertEqual([], self._paths())

    def test_a_folder_inside_the_home_is_not_mistaken_for_it(self):
        """The check is the home itself, not anything under it."""
        self.answers[DOCUMENTS] = self._folder('Documentos')
        self.answers[PICTURES] = self._folder('Fotos')
        self.assertEqual(
            sorted(['Documentos', 'Fotos']), sorted(self._labels()),
            'ordinary folders inside the home are being refused, so the '
            'wizard offers nothing at all')

    def test_with_nothing_left_the_conventional_names_still_answer(self):
        """Refusing the home must not leave the step blank.

        candidate_dirs() falls back to the usual folder names when XDG is
        unset, and that path has to be reached when the only XDG answer was
        the home - which is exactly the configuration this is about.
        """
        self.answers[DESKTOP] = self.home.name
        self._folder('Documentos')
        self._folder('Music')
        self.assertEqual(
            sorted(['Documentos', 'Music']), sorted(self._labels()),
            'with the home refused and XDG otherwise unset, the folder '
            'step is left with no suggestions')


if __name__ == '__main__':
    unittest.main(verbosity=2)
