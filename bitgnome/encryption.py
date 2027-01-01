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


PROBE_NAME = '.backintime-gnome-write-probe'
# Up to 0.7.1 the probe had another name. One of those may still be sitting on
# a disk that dropped off mid-write, and must not make it look occupied.
OLD_PROBE_NAME = '.rewind-write-probe'
PROBE_NAMES = (PROBE_NAME, PROBE_NAME + '.probe',
               OLD_PROBE_NAME, OLD_PROBE_NAME + '.probe')


def destination_unreadable(path):
    """The error from listing ``path``, or None when it listed.

    A separate question from "is this destination suitable", because the
    answers lead to different places: a folder with holiday photos in it
    is the user's to fix by picking another one, and a folder nobody can
    read is not, so «Elige una carpeta nueva o vacía» would blame them
    for a folder that may well be empty (#438).

    Asked by listing it, like ``Backend._unreadable_destination``, and
    not by ``os.access()``, which answers from the permission bits and
    gets ACLs and root wrong. A path that is not there yet is not a
    problem: that is an ordinary new profile.
    """
    return _backend.Backend._unreadable_destination(path)


def destination_is_empty_or_initialized(path):
    """Allow new directories, empty directories and existing Gocryptfs stores.

    Never raises. ``exists()`` and ``is_dir()`` answer False instead of
    raising, so an unreadable directory used to walk past both and have
    ``iterdir()`` raise out of whatever called this - and two of the
    callers are button handlers, where the exception left the handler and
    the screen simply did not move (#438). An unsuitable destination and
    an unreadable one both answer False here; `destination_unreadable()`
    is what tells them apart.
    """
    if not path:
        return False
    destination = Path(path)
    if not destination.exists():
        return True
    if not destination.is_dir():
        return False
    # Our own leftovers do not make a destination "not empty": a probe file
    # left behind by a failed write used to lock the folder for good.
    try:
        entries = list(destination.iterdir())
    except OSError:
        return False
    if not any(entry.name not in PROBE_NAMES for entry in entries):
        return True
    try:
        with (destination / 'gocryptfs.conf').open(encoding='utf-8') as conf:
            json.load(conf)
        return True
    except (OSError, ValueError):
        return False


ENCRYPTED_FOLDER = 'backintime-encrypted'


def encrypted_folder_for(path):
    """Where an encrypted copy goes when the user picks ``path`` (#583).

    ``path`` itself when it can hold the store. The store takes a whole
    folder, so for one with files in it, like the top of a disk, the answer
    is a new folder inside. One with that name and something in it is left
    alone and the next number is used. Nothing is created here.
    """
    if (not path or destination_unreadable(path) is not None
            or destination_is_empty_or_initialized(path)
            or not os.path.isdir(path)):
        return path
    number = 1
    while True:
        name = ENCRYPTED_FOLDER + ('' if number == 1 else f'-{number}')
        candidate = os.path.join(path, name)
        try:
            if not os.listdir(candidate):
                return candidate
        except FileNotFoundError:
            if not os.path.islink(candidate):
                return candidate
        except OSError:
            pass
        number += 1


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
        for leftover in PROBE_NAMES:
            try:
                (destination / leftover).unlink(missing_ok=True)
            except OSError:
                pass


class EncryptionSetupDialog(Adw.Window):

    def __init__(self, parent, on_done=None, remote=None):
        # Resolved, not passed through: this is still a Gtk.Window and one
        # of its two callers is Preferences, which since #316 is an
        # Adw.Dialog and would be refused with a TypeError (#316).
        super().__init__(transient_for=ui.window_for(parent), modal=True,
                         title=_('Cifrar copia'), default_width=520,
                         default_height=480)
        # The one call every other window makes. Without it the stylesheet
        # keeps handing this dialog the light-desktop colours while
        # libadwaita paints it dark, which left Cancel at 2.95 of contrast
        # on a dark desktop.
        ui.apply_theme(self)
        # Cancel used to close the window while the setup carried on writing
        # the profile, so the button cancelled nothing. See
        # _on_close_request(): the work cannot be torn in half, so the
        # dialog says so instead of pretending.
        self._abandoned = False
        self.connect('close-request', self._on_close_request)
        self.backend = parent.backend
        self.on_done = on_done
        mode = self.backend.profile_mode()
        self.existing = 'gocryptfs' in mode or 'encfs' in mode
        # Which side the caller asked for, kept so _apply can refuse a side
        # the switch cannot even show. Without it, opening the dialog with
        # remote=True on a local encrypted profile fell through to the
        # local branch and reported a success for a side change that never
        # happened.
        self.side_problem = None if remote is None else (
            _backend.Backend.encryption_side_problem(
                mode, 'ssh_gocryptfs' if remote else 'local_gocryptfs'))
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

        # Where the encrypted store lives. Only offered when the loaded core
        # has the mode: 1.6.x has no ssh_gocryptfs, and an app that offers a
        # destination the core cannot write is worse than one that does not.
        self.remote_supported = (
            'ssh_gocryptfs' in _backend.core_modes(self.backend.cfg)
            and (not self.existing or 'ssh' in mode))
        self.remote = Gtk.Switch(valign=Gtk.Align.CENTER)
        # ``remote`` is what the caller asked for (the mode picked in the
        # list); without it the switch follows the profile, so choosing
        # "SSH encrypted" from the modes would open the dialog on the local
        # side and make the user flip it again.
        self.remote.set_active('ssh' in mode if remote is None
                               else bool(remote))
        if self.remote_supported:
            self.remote.connect('notify::active', self._kind_changed)
            ui.a11y(self.remote, _('Guardar en un servidor por SSH'))
            # An existing store cannot change sides: moving it would leave
            # the snapshots it already holds behind. The switch still shows
            # which side it is on, it just cannot be flipped.
            self.remote.set_sensitive(not self.existing)
            root.append(ui.row(
                _('Guardar en un servidor'),
                _('Las copias viajan cifradas y se guardan cifradas en el '
                  'servidor; se descifran solo en este equipo.'),
                self.remote))

        self.destination_button = Gtk.Button(
            label=self.destination or _('Elegir destino…'))
        self.destination_button.add_css_class('rw-choice')
        self.destination_button.set_sensitive(not self.existing)
        self.destination_button.connect('clicked', self._choose_destination)
        destination_hint = (_('Destino cifrado actual') if self.existing
                            else _('Usa una carpeta nueva o vacía'))
        self.destination_row = ui.row(_('Destino'), destination_hint,
                                      self.destination_button)
        root.append(self.destination_row)

        self.ssh_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                               spacing=8)
        self.ssh_entries = {}
        for key, label, placeholder in (
                ('host', _('Servidor'), _('ejemplo.com o 192.168.1.10')),
                ('user', _('Usuario'), _('usuario del servidor')),
                ('path', _('Carpeta remota'), '/home/usuario/copias'),
                ('key', _('Clave privada (opcional)'),
                 _('~/.ssh/id_ed25519'))):
            entry = Gtk.Entry(hexpand=True, placeholder_text=placeholder)
            ui.a11y(entry, label)
            self.ssh_entries[key] = entry
            self.ssh_box.append(ui.row(label, '', entry))
        self.ssh_port = Gtk.SpinButton.new_with_range(1, 65535, 1)
        self.ssh_port.set_value(22)
        ui.a11y(self.ssh_port, _('Puerto'))
        self.ssh_box.append(ui.row(_('Puerto'), '', self.ssh_port))
        # Prefill from the profile: an 'ssh' profile being encrypted keeps
        # the server it already backs up to.
        self.ssh_port_unreadable = False
        if 'ssh' in mode:
            # One try per read, and not one around all five. Shared, the
            # first failure truncated the rest in silence, and which
            # fields survived depended on the order they happened to be
            # written in: an unreadable port - the only one of these that
            # converts, so the only one that can fail - left host, user
            # and path filled in and dropped the private key, because the
            # line that reads it never ran (#422).
            for name, read in (
                    ('host', self.backend.cfg.sshHost),
                    ('user', self.backend.cfg.sshUser),
                    ('path', self.backend.cfg.sshSnapshotsPath)):
                try:
                    self.ssh_entries[name].set_text(read() or '')
                except Exception:         # noqa: BLE001
                    pass
            try:
                self.ssh_port.set_value(int(self.backend.cfg.sshPort() or 22))
            except Exception:             # noqa: BLE001
                # Said below rather than here: error_label does not exist
                # yet at this point in __init__, which is the mistake
                # #415 was about - the warning emitted before the place
                # to show it is built.
                self.ssh_port_unreadable = True
            try:
                # The core answers a PosixPath here, or None when there
                # is no key, so the old isinstance(..., str) was never
                # true and the field was always left empty (#210).
                stored_key = self.backend.cfg.sshPrivateKeyFile()
                if stored_key is not None:
                    self.ssh_entries['key'].set_text(str(stored_key))
            except Exception:             # noqa: BLE001
                pass
        root.append(self.ssh_box)
        self._kind_changed()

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
        if self.ssh_port_unreadable:
            # Here and not up where the read failed, because up there this
            # label does not exist yet (#415, #422). The 22 on screen is
            # the one the spin was built with, not the stored port.
            self.error_label.set_text(
                _('No se pudo leer el puerto guardado de este perfil: '
                  'comprueba el que se muestra antes de continuar'))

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

    def _on_close_request(self, *_args):
        """Stop Cancel from closing a setup that is already writing.

        The work behind Apply creates a Gocryptfs store on the destination,
        writes the password to the keyring and rewrites the profile's mode.
        None of that can be stopped half way, and the worker thread carried
        on after the window was gone, so pressing Cancel set up the
        encryption anyway with nothing left on screen to say so.

        Closing is still allowed, because an sshfs mount can take a while
        and trapping the user in a modal window would be worse. What is not
        allowed is doing it silently.
        """
        if not self._working or self._abandoned:
            return False
        dialog = ui.alert_class()(
            heading=_('El cifrado ya se está preparando'),
            body=_('Cerrar ahora no lo deshace: el almacén cifrado se está '
                   'creando y el perfil se va a quedar cifrado igualmente. '
                   'Si cierras, lo hará sin que veas el resultado.'))
        dialog.add_response('wait', _('Seguir esperando'))
        dialog.add_response('close', _('Cerrar igualmente'))
        dialog.set_response_appearance('close',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response('wait')

        def on_response(_dialog, response):
            if response != 'close':
                return
            self._abandoned = True
            self.close()

        dialog.connect('response', on_response)
        ui.present_dialog(dialog, self)
        return True

    def remote_wanted(self):
        return bool(self.remote_supported and self.remote.get_active())

    def _kind_changed(self, *_args):
        """Show the fields of the destination that is actually being set."""
        remote = self.remote_wanted()
        self.ssh_box.set_visible(remote)
        # The folder chooser browses this machine: on a remote destination
        # it would offer a path that means nothing on the server.
        self.destination_row.set_visible(not remote)

    def _choose_destination(self, _btn):
        def selected(path):
            self.destination = path
            self.destination_button.set_label(path)

        ui.choose_folder(self, _('Elegir destino cifrado'), selected)

    def ssh_values(self):
        """What is typed in the SSH fields, trimmed."""
        values = {key: entry.get_text().strip()
                  for key, entry in self.ssh_entries.items()}
        values['port'] = str(self.ssh_port.get_value_as_int())
        return values

    def _apply_remote(self):
        """Check the server, trust it if asked, then set the profile up."""
        values = self.ssh_values()
        password = self.password_entry.get_text()
        problem = self.backend.ssh_setup_problem(
            values['host'], values['port'], values['user'], values['path'])
        if problem:
            self.error_label.set_text(problem)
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
        # Everything above reads widgets and costs nothing. What follows
        # talks to the network, so it goes to a worker: ssh-keyscan is run
        # with -T 8 and a 20 s timeout, and measured at 8 s against a host
        # that does not route. On the main thread that froze the window,
        # and this very message never got painted.
        self._working = True
        self.apply_button.set_sensitive(False)
        self.error_label.set_text(_('Comprobando el servidor…'))
        remember = self.remember_check.get_active()
        Worker(lambda: self._probe_host(values),
               lambda result, error: self._host_checked(
                   values, password, remember, result, error))

    def _probe_host(self, values):
        """Ask what the server is and what the folder already holds.

        Runs on a worker, and answers a dict so a new question can be
        added without every caller unpacking one more element. The
        fingerprints are computed here too, because they come from the
        same keyscan output and the dialog needs them to ask.
        """
        probe = {'known': None, 'lines': None, 'prints': None,
                 'problem': None, 'cipher': None}
        probe['known'] = self.backend.ssh_host_is_known(values['host'],
                                                        values['port'])
        if probe['known'] is False:
            lines, problem = self.backend.ssh_host_keys(values['host'],
                                                        values['port'])
            if problem:
                probe['problem'] = problem
                return probe
            probe['lines'] = lines
            # Falls back to the raw known_hosts lines, as the probe in
            # backend.py and the one in prefs.py already did: without this
            # a key ssh-keygen cannot fingerprint left the trust dialog
            # asking about an empty space (#449). What gets written is
            # still probe['lines']; this is only what is shown.
            probe['prints'] = self.backend.ssh_key_fingerprints(lines) or lines
            return probe
        # The host can be talked to, so ask what is in the folder. The
        # setup asks again before writing anything, and this costs one
        # more connection, but it is the only way to say it to the user:
        # the setup runs on a worker, where no dialog can be opened.
        state, _problem = self.backend.remote_cipher_state(
            values['host'], values['port'], values['user'], values['path'],
            values['key'] or None)
        # A probe error is not reported here on purpose: the setup makes
        # the same call and turns it into its own message.
        probe['cipher'] = state
        return probe

    def _host_checked(self, values, password, remember, result, error):
        """Trust the host or start the setup, back on the GTK loop."""
        if error or result is None:
            self._working = False
            self.apply_button.set_sensitive(True)
            self.error_label.set_text(
                str(error) if error else _('No se pudo comprobar el servidor'))
            return
        known = result['known']
        problem = result['problem']
        if problem:
            self._working = False
            self.apply_button.set_sensitive(True)
            self.error_label.set_text(problem)
            return
        if known is False:
            lines, prints = result['lines'], result['prints']
            # An unknown host makes every later step fail with a message
            # about host keys, in the middle of a worker. Ask here, where
            # the fingerprint can be compared, and never accept it
            # silently. The flow now belongs to the user, so the button
            # goes live again and _apply_remote starts over once trusted.
            self._working = False
            self.apply_button.set_sensitive(True)

            def trusted():
                ok, message = self.backend.trust_ssh_host(
                    values['host'], values['port'], lines)
                if not ok:
                    self.error_label.set_text(message)
                    return
                self._apply_remote()

            self.error_label.set_text(_('Servidor desconocido'))
            ui.ask_host_key(self, values['host'], prints, trusted)
            return
        initialized = getattr(_backend, 'CIPHER_INITIALIZED', 'initialized')
        if result['cipher'] == initialized and \
                self.backend.profile_mode() != 'ssh_gocryptfs':
            # The folder already holds a store, so the setup will reuse it
            # and the password has to be *that* store's. Said before the
            # mount, because an unmatched password fails with a message
            # about the mount and never mentions the password.
            self._working = False
            self.apply_button.set_sensitive(True)
            self.error_label.set_text('')
            ui.confirm(
                self, _('La carpeta ya tiene un almacén cifrado'),
                _('«{path}» ya contiene un almacén Gocryptfs. Se usará el '
                  'que ya está, así que la contraseña tiene que ser la de '
                  'ese almacén, no una nueva.').format(path=values['path']),
                _('Usar ese almacén'),
                lambda: self._start_remote_setup(values, password, remember))
            return
        self._start_remote_setup(values, password, remember)

    def _start_remote_setup(self, values, password, remember):
        """Hand the profile over to the backend, on a worker."""
        self._working = True
        self.apply_button.set_sensitive(False)
        self.error_label.set_text(_('Preparando el cifrado…'))
        Worker(lambda: self._setup_remote(values, password, remember),
               lambda result, error: self._apply_done(
                   values['path'], result, error))

    def _setup_remote(self, values, password, remember=True):
        self.backend.setup_ssh_gocryptfs(
            values['host'], values['port'], values['user'], values['path'],
            # The field itself, empty included: the dialog prefills the
            # saved key, so an empty field is the user removing it. With
            # `or None` the setting survived and the profile kept a key
            # the user had just deleted (#202).
            password, key_file=values['key'],
            save_in_keyring=remember and bool(getattr(
                _backend.tools, 'KEYRING_SUPPORTED', False)),
            use_ram_cache=remember)
        return True

    def _apply(self, _btn=None):
        if self.side_problem:
            self.error_label.set_text(self.side_problem)
            return
        if self.remote_wanted():
            self._apply_remote()
            return
        destination = self.destination
        password = self.password_entry.get_text()
        unreadable = destination_unreadable(destination)
        if unreadable is not None:
            # Asked before the suitability check, which cannot tell this
            # apart: a folder nobody can read is not one the user should
            # be told to empty (#438).
            self.error_label.set_text(
                _('No se puede abrir la carpeta de destino: {error}')
                .format(error=unreadable.strerror or unreadable))
            return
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
