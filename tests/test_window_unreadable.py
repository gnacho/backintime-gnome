"""The main window does not state things about a list it could not read.

Same collapse as #415, three screens over. `_include_roots()` and the hero
both turned a failed read into `[]`, and the empty list became a claim:

    == lo que el usuario copia: 3 carpetas ==
    == portada con instantaneas y lista LEGIBLE ==
        '... 3 carpetas vigiladas · 1 puntos en e'
    == portada con la lista ILEGIBLE ==
        '... 0 carpetas vigiladas · 1 puntos en e'
      estado del anillo: ok

    == BUSQUEDA con la lista ILEGIBLE ==
        resultados=0
        ambito: 'Búsqueda en todo el perfil'

    == QUITAR CARPETA con la lista ILEGIBLE ==
        antes:   include=[('.../Documentos', 0)] exclude=[]
        despues: include=[('.../Documentos', 0)] exclude=['.../Documentos']

The third one is the worst of the three: `forget_selection()` decides by
`rel in roots`, so with no roots it took the *other* branch and wrote an
exclusion for a folder that stayed in the include list. The profile then
both copied and excluded it, and the toast said «dejará de copiarse»
instead of «ya no se copiará».

Worth keeping, because it is what the first run of the hero measurement
got wrong: with **no snapshots at all** the hero takes another branch
(«Crea la primera copia para empezar a viajar en el tiempo»), so the count
needs at least one snapshot to be reachable. There is a check for that
below, since it is the premise the rest rests on.

Deliberately not bundled into #415, which stayed on the two pages that
write the list. Fixing the sentence and leaving the neighbour is how #412
and #413 came about, so this followed immediately rather than later.

What is pinned here is the distinction, not the wording.
"""
import itertools
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

from helpers import isolated_home, pump  # noqa: E402

CONFIG = '~/.config/backintime/config'




def stored(kind):
    """What the config file says, read without the core's int()."""
    path = Path(os.path.expanduser(CONFIG))
    if not path.exists():
        return []
    return sorted(re.findall(
        rf'^profile1\.snapshots\.{kind}\.\d+\.value=(.*)$',
        path.read_text(), re.M))


class Sid:
    """The only two things the hero asks a snapshot."""

    failed = False

    def displayName(self):
        return 'ayer'


class Wrapped:
    """A cfg with one answer replaced, everything else the real thing."""

    def __init__(self, wrapped):
        self._wrapped = wrapped

    def __getattr__(self, name):
        return getattr(self._wrapped, name)


class IncludeUnreadable(Wrapped):
    """What the core raises on a stored type it cannot parse.

    Measured against the real config file with `...include.1.type=carpeta`:
    ValueError: invalid literal for int() with base 10: 'carpeta'
    """

    def include(self):
        raise ValueError("invalid literal for int() with base 10: 'carpeta'")


class NoFolders(Wrapped):
    """A profile that genuinely copies nothing: a legitimate state."""

    def include(self):
        return []


class WindowTestCase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeWin%d' % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.real = self.app.backend.cfg
        # Real directories, because the search has to have somewhere to
        # look when the list *can* be read.
        self.box = Path(self.home.name) / 'Documentos'
        self.box.mkdir(parents=True, exist_ok=True)
        (self.box / 'factura.pdf').write_text('x')
        self.other = Path(self.home.name) / 'Imágenes'
        self.other.mkdir(parents=True, exist_ok=True)
        # The file has to be there too, not only the folders: since #527
        # the front page says so when a stored source is not on disk, and
        # a fixture that lists a .bashrc it never created was making this
        # file measure that warning instead of what it is about.
        self.file = Path(self.home.name) / '.bashrc'
        self.file.write_text('# x\n')
        self.mine = [(str(self.box), 0), (str(self.other), 0),
                     (str(self.file), 1)]
        self.real.setInclude(self.mine)
        ui.save(self.real)
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)
        pump()
        self.toasts = []
        self.win.toast = lambda message, *a, **k: self.toasts.append(message)

    def with_cfg(self, wrapper):
        self.win.cfg = self.real if wrapper is None else wrapper(self.real)

    def hero(self, wrapper=None, snapshots=1):
        """The hero subtitle, with however many snapshots are needed."""
        self.win.chrono = [Sid() for _ in range(snapshots)]
        self.with_cfg(wrapper)
        try:
            self.win._update_hero()
            pump()
            return self.win.hero_sub.get_text()
        finally:
            self.win.cfg = self.real

    def search(self, query, wrapper=None):
        """(results, what the page says about the scope of the search)."""
        self.with_cfg(wrapper)
        try:
            results, limits = self.win._search_tree(query)
            self.win._show_results(results, query, limits)
            pump()
            return results, self.win.section_hint.get_text()
        finally:
            self.win.cfg = self.real

    def forget(self, path, name, wrapper=None):
        self.win.selected = {'name': name, 'rel': str(path).lstrip('/')}
        self.with_cfg(wrapper)
        try:
            self.win.forget_selection()
            pump()
        finally:
            self.win.cfg = self.real


class TheCountWeDoNotHaveTests(WindowTestCase):
    def test_it_is_not_reported_as_zero(self):
        """The defect itself, in the words the user met."""
        text = self.hero(IncludeUnreadable)
        self.assertNotIn(
            '0 carpetas', text,
            'a list that could not be read was counted as no folders at '
            'all, on the first screen of the app: %r' % text)

    def test_it_does_not_read_like_a_profile_that_copies_nothing(self):
        """The distinction, which is the whole of this issue."""
        self.assertNotEqual(
            self.hero(NoFolders), self.hero(IncludeUnreadable),
            'a list that could not be read and a profile that really '
            'copies nothing produced the same front page')

    def test_the_page_says_the_list_could_not_be_read(self):
        text = self.hero(IncludeUnreadable)
        self.assertIn(
            'no se pudo leer', text.lower(),
            'the front page gave a figure for something it had not read, '
            'and said nothing about it: %r' % text)


class TheSearchThatCoveredNothingTests(WindowTestCase):
    def test_it_does_not_claim_the_whole_profile(self):
        _results, scope = self.search('factura', IncludeUnreadable)
        self.assertNotIn(
            'todo el perfil', scope,
            'the search said it had covered the whole profile without '
            'having opened a single folder: %r' % scope)

    def test_it_does_not_read_like_a_search_that_found_nothing(self):
        _r, honest = self.search('nada-que-exista')
        _r, broken = self.search('nada-que-exista', IncludeUnreadable)
        self.assertNotEqual(
            honest, broken,
            'a search that covered nothing and a search that genuinely '
            'found nothing said the same thing')

    def test_it_says_the_list_could_not_be_read(self):
        _results, scope = self.search('factura', IncludeUnreadable)
        self.assertIn(
            'no se pudo leer', scope.lower(),
            'the search reported a result of its own with no idea what it '
            'was meant to search: %r' % scope)


class TheFolderWeCannotIdentifyTests(WindowTestCase):
    def test_it_does_not_write_an_exclusion(self):
        """The measured damage: the other branch ran by default."""
        before = stored('exclude')
        self.forget(self.box, 'Documentos', IncludeUnreadable)
        self.assertEqual(
            before, stored('exclude'),
            'with the list unreadable, "stop copying this folder" wrote an '
            'exclusion instead, for a folder still in the include list')

    def test_the_copied_list_is_left_alone(self):
        before = stored('include')
        self.forget(self.box, 'Documentos', IncludeUnreadable)
        self.assertEqual(
            before, stored('include'),
            'the stored list of copied folders was rewritten from a list '
            'that could not be read')

    def test_it_says_why(self):
        self.forget(self.box, 'Documentos', IncludeUnreadable)
        self.assertTrue(
            any('no se pudo leer' in t.lower() for t in self.toasts),
            'nothing happened and nothing was said: %r' % self.toasts)


class TheHonestCasesTests(WindowTestCase):
    """None of the fixes may be "stop doing the thing"."""

    def test_a_readable_list_still_says_how_many(self):
        text = self.hero()
        self.assertIn(
            '2 carpetas y 1 archivo', text,
            'the front page stopped saying how many folders are copied '
            'when it could read them perfectly well: %r' % text)

    def test_a_profile_that_copies_nothing_is_not_marked(self):
        text = self.hero(NoFolders)
        self.assertNotIn(
            'no se pudo leer', text.lower(),
            'a profile that genuinely copies nothing was told its list '
            'could not be read: %r' % text)
        # Said in the title since #533: «0 carpetas» sat in small print under
        # «Todo protegido», which is not telling anyone.
        title = self.win.hero_title.get_text()
        self.assertEqual(
            'No hay nada que copiar', title,
            'a profile that copies nothing stopped being told so: %r'
            % title)

    def test_a_search_with_no_matches_still_says_so(self):
        _results, scope = self.search('nada-que-exista')
        self.assertNotIn(
            'no se pudo leer', scope.lower(),
            'a search that read everything and matched nothing was '
            'reported as unreadable: %r' % scope)

    def test_forgetting_a_root_folder_still_removes_it(self):
        self.forget(self.box, 'Documentos')
        self.assertNotIn(
            str(self.box), stored('include'),
            'a folder that was asked to be dropped is still copied')

    def test_forgetting_something_else_still_excludes_it(self):
        """The branch the broken case used to fall into by accident.

        It is the right branch for anything that is not a copied root, so
        the refusal must not have taken it away.
        """
        inside = self.box / 'subcarpeta'
        inside.mkdir()
        self.forget(inside, 'subcarpeta')
        self.assertIn(
            str(inside), stored('exclude'),
            'excluding something inside a copied folder stopped working')


class ThePremiseTests(WindowTestCase):
    """The facts the rest of this file stands on."""

    def test_the_count_branch_needs_a_snapshot(self):
        """What the first run of the measurement got wrong.

        With no snapshots the hero says something else entirely, so every
        check above has to put one there. If this ever stops being true,
        those checks are measuring the wrong branch.
        """
        empty = self.hero(snapshots=0)
        self.assertNotIn(
            'carpetas', empty,
            'the hero now gives the folder count with no snapshots too, so '
            'these checks no longer cover the branch they were written '
            'for: %r' % empty)

    def test_the_count_comes_from_the_stored_list(self):
        """Otherwise the figure above proves nothing."""
        self.real.setInclude(self.mine[:2])
        ui.save(self.real)
        text = self.hero()
        self.assertIn(
            '2 carpetas', text,
            'the front page no longer counts the stored list: %r' % text)

    def test_the_search_finds_things_when_the_list_is_readable(self):
        """Otherwise an empty search result means nothing either."""
        results, _scope = self.search('factura')
        self.assertTrue(
            results,
            'the search found nothing in a folder that has the file in '
            'it, so the unreadable case above is not measuring anything')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('WINDOW_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
