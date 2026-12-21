"""The guard that stops the suite drawing on the developer's screen (#336).

Two halves, and they are tested differently on purpose.

The decision is pure, so Wayland and Xwayland can be checked on a machine
that has neither, which is what CI is. The measurement is not pure and
cannot be faked: it asks GDK what display it would really open, so it also
answers for the machine this is running on right now.

The advice is tested by running it. A refusal that prints a command which
no longer isolates anything would be worse than no refusal, because it
reads as authoritative - this file executes the printed invocation and
checks the result is an Xvfb and not somebody's desktop.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

import display_guard  # noqa: E402


class VerdictTests(unittest.TestCase):
    """What counts as someone's screen, decided without one."""

    def test_a_wayland_display_is_refused(self):
        reason = display_guard.verdict('GdkWaylandDisplay', 'wayland-0')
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
        reason = display_guard.verdict('GdkWaylandDisplay', 'wayland-0',
                                       xvfb=[':99'])
        self.assertIsNotNone(reason)

    def test_no_display_at_all_is_refused(self):
        reason = display_guard.verdict('', '')
        self.assertIsNotNone(
            reason,
            'DISPLAY pointing at an X server nobody started gives None, and '
            'the suite dies several frames in instead of saying so')

    def test_a_real_x_server_is_refused(self):
        # GDK_BACKEND=x11 with no Xvfb lands on the session's Xwayland,
        # measured as ':0'. Being X11 is not being isolated.
        reason = display_guard.verdict('X11Display', ':0', xvfb=[':99'])
        self.assertIsNotNone(reason)
        self.assertIn(':0', reason)

    def test_an_xvfb_display_is_allowed(self):
        self.assertIsNone(
            display_guard.verdict('X11Display', ':99', xvfb=[':99']))

    def test_the_screen_number_does_not_change_the_server(self):
        # ':99.0' and ':99' are the same X server; refusing the first would
        # make the guard fail on a correct invocation.
        self.assertIsNone(
            display_guard.verdict('X11Display', ':99.0', xvfb=[':99']))

    def test_a_different_xvfb_does_not_vouch_for_this_display(self):
        self.assertIsNotNone(
            display_guard.verdict('X11Display', ':0', xvfb=[':99', ':100']))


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
        self.assertEqual(display_guard.xvfb_displays(proc), {':99'})

    def test_a_real_x_server_is_not_an_xvfb(self):
        proc = self._fake_proc({
            '201': ['/usr/bin/Xwayland', ':0', '-rootless'],
            '202': ['/usr/lib/Xorg', ':0', '-seat', 'seat0'],
        })
        self.assertEqual(display_guard.xvfb_displays(proc), set())

    def test_a_kernel_thread_is_not_read_as_a_server(self):
        # Empty cmdlines and unreadable entries must not raise: this runs
        # before every suite, so a crash here is the whole suite gone.
        proc = self._fake_proc({'301': [''], 'not-a-pid': ['Xvfb', ':5']})
        self.assertEqual(display_guard.xvfb_displays(proc), set())

    def test_a_missing_proc_is_not_a_crash(self):
        self.assertEqual(display_guard.xvfb_displays('/nonexistent'), set())


class MeasurementTests(unittest.TestCase):
    """The half that cannot be faked: what GDK really answers here."""

    def test_the_probe_reports_the_display_this_runs_on(self):
        kind, name = display_guard.probe_display()
        self.assertTrue(kind, 'GDK reported no display at all for this run')
        self.assertTrue(name)

    def test_this_very_run_is_on_an_isolated_display(self):
        # Fails when the suite is started the wrong way, which is the
        # entire point: the condition lives where it cannot be skipped.
        kind, name = display_guard.probe_display()
        self.assertIsNone(
            display_guard.verdict(kind, name, display_guard.xvfb_displays()),
            'this suite is running on a real display')

    def test_an_x_server_that_does_not_exist_is_reported_as_nothing(self):
        env = dict(os.environ, DISPLAY=':81', GDK_BACKEND='x11')
        env.pop('WAYLAND_DISPLAY', None)
        self.assertEqual(display_guard.probe_display(env), ('', ''),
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

    def test_ci_isolates_the_display_the_same_way(self):
        # Not pinned word for word (CI runs `python` through runuser), but
        # the two parts that do the isolating have to be there, or the
        # advice and the thing that actually runs drift apart.
        workflow = (ROOT / '.github' / 'workflows' / 'tests.yml').read_text(
            encoding='utf-8')
        suite = [line for line in workflow.splitlines()
                 if 'run_checks.py' in line]
        self.assertTrue(suite, 'CI no longer runs the suite at all')
        block = workflow[workflow.index('Run the regression suite'):]
        self.assertIn('xvfb-run', block)
        self.assertIn('GDK_BACKEND=x11', block)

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
        original = display_guard.probe_display
        display_guard.probe_display = lambda *a, **k: ('GdkWaylandDisplay',
                                                       'wayland-0')
        try:
            allowed = display_guard.refuse_unless_isolated(
                out=guard_out, exit_on_failure=False)
        finally:
            display_guard.probe_display = original
        self.assertFalse(allowed)
        text = guard_out.getvalue()
        self.assertIn(display_guard.GOOD_INVOCATION, text)
        self.assertIn('wayland-0', text)

    def test_the_invocation_it_prints_really_isolates_a_display(self):
        if not shutil_which('xvfb-run'):
            self.skipTest('xvfb-run is not installed here')
        words = display_guard.GOOD_INVOCATION.split()
        self.assertEqual(words[-2:], ['python3', 'tests/run_checks.py'],
                         'the advice changed shape; this test has to follow')
        # Written outside the checkout: tests/ is itself inspected by other
        # suites, and a file appearing there mid-run is their business.
        import tempfile
        handle = tempfile.NamedTemporaryFile(
            'w', suffix='.py', prefix='rewind-probe-', delete=False)
        handle.write('import sys\n'
                     'sys.path.insert(0, %r)\n'
                     'import display_guard\n'
                     'print(*display_guard.probe_display())\n'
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
        reported = result.stdout.strip().splitlines()[-1].split()
        self.assertEqual(
            reported[0], 'X11Display',
            'the invocation this guard recommends did not reach an X '
            'display: %r' % result.stdout)
        self.assertIsNone(
            display_guard.verdict(reported[0], reported[1],
                                  display_guard.xvfb_displays()),
            'the guard would refuse the very command it tells people to '
            'use: %r' % reported)


def shutil_which(name):
    import shutil
    return shutil.which(name)


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DISPLAY_GUARD_TESTS_PASSED')
    else:
        raise SystemExit(1)
