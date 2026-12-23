"""A schedule the crontab refused is not a scheduled backup (#444).

With a cron package installed, its daemon running and a daily schedule at
23:30, a crontab that refuses the write left the front page saying

    la próxima, mañana a las 23:30

while `crontab -l` had no entry at all, so nothing would run - tomorrow or
ever. The app had already measured the failure and said nothing about it
where it could be seen.

Measured, one process per case with its own HOME and its own fake crontab
on PATH, engine 2.0.0-rc2:

    | | accepts | refuses |
    | _cron_service_state()      | active | active |
    | apply_automation()         | True   | False  |
    | last_automation_error      | None   | 'crontab not updated' |
    | _cron_installed()          | True   | False  |
    | cron_status()['problem']   | None   | None   |
    | banner visible             | False  | False  |
    | card                       | 23:30  | 23:30  |

The two columns differed in everything the app measured and in nothing the
app showed.

`apply_automation()` verifies the result on purpose, because the core
swallows crontab write errors, and records what happened. `cron_status()`,
which feeds the persistent banner, asked only whether a mode was set,
whether a cron binary existed and whether its daemon ran. "Was the entry
written" was not among them.

How a user gets here, all reachable without touching anything exotic:
`/etc/cron.deny`, an `/etc/cron.allow` that does not list them (normal on
Debian and on managed machines), a spool that is read only or out of
quota, SELinux or AppArmor, or a schedule time left out of range in the
config file - `profile1.schedule.time=999999` produces the cron line
`99 9999 * * * ...`, measured, which every implementation rejects.

What is pinned is the DISTINCTION, not the wording: an entry that was
written still says when the next copy is due, a refused one says so, and
the two other reasons a schedule cannot run (no cron installed, daemon
stopped) keep their own answers.

The fake crontab here never touches the user's real one: it is a script on
a temporary PATH that writes to its own file under the test HOME.
"""
import itertools
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import (MainWindow, cron_fix_text,  # noqa: E402
                             cron_warning, next_copy_text)

from helpers import isolated_home, pump, pump_until  # noqa: E402

REFUSING = """#!/bin/sh
# The shape of a user excluded by cron.deny: listing works, writing does not.
case "$1" in
  -l) exit 1 ;;
  -r) exit 0 ;;
esac
cat > /dev/null
echo "You ($(id -un)) are not allowed to use this program (crontab)" >&2
exit 1
"""

ACCEPTING = """#!/bin/sh
SPOOL="$HOME/.fake-crontab"
case "$1" in
  -l) [ -f "$SPOOL" ] || exit 1
      cat "$SPOOL"
      exit 0 ;;
  -r) rm -f "$SPOOL"
      exit 0 ;;
esac
cat > "$SPOOL"
exit 0
"""

# cronie is installed, loaded and running: the honest half of the scenario.
SYSTEMCTL = """#!/bin/sh
for arg in "$@"; do
  case "$arg" in
    cronie.service)
      echo "LoadState=loaded"
      echo "ActiveState=%(state)s"
      exit 0 ;;
  esac
done
echo "LoadState=not-found"
echo "ActiveState=inactive"
exit 0
"""

RUNNING = SYSTEMCTL % {'state': 'active'}
# A unit that is loaded and stopped. Not reporting the unit at all is a
# different answer ('unknown'), on purpose: a banner over a cron that works
# would be worse than none (backend._cron_service_state).
STOPPED = SYSTEMCTL % {'state': 'inactive'}


class CronWriteTestCase(unittest.TestCase):
    _ids = itertools.count()

    def setUp(self):
        self.home = isolated_home(self)
        self.bin = Path(self.home.name) / 'bin'
        self.bin.mkdir()
        self.script('systemctl', RUNNING)
        self.applied = []
        # Ordered log of what happened, because counting renders races
        # with the loop that dispatches them.
        self.events = []
        self.destination = Path(self.home.name) / 'destino'
        self.destination.mkdir()
        self.source = Path(self.home.name) / 'Documentos'
        self.source.mkdir()

    def script(self, name, body):
        path = self.bin / name
        path.write_text(body)
        path.chmod(0o755)
        return path

    def on_path(self, only_fakes=False):
        """Run with the fake binaries first, the real ones after.

        ``only_fakes`` hides the system's own crontab, which is how "no
        cron installed at all" is reached on a machine that has one.
        """
        path = str(self.bin) if only_fakes \
            else '%s:%s' % (self.bin, os.defpath)
        return mock.patch.dict('os.environ', {'PATH': path})

    def backend(self, crontab=REFUSING, schedule=True):
        """A healthy daily profile, written by the app itself."""
        store = Backend()
        if store.cfg is None:
            self.skipTest('the Back In Time core is not available')
        store.cfg.set_snapshots_path(str(self.destination))
        store.cfg.setInclude([(str(self.source), 0)])
        if schedule:
            store.cfg.setScheduleMode(store.cfg.DAY)
            store.cfg.setScheduleTime(2330)
        ui.save(store.cfg)
        store = Backend()
        if crontab is not None:
            self.script('crontab', crontab)
        return store

    def automate(self, store, only_fakes=False):
        """apply_automation() with the fake PATH in place."""
        with self.on_path(only_fakes):
            return store.apply_automation()

    def status(self, store, only_fakes=False):
        with self.on_path(only_fakes):
            return store.cron_status()

    def window(self, store):
        app = Adw.Application(
            application_id=('org.test.BitGnomeCronWrite%d'
                            % next(self._ids)),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        app.register(None)
        app.backend = store
        app.force_wizard = False
        # The same method, observed: the window calls it from a Worker, so
        # the tests need to know when that landed rather than guessing.
        installer = store.apply_automation

        def watched():
            result = installer()
            self.events.append('applied')
            self.applied.append(result)
            return result

        store.apply_automation = watched
        with self.on_path():
            window = MainWindow(app)
            self.addCleanup(window.destroy)
            pump()
        return window


class ThePremiseTests(CronWriteTestCase):
    """The app does measure the refusal, and did not show it."""

    def test_the_write_is_refused_and_the_daemon_is_fine(self):
        store = self.backend()
        with self.on_path():
            self.assertEqual('active', store._cron_service_state(),
                             'premise: the cron daemon is running')
            self.assertFalse(self.automate(store),
                             'premise: the write is refused')
            self.assertFalse(store._cron_installed(),
                             'premise: no entry was written')
        self.assertEqual('crontab not updated',
                         store.last_automation_error,
                         'premise: and the app wrote down exactly that')

    def test_an_accepted_write_is_the_control(self):
        store = self.backend(crontab=ACCEPTING)
        self.assertTrue(self.automate(store),
                        'control: an accepting crontab installs the entry')
        with self.on_path():
            self.assertTrue(store._cron_installed())


class TheStatusTests(CronWriteTestCase):
    """What the persistent banner is told."""

    def test_a_refused_write_is_a_problem(self):
        store = self.backend()
        self.automate(store)
        self.assertEqual('write', self.status(store).get('problem'),
                         'a schedule that was not written cannot run')

    def test_an_accepted_write_is_not_a_problem(self):
        store = self.backend(crontab=ACCEPTING)
        self.automate(store)
        self.assertIsNone(self.status(store).get('problem'),
                          'control: this schedule really is installed')

    def test_nothing_is_claimed_before_anything_was_tried(self):
        """No attempt means no evidence, and no accusation."""
        store = self.backend()
        self.assertIsNone(self.status(store).get('problem'),
                          'the entry may simply not have been written yet')

    def test_a_missing_cron_package_is_still_reported_as_one(self):
        store = self.backend(crontab=None)
        self.automate(store, only_fakes=True)
        self.assertEqual('binary',
                         self.status(store, only_fakes=True).get('problem'),
                         'with no crontab at all, that is the problem')

    def test_a_stopped_daemon_is_still_reported_as_one(self):
        store = self.backend(crontab=ACCEPTING)
        self.script('systemctl', STOPPED)
        self.automate(store)
        self.assertEqual('service', self.status(store).get('problem'),
                         'the entry is written, the daemon is not running')


class TheWordingTests(CronWriteTestCase):
    """Three reasons a schedule cannot run, three things to do."""

    def test_the_warning_does_not_tell_the_user_to_install_cron(self):
        said = cron_warning({'problem': 'write'})
        self.assertTrue(said, 'a refused write has to say something')
        self.assertNotIn('No hay cron instalado', said,
                         'cron is installed: that advice cannot help')

    def test_the_three_reasons_do_not_share_a_warning(self):
        said = [cron_warning({'problem': name})
                for name in ('binary', 'service', 'write')]
        self.assertEqual(3, len(set(said)),
                         'three different problems, three answers')

    def test_there_is_something_to_do_about_it(self):
        text = cron_fix_text({'problem': 'write'})
        self.assertTrue(text, 'the banner offers «Cómo arreglarlo»')
        self.assertNotEqual(text, cron_fix_text({'problem': 'binary'}),
                            'installing cronie is not the repair here')

    def test_a_healthy_schedule_says_nothing(self):
        self.assertIsNone(cron_warning({'problem': None}),
                          'control: no banner over a working schedule')


class TheCardTests(CronWriteTestCase):
    """The front page stops promising a copy that is not scheduled."""

    def test_it_does_not_promise_an_hour(self):
        said = next_copy_text('DAY', (23, 30), installed=False)
        self.assertNotIn('23:30', said,
                         'nothing will run at 23:30 or at any other time')

    def test_an_installed_schedule_still_promises_it(self):
        said = next_copy_text('DAY', (23, 30), installed=True)
        self.assertIn('23:30', said, 'control: this one really is installed')

    def test_an_unreadable_schedule_keeps_its_own_answer(self):
        """#439's distinction is not swallowed by this one."""
        said = next_copy_text('DAY', None, unreadable=True, installed=False)
        self.assertIn('no se pudo leer', said)


class TheRedrawTests(CronWriteTestCase):
    """The card is composed before the attempt, so it has to be redrawn.

    _prepare_profile() renders the front page and only then schedules
    apply_automation(), which means a refusal is discovered after the card
    has already answered. Pinned here as a transition rather than through
    the label, because with no snapshots yet the hero line never mentions
    an hour at all and would pass without measuring anything.
    """

    def setUp(self):
        super().setUp()
        original = MainWindow.reload_snapshots

        def counted(window, *args, **kwargs):
            self.events.append('render')
            return original(window, *args, **kwargs)

        patch = mock.patch.object(MainWindow, 'reload_snapshots', counted)
        patch.start()
        self.addCleanup(patch.stop)

    def rendered_after_the_attempt(self, store):
        """Whether the front page was drawn again once the attempt landed.

        The attempt is logged from the worker thread, before the window is
        told about it on the main loop, so the order is what decides.
        """
        window = self.window(store)
        with self.on_path():
            self.assertTrue(pump_until(lambda: bool(self.applied), limit=20),
                            'premise: the automation attempt happened')
        pump()
        self.assertIn('applied', self.events, 'premise: it was attempted')
        tail = self.events[len(self.events)
                           - self.events[::-1].index('applied'):]
        del window
        return 'render' in tail

    def test_a_refusal_redraws_the_front_page(self):
        self.assertTrue(
            self.rendered_after_the_attempt(self.backend()),
            'the card answered before the refusal was known')

    def test_a_working_schedule_is_not_redrawn(self):
        self.assertFalse(
            self.rendered_after_the_attempt(self.backend(crontab=ACCEPTING)),
            'control: the card was right all along, so no extra work')


class TheWindowTests(CronWriteTestCase):
    """End to end, through the window that shows both surfaces."""

    def automation_ran(self, window):
        """Wait for the automation worker, like the user's first seconds."""
        with self.on_path():
            return pump_until(lambda: bool(self.applied), limit=20)

    def test_the_banner_is_revealed(self):
        store = self.backend()
        window = self.window(store)
        self.assertTrue(self.automation_ran(window),
                        'premise: the automation attempt happened')
        pump()
        self.assertTrue(window.cron_revealer.get_reveal_child(),
                        'a schedule that cannot run is worth a banner')
        self.assertTrue(window.cron_label.get_text(),
                        'and the banner has to say something')

    def test_the_front_page_does_not_promise_the_hour(self):
        """Asked of the window's own answer, not of the hero label.

        With no snapshots yet the hero shows «Crea la primera copia» and
        never mentions an hour, so a test reading that label passes
        against the unfixed code without measuring anything. What the
        front page composes the line from is this.
        """
        store = self.backend()
        window = self.window(store)
        self.assertTrue(self.automation_ran(window),
                        'premise: the automation attempt happened')
        pump()
        self.assertNotIn('23:30', window._next_copy_text(),
                         'the entry was refused: there is no next copy')

    def test_a_working_schedule_still_promises_the_hour(self):
        store = self.backend(crontab=ACCEPTING)
        window = self.window(store)
        self.assertTrue(self.automation_ran(window),
                        'premise: the automation attempt happened')
        pump()
        self.assertIn('23:30', window._next_copy_text(),
                      'control: this entry is installed, so it will run')

    def test_a_working_schedule_is_left_alone(self):
        store = self.backend(crontab=ACCEPTING)
        window = self.window(store)
        self.assertTrue(self.automation_ran(window),
                        'premise: the automation attempt happened')
        pump()
        self.assertFalse(window.cron_revealer.get_reveal_child(),
                         'control: no banner over a working schedule')


if __name__ == '__main__':
    unittest.main(verbosity=2)
