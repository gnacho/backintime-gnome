"""A list of folders we could not read is not an empty list.

Both pages that draw it collapsed a failed read to `[]`, so a profile that
backs up three folders was drawn exactly like one that backs up nothing -
and the "add a folder" handler built the new list from that same empty
list, writing it over the stored one.

Measured in the real page:

    == lo que el usuario copia: [('~/Documentos', 0), ('~/.bashrc', 1),
                                 ('~/Imágenes', 0)] ==
    == con el config roto, include() LANZA ValueError ==
    == lo que la pagina de carpetas muestra ==
        fila: Añadir…
      avisos de lectura fallida: 0
    == el usuario anade una carpeta ==
      _includes() -> []
      with_include -> [('/home/nacho/Vídeos', 0)] (added=True)
      releido del disco: [('/home/nacho/Vídeos', 0)]
      *** PERDIDAS: las tres ***

What is lost here is not a deletion policy but *what gets copied*, so the
decision differs from #413 on purpose. There, writing on touch was kept:
the policy is replaced whole by definition, so letting the user write a
fresh one was the only way to repair it. Here a write deletes entries
nobody has seen, so adding a folder while the list is unreadable refuses
and says why.

Reachable because the core converts on the way in and not on the way out -
`int(self[f'...{id}.type'])` against `self[f'...{idx}.type'] = str(...)` -
which is also why the exclusion list was measured and discarded: there the
setter raised for the same reason as the getter and nothing reached disk.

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
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome.settings_sheet import SettingsSheet  # noqa: E402
from bitgnome.wizard import FirstRunWizard  # noqa: E402

from helpers import isolated_home  # noqa: E402

MINE = [('/home/nacho/Documentos', 0), ('/home/nacho/.bashrc', 1),
        ('/home/nacho/Imágenes', 0)]
CONFIG = '~/.config/backintime/config'


def pump():
    ctx = GLib.MainContext.default()
    for _ in range(50):
        while ctx.pending():
            ctx.iteration(False)


def _collect(widget, kind, out):
    child = widget.get_first_child() if hasattr(widget, 'get_first_child') \
        else None
    while child is not None:
        if isinstance(child, kind):
            out.append(child)
        _collect(child, kind, out)
        child = child.get_next_sibling()
    return out


def said(widget):
    """Every bit of text on screen, labels and row titles alike."""
    out = [w.get_text() for w in _collect(widget, Gtk.Label, [])
           if w.get_text()]
    for row in _collect(widget, Adw.ActionRow, []):
        out.extend([row.get_title() or '', row.get_subtitle() or ''])
    for group in _collect(widget, Adw.PreferencesGroup, []):
        out.append(group.get_description() or '')
    return [t for t in out if t]


def stored_folders():
    """What the config file says, read without the core's int()."""
    path = Path(os.path.expanduser(CONFIG))
    if not path.exists():
        return []
    return sorted(re.findall(r'^profile1\.snapshots\.include\.\d+\.value=(.*)$',
                             path.read_text(), re.M))


class IncludeTestCase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeInclude%d' % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False

    def store(self, entries):
        """Put a list in the profile, through the core, and save it."""
        self.app.backend.cfg.setInclude(entries)
        ui.save(self.app.backend.cfg)
        if not Path(os.path.expanduser(CONFIG)).exists():
            self.skipTest('the core did not write a config file')

    def make_unreadable(self, value='carpeta'):
        """One stored `type` the core cannot parse, and a fresh backend.

        This is what the premise rests on, so it is asked of the real core
        rather than stubbed: see ThePremiseTests below.
        """
        path = Path(os.path.expanduser(CONFIG))
        key = 'profile1.snapshots.include.1.type'
        raw = path.read_text()
        if not re.search(rf'^{re.escape(key)}=.*$', raw, re.M):
            self.skipTest('the core does not store include types by name')
        path.write_text(re.sub(rf'^{re.escape(key)}=.*$', f'{key}={value}',
                               raw, flags=re.M))
        fresh = Backend()
        if fresh.cfg is None:
            self.skipTest('the core would not load the edited config')
        try:
            fresh.cfg.include()
        except Exception:  # noqa: BLE001
            self.app.backend = fresh
            return fresh
        self.skipTest('the core no longer raises on an unparseable type')

    def prefs_page(self):
        prefs = PreferencesWindow(self.app)
        page = prefs._include_page()
        pump()
        return prefs, page

    def sheet(self):
        sheet = SettingsSheet(self.app)
        self.addCleanup(sheet.destroy)
        pump()
        # A collapsed Gtk.Expander does not hand its child to this walk,
        # so it is opened the way the user opens it.
        for expander in _collect(sheet, Gtk.Expander, []):
            expander.set_expanded(True)
        pump()
        return sheet

    def warnings(self, widget):
        return [t for t in said(widget) if 'no se pudo leer' in t.lower()]


class TheListWeCouldNotReadTests(IncludeTestCase):
    def test_the_page_says_the_list_could_not_be_read(self):
        """The defect as the user met it: one row, «Añadir…», and silence."""
        self.store(MINE)
        self.make_unreadable()
        _prefs, page = self.prefs_page()
        self.assertTrue(
            self.warnings(page),
            'the list of folders could not be read and the page drew no '
            'rows at all, which is how a profile that backs up nothing '
            'looks')

    def test_it_does_not_look_like_a_profile_that_backs_up_nothing(self):
        """The distinction, which is the whole of #415."""
        self.store([])
        _p1, empty = self.prefs_page()
        empty_text = said(empty)
        self.store(MINE)
        self.make_unreadable()
        _p2, broken = self.prefs_page()
        self.assertNotEqual(
            empty_text, said(broken),
            'a list that could not be read and a profile that really backs '
            'up nothing drew the same page, so nothing on screen could tell '
            'them apart')

    def test_adding_a_folder_does_not_overwrite_the_stored_list(self):
        """The damage: three folders in, one folder out."""
        self.store(MINE)
        self.make_unreadable()
        prefs, _page = self.prefs_page()
        prefs._add_include_path('/home/nacho/Vídeos', 0)
        pump()
        kept = stored_folders()
        for path, _ftype in MINE:
            self.assertIn(
                path, kept,
                'adding a folder wrote the empty list over the stored one, '
                'so this profile stopped backing up %s. What is left: %r'
                % (path, kept))

    def test_the_sheet_says_it_too(self):
        """The same defect one screen over, which is why both are fixed."""
        self.store(MINE)
        self.make_unreadable()
        self.assertTrue(
            self.warnings(self.sheet()),
            'the settings sheet still draws an unreadable list as an empty '
            'one')

    def test_the_sheet_does_not_overwrite_either(self):
        self.store(MINE)
        self.make_unreadable()
        sheet = self.sheet()
        sheet._add_include_path('/home/nacho/Vídeos', 0)
        pump()
        kept = stored_folders()
        for path, _ftype in MINE:
            self.assertIn(
                path, kept,
                'the settings sheet wrote the empty list over the stored '
                'one: %r' % kept)

    def test_the_assistant_does_not_drop_what_it_could_not_read(self):
        """`preserved` is what keeps entries the assistant does not manage.

        With the list unreadable it was empty, so finishing the assistant
        wrote the chosen folders over everything else.
        """
        self.store(MINE)
        self.make_unreadable()
        wizard = FirstRunWizard(self.app)
        self.addCleanup(wizard.destroy)
        pump()
        self.assertIsNone(
            wizard._include_entries(),
            'the assistant built a list of folders to write while the '
            'stored one could not be read, so the entries it never saw '
            'would be deleted')


class TheHonestCasesTests(IncludeTestCase):
    """The fix cannot be "always warn" or "never write"."""

    def test_a_readable_list_is_not_marked(self):
        self.store(MINE)
        _prefs, page = self.prefs_page()
        self.assertEqual(
            [], self.warnings(page),
            'a list that was read fine was reported as unreadable')

    def test_a_readable_list_still_shows_its_folders(self):
        self.store(MINE)
        _prefs, page = self.prefs_page()
        titles = [r.get_title() for r in _collect(page, Adw.ActionRow, [])]
        for path, _ftype in MINE:
            self.assertIn(path, titles,
                          'the page stopped listing %s: %r' % (path, titles))

    def test_a_profile_that_really_backs_up_nothing_is_not_marked(self):
        """An empty list is a legitimate state, and a common first one."""
        self.store([])
        _prefs, page = self.prefs_page()
        self.assertEqual(
            [], self.warnings(page),
            'a profile that genuinely backs up nothing was told its list '
            'could not be read')

    def test_adding_to_a_readable_list_keeps_the_others(self):
        """The ordinary path, which is what this must not break."""
        self.store(MINE)
        prefs, _page = self.prefs_page()
        prefs._add_include_path('/home/nacho/Vídeos', 0)
        pump()
        kept = stored_folders()
        self.assertIn('/home/nacho/Vídeos', kept,
                      'adding a folder stopped working: %r' % kept)
        for path, _ftype in MINE:
            self.assertIn(path, kept,
                          'adding a folder dropped %s: %r' % (path, kept))

    def test_the_assistant_still_builds_its_list_when_it_can_read(self):
        self.store(MINE)
        wizard = FirstRunWizard(self.app)
        self.addCleanup(wizard.destroy)
        pump()
        entries = wizard._include_entries()
        self.assertIsNotNone(
            entries, 'the assistant stopped being able to write a list at '
                     'all, which is more than #415 asked for')
        for item in MINE:
            self.assertIn(
                item, entries,
                'the assistant would drop %r, which it had read fine: %r'
                % (item, entries))


class ThePremiseTests(IncludeTestCase):
    """The facts this file stands on, asked of the real core."""

    def test_the_core_raises_on_an_unparseable_type(self):
        """Why the fallback is ever reached: the file is plain text."""
        self.store(MINE)
        backend = self.make_unreadable()
        with self.assertRaises(Exception):
            backend.cfg.include()

    def test_the_write_survives_the_failed_read(self):
        """Why refusing to write is the fix, rather than writing anyway.

        The getter converts and the setter does not, so a list that cannot
        be read can still be replaced - which is the difference between
        this and the exclusion list, where both raised.
        """
        self.store(MINE)
        backend = self.make_unreadable()
        backend.cfg.setInclude([('/home/nacho/Vídeos', 0)])
        ui.save(backend.cfg)
        self.assertEqual(
            ['/home/nacho/Vídeos'], stored_folders(),
            'the core no longer lets an unreadable list be overwritten, so '
            'the damage this change prevents is gone and the refusal could '
            'be relaxed')

    def test_the_empty_list_is_what_the_frontend_saw(self):
        """The collapse itself, before anything is drawn."""
        self.store(MINE)
        self.make_unreadable()
        prefs = PreferencesWindow(self.app)
        entries, unreadable = prefs._includes()
        self.assertEqual([], entries,
                         'the core started answering after all: %r' % entries)
        self.assertTrue(
            unreadable,
            'the failed read is no longer reported to the caller, so every '
            'page is back to guessing from an empty list')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('INCLUDE_UNREADABLE_TESTS_PASSED')
    else:
        raise SystemExit(1)
