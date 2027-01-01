#!/usr/bin/env python3
"""Render the README screenshots from a throwaway profile.

Nothing here touches the real profile: ``HOME``, ``XDG_CONFIG_HOME`` and
``XDG_DATA_HOME`` point at a temporary directory, three real snapshots are taken
with the installed engine and the window states are painted with
``Gtk.WidgetPaintable``. That skips ``org.gnome.Shell.Screenshot`` and needs no
compositor portal, which is what made the first captures impossible.

    ./packaging/screenshots.py --lang en --out capturas/en

Requires a running session (a display and GTK) and the Back In Time engine
installed. The output names are fixed: main-window, time-travel, search,
settings and encryption.
"""
import argparse
import os
import shutil
import sys
import tempfile
import time

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, GLib, Gtk, Gsk, Graphene  # noqa: E402

SIZE = (1160, 780)
SHEET_SIZE = (660, 760)
# The encryption dialog with the remote side on is the tallest thing here:
# four server fields, the port and two passwords.
DIALOG_SIZE = (560, 700)
# Shown in the settings capture instead of the temporary folder, which would
# leak a throwaway path. Only the label is affected: no snapshot is taken
# after this point.
DEMO_DESTINATION = '/media/backup/Back In Time'
# Typed into the encryption dialog so the shot shows a destination somebody
# could have, and painted before anything is applied: no host is contacted
# and no password is a real one.
DEMO_SSH = {'host': 'nas.casa', 'user': 'nacho',
            'path': '/srv/copias/portatil', 'key': '~/.ssh/id_ed25519'}
SHOT_NAMES = {
    'en': {'main': 'main-window', 'time': 'time-travel',
           'search': 'search', 'settings': 'settings',
           'encryption': 'encryption'},
    'es': {'main': 'ventana-principal', 'time': 'viaje-en-el-tiempo',
           'search': 'busqueda', 'settings': 'ajustes',
           'encryption': 'cifrado'},
}


def pump(seconds):
    """Iterate the main loop for a while so workers and layout settle."""
    context = GLib.MainContext.default()
    deadline = time.time() + seconds
    while time.time() < deadline:
        while context.iteration(False):
            pass
        time.sleep(0.02)


def wait_for(predicate, timeout=20.0):
    context = GLib.MainContext.default()
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        while context.iteration(False):
            pass
        time.sleep(0.02)
    return False


def node_of(widget, width, height):
    paintable = Gtk.WidgetPaintable.new(widget)
    snapshot = Gtk.Snapshot.new()
    paintable.snapshot(snapshot, width, height)
    return snapshot.to_node()


def wake_up(widget):
    """Hide and show the window so it produces frames again.

    A window that has stopped snapshotting does not start again on its
    own: to_node() keeps returning None, and neither pumping the loop
    nor queue_draw() changes that. Hiding and showing it does, and that
    is the whole reason this exists::

        visible      : False
        old render() : False
        new render() : True   (64426 bytes written)

    It also brings back layout, which matters because a view switched to
    while the window was in that state is never allocated: a search list
    was measured visible and mapped at 0x0 with a row in it.

    This is a retry rather than something done before every capture: on
    a healthy run the window paints on the first try, and hiding and
    showing it would only cost a second and a half a shot.
    """
    window = widget.get_root()
    if window is None or not isinstance(window, Gtk.Window):
        return
    window.set_visible(False)
    pump(0.4)
    window.set_visible(True)
    pump(1.2)


def render(widget, path, size, tries=4):
    width, height = size
    node = node_of(widget, width, height)
    for attempt in range(tries):
        if node is not None:
            break
        # Alternate: another pump is worth trying for a window that is
        # merely slow, and wake_up() for one that has stopped drawing.
        if attempt % 2:
            wake_up(widget)
        else:
            pump(0.5)
        node = node_of(widget, width, height)
    if node is None:
        print('nothing to paint in', path, file=sys.stderr)
        return False
    native = widget.get_native()
    renderer = native.get_renderer() if native is not None else None
    if renderer is None:
        renderer = Gsk.CairoRenderer.new()
    texture = renderer.render_texture(node, Graphene.Rect().init(0, 0, width,
                                                                height))
    texture.save_to_png(path)
    print('wrote', path)
    return True


FOLDER_NAMES = {
    'en': ('Documents', 'Pictures', 'Projects', 'invoices'),
    'es': ('Documentos', 'Imágenes', 'Proyectos', 'facturas'),
}


def seed_files(root, lang='en'):
    """A small tree with something to change and something to remove."""
    documents_name, pictures_name, projects_name, invoices_name = FOLDER_NAMES.get(
        lang, FOLDER_NAMES['en'])
    documents = os.path.join(root, documents_name)
    pictures = os.path.join(root, pictures_name)
    projects = os.path.join(root, projects_name)
    invoices = os.path.join(documents, invoices_name)
    for folder in (documents, pictures, projects, invoices):
        os.makedirs(folder, exist_ok=True)
    lines = ['Presupuesto del trimestre', '', 'Servidor: 1.200 EUR',
             'Soporte: 480 EUR', '']
    with open(os.path.join(documents, 'informe.odt'), 'w') as handle:
        handle.write('\n'.join(lines))
    with open(os.path.join(documents, 'notas.txt'), 'w') as handle:
        handle.write('Llamar al gestor el martes\n')
    with open(os.path.join(invoices, '2026-01.pdf'), 'w') as handle:
        handle.write('%PDF-1.4 factura de enero\n')
    with open(os.path.join(pictures, 'obra.jpg'), 'w') as handle:
        handle.write('foto\n')
    return documents, invoices


def touch_round(document, invoices, round_number):
    if round_number == 1:
        with open(document, 'a') as handle:
            handle.write('Revisión del cliente: 1.450 EUR\n')
        with open(os.path.join(invoices, '2026-02.pdf'), 'w') as handle:
            handle.write('%PDF-1.4 factura de febrero\n')
    else:
        os.unlink(os.path.join(os.path.dirname(document), 'notas.txt'))
        with open(document, 'a') as handle:
            handle.write('Cierre: pendiente de firma\n')


def current_lang():
    from bitgnome import i18n
    return i18n.languages()[0]


def home_root(path):
    return os.path.dirname(path)


def configure(backend, documents, backend_module):
    cfg = backend.cfg
    destination = os.path.join(os.environ['HOME'], 'Respaldos')
    os.makedirs(destination, exist_ok=True)
    cfg.setSnapshotsMode('local')
    backend.set_destination_path(destination)
    _documents, pictures, projects, _invoices = FOLDER_NAMES.get(
        current_lang(), FOLDER_NAMES['en'])
    root = home_root(documents)
    cfg.setInclude([(documents, 0),
                    (os.path.join(root, pictures), 0),
                    (os.path.join(root, projects), 0)])
    cfg.setExclude([])
    cfg.setScheduleMode(backend_module.bitbase.ScheduleMode['DISABLED'])
    cfg.setRemoveOldSnapshots(True, 2,
                              backend_module.bitbase.TimeUnit['WEEK'])
    cfg.save()
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lang', default='en')
    parser.add_argument('--out', default='capturas/en')
    parser.add_argument('--keep', action='store_true',
                        help='do not delete the temporary profile')
    args = parser.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, root)

    home = tempfile.mkdtemp(prefix='bitgnome-shots-')
    os.environ['HOME'] = home
    os.environ['XDG_CONFIG_HOME'] = os.path.join(home, '.config')
    os.environ['XDG_DATA_HOME'] = os.path.join(home, '.local', 'share')
    # The window shows the application icon, which a checkout has not installed.
    from bitgnome import APP_ID
    theme = os.path.join(home, '.local/share/icons/hicolor/scalable/apps')
    os.makedirs(theme)
    shutil.copy(os.path.join(root, 'icons', APP_ID + '.svg'), theme)
    os.environ['BACKINTIME_GNOME_LANG'] = args.lang
    os.environ['LANGUAGE'] = args.lang

    documents, invoices = seed_files(home, args.lang)

    from bitgnome import backend as backend_module
    from bitgnome.backend import Backend
    from bitgnome.encryption import EncryptionSetupDialog
    from bitgnome.window import MainWindow

    backend = Backend()
    if backend.error:
        print('engine error:', backend.error, file=sys.stderr)
        return 1
    configure(backend, documents, backend_module)

    for round_number in range(3):
        if round_number:
            touch_round(os.path.join(documents, 'informe.odt'), invoices,
                        round_number)
        error = backend.take_snapshot()
        if error:
            print('snapshot error:', error, file=sys.stderr)
            return 1
    print('snapshots:', len(backend.list_snapshots()))

    app = Adw.Application(application_id='com.github.bitteam.'
                                         'BackInTimeGNOME.Shots')
    app.backend = backend
    # The captures must not depend on whether the desktop is in dark mode.
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
    app.register(None)
    window = MainWindow(app)
    window.set_default_size(*SIZE)
    window.present()
    if not wait_for(lambda: bool(window.chrono)):
        print('the window never loaded the snapshots', file=sys.stderr)
        return 1
    pump(1.5)

    out = args.out if os.path.isabs(args.out) else os.path.join(root, args.out)
    os.makedirs(out, exist_ok=True)
    names = SHOT_NAMES.get(args.lang, SHOT_NAMES['en'])

    window.index = None
    window._apply_mode()
    pump(1.0)
    render(window, os.path.join(out, names['main'] + '.png'), SIZE)

    window.set_snapshot(1)
    window.rel = ''
    window.render_files()
    pump(0.8)
    target = os.path.basename(documents)
    for entry in window._root_entries():
        if entry['name'] == target:
            window._activate(entry)
            break
    pump(1.5)
    render(window, os.path.join(out, names['time'] + '.png'), SIZE)

    window.search.set_text('informe')
    pump(2.0)
    render(window, os.path.join(out, names['search'] + '.png'), SIZE)

    window.search.set_text('')
    window.backend.set_destination_path(DEMO_DESTINATION)
    window.open_settings()
    sheet = getattr(window, '_settings_sheet', None)
    if sheet is None:
        print('the settings sheet did not open', file=sys.stderr)
        return 1
    sheet.set_default_size(*SHEET_SIZE)
    pump(2.0)
    render(sheet, os.path.join(out, names['settings'] + '.png'), SHEET_SIZE)

    sheet.close()
    pump(0.5)

    # The guided encrypted setup, remote side on. It is the one thing here
    # the Qt frontend cannot do, and until now no capture showed it (#219).
    dialog = EncryptionSetupDialog(window, remote=True)
    dialog.set_default_size(*DIALOG_SIZE)
    dialog.present()
    if not wait_for(dialog.get_mapped):
        print('the encryption dialog never came up', file=sys.stderr)
        return 1
    if not dialog.remote_supported:
        print('this engine has no ssh_gocryptfs, so the remote side of the '
              'dialog is not even shown', file=sys.stderr)
        return 1
    dialog.remote.set_active(True)
    for key, value in DEMO_SSH.items():
        dialog.ssh_entries[key].set_text(value)
    dialog.ssh_port.set_value(22)
    dialog.password_entry.set_text('contraseña de ejemplo')
    dialog.password_confirm.set_text('contraseña de ejemplo')
    # Long enough for the window to finish fading in: painted earlier, the
    # title and the explanations came out almost transparent.
    pump(3.0)
    if not render(dialog, os.path.join(out, names['encryption'] + '.png'),
                  DIALOG_SIZE):
        return 1
    dialog.close()
    pump(0.5)

    window._close_now()
    pump(0.5)
    if not args.keep:
        shutil.rmtree(home, ignore_errors=True)
    else:
        print('profile kept in', home)
    return 0


if __name__ == '__main__':
    sys.exit(main())
