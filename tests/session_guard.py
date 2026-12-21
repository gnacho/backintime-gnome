"""Refuse to run the suite on the session the developer is living in.

Two things leak out of this suite into a running desktop, and both have
cost a session: the display it draws on (#336) and the bus it talks to
(#339). They are checked the same way - by asking the thing itself, in a
child process, never by reading the variable that is supposed to describe
it, because reading the variable is what went wrong in the first place.

                        THE DISPLAY (#336)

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

                          THE BUS (#339)

Isolating the display does not isolate the bus, and the bus is the half
that ended the session. ``xvfb-run`` passes ``DBUS_SESSION_BUS_ADDRESS``
straight through, so with the display safely on an Xvfb the suite was
still mounting, unmounting and registering notifications against the
desktop's own bus until the per-UID quota was gone. ``dbus-broker``
enforces that quota per UID whatever the global limits are, so a machine
with free memory to spare does not help.

Measured through the invocation #338 recommended, which only fixed the
display:

    bus reachable in 0.0s -> {'org.gnome.Shell': True,
                              'org.freedesktop.Notifications': True,
                              'org.freedesktop.secrets': True}

The keyring line matters as much as the other two: this application saves
backup passwords through the engine, and a suite on the real bus is a
suite writing into somebody's actual keyring.

``NameHasOwner`` is the question asked, because it activates nothing and
starts nothing - a wrong choice here would have the guard waking services
on the bus it is trying to protect. A bus that connects but owns none of
those names is somebody's private bus, which is not the session and is
allowed.

What is *not* recommended for isolating it, measured rather than assumed:

    dbus-run-session -- backintime --version                 25.26 s
    DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent/bus      0.23 s

On a fresh bus the engine blocks on a D-Bus activation while importing
``common/tools.py``, 110 times slower, and two tests in
tests/test_unmount_notice.py fail on timeouts that have nothing to do with
what they asserted (upstream bit-team/backintime#2687). An address that
connects to nothing is both faster and stricter: a private bus is merely a
different bus, while an unreachable one means no route to the real one
exists at all. The full suite with it: 1087 tests, 103 groups, 0 failures,
3m07 against 3m05 with the real bus, so the stricter option costs nothing.
"""
import os
import subprocess
import sys

# Printed verbatim when the guard refuses, and executed by
# tests/test_session_guard.py so it cannot rot into advice that no longer
# isolates anything.
GOOD_INVOCATION = (
    'xvfb-run -a env GDK_BACKEND=x11 '
    'DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent/bus '
    'python3 tests/run_checks.py')

# Owned on a desktop session and on nothing else. The list does not need
# to be exhaustive: a desktop it misses is still caught by its display.
DESKTOP_NAMES = (
    'org.gnome.Shell',
    'org.kde.KWin',
    'org.freedesktop.Notifications',
    'org.freedesktop.secrets',
    'org.gnome.SessionManager',
)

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


_BUS_PROBE = (
    'import sys\n'
    'from gi.repository import Gio, GLib\n'
    'try:\n'
    '    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)\n'
    'except GLib.Error:\n'
    '    sys.exit(0)\n'
    'owned = []\n'
    'for name in %r:\n'
    '    try:\n'
    '        reply = bus.call_sync(\n'
    '            "org.freedesktop.DBus", "/org/freedesktop/DBus",\n'
    '            "org.freedesktop.DBus", "NameHasOwner",\n'
    '            GLib.Variant("(s)", (name,)), GLib.VariantType("(b)"),\n'
    '            Gio.DBusCallFlags.NONE, 2000, None)\n'
    '    except GLib.Error:\n'
    '        continue\n'
    '    if reply.unpack()[0]:\n'
    '        owned.append(name)\n'
    'print("CONNECTED\\t%%s" %% " ".join(owned))\n'
)


def probe_bus(env=None, timeout=20):
    """(connected, names owned) for the session bus reachable from here.

    A child again, and for the same two reasons: asking must not leave
    this process attached to the bus it is about to refuse, and a failure
    to connect must read as an answer rather than as an exception.
    """
    try:
        result = subprocess.run(
            [sys.executable, '-c', _BUS_PROBE % (DESKTOP_NAMES,)],
            capture_output=True, text=True, timeout=timeout,
            env=env if env is not None else os.environ)
    except subprocess.TimeoutExpired:
        # Something is listening but not answering. Not the session, and
        # not worth waiting for either.
        return False, ()
    for line in result.stdout.splitlines():
        if line.startswith('CONNECTED\t'):
            return True, tuple(line.partition('\t')[2].split())
    return False, ()


def bus_verdict(connected, owned=()):
    """Why this bus must not be used, or ``None`` when it is fine."""
    if not connected:
        return None
    if not owned:
        # dbus-run-session and friends: a different bus, not the session.
        return None
    return ('The suite is connected to the session bus of a running '
            'desktop: %s answered on it. It mounts, unmounts and registers '
            'notifications there, and it exhausted the per-UID quota twice, '
            'which is what actually ended the session. Isolating the '
            'display does not isolate this.' % ', '.join(owned))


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
    """Check display and bus; stop the run when either is someone's own.

    Both are reported together: fixing one and being refused again for the
    other, in a second run several seconds later, is how an invocation ends
    up half right - which is exactly what #338 shipped.
    """
    out = out if out is not None else sys.stderr
    kind, name = probe_display()
    reasons = [reason for reason in (verdict(kind, name, xvfb_displays()),
                                     bus_verdict(*probe_bus()))
               if reason is not None]
    if not reasons:
        return True
    print('\n'.join((
        '',
        'Refusing to run: this suite opens real windows and talks to a '
        'real bus.',
        '',
        '\n\n'.join(reasons),
        '',
        'Run it like this instead:',
        '',
        '    %s' % GOOD_INVOCATION,
        '',
        'Asking DISPLAY is not enough and never was: on Wayland it is read '
        'by nobody, and unsetting WAYLAND_DISPLAY does not help either, '
        'because GDK finds the socket by its default name. Nor is '
        'dbus-run-session the answer for the bus: it costs 25 s per engine '
        'import and fails two tests on timeouts. See tests/session_guard.py '
        'for the measurements.',
        '',
    )), file=out)
    if exit_on_failure:
        raise SystemExit(1)
    return False
