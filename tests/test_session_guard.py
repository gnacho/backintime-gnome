"""The guard that keeps the suite off the developer's own session.

It covers two leaks, the screen (#336) and the session bus (#339), and
each is tested in two layers on purpose.

The decision is pure, so a Wayland compositor, a session Xwayland and a
desktop bus can all be judged on a machine that has none of them, which is
what CI is. The measurement is not pure and cannot be faked: it asks GDK
and D-Bus what they would really reach, so it also answers for the machine
it is running on right now, and fails when this suite itself is started
the wrong way.

The advice is tested by running it. A refusal printing a command that no
longer isolates anything would be worse than no refusal, since it reads as
authoritative - so the printed invocation is executed, handed a desktop's
display and a desktop's bus, and has to shake off both. That last part is
not theory: #338 recommended a command that isolated the display and left
the suite on the session bus, which was the half that did the damage.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

import session_guard  # noqa: E402


class VerdictTests(unittest.TestCase):
    """What counts as someone's screen, decided without one."""

    def test_a_wayland_display_is_refused(self):
        reason = session_guard.verdict('GdkWaylandDisplay', 'wayland-0')
        self.assertIsNotNone(reason, 'the compositor is the desktop itself')
        self.assertIn('wayland-0', reason,
                      'the refusal has to name what it found')
        # Asserting only "it refused" is not enough, measured: with the
        # Wayland branch deleted, a Wayland display falls through to the X
        # one and is refused for a reason that is not true. The word only
        # the right branch uses is what pins it.
        self.assertIn('compositor', reason,
                      'refused, but as though it were an X server')

    def test_a_wayland_display_is_refused_even_with_an_xvfb_running(self):
        # The bug that started this: an Xvfb existed and GTK ignored it.
        reason = session_guard.verdict('GdkWaylandDisplay', 'wayland-0',
                                       xvfb=[':99'])
        self.assertIsNotNone(reason)

    def test_no_display_at_all_is_refused(self):
        reason = session_guard.verdict('', '')
        self.assertIsNotNone(
            reason,
            'DISPLAY pointing at an X server nobody started gives None, and '
            'the suite dies several frames in instead of saying so')

    def test_a_real_x_server_is_refused(self):
        # GDK_BACKEND=x11 with no Xvfb lands on the session's Xwayland,
        # measured as ':0'. Being X11 is not being isolated.
        reason = session_guard.verdict('X11Display', ':0', xvfb=[':99'])
        self.assertIsNotNone(reason)
        self.assertIn(':0', reason)

    def test_an_xvfb_display_is_allowed(self):
        self.assertIsNone(
            session_guard.verdict('X11Display', ':99', xvfb=[':99']))

    def test_the_screen_number_does_not_change_the_server(self):
        # ':99.0' and ':99' are the same X server; refusing the first would
        # make the guard fail on a correct invocation.
        self.assertIsNone(
            session_guard.verdict('X11Display', ':99.0', xvfb=[':99']))

    def test_a_different_xvfb_does_not_vouch_for_this_display(self):
        self.assertIsNotNone(
            session_guard.verdict('X11Display', ':0', xvfb=[':99', ':100']))


class BusVerdictTests(unittest.TestCase):
    """What counts as somebody's session bus, decided without one."""

    def test_the_session_bus_of_a_running_desktop_is_refused(self):
        reason = session_guard.bus_verdict(True, ('org.gnome.Shell',))
        self.assertIsNotNone(reason)
        self.assertIn('org.gnome.Shell', reason,
                      'the refusal has to name what answered')

    def test_the_keyring_alone_is_enough_to_refuse(self):
        # Not a cosmetic entry: the engine saves backup passwords through
        # the keyring, so a suite on this bus writes into a real one.
        self.assertIsNotNone(
            session_guard.bus_verdict(True, ('org.freedesktop.secrets',)))

    def test_a_private_bus_is_allowed(self):
        # dbus-run-session connects fine and owns none of those names. It
        # is a different bus, not the session, so it is not our business.
        self.assertIsNone(session_guard.bus_verdict(True, ()))

    def test_no_bus_at_all_is_allowed(self):
        # CI, and the invocation this guard recommends.
        self.assertIsNone(session_guard.bus_verdict(False, ()))

    def test_the_names_watched_are_desktop_names(self):
        # A list that drifted into something every bus owns would refuse
        # every run, including the correct one.
        self.assertTrue(session_guard.DESKTOP_NAMES)
        for name in session_guard.DESKTOP_NAMES:
            self.assertFalse(name.startswith('org.freedesktop.DBus'),
                             'every bus owns %s, including a private one'
                             % name)


class BusMeasurementTests(unittest.TestCase):
    """The half that cannot be faked, asked of a real bus."""

    def test_this_very_run_is_not_on_a_session_bus(self):
        # Fails when the suite is started without isolating the bus, which
        # is the whole point of the issue this comes from.
        connected, owned = session_guard.probe_bus()
        self.assertIsNone(
            session_guard.bus_verdict(connected, owned),
            'this suite is talking to a running desktop session bus')

    def test_an_unreachable_address_reads_as_no_bus(self):
        env = dict(os.environ,
                   DBUS_SESSION_BUS_ADDRESS='unix:path=/nonexistent/bus')
        self.assertEqual(session_guard.probe_bus(env), (False, ()))

    def test_asking_does_not_leave_this_process_on_the_bus(self):
        # The probe runs in a child on purpose. If it ran here, the guard
        # would be one more client on the bus it refuses to use, and on a
        # quota that is counted per connection that is not a detail.
        #
        # Written once as a comprehension over gi.repository modules looking
        # for 'Gio', which can only ever contain 'gi': a test that could not
        # fail. The module name is checked directly instead.
        session_guard.probe_bus()
        # assertTrue rather than assertNotIn: the latter prints the whole
        # of sys.modules on failure, which buries the one line that matters.
        self.assertTrue('gi.repository.Gio' not in sys.modules,
                        'the guard imported a bus client into the runner, '
                        'so asking the question joins the bus')


class ProcessTableTests(unittest.TestCase):
    """Which displays have a throwaway server behind them."""

    def _fake_proc(self, argv_by_pid):
        import tempfile
        root = tempfile.mkdtemp(prefix='rewind-proc-')
        for pid, argv in argv_by_pid.items():
            os.mkdir(os.path.join(root, pid))
            with open(os.path.join(root, pid, 'cmdline'), 'wb') as handle:
                handle.write(b'\0'.join(a.encode() for a in argv) + b'\0')
        return root

    def test_an_xvfb_is_recognised_by_its_arguments(self):
        proc = self._fake_proc({
            '101': ['/usr/bin/Xvfb', ':99', '-screen', '0', '1280x1024x24'],
            '102': ['/usr/bin/gnome-shell'],
        })
        self.assertEqual(session_guard.xvfb_displays(proc), {':99'})

    def test_a_real_x_server_is_not_an_xvfb(self):
        proc = self._fake_proc({
            '201': ['/usr/bin/Xwayland', ':0', '-rootless'],
            '202': ['/usr/lib/Xorg', ':0', '-seat', 'seat0'],
        })
        self.assertEqual(session_guard.xvfb_displays(proc), set())

    def test_a_kernel_thread_is_not_read_as_a_server(self):
        # Empty cmdlines and unreadable entries must not raise: this runs
        # before every suite, so a crash here is the whole suite gone.
        proc = self._fake_proc({'301': [''], 'not-a-pid': ['Xvfb', ':5']})
        self.assertEqual(session_guard.xvfb_displays(proc), set())

    def test_a_missing_proc_is_not_a_crash(self):
        self.assertEqual(session_guard.xvfb_displays('/nonexistent'), set())


class MeasurementTests(unittest.TestCase):
    """The half that cannot be faked: what GDK really answers here."""

    def test_the_probe_reports_the_display_this_runs_on(self):
        kind, name = session_guard.probe_display()
        self.assertTrue(kind, 'GDK reported no display at all for this run')
        self.assertTrue(name)

    def test_this_very_run_is_on_an_isolated_display(self):
        # Fails when the suite is started the wrong way, which is the
        # entire point: the condition lives where it cannot be skipped.
        kind, name = session_guard.probe_display()
        self.assertIsNone(
            session_guard.verdict(kind, name, session_guard.xvfb_displays()),
            'this suite is running on a real display')

    def test_an_x_server_that_does_not_exist_is_reported_as_nothing(self):
        env = dict(os.environ, DISPLAY=':81', GDK_BACKEND='x11')
        env.pop('WAYLAND_DISPLAY', None)
        self.assertEqual(session_guard.probe_display(env), ('', ''),
                         'a display that was never started should read as '
                         'absent, not as usable')


class WiringTests(unittest.TestCase):
    """A guard nobody calls is a module with tests and no effect."""

    def test_run_checks_calls_the_guard(self):
        text = (ROOT / 'tests' / 'run_checks.py').read_text(encoding='utf-8')
        self.assertIn('refuse_unless_isolated()', text,
                      'nothing calls the guard, so the suite would open '
                      'windows wherever it is started and every check in '
                      'this file would still pass')

    def test_ci_isolates_the_session_the_same_way(self):
        # Not pinned word for word (CI runs `python` through runuser), but
        # every part that does the isolating has to be there, or the advice
        # and the thing that actually runs drift apart. The runner has no
        # compositor and no session bus, so these cannot be checked by CI
        # failing; they are checked by reading what it says.
        workflow = (ROOT / '.github' / 'workflows' / 'tests.yml').read_text(
            encoding='utf-8')
        suite = [line for line in workflow.splitlines()
                 if 'run_checks.py' in line]
        self.assertTrue(suite, 'CI no longer runs the suite at all')
        block = workflow[workflow.index('Run the regression suite'):]
        self.assertIn('xvfb-run', block)
        self.assertIn('GDK_BACKEND=x11', block)
        self.assertIn('DBUS_SESSION_BUS_ADDRESS=', block)

    def test_the_guard_refuses_a_desktop_bus_on_a_safe_display(self):
        # The two checks are wired separately, so each needs its own gate:
        # with the display judged fine, deleting the bus check would leave
        # every other test in this file green and the suite back on the
        # session bus, which is what #338 did.
        import io
        out = io.StringIO()
        saved = {name: getattr(session_guard, name)
                 for name in ('probe_display', 'probe_bus', 'xvfb_displays')}
        self.addCleanup(lambda: [setattr(session_guard, name, value)
                                 for name, value in saved.items()])
        session_guard.probe_display = lambda *a, **k: ('X11Display', ':99')
        session_guard.probe_bus = lambda *a, **k: (True, ('org.gnome.Shell',))
        session_guard.xvfb_displays = lambda *a, **k: {':99'}
        allowed = session_guard.refuse_unless_isolated(
            out=out, exit_on_failure=False)
        self.assertFalse(allowed, 'the display was fine and the bus was a '
                                  'running desktop, and it ran anyway')
        self.assertIn('org.gnome.Shell', out.getvalue())

    def test_the_guard_runs_before_anything_opens_a_window(self):
        text = (ROOT / 'tests' / 'run_checks.py').read_text(encoding='utf-8')
        call = text.index('refuse_unless_isolated()\n')
        loop = text.index('for command in CHECKS:')
        self.assertLess(
            call, loop,
            'the guard is called after the suites have already run, which '
            'is the windows already on the screen')


class AdviceTests(unittest.TestCase):
    """The printed invocation has to be true, so it gets executed."""

    def test_the_refusal_names_the_invocation(self):
        import io
        # Forced to refuse, without touching the display this test runs on.
        guard_out = io.StringIO()
        original = session_guard.probe_display
        session_guard.probe_display = lambda *a, **k: ('GdkWaylandDisplay',
                                                       'wayland-0')
        try:
            allowed = session_guard.refuse_unless_isolated(
                out=guard_out, exit_on_failure=False)
        finally:
            session_guard.probe_display = original
        self.assertFalse(allowed)
        text = guard_out.getvalue()
        self.assertIn(session_guard.GOOD_INVOCATION, text)
        self.assertIn('wayland-0', text)

    def _run_the_advice(self, body):
        """Run the printed invocation over a script, from a desktop-like env.

        The environment handed to it is the one a developer actually has,
        not the one this test inherited: this process is already isolated,
        so inheriting it would let a recommendation that isolates nothing
        pass on borrowed isolation. Measured once with GDK_BACKEND, which
        is why the display half of this exists at all.
        """
        if not shutil_which('xvfb-run'):
            self.skipTest('xvfb-run is not installed here')
        words = session_guard.GOOD_INVOCATION.split()
        self.assertEqual(words[-2:], ['python3', 'tests/run_checks.py'],
                         'the advice changed shape; this test has to follow')
        # Written outside the checkout: tests/ is itself inspected by other
        # suites, and a file appearing there mid-run is their business.
        import tempfile
        handle = tempfile.NamedTemporaryFile(
            'w', suffix='.py', prefix='rewind-probe-', delete=False)
        handle.write('import sys\n'
                     'sys.path.insert(0, %r)\n'
                     'import session_guard\n'
                     '%s\n' % (str(ROOT / 'tests'), body))
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        env = {key: value for key, value in os.environ.items()
               if key not in ('GDK_BACKEND', 'DISPLAY')}
        bus = real_session_bus()
        if bus is None:
            self.skipTest('no desktop session bus here to be protected from')
        env['DBUS_SESSION_BUS_ADDRESS'] = bus
        result = subprocess.run(words[:-2] + [sys.executable, handle.name],
                                cwd=ROOT, capture_output=True, text=True,
                                env=env)
        self.assertEqual(result.returncode, 0, result.stderr[-400:])
        return result.stdout.strip().splitlines()[-1]

    def test_the_invocation_it_prints_really_isolates_a_display(self):
        reported = self._run_the_advice(
            'print(*session_guard.probe_display())').split()
        self.assertEqual(
            reported[0], 'X11Display',
            'the invocation this guard recommends did not reach an X '
            'display: %r' % reported)
        self.assertIsNone(
            session_guard.verdict(reported[0], reported[1],
                                  session_guard.xvfb_displays()),
            'the guard would refuse the very command it tells people to '
            'use: %r' % reported)

    def test_the_invocation_it_prints_really_isolates_the_bus(self):
        # Handed the real session bus and expected to shake it off. This is
        # the half #338 shipped without: its command isolated the display
        # and left the suite on the desktop's bus.
        reported = self._run_the_advice(
            'connected, owned = session_guard.probe_bus()\n'
            'print(connected, " ".join(owned))')
        connected = reported.split()[0] == 'True'
        owned = tuple(reported.split()[1:])
        self.assertIsNone(
            session_guard.bus_verdict(connected, owned),
            'the command this guard recommends stays on the session bus: '
            '%r' % reported)


def shutil_which(name):
    import shutil
    return shutil.which(name)


def real_session_bus():
    """Address of a desktop session bus on this machine, or ``None``.

    Found by its default path rather than by the variable, since the
    variable is exactly what the correct invocation overrides, and
    confirmed by asking: an address that connects but owns no desktop name
    is somebody's private bus and proves nothing here. CI has neither, so
    the tests that need one skip there and the pure half carries it.
    """
    runtime = os.environ.get('XDG_RUNTIME_DIR')
    if not runtime:
        return None
    path = os.path.join(runtime, 'bus')
    if not os.path.exists(path):
        return None
    address = 'unix:path=%s' % path
    connected, owned = session_guard.probe_bus(
        dict(os.environ, DBUS_SESSION_BUS_ADDRESS=address))
    return address if connected and owned else None


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SESSION_GUARD_TESTS_PASSED')
    else:
        raise SystemExit(1)
