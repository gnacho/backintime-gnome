"""Refuse to run the suite on the session the developer is using (#336, #339).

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

The session bus is the other half, and it is the half that actually ended
those two sessions (#339). Windows on the wrong screen are a nuisance;
what logged the user out was a run launched under ``xvfb-run`` alone,
which isolates the X display and not the bus. The process inherited
``DBUS_SESSION_BUS_ADDRESS`` from the real session, so
``test_mountpoint_lock.py`` mounted, unmounted and registered
notifications against the live bus until it exhausted the per-UID quota
``dbus-broker`` enforces however generous the global limits are.

That question is not asked of the environment either, for the same reason:
an address can be set and still be the real bus by another route. The bus
itself is asked who owns the names only a running desktop owns, with
``NameHasOwner``, which activates nothing and answers in 0.0 s. Measured:

    the session's own bus              org.gnome.Shell owned     refused
    dbus-run-session                   nothing owned             permitted
    unix:path=/nonexistent/bus         does not connect          permitted
    CI, with no bus at all             does not connect          permitted

``dbus-run-session`` is the obvious way to get the second line and it is
the wrong one here: on a fresh bus the engine blocks for a 25 s D-Bus
activation while importing ``common/tools.py``, so a suite that imports it
goes from 1.9 s to 50 s and fails on timeouts unrelated to what it asserts
(upstream bit-team/backintime#2687; ``backintime --version`` alone takes
25.4 s there against 0.23 s on an unreachable address). An address that
connects to nothing is both faster and stricter, since no route reaches
the real bus from it.
"""
import os
import subprocess
import sys

# Printed verbatim when the guard refuses, and executed by
# tests/test_session_guard.py - both halves of it - so it cannot rot into
# advice that no longer isolates anything.
GOOD_INVOCATION = ('xvfb-run -a env GDK_BACKEND=x11 '
                   'DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent/bus '
                   'python3 tests/run_checks.py')

# Names that only a running desktop owns. Not an exhaustive list of
# desktops and it does not need to be: one this misses is still caught by
# its display, since it has to be drawing somewhere.
DESKTOP_NAMES = (
    'org.gnome.Shell',
    'org.kde.KWin',
    'org.freedesktop.Notifications',
    # Not here for the quota, which is what the rest of this guards. The
    # engine saves backup passwords through the keyring, so a suite that
    # reaches this bus writes into somebody's real one.
    'org.freedesktop.secrets',
    # Cheap, and it answers on a session whose shell is neither of the two
    # above.
    'org.gnome.SessionManager',
)

_BUS_PROBE = (
    'import sys\n'
    'from gi.repository import Gio, GLib\n'
    'try:\n'
    '    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)\n'
    'except GLib.Error:\n'
    '    sys.exit(0)\n'
    'for name in %r:\n'
    '    try:\n'
    '        answer = bus.call_sync(\n'
    '            "org.freedesktop.DBus", "/org/freedesktop/DBus",\n'
    '            "org.freedesktop.DBus", "NameHasOwner",\n'
    '            GLib.Variant("(s)", (name,)), GLib.VariantType("(b)"),\n'
    '            Gio.DBusCallFlags.NONE, 2000, None)\n'
    '    except GLib.Error:\n'
    '        continue\n'
    '    if answer.unpack()[0]:\n'
    '        print(name)\n'
) % (DESKTOP_NAMES,)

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


def probe_bus(env=None, timeout=20):
    """Names of the given list a live desktop owns on the session bus.

    In a child process for the same reason the display is: this process
    must not open a connection to the bus it is about to refuse, and a
    connection to the session bus is cached for the life of the process
    once it exists. Empty when the bus is unreachable or absent, which is
    what the recommended invocation and CI both produce.

    The timeout is not decoration. ``Gio.bus_get_sync`` blocks, and the
    2000 ms on each ``NameHasOwner`` never gets the chance to apply, so a
    socket that accepts the connection and then says nothing hangs this
    forever - measured at 90 s and still going, against a listener that
    accepted and kept quiet. Being before every suite, that is the whole
    run hanging with nothing printed to explain it, which is worse than
    either verdict. A stale socket in XDG_RUNTIME_DIR after a crash, a
    half-dead dbus-daemon or a forwarded socket whose far end went away
    all look like this. Timing out reads as "no desktop answered": a bus
    that cannot answer in twenty seconds is not the session anyone is
    using, and the display check still has its own say.
    """
    try:
        result = subprocess.run([sys.executable, '-c', _BUS_PROBE],
                                capture_output=True, text=True,
                                timeout=timeout,
                                env=env if env is not None else os.environ)
    except subprocess.TimeoutExpired:
        return ()
    return tuple(line.strip() for line in result.stdout.splitlines()
                 if line.strip() in DESKTOP_NAMES)


def bus_verdict(owned=()):
    """Why this session bus must not be used, or ``None`` when it is fine.

    Pure, like ``verdict``, so the live-desktop case can be checked
    wherever the tests happen to run.
    """
    if not owned:
        return None
    return ('The session bus is a running desktop\'s: %s has an owner on '
            'it. The suites mount, unmount and notify, and against that '
            'bus they have exhausted its per-UID quota and ended the '
            'session twice - which is how this is worse than the windows, '
            'not better.' % owned[0])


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
    """Check display and bus, and stop the run when either is the user's.

    Both are reported together rather than one at a time: an invocation
    missing the bus clause fixes the first complaint and earns a second,
    and a guard that drip-feeds its reasons teaches people to add clauses
    until it shuts up.
    """
    out = out if out is not None else sys.stderr
    kind, name = probe_display()
    reasons = [reason for reason in (verdict(kind, name, xvfb_displays()),
                                     bus_verdict(probe_bus()))
               if reason is not None]
    if not reasons:
        return True
    print('\n'.join((
        '',
        'Refusing to run: this suite opens real windows and talks to the '
        'session bus.',
        '',
    ) + tuple('\n'.join((reason, '')) for reason in reasons) + (
        'Run it like this instead:',
        '',
        '    %s' % GOOD_INVOCATION,
        '',
        'Asking the environment is not enough and never was: on Wayland '
        'DISPLAY is read by nobody, unsetting WAYLAND_DISPLAY does not help '
        'either because GDK finds the socket by its default name, and an '
        'address is not proof of which bus is reachable. See '
        'tests/session_guard.py for the measurements, and note that '
        'dbus-run-session is deliberately not the advice here.',
        '',
    )), file=out)
    if exit_on_failure:
        raise SystemExit(1)
    return False
