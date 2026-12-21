"""Refuse to run the suite on the display the developer is looking at (#336).

These tests open real GTK windows, on purpose: several of them exist
because a dialog appeared with the wrong parent, or did not appear at all.
Run from a desktop session they open on the desktop - dozens of windows,
and twice the session went down with them.

The invocation that caused it looked careful and was not:

    DISPLAY=:81 python3 tests/run_checks.py

Measured afterwards, with GDK asked rather than the environment:

    plain                                    GdkWaylandDisplay  wayland-0
    DISPLAY=:81                              GdkWaylandDisplay  wayland-0
    DISPLAY and WAYLAND_DISPLAY both unset   GdkWaylandDisplay  wayland-0
    xvfb-run -a                              GdkWaylandDisplay  wayland-0
    env -u WAYLAND_DISPLAY xvfb-run -a       GdkWaylandDisplay  wayland-0
    GDK_BACKEND=x11, no Xvfb                 X11Display         :0
    xvfb-run -a env GDK_BACKEND=x11          X11Display         :99

Four things that look like isolation and are not. ``DISPLAY`` is read by
the X11 backend and by nothing else, so on Wayland it is inert. Unsetting
``WAYLAND_DISPLAY`` is inert too: GDK falls back to the default socket
name inside ``XDG_RUNTIME_DIR`` and finds the compositor anyway. Only
``GDK_BACKEND=x11`` decides the backend - and on its own it lands on the
session's Xwayland at ``:0``, which is still the real screen.

So the question cannot be asked of the environment. It is asked of GDK, in
a child process, because this one must not open the display it is about to
refuse, and because a GDK display cannot be opened twice to change its
mind.

Being X11 is not enough either, per the ``:0`` line above. What makes a
display safe is that it belongs to a throwaway server we started, so that
is what gets checked: an ``Xvfb`` serving that display number. Anything
else - a nested Xephyr, a real Xorg - is refused with the invocation that
works, rather than quietly drawing on someone's screen.
"""
import os
import subprocess
import sys

# Printed verbatim when the guard refuses, and executed by
# tests/test_display_guard.py so it cannot rot into advice that no longer
# isolates anything.
GOOD_INVOCATION = 'xvfb-run -a env GDK_BACKEND=x11 python3 tests/run_checks.py'

_PROBE = (
    'import gi\n'
    'gi.require_version("Gtk", "4.0")\n'
    'gi.require_version("Gdk", "4.0")\n'
    'from gi.repository import Gdk, Gtk\n'
    'Gtk.init_check()\n'
    'd = Gdk.Display.get_default()\n'
    'print("%s\\t%s" % (type(d).__name__, d.get_name()) if d else "\\t")\n'
)


def probe_display(env=None):
    """(class name, display name) of the display GTK would open.

    ``('', '')`` when there is none, which is what ``DISPLAY`` pointing at
    an X server that was never started produces: not an error, just
    nothing, and then every suite dies further in.
    """
    result = subprocess.run([sys.executable, '-c', _PROBE],
                            capture_output=True, text=True,
                            env=env if env is not None else os.environ)
    line = ''
    for candidate in result.stdout.splitlines():
        if '\t' in candidate:
            line = candidate
    kind, _tab, name = line.partition('\t')
    return kind.strip(), name.strip()


def screen_of(name):
    """``:99.0`` and ``:99`` are the same server; the screen is not ours."""
    return name.partition('.')[0]


def xvfb_displays(proc='/proc'):
    """Display names served by an ``Xvfb`` running right now.

    Read from the process table rather than from a variable, for the same
    reason as everything else here: the variable is what lied.
    """
    found = set()
    try:
        entries = os.listdir(proc)
    except OSError:
        return found
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(os.path.join(proc, entry, 'cmdline'), 'rb') as handle:
                argv = handle.read().split(b'\0')
        except OSError:
            continue
        if not argv or not argv[0]:
            continue
        if os.path.basename(argv[0].decode('utf-8', 'replace')) != 'Xvfb':
            continue
        for word in argv[1:]:
            text = word.decode('utf-8', 'replace')
            if text.startswith(':'):
                found.add(screen_of(text))
    return found


def verdict(kind, name, xvfb=()):
    """Why this display must not be used, or ``None`` when it is fine.

    Pure, so that the Wayland and Xwayland cases can be checked on a
    machine that has neither.
    """
    if not kind:
        return ('GTK has no display at all here, so every suite would die '
                'several frames in rather than report anything. This is '
                'what DISPLAY pointing at an X server that was never '
                'started looks like.')
    if 'Wayland' in kind:
        # Named as a compositor, and the X branch below deliberately does
        # not use that word: a Wayland display reaching the wrong branch
        # would otherwise be refused with a reason that is not true, and a
        # test asserting only "it refused" would never notice.
        return ('GTK would open the Wayland display %r - the compositor '
                'running your session. The suite opens real windows and '
                'they would land on your screen.' % name)
    if screen_of(name) not in set(xvfb):
        return ('GTK would open the X display %r, and no Xvfb is serving '
                'it, so it is a real X server: a session Xorg, or the '
                'Xwayland a desktop session starts for X clients. Either '
                'way, still your screen.' % name)
    return None


def refuse_unless_isolated(out=None, exit_on_failure=True):
    """Check the display, and stop the run when it is someone's desktop."""
    out = out if out is not None else sys.stderr
    kind, name = probe_display()
    reason = verdict(kind, name, xvfb_displays())
    if reason is None:
        return True
    print('\n'.join((
        '',
        'Refusing to run: this suite opens real windows.',
        '',
        reason,
        '',
        'Run it like this instead:',
        '',
        '    %s' % GOOD_INVOCATION,
        '',
        'Asking DISPLAY is not enough and never was: on Wayland it is read '
        'by nobody, and unsetting WAYLAND_DISPLAY does not help either '
        'because GDK finds the socket by its default name. See '
        'tests/display_guard.py for the measurements.',
        '',
    )), file=out)
    if exit_on_failure:
        raise SystemExit(1)
    return False
