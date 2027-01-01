"""The guard that keeps the suite off the developer's session (#336, #339).

Two things are guarded - the display and the session bus - and three
kinds of test cover each.

The decision is pure, so Wayland and Xwayland can be checked on a machine
that has neither, which is what CI is. The measurement is not pure and
cannot be faked: it asks GDK what display it would really open, so it also
answers for the machine this is running on right now.

The advice is tested by running it. A refusal that prints a command which
no longer isolates anything would be worse than no refusal, because it
reads as authoritative - this file executes the printed invocation and
checks the result is an Xvfb and not somebody's desktop, and that no
desktop owns a name on the bus it ends up with.

The bus half earns its own tests rather than riding on the display's. The
two runs that ended the session had a perfectly isolated display: that is
the whole of #339, and `test_a_display_that_is_fine_does_not_hide_a_bus_
that_is_not` is that run written down.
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


class ProcessTableTests(unittest.TestCase):
    """Which displays have a throwaway server behind them."""

    def _fake_proc(self, argv_by_pid):
        import tempfile
        root = tempfile.mkdtemp(prefix='bitgnome-proc-')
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


class BusVerdictTests(unittest.TestCase):
    """The bus half, decided apart from the probing (#339).

    This is the half that ended the session twice. `xvfb-run` isolates
    the X display and not the bus, so a run can have a perfectly
    isolated display and still mount, unmount and notify against the
    desktop you are logged into until dbus-broker's per-UID quota runs
    out.
    """

    def test_a_desktop_on_the_bus_is_refused(self):
        reason = session_guard.bus_verdict(('org.gnome.Shell',))
        self.assertIsNotNone(reason)
        self.assertIn('org.gnome.Shell', reason,
                      'the refusal has to say which name it found, or it '
                      'cannot be checked by the person reading it')

    def test_a_bus_nobody_owns_is_allowed(self):
        self.assertIsNone(session_guard.bus_verdict(()))

    def test_every_desktop_in_the_list_is_refused(self):
        for name in session_guard.DESKTOP_NAMES:
            with self.subTest(name=name):
                self.assertIsNotNone(session_guard.bus_verdict((name,)))

    def test_the_keyring_is_watched(self):
        """Different damage from the quota, and the reason it is listed.

        The engine saves backup passwords through the keyring, so a suite
        that reaches this bus writes into a real one rather than merely
        spending somebody's connection allowance. Measured on this
        desktop: org.freedesktop.secrets answers alongside the shell.
        """
        self.assertIn('org.freedesktop.secrets', session_guard.DESKTOP_NAMES)
        self.assertIsNotNone(
            session_guard.bus_verdict(('org.freedesktop.secrets',)),
            'the keyring answering is enough on its own: nothing else has '
            'to be on the bus for the suite to write into it')

    def test_the_advice_does_not_recommend_dbus_run_session(self):
        """The obvious answer, and the wrong one here.

        On a fresh bus the engine blocks for a 25 s D-Bus activation
        while importing common/tools.py, so an engine-importing suite
        goes from 1.9 s to 50 s and fails on timeouts unrelated to what
        it asserts. Measured: `backintime --version` takes 25.4 s under
        dbus-run-session against 0.23 s on an unreachable address.
        Reported upstream as bit-team/backintime#2687.
        """
        self.assertNotIn('dbus-run-session', session_guard.GOOD_INVOCATION)
        self.assertIn('DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent/bus',
                      session_guard.GOOD_INVOCATION,
                      'the invocation stopped isolating the bus, and the '
                      'display half passing is exactly how this was missed')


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

    def test_this_very_run_is_not_on_a_live_desktop_bus(self):
        # The condition where it cannot be skipped, same as the display
        # above: started the wrong way, this fails.
        self.assertIsNone(
            session_guard.bus_verdict(session_guard.probe_bus()),
            'this suite is running against the session bus of a desktop '
            'somebody is using')

    def test_an_unreachable_address_reads_as_no_bus(self):
        env = dict(os.environ,
                   DBUS_SESSION_BUS_ADDRESS='unix:path=/nonexistent/bus')
        self.assertEqual(session_guard.probe_bus(env), (),
                         'an address that connects to nothing was read as a '
                         'live desktop, so the advice would refuse itself')

    def test_the_real_session_bus_is_recognised_when_there_is_one(self):
        """The measurement the whole guard rests on.

        Proves the probe finds a live desktop rather than merely
        returning empty everywhere, which an unconditionally broken
        probe would also do while passing every other test in this file.
        Handed the real address explicitly, because the suite's own
        environment says the bus is unreachable - which is the point.

        NameHasOwner activates nothing and mounts nothing, so asking the
        real bus costs it a round trip and no state.
        """
        runtime = os.environ.get('XDG_RUNTIME_DIR')
        path = os.path.join(runtime, 'bus') if runtime else None
        if not path or not os.path.exists(path):
            self.skipTest('no session bus on this machine, as on CI')
        env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS='unix:path=%s' % path)
        owned = session_guard.probe_bus(env)
        if not owned:
            self.skipTest('a session bus exists but no desktop owns a name '
                          'on it')
        self.assertIsNotNone(session_guard.bus_verdict(owned))

    def test_a_private_bus_is_not_mistaken_for_a_desktop(self):
        """Reachable is not the same question as owned by a desktop.

        A guard that refused any reachable bus would refuse CI the day
        something reachable appears there, and would not distinguish a
        throwaway bus from the one you are logged into. Measured on a
        real dbus-run-session bus rather than argued about.
        """
        if not shutil_which('dbus-run-session'):
            self.skipTest('dbus-run-session is not installed here')
        script = ("import sys; sys.path.insert(0, %r); import session_guard;"
                  " print(session_guard.probe_bus())" % str(ROOT / 'tests'))
        result = subprocess.run(
            ['dbus-run-session', '--', sys.executable, '-c', script],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr[-400:])
        self.assertEqual(result.stdout.strip().splitlines()[-1], '()',
                         'a bus with no desktop on it was refused, so the '
                         'check is measuring reachability instead of '
                         'ownership')

    def test_a_bus_that_accepts_and_never_answers_does_not_hang(self):
        """The failure mode with no verdict at all.

        Gio.bus_get_sync blocks, and the 2000 ms on each NameHasOwner
        never gets a chance to apply, so a socket that accepts the
        connection and then says nothing stops the guard dead - measured
        at 90 s and still going before the timeout existed. Since this
        runs before every suite, that is the whole run hanging with
        nothing printed to say why, which is worse than either answer.

        Run in a child with an outer limit on purpose: without it, the
        defect this covers would hang the suite instead of failing it, and
        a gate that hangs is not a gate.
        """
        import socket
        import tempfile
        directory = tempfile.mkdtemp(prefix='bitgnome-deaf-bus-')
        path = os.path.join(directory, 'bus')
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        # Bound and listening, never accepted: the client connects into
        # the backlog, sends its greeting and waits for a reply forever.
        listener.bind(path)
        listener.listen(1)
        self.addCleanup(shutil_rmtree, directory)
        self.addCleanup(listener.close)
        script = ('import sys, time\n'
                  'sys.path.insert(0, %r)\n'
                  'import session_guard\n'
                  'start = time.monotonic()\n'
                  'owned = session_guard.probe_bus(timeout=5)\n'
                  'print(owned, round(time.monotonic() - start, 1))\n'
                  % str(ROOT / 'tests'))
        env = dict(os.environ,
                   DBUS_SESSION_BUS_ADDRESS='unix:path=%s' % path)
        try:
            result = subprocess.run([sys.executable, '-c', script],
                                    capture_output=True, text=True,
                                    timeout=60, env=env)
        except subprocess.TimeoutExpired:
            self.fail('the probe never came back from a bus that accepts '
                      'and does not answer, so the guard hangs every suite '
                      'it is supposed to protect')
        self.assertEqual(result.returncode, 0, result.stderr[-400:])
        reported = result.stdout.strip().splitlines()[-1]
        self.assertTrue(reported.startswith('()'),
                        'a bus that never answered was read as a desktop: '
                        '%r' % reported)

    def test_asking_does_not_leave_this_process_on_the_bus(self):
        # The probe runs in a child precisely so the guard does not become
        # one more connection against the quota it exists to protect.
        # Nothing else in this file notices if that moves in-process.
        #
        # Checked by module name: written once as a comprehension over
        # gi.repository modules looking for 'Gio', it could only ever
        # contain 'gi', and so could never fail.
        session_guard.probe_bus()
        self.assertTrue('gi.repository.Gio' not in sys.modules,
                        'the guard imported a bus client into the runner, so '
                        'asking the question joins the bus it refuses')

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
        # the parts that do the isolating have to be there, or the advice
        # and the thing that actually runs drift apart.
        workflow = (ROOT / '.github' / 'workflows' / 'tests.yml').read_text(
            encoding='utf-8')
        suite = [line for line in workflow.splitlines()
                 if 'run_checks.py' in line]
        self.assertTrue(suite, 'CI no longer runs the suite at all')
        block = workflow[workflow.index('Run the regression suite'):]
        self.assertIn('xvfb-run', block)
        self.assertIn('GDK_BACKEND=x11', block)
        self.assertIn(
            'DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent/bus', block,
            'CI stopped isolating the bus. It has no desktop, so nothing '
            'there would fail - and the command people are told to use '
            'would no longer be the command anything runs')
        self.assertNotIn('dbus-run-session', block)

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

    def test_it_reports_the_display_and_the_bus_in_one_refusal(self):
        """Both at once, or the second one is a surprise.

        The shape that caused #339 is a developer who has isolated the
        display and not the bus - `xvfb-run -a env GDK_BACKEND=x11`,
        measured on this machine as display ':100' with org.gnome.Shell
        still owned. Reporting one reason at a time trains people to add
        clauses until the guard goes quiet, and the clause they are
        missing is the one that logs them out.
        """
        import io
        guard_out = io.StringIO()
        originals = session_guard.probe_display, session_guard.probe_bus
        session_guard.probe_display = lambda *a, **k: ('GdkWaylandDisplay',
                                                       'wayland-0')
        session_guard.probe_bus = lambda *a, **k: ('org.gnome.Shell',)
        try:
            allowed = session_guard.refuse_unless_isolated(
                out=guard_out, exit_on_failure=False)
        finally:
            session_guard.probe_display, session_guard.probe_bus = originals
        self.assertFalse(allowed)
        text = guard_out.getvalue()
        self.assertIn('wayland-0', text)
        self.assertIn('org.gnome.Shell', text,
                      'the bus went unmentioned, so the developer fixes the '
                      'display and runs straight into the half that ends '
                      'the session')

    def test_a_display_that_is_fine_does_not_hide_a_bus_that_is_not(self):
        """The exact situation #338 left open, as a test.

        An Xvfb at ':100' with the real bus still reachable: the display
        half has nothing to say, and the run must still be refused.
        """
        import io
        guard_out = io.StringIO()
        originals = (session_guard.probe_display, session_guard.probe_bus,
                     session_guard.xvfb_displays)
        session_guard.probe_display = lambda *a, **k: ('X11Display', ':100')
        session_guard.xvfb_displays = lambda *a, **k: {':100'}
        session_guard.probe_bus = lambda *a, **k: (
            'org.gnome.Shell', 'org.freedesktop.Notifications')
        try:
            allowed = session_guard.refuse_unless_isolated(
                out=guard_out, exit_on_failure=False)
        finally:
            (session_guard.probe_display, session_guard.probe_bus,
             session_guard.xvfb_displays) = originals
        self.assertFalse(
            allowed,
            'an isolated display with the real bus was allowed through, '
            'which is precisely the run that ended the session twice')
        self.assertIn('org.gnome.Shell', guard_out.getvalue())

    def test_the_invocation_it_prints_really_isolates_a_display(self):
        """The verdict is reached in the child, where the server is alive.

        The first version of this test probed in the child and judged in
        the parent, which is a race it lost on CI (#346): `xvfb-run` kills
        its `Xvfb` when the command finishes, so by the time
        `subprocess.run` returns there is nothing left to vouch for the
        display the child reported, and a correct invocation is judged a
        real X server.

        It passed anyway, and not for the reason first supposed. Measured
        here with a wait inserted between the two steps:

            wait=0.00s  child=:99   parent sees [':99']  -> allowed
            wait=0.05s  child=:100  parent sees []       -> refused
            wait=0.20s  child=:99   parent sees []       -> refused

        What the parent saw was the child's own `Xvfb`, signalled but not
        yet reaped, still carrying a readable /proc/<pid>/cmdline. The
        witness was the corpse, and 50 ms was enough to lose it. The CI
        runner reaps inside that window; this machine does not.

        So the judging moves to where `refuse_unless_isolated()` actually
        does it - inside the invocation - which is both faithful and
        race-free. The parent checks the answer instead of recomputing it.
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
            'w', suffix='.py', prefix='bitgnome-probe-', delete=False)
        handle.write('import json\n'
                     'import sys\n'
                     'sys.path.insert(0, %r)\n'
                     'import session_guard\n'
                     'kind, name = session_guard.probe_display()\n'
                     'servers = session_guard.xvfb_displays()\n'
                     'print("BITGNOME_VERDICT " + json.dumps({\n'
                     '    "kind": kind, "name": name,\n'
                     '    "servers": sorted(servers),\n'
                     '    "verdict": session_guard.verdict(kind, name,\n'
                     '                                     servers),\n'
                     '}))\n'
                     % str(ROOT / 'tests'))
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        command = words[:-2] + [sys.executable, handle.name]
        # Handed an environment like the one a developer runs in, so the
        # invocation has to do the isolating itself. Measured: inheriting
        # this process's own GDK_BACKEND made a recommendation without it
        # look like it worked, which is the test passing on borrowed
        # isolation. DISPLAY goes too; xvfb-run sets its own.
        env = {key: value for key, value in os.environ.items()
               if key not in ('GDK_BACKEND', 'DISPLAY')}
        result = subprocess.run(command, cwd=ROOT, capture_output=True,
                                text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr[-400:])
        reported = [line for line in result.stdout.splitlines()
                    if line.startswith('BITGNOME_VERDICT ')]
        self.assertTrue(
            reported,
            'the probe printed no verdict at all: %r' % result.stdout[-400:])
        import json
        answer = json.loads(reported[-1].split(' ', 1)[1])
        self.assertEqual(
            answer['kind'], 'X11Display',
            'the invocation this guard recommends did not reach an X '
            'display: %r' % answer)
        self.assertIsNone(
            answer['verdict'],
            'the guard would refuse the very command it tells people to '
            'use: %r' % answer)
        # The point of the move, asserted rather than assumed: the server
        # that cleared the display was running at the time it cleared it.
        self.assertIn(
            session_guard.screen_of(answer['name']), answer['servers'],
            'the display was allowed without a live Xvfb behind it, which '
            'is the hole this test was supposed to cover: %r' % answer)


    def test_the_invocation_it_prints_really_isolates_the_bus(self):
        """Executed, not read, exactly like the display half above.

        Measured here before this was written: with the bus clause
        dropped - `xvfb-run -a env GDK_BACKEND=x11` - the display is a
        clean ':100' and org.gnome.Shell and
        org.freedesktop.Notifications are both still owned. The display
        being right is what made that look isolated for days.
        """
        if not shutil_which('xvfb-run'):
            self.skipTest('xvfb-run is not installed here')
        words = session_guard.GOOD_INVOCATION.split()
        self.assertEqual(words[-2:], ['python3', 'tests/run_checks.py'],
                         'the advice changed shape; this test has to follow')
        import tempfile
        handle = tempfile.NamedTemporaryFile(
            'w', suffix='.py', prefix='bus-probe-', delete=False)
        handle.write('import sys\n'
                     'sys.path.insert(0, %r)\n'
                     'import session_guard\n'
                     'print(session_guard.probe_bus())\n'
                     % str(ROOT / 'tests'))
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        # The developer's own environment, so the invocation has to do the
        # isolating rather than inherit it from this run.
        env = {key: value for key, value in os.environ.items()
               if key not in ('GDK_BACKEND', 'DISPLAY',
                              'DBUS_SESSION_BUS_ADDRESS')}
        result = subprocess.run(words[:-2] + [sys.executable, handle.name],
                                cwd=ROOT, capture_output=True, text=True,
                                env=env)
        self.assertEqual(result.returncode, 0, result.stderr[-400:])
        self.assertEqual(
            result.stdout.strip().splitlines()[-1], '()',
            'the invocation this guard recommends still reaches a live '
            'desktop bus: %r' % result.stdout)


def shutil_which(name):
    import shutil
    return shutil.which(name)


def shutil_rmtree(path):
    import shutil
    shutil.rmtree(path, ignore_errors=True)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('SESSION_GUARD_TESTS_PASSED')
    else:
        raise SystemExit(1)
