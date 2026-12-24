"""Two switches that are one flag must not contradict each other.

On 2.0.0-rc2 both cron priority readers and the nice setter answer
``p.ionice_on_cron``, with the correct line commented out above, so
``snapshots.cron.nice`` is never read and never written - measured:

    pedido nice=True  ionice=False -> konfig.nice=True konfig.ionice=False
                                      niceOnCron()=False ioniceOnCron()=False
    konfig nice=True  ionice=False -> niceOnCron()=False ioniceOnCron()=False

and ``_cron_cmd()`` prefixes both ``nice`` and ``ionice`` from that one
remaining flag (config.py:2063 and 2067). So turning either switch on turns
both on, and the other row went on saying it was off - until Preferences
was reopened, when a setting nobody had touched appeared enabled (#516).

The guard asks the engine directly rather than the detector under test:
breaking the detection must fail these checks, not skip them, which is the
lesson of ``test_exclude_size.py``.

Nothing here installs a crontab.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gtk  # noqa: E402

from bitgnome import ui as _ui  # noqa: E402
from bitgnome.prefs import PreferencesWindow  # noqa: E402

from helpers import TestApp, first_child, isolated_home, pump  # noqa: E402

NICE = 'Ejecutar cron con nice -n19'
IONICE = 'Ejecutar cron con ionice -c2 -n7'
TOGETHER = 'las dos juntas'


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


class WithoutKonfig:
    """An engine whose profiles have no konfig attributes: 1.5.5, 1.7.0."""

    def niceOnCron(self, profile_id=None):      # noqa: N802
        return True

    def get_profile(self, profile_id=None):
        raise AttributeError('no konfig profiles here')


class CronPriorityTestCase(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg
        self.cfg.setSnapshotsMode('local')

    # --- asked of the engine, never of the code under test
    def _flags(self):
        profile = self.cfg.get_profile(None)
        return (bool(profile.nice_on_cron), bool(profile.ionice_on_cron))

    def _set_flags(self, nice, ionice):
        profile = self.cfg.get_profile(None)
        profile.nice_on_cron = nice
        profile.ionice_on_cron = ionice

    def engine_merges(self):
        try:
            before = self._flags()
        except Exception:                 # noqa: BLE001
            return False
        try:
            self._set_flags(True, False)
            return not bool(self.cfg.niceOnCron(None))
        except Exception:                 # noqa: BLE001
            return False
        finally:
            self._set_flags(*before)

    def require_merged(self):
        if not self.engine_merges():
            self.skipTest('this engine keeps the two cron flags apart')

    def _page(self):
        window = PreferencesWindow(self.app)
        self.addCleanup(_ui.dismiss, window)
        page = window._options_page()
        pump()
        return page

    def _row(self, page, title):
        row = find_widget(page, lambda w: isinstance(w, Adw.ActionRow)
                          and w.get_title() == title)
        self.assertIsNotNone(row, 'row %r is not there' % title)
        return row

    def _switch(self, page, title):
        return find_widget(self._row(page, title),
                           lambda w: isinstance(w, Gtk.Switch))


# --------------------------------------------------------------- premise
class PremiseTests(CronPriorityTestCase):
    def test_the_engine_answers_ionice_when_asked_for_nice(self):
        before = self._flags()
        self.addCleanup(self._set_flags, *before)
        self._set_flags(True, False)
        self.assertFalse(
            bool(self.cfg.niceOnCron(None)),
            'this engine answers its own nice flag, so there is nothing to '
            'warn about and the tests below prove nothing')

    def test_the_nice_setter_never_writes_its_own_flag(self):
        self.require_merged()
        self._set_flags(False, False)
        self.cfg.setNiceOnCron(True)
        self.assertEqual(
            self._flags(), (False, True),
            'the nice setter wrote snapshots.cron.nice after all, so the '
            'two settings are not one')


# -------------------------------------------------------------- detector
class DetectorTests(CronPriorityTestCase):
    def test_it_agrees_with_the_engine(self):
        self.assertEqual(self.app.backend.engine_merges_cron_priorities(),
                         self.engine_merges(),
                         'the detector and the engine disagree about '
                         'whether the two flags are one')

    def test_the_probe_puts_both_flags_back(self):
        self.require_merged()
        for flags in ((True, False), (False, True), (True, True)):
            self._set_flags(*flags)
            self.app.backend.engine_merges_cron_priorities()
            self.assertEqual(self._flags(), flags,
                             'the probe left its own values behind')

    def test_the_probe_writes_nothing_to_disk(self):
        self.cfg.save()
        path = Path(self.app.backend.config_path())
        before = path.read_text()
        self.app.backend.engine_merges_cron_priorities()
        self.assertEqual(path.read_text(), before,
                         'the probe reached the config file')

    def test_it_says_no_when_the_engine_has_no_konfig_profiles(self):
        """1.5.5 and 1.7.0 keep the two flags apart, so no warning there."""
        backend = self.app.backend
        original = backend.cfg
        backend.cfg = WithoutKonfig()
        self.addCleanup(setattr, backend, 'cfg', original)
        self.assertFalse(backend.engine_merges_cron_priorities(),
                         'an engine with separate flags was accused of '
                         'merging them')


# ----------------------------------------------------------- the screen
class ScreenTests(CronPriorityTestCase):
    def test_both_rows_say_they_are_one_setting(self):
        self.require_merged()
        page = self._page()
        for title in (NICE, IONICE):
            row = self._row(page, title)
            self.assertIn(TOGETHER, row.get_subtitle() or '',
                          'row %r does not say the engine applies both '
                          'together' % title)
            self.assertTrue(row.has_css_class('warning'))

    def test_turning_nice_on_shows_the_other_one_on(self):
        self.require_merged()
        self._set_flags(False, False)
        self.cfg.save()
        page = self._page()
        self._switch(page, NICE).set_active(True)
        pump()
        self.assertTrue(
            self._switch(page, IONICE).get_active(),
            'ionice is on in the config and its row says off, which is the '
            'lie this issue is about')

    def test_turning_ionice_off_shows_the_other_one_off(self):
        self.require_merged()
        self._set_flags(True, True)
        self.cfg.save()
        page = self._page()
        self._switch(page, IONICE).set_active(False)
        pump()
        self.assertFalse(self._switch(page, NICE).get_active(),
                         'the nice row still claims the priority is applied')

    def test_what_both_rows_show_is_what_is_stored(self):
        self.require_merged()
        self._set_flags(False, False)
        self.cfg.save()
        page = self._page()
        self._switch(page, NICE).set_active(True)
        pump()
        stored = bool(self.cfg.ioniceOnCron(None))
        self.assertEqual(
            [self._switch(page, t).get_active() for t in (NICE, IONICE)],
            [stored, stored],
            'the screen and the config do not agree after one touch')

    def test_reopening_shows_the_same_thing(self):
        self.require_merged()
        self._set_flags(False, False)
        self.cfg.save()
        page = self._page()
        self._switch(page, NICE).set_active(True)
        pump()
        again = self._page()
        self.assertEqual(
            [self._switch(again, t).get_active() for t in (NICE, IONICE)],
            [True, True],
            'reopening Preferences revealed a setting nobody touched')

    def test_an_engine_that_keeps_them_apart_says_nothing(self):
        backend = self.app.backend
        backend.engine_merges_cron_priorities = lambda *a, **k: False
        self.addCleanup(lambda: backend.__dict__.pop(
            'engine_merges_cron_priorities', None))
        page = self._page()
        for title in (NICE, IONICE):
            row = self._row(page, title)
            self.assertNotIn(TOGETHER, row.get_subtitle() or '',
                             'row %r warns about a defect this engine does '
                             'not have' % title)
            self.assertFalse(row.has_css_class('warning'))


if __name__ == '__main__':
    unittest.main(verbosity=0)
