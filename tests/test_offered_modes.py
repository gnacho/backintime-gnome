"""What the profile mode row offers, and what it only names (#333).

Upstream asked this frontend to stop supporting EncFS
(bit-team/backintime#2683). The first answer was wrong in both directions,
and both halves are pinned here.

Wrong half one, mine: I reported that a new EncFS profile could be
created. It could not. ``prefs._on_mode_changed`` reverted the selection
and explained there was no guided flow, so the measured result of picking
``local_encfs`` was the mode ``local`` written back and a dialog.

Wrong half two, the code: the row still *offered* two entries that always
refuse, on the two engines most people have. An option that cannot be
taken is not a choice, it is a dead end with a label.

So the offer is now the intersection of what the core implements and what
this app can drive, minus the formats nobody should be handed:

    1.5.5   core: local, ssh, local_encfs, ssh_encfs
            offered: local, ssh
    1.7.0   core: local, local_gocryptfs, ssh, local_encfs, ssh_encfs
            offered: local, ssh          (the core marks the other three
                                          DEPRECATED in its own table)
    2.0rc2  core: local, local_gocryptfs, ssh, ssh_gocryptfs
            offered: all four

Reading and restoring an existing EncFS profile is untouched, and that is
the half of this change that can break someone's backups, so it has its
own tests rather than a promise in a commit message.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw  # noqa: E402

from bitgnome import backend as backend_module  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402

from helpers import TestApp, first_child, isolated_home  # noqa: E402

# The three engines, as their own SNAPSHOT_MODES tables describe them.
# Taken from common/config.py of each release, not from release notes:
# 1.5.5 names its EncFS modes plainly, 1.7.0 prefixes three labels with
# DEPRECATED, 2.0.0-rc2 marks nothing.
ENGINES = {
    '1.5.5': {
        'local': 'Local',
        'ssh': 'SSH',
        'local_encfs': 'Local encrypted',
        'ssh_encfs': 'SSH encrypted',
    },
    '1.7.0': {
        'local': 'Local',
        'local_gocryptfs':
            'DEPRECATED - Local encrypted (via gocryptfs forward mount)',
        'ssh': 'SSH',
        'local_encfs': 'DEPRECATED - Local encrypted (via EncFS)',
        'ssh_encfs': 'DEPRECATED - SSH encrypted (via EncFS)',
    },
    '2.0.0-rc2': {
        'local': 'Local',
        'local_gocryptfs': 'Local (encrypted)',
        'ssh': 'SSH',
        'ssh_gocryptfs': 'SSH (encrypted)',
    },
}


class FakeConfig:
    """Just the table, because that is all these functions read."""

    def __init__(self, labels):
        self.SNAPSHOT_MODES = {
            mode: (None, label, False, False)
            for mode, label in labels.items()
        }


def offered(engine):
    return backend_module.snapshot_modes(FakeConfig(ENGINES[engine]))


class OfferedModeTests(unittest.TestCase):
    def test_no_engine_offers_an_encfs_mode(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                ids, _labels = offered(engine)
                self.assertEqual(
                    [mode for mode in ids if 'encfs' in mode], [],
                    'an EncFS mode is still offered on %s, and the 2.0 core '
                    'deletes those profiles at startup' % engine)

    def test_the_two_plain_modes_survive_on_every_engine(self):
        # The point of the change is to remove dead ends, not choices.
        for engine in ENGINES:
            with self.subTest(engine=engine):
                ids, _labels = offered(engine)
                self.assertEqual(ids[:2], ['local', 'ssh'])

    def test_a_mode_the_core_calls_deprecated_is_not_offered(self):
        ids, _labels = offered('1.7.0')
        self.assertNotIn(
            'local_gocryptfs', ids,
            "1.7.0 labels its own gocryptfs mode 'DEPRECATED - ... forward "
            'mount' + "', which is the core telling frontends not to offer it")

    def test_the_live_gocryptfs_modes_are_still_offered(self):
        # Narrowing the offer must not take the working modes with it.
        ids, _labels = offered('2.0.0-rc2')
        self.assertEqual(
            ids, ['local', 'ssh', 'local_gocryptfs', 'ssh_gocryptfs'])

    def test_a_mode_the_core_does_not_implement_is_not_offered(self):
        ids, _labels = offered('1.5.5')
        self.assertNotIn('local_gocryptfs', ids,
                         '1.5.5 has no gocryptfs at all')
        self.assertNotIn('ssh_gocryptfs', ids)

    def test_a_core_mode_this_app_cannot_drive_is_not_offered(self):
        # The lesson of #274, kept pointing the right way: the question is
        # not "does the core support it" but "can this app carry it
        # through". A mode nobody here has written code for is not an
        # offer, whatever the core says.
        cfg = FakeConfig(dict(ENGINES['2.0.0-rc2'],
                              local_weirdfs='Local (weird)'))
        ids, _labels = backend_module.snapshot_modes(cfg)
        self.assertNotIn('local_weirdfs', ids)

    def test_every_offered_mode_has_a_label(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                ids, labels = offered(engine)
                self.assertEqual(len(ids), len(labels))
                self.assertTrue(all(labels))
                self.assertNotIn(
                    'local', labels[2:],
                    'a raw mode id leaked into the labels')


class ModeNamingTests(unittest.TestCase):
    """Not offering a mode is not the same as not knowing its name."""

    def test_a_legacy_encfs_mode_is_still_named(self):
        for mode in ('local_encfs', 'ssh_encfs'):
            with self.subTest(mode=mode):
                label = backend_module.snapshot_mode_label(mode)
                self.assertNotEqual(
                    label, mode,
                    'an existing EncFS profile would show its raw config '
                    'value where the interface promises a label')
                self.assertIn('EncFS', label)

    def test_an_unknown_mode_falls_back_to_its_id(self):
        self.assertEqual(
            backend_module.snapshot_mode_label('local_weirdfs'),
            'local_weirdfs')


class CoreQuestionTests(unittest.TestCase):
    """``core_modes`` answers about the core, ``snapshot_modes`` about us."""

    def test_the_core_table_is_reported_as_it_is(self):
        for engine, labels in ENGINES.items():
            with self.subTest(engine=engine):
                self.assertEqual(
                    backend_module.core_modes(FakeConfig(labels)),
                    list(labels),
                    'core_modes is meant to report the core, deprecations '
                    'and EncFS included')

    def test_remote_encryption_is_not_asked_of_the_offered_list(self):
        # Asking "is ssh_gocryptfs offered?" to decide whether the core can
        # do remote encryption would mean that narrowing the offer silently
        # turns the feature off. Read as text on purpose: the call sites
        # are what this pins.
        root = Path(__file__).resolve().parents[1] / 'bitgnome'
        for name in ('backend.py', 'encryption.py'):
            source = (root / name).read_text(encoding='utf-8')
            for line in source.splitlines():
                if 'ssh_gocryptfs' in line and 'snapshot_modes' in line:
                    self.fail('%s asks the offered list whether the core '
                              'supports ssh_gocryptfs: %s'
                              % (name, line.strip()))

    def test_without_a_config_the_markers_still_answer(self):
        # A caller with no Config (the core failed to load) must not get an
        # empty list, which would read as "this core does nothing".
        self.assertIn('local', backend_module.core_modes(None))
        self.assertIn('ssh', backend_module.core_modes(None))


def find_widget(widget, predicate):
    if predicate(widget):
        return widget
    child = first_child(widget)
    while child is not None:
        found = find_widget(child, predicate)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def the_mode_row(window):
    return find_widget(window, lambda w: isinstance(w, Adw.ComboRow)
                       and 'Modo' in (w.get_title() or ''))


class ExistingEncfsProfileTests(unittest.TestCase):
    """The half of #333 that could break real backups if it went wrong."""

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        # SNAPSHOT_MODES is an instance attribute in every engine, so the
        # real Config can be handed the table of an older one.
        self.app.backend.cfg.SNAPSHOT_MODES = FakeConfig(
            ENGINES['1.5.5']).SNAPSHOT_MODES

    def _window(self, mode):
        self.app.backend.cfg.snapshotsMode = lambda *_a, **_k: mode
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        return window

    def test_the_row_offers_no_encfs_entry_on_a_1x_core(self):
        window = self._window('local')
        row = the_mode_row(window)
        self.assertIsNotNone(row, 'no mode row in the window')
        self.assertEqual([m for m in window._modes if 'encfs' in m], [])
        self.assertEqual(row.get_model().get_n_items(), len(window._modes))

    def test_an_existing_encfs_profile_is_still_shown_and_selected(self):
        window = self._window('local_encfs')
        row = the_mode_row(window)
        self.assertIn('local_encfs', window._modes,
                      'the profile its owner is using disappeared from the '
                      'row, which is how a mode gets quietly turned into '
                      'local')
        self.assertEqual(window._modes[row.get_selected()], 'local_encfs')
        self.assertEqual(row.get_model().get_n_items(), len(window._modes))

    def test_an_existing_encfs_profile_is_named_not_spelled(self):
        window = self._window('local_encfs')
        label = window._mode_label('local_encfs')
        self.assertNotEqual(label, 'local_encfs')
        self.assertIn('EncFS', label)
        model = the_mode_row(window).get_model()
        shown = [model.get_string(i) for i in range(model.get_n_items())]
        self.assertNotIn('local_encfs', shown,
                         'the raw id went into the combo model as a label')

    def test_leaving_encfs_for_a_plain_mode_is_written(self):
        # The way out has to work: this is the migration path for whoever
        # is on EncFS today.
        window = self._window('local_encfs')
        row = the_mode_row(window)
        saved = []
        window.cfg.setSnapshotsMode = lambda value: saved.append(value)
        window._save = lambda *_a, **_k: None
        row.set_selected(window._modes.index('local'))
        window._on_mode_changed(row)
        self.assertEqual(saved[-1:], ['local'])


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('OFFERED_MODE_TESTS_PASSED')
    else:
        raise SystemExit(1)
