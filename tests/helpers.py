"""Shared helpers for isolated GTK tests using the real Back In Time backend."""
import os
import tempfile
import threading
import time

# The assertions below are written against the source language, so the suite
# pins it instead of depending on the locale the machine happens to use.
os.environ['BACKINTIME_GNOME_LANG'] = 'es'

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')
from gi.repository import Adw, GLib, Gtk

from bitgnome.backend import Backend


def pump_until(predicate, limit=5):
    """Run the GTK loop until ``predicate`` holds. True when it did.

    Work that used to freeze the window now goes through ``Worker``, so the
    result lands in a ``GLib.idle_add`` callback that only runs while the
    main loop is turning.
    """
    context = GLib.MainContext.default()
    deadline = time.monotonic() + limit
    while not predicate() and time.monotonic() < deadline:
        context.iteration(False)
        time.sleep(0.01)
    return predicate()


def pump(limit=5, rounds=400):
    """Run the GTK loop until the work has landed, not until the queue empties.

    Ten files used to carry a private copy of this, and the two that broke
    out of their loop on ``if not context.pending()`` exited on the first
    empty queue - which is not the same thing as the work being done. A
    ``Worker`` publishes its result with ``GLib.idle_add`` from a thread, so
    between the call returning and that thread reaching the queue there is a
    window where nothing is pending at all, and the test read the
    placeholder the view paints while it waits (#432).

    The race is won by the thread on a fast machine and lost in CI, which is
    why it sat there: fifteen consecutive runs of the affected file pass
    here, and delaying the reader by 10 ms makes it fail every time.

    So this waits for the two things that mean "nothing is in flight": no
    thread other than the main one is alive, and the queue it would publish
    into is empty. ``Worker`` calls ``idle_add`` before its thread ends, so
    a dead thread has already queued its callback, and a callback that
    starts more work is caught by the next turn of the loop.

    What it deliberately does *not* wait for is an empty queue.
    ``test_app_smoke`` already warned why: "a frame clock that keeps asking
    to draw would turn a failing assertion into a hung suite". A window that
    wants to redraw always has something pending, so the queue emptying is
    neither necessary nor sufficient. The threads are the work; the drawing
    is drained in bounded passes around them.

    Raises on expiry rather than returning, because a timeout reported as a
    timeout is a bug in the test and a timeout reported as "the window said
    the wrong thing" is a wild goose chase.
    """
    context = GLib.MainContext.default()

    def working():
        return threading.active_count() > 1

    def drain():
        for _ in range(rounds):
            if not context.pending():
                return
            context.iteration(False)

    deadline = time.monotonic() + limit
    while True:
        drain()
        if not working():
            drain()         # the callback the last thread queued on its way out
            if not working():
                return
        if time.monotonic() >= deadline:
            alive = [t.name for t in threading.enumerate()
                     if t is not threading.main_thread()]
            raise AssertionError(
                'work was still in flight after %gs: threads=%r'
                % (limit, alive))
        time.sleep(0.005)


class TestApp:
    def __init__(self):
        self.backend = Backend()

    @staticmethod
    def get_active_window():
        return None

    @staticmethod
    def activate_action(_name, _parameter):
        return None


def no_password_cache_daemon(test):
    """Keep the engine from starting ``backintime pw-cache start``.

    It is a real daemon that outlives the suite. The engine only starts one
    when the HOME has none, and every test has a new HOME, so 314 of them
    were found running after two days of suites.

    Only the daemon goes. Looking for a running one creates the engine's data
    folder, and there are tests that write in it.
    """
    from unittest import mock
    import mount
    manager = getattr(mount, 'MountManager', None)
    if hasattr(manager, '_ensure_password_cache'):
        def look_but_do_not_start(self):
            if self.cfg.passwordUseCache():
                mount.Password_Cache(self.cfg).status()

        patcher = mock.patch.object(
            manager, '_ensure_password_cache', look_but_do_not_start)
        patcher.start()
        test.addCleanup(patcher.stop)


def isolated_home(test):
    """Create a temporary HOME and restore it during test cleanup."""
    # A worker thread may still be writing into HOME when the test
    # ends: the cleanup must not turn that into a test failure.
    home = tempfile.TemporaryDirectory(
        prefix='bitgnome-encryption-home-', ignore_cleanup_errors=True)
    old_home = os.environ.get('HOME')
    old_config = os.environ.get('XDG_CONFIG_HOME')
    old_data = os.environ.get('XDG_DATA_HOME')
    os.environ['HOME'] = home.name
    os.environ['XDG_CONFIG_HOME'] = home.name + '/.config'
    os.environ['XDG_DATA_HOME'] = home.name + '/.local/share'
    from pathlib import Path
    import bitbase
    bitbase.XDG_DATA_HOME = Path(home.name, '.local/share')
    bitbase.XDG_CONFIG_HOME = Path(home.name, '.config')
    bitbase.BIT_DATA_HOME = bitbase.XDG_DATA_HOME / bitbase.BINARY_NAME_BASE
    bitbase.DEFAULT_CONFIG_FILE_PATH = (
        bitbase.XDG_CONFIG_HOME / bitbase.BINARY_NAME_BASE / 'config')
    bitbase.CRON_ENV_PATH = bitbase.XDG_DATA_HOME / 'cron_env.json'
    bitbase.context['--config'] = bitbase.DEFAULT_CONFIG_FILE_PATH
    bitbase.DEFAULT_CONFIG_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    test.addCleanup(lambda: os.environ.__setitem__('HOME', old_home or ''))
    test.addCleanup(lambda: os.environ.__setitem__(
        'XDG_CONFIG_HOME', old_config or ''))
    test.addCleanup(lambda: os.environ.__setitem__(
        'XDG_DATA_HOME', old_data or ''))
    test.addCleanup(home.cleanup)
    no_password_cache_daemon(test)
    Adw.init()
    return home


def first_child(widget):
    """Where this widget's children start.

    Normally ``get_first_child()``, except on an ``Adw.Dialog`` that has
    not been presented yet, where it is ``None`` and the content hangs off
    ``get_child()`` instead. Measured, with a page and a group added:

        Adw.PreferencesWindow.get_first_child()   AdwDialogHost
        Adw.PreferencesDialog.get_first_child()   None
        Adw.PreferencesDialog.get_child()         AdwToastOverlay
        ...and after present(), get_first_child()  AdwBreakpointBin

    Since #316 Preferences is an Adw.Dialog where libadwaita has one, and
    the suites that walk it for labels do not present it - they never
    presented the window either. Without this they walk nothing at all and
    pass every assertion phrased as "this text is absent".
    """
    child = widget.get_first_child()
    if child is None and hasattr(widget, 'get_child'):
        try:
            return widget.get_child()
        except TypeError:
            return None
    return child


def children(widget):
    """Every child a walk through ``widget`` has to visit.

    The sibling chain from ``first_child()``, plus a ``Gtk.Expander``'s own
    child when the chain does not already carry it. Measured, with a box
    holding an entry set as the expander's child:

        colapsado -> box.get_parent():      None
        colapsado -> exp.get_first_child(): Box   (the title)
        colapsado -> exp.get_child():       Box
        expandido -> box.get_parent():      Box

    A collapsed expander keeps its child out of the widget tree entirely,
    and answers the *title* from ``get_first_child()`` rather than None, so
    ``first_child()``'s fallback - which only fires when get_first_child()
    is None - never does. Every walk went straight past the contents: on
    the settings sheet, which holds the only five expanders in the app,
    34 texts were visible closed against 69 open.

    That is the failure mode ``first_child()`` was written for one widget
    earlier, and it is why this is shared rather than fixed per suite: a
    walk that reaches nothing passes every assertion phrased as "this text
    is absent" (#481).
    """
    found = []
    child = first_child(widget)
    while child is not None:
        found.append(child)
        child = child.get_next_sibling()
    if isinstance(widget, Gtk.Expander):
        inner = widget.get_child()
        # Only when it is out of the tree, which is exactly the case the
        # sibling chain cannot reach. An expanded expander does carry its
        # child, but *below* the title widget rather than beside it, so
        # asking whether it is in this list answers no in both states and
        # the contents get reported twice. Measured:
        #
        #     colapsado -> inner.get_parent(): None   cadena lo alcanza: no
        #     expandido -> inner.get_parent(): Box    cadena lo alcanza: si
        if inner is not None and inner.get_parent() is None:
            found.append(inner)
    return found


def find_widget_by_label(widget, label):
    """Find the first widget with an exact label or text."""
    for method in ('get_label', 'get_text'):
        try:
            if getattr(widget, method)() == label:
                return widget
        except (AttributeError, TypeError):
            pass
    for child in children(widget):
        found = find_widget_by_label(child, label)
        if found is not None:
            return found
    return None


def widget_texts(widget):
    """Return visible label/button text for assertions about user choices."""
    texts = []
    for method in ('get_label', 'get_text'):
        try:
            value = getattr(widget, method)()
        except (AttributeError, TypeError):
            continue
        # A Gtk.Label answers the same to both, and was counted twice (#488).
        if value and str(value) not in texts:
            texts.append(str(value))
    for child in children(widget):
        texts.extend(widget_texts(child))
    return texts
