"""Guided encrypted-profile setup shared by settings and the wizard."""
import json
import os
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk

from . import backend as _backend
from . import ui
from .backend import Worker
from bitgnome.i18n import _


PROBE_NAME = '.rewind-write-probe'
PROBE_NAMES = (PROBE_NAME, PROBE_NAME + '.probe')


def destination_is_empty_or_initialized(path):
    """Allow new directories, empty directories and existing Gocryptfs stores."""
    if not path:
        return False
    destination = Path(path)
    if not destination.exists():
        return True
    if not destination.is_dir():
        return False
    # Our own leftovers do not make a destination "not empty": a probe file
    # left behind by a failed write used to lock the folder for good.
    if not any(entry.name not in PROBE_NAMES
               for entry in destination.iterdir()):
        return True
    try:
        with (destination / 'gocryptfs.conf').open(encoding='utf-8') as conf:
            json.load(conf)
        return True
    except (OSError, ValueError):
        return False


DEVICE_GONE_MARKERS = (
    'no such device', 'input/output error', 'read-only file system',
    'transport endpoint is not connected', 'device not configured',
)


def device_problem_text(text):
    """Point at the disk when the error is the disk.

    A USB drive that drops off the bus makes gocryptfs fail with rc 24 and a
    raw ENODEV while fsyncing. Showing that to the user hides the only thing
    that matters: the destination is gone, not the password or the folder.
    """
    lowered = (text or '').lower()
    if 'permission denied' in lowered or 'permiso denegado' in lowered:
        return _('La carpeta de destino no admite escritura con tu usuario. '
                 'Elige otra carpeta o revisa los permisos.')
    if any(marker in lowered for marker in DEVICE_GONE_MARKERS):
        return _('El disco de destino se ha desconectado o ha pasado a solo '
                 'lectura durante la operación. Comprueba el cable y el '
                 'puerto, vuelve a conectarlo y revisa el estado del disco '
                 '(por ejemplo con `sudo smartctl -a` y un `fsck` de la '
                 'partición) antes de reintentar.')
    return text or _('Error desconocido del motor')


def write_probe(path):
    """Write, fsync, rename and delete a tiny file in the destination.

    Returns ``(ok, message)``. Doing this before ``gocryptfs -init`` fails
    early and in plain words when the disk is gone, instead of leaving a half
    initialized store behind.
    """
    destination = Path(path)
    probe = destination / PROBE_NAME
    renamed = destination / (PROBE_NAME + '.probe')
    try:
        destination.mkdir(parents=True, exist_ok=True)
        with probe.open('wb') as handle:
            handle.write(b'probe')
            handle.flush()
            os.fsync(handle.fileno())
        os.rename(probe, renamed)
        return True, ''
    except OSError as exc:
        return False, device_problem_text(f'{exc.strerror or exc}: {exc}')
    finally:
        # The probe exists for the disk dropping off the bus mid-fsync, which
        # is precisely when the file is left behind, so the cleanup cannot
        # live on the happy path.
        for leftover in (probe, renamed):
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                pass


class EncryptionSetupDialog(Adw.Window):

    def __init__(self, parent, on_done=None):
        super().__init__(transient_for=parent, modal=True,
                         title=_('Cifrar copia'), default_width=520,
                         default_height=480)
        self.backend = parent.backend
        self.on_done = on_done
        mode = self.backend.profile_mode()
        self.existing = 'gocryptfs' in mode or 'encfs' in mode
        # Start from the current destination so the user does not have to
        # browse to a /run/media/<uuid>/ path by hand. It is still validated:
        # an encrypted profile needs an empty or already initialised folder.
        self.destination = self.backend.destination_path() or ''
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        root.set_margin_top(22)
        root.set_margin_bottom(22)
        root.set_margin_start(22)
        root.set_margin_end(22)
        self.set_content(root)

        title = Gtk.Label(label=_('Protege tus copias con una contraseña'),
                          xalign=0)
        title.add_css_class('rw-wiz-title')
        title.set_wrap(True)
        root.append(title)

        self.destination_button = Gtk.Button(
            label=self.destination or _('Elegir destino…'))
        self.destination_button.add_css_class('rw-choice')
        self.destination_button.set_sensitive(not self.existing)
        self.destination_button.connect('clicked', self._choose_destination)
        destination_hint = (_('Destino cifrado actual') if self.existing
                            else _('Usa una carpeta nueva o vacía'))
        root.append(ui.row(_('Destino'), destination_hint,
                           self.destination_button))

        password_title = (_('Contraseña (vacía para conservar la actual)')
                          if self.existing else _('Contraseña'))
        root.append(Gtk.Label(label=password_title, xalign=0))
        self.password_entry = Gtk.PasswordEntry()
        ui.a11y(self.password_entry, _('Contraseña del cifrado'))
        root.append(self.password_entry)
        root.append(Gtk.Label(label=_('Confirmar contraseña'), xalign=0))
        self.password_confirm = Gtk.PasswordEntry()
        ui.a11y(self.password_confirm, _('Confirmar contraseña del cifrado'))
        root.append(self.password_confirm)

        warning = Gtk.Label(
            label=_('Guarda la contraseña en un lugar seguro: sin ella no '
                    'podrás restaurar tus copias.'), xalign=0, wrap=True)
        warning.add_css_class('rw-wiz-sub')
        root.append(warning)

        # This used to be decided for the user: the keyring whenever one was
        # available, and the pw-cache daemon always. That cache is not
        # process memory, it is a separate long lived process holding the
        # plaintext, so it has to be a choice.
        self.remember_check = Gtk.CheckButton(
            label=_('Recordar la contraseña en este equipo'))
        self.remember_check.set_active(True)
        root.append(self.remember_check)
        remember_note = Gtk.Label(
            label=_('Se guarda en el llavero y en el proceso de contraseñas '
                    'de Back In Time. Si lo desactivas tendrás que '
                    'escribirla en cada copia, y las copias programadas no '
                    'podrán ejecutarse solas.'),
            xalign=0, wrap=True)
        remember_note.add_css_class('rw-wiz-sub')
        root.append(remember_note)

        self.error_label = Gtk.Label(xalign=0, wrap=True)
        self.error_label.add_css_class('rw-wiz-sub')
        root.append(self.error_label)

        actions = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label=_('Cancelar'))
        cancel.add_css_class('rw-soft')
        cancel.connect('clicked', lambda *_: self.close())
        actions.append(cancel)
        apply = Gtk.Button(label=_('Activar cifrado'))
        apply.add_css_class('rw-primary')
        apply.connect('clicked', self._apply)
        actions.append(apply)
        root.append(actions)
        self.apply_button = apply
        self.cancel_button = cancel
        self._working = False

    def _choose_destination(self, _btn):
        def selected(path):
            self.destination = path
            self.destination_button.set_label(path)

        ui.choose_folder(self, _('Elegir destino cifrado'), selected)

    def _apply(self, _btn=None):
        destination = self.destination
        password = self.password_entry.get_text()
        if not destination_is_empty_or_initialized(destination):
            self.error_label.set_text(
                _('Elige una carpeta nueva o vacía, o un destino Gocryptfs '
                  'ya inicializado'))
            return
        if not password and not self.existing:
            self.error_label.set_text(
                _('Escribe una contraseña para el cifrado'))
            return
        if password != self.password_confirm.get_text():
            self.error_label.set_text(_('Las contraseñas no coinciden'))
            return
        if self._working:
            return
        # gocryptfs -init plus a FUSE mount, an fsync on the destination and
        # a password lookup that can fall through to getpass: measured at
        # 1.7 s in the wizard, which is why it runs in a worker there too.
        self._working = True
        self.apply_button.set_sensitive(False)
        self.error_label.set_text(_('Preparando el cifrado…'))
        # Read on this thread: _setup runs on a worker, and touching a widget
        # from there is not allowed. It also made the first call to the
        # backend arrive late enough to look like it never happened.
        remember = self.remember_check.get_active()
        Worker(lambda: self._setup(destination, password, remember),
               lambda result, error: self._apply_done(
                   destination, result, error))

    def _setup(self, destination, password, remember=True):
        self.backend.setup_local_gocryptfs(
            destination, password,
            save_in_keyring=remember and bool(getattr(
                _backend.tools, 'KEYRING_SUPPORTED', False)),
            use_ram_cache=remember)
        return True

    def _apply_done(self, destination, result, error):
        self._working = False
        self.apply_button.set_sensitive(True)
        if error or not result:
            self.error_label.set_text(
                str(error) if error else _('No se pudo preparar el cifrado'))
            return
        self.error_label.set_text('')
        if self.on_done is not None:
            self.on_done(destination)
        self.close()
