"""Preferences window: reads/writes the real Back In Time profile config.

Adw 1.2 baseline (PreferencesWindow, PreferencesPage/Group, ActionRow,
EntryRow, ComboRow, SpinRow). Every control writes through
``config.Config`` setters and calls ``cfg.save()`` - no mock state.
"""
import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import backend as _backend  # noqa: E402
from . import ui  # noqa: E402
from .i18n import _  # noqa: E402
from .settings_sheet import MODE_LABELS  # noqa: E402

def mode_lists(cfg=None):
    """A fresh (mode ids, labels) pair for one window.

    The config travels with the question: the modes a core implements live
    in ``cfg.SNAPSHOT_MODES``, an instance attribute, so asking without it
    falls back to coarser markers (see ``backend.core_modes``).

    These used to be module globals that _mode_index() appended to. The
    combo model is built from the labels once, while the appends happen
    later, so the model and the id list could end up with different lengths
    in the same session and _on_mode_changed() indexed the list with the
    row's selection. Per window, there is nothing to drift from.
    """
    return _backend.snapshot_modes(cfg)


# Resolved at import time on purpose: this is a base class, so there is no
# later moment at which it could be decided (#316).
_BASE = ui.preferences_base()


class PreferencesWindow(_BASE):
    """The profile manager.

    Named after the window it used to be. Since libadwaita 1.5 this is an
    Adw.Dialog where one is available, so it is no longer a Gtk.Window and
    takes its parent in present() - ui.present_dialog() handles both, and
    the name is left alone because twenty test files and every call site
    use it.
    """

    def __init__(self, app):
        super().__init__(title=_('Gestionar perfiles'),
                         **ui.size_kwargs(_BASE, 820, 640))
        self.app = app
        self.backend = app.backend
        self.cfg = app.backend.cfg
        # How many rows each group actually got: see _add_if_filled().
        self._group_rows = {}
        self._modes, self._mode_labels = mode_lists(self.cfg)
        from bitgnome import ui as _ui
        _ui.apply_theme(self)

        if self.cfg is None:
            page = Adw.PreferencesPage()
            group = Adw.PreferencesGroup()
            row = Adw.ActionRow(title=_('Núcleo de Back In Time no disponible'),
                                subtitle=self.backend.error or '')
            group.add(row)
            page.add(group)
            self.add(page)
            return

        self.add(self._general_page())
        self.add(self._include_page())
        self.add(self._exclude_page())
        self.add(self._autoremove_page())
        self.add(self._options_page())
        self.add(self._expert_page())

    def _row_text(self, row, getter):
        """What a row shows, falling back to the stored value."""
        row = getattr(self, row, None)
        if row is not None:
            try:
                return (row.get_text() or '').strip()
            except Exception:             # noqa: BLE001
                pass
        return (getter() or '').strip()

    def _check_ssh(self, _btn=None):
        """Probe the SSH destination from the values on screen.

        The docstring used to be a lie: it read the configuration. An
        Adw.EntryRow only writes on 'apply' (Enter, or the apply icon), so
        server, user and remote path just typed are on screen and nowhere
        else, and the test reported on a destination the user is not looking
        at: a green "all set" for the old server while the new one is
        wrong, or a failure for a host that was already corrected. The port
        is the exception, a SpinButton that saves on value-changed.
        """
        try:
            host = self._row_text('ssh_host_row', self.cfg.sshHost)
            user = self._row_text('ssh_user_row', self.cfg.sshUser)
            path = self._row_text('ssh_path_row', self.cfg.sshSnapshotsPath)
            spin = getattr(self, 'ssh_port_spin', None)
            port = (spin.get_value_as_int() if spin is not None
                    else self.cfg.sshPort() or 22)
        except Exception as exc:          # noqa: BLE001
            self._show_ssh_result(
                False, _('No se pudo leer la configuración: {error}').format(
                    error=exc))
            return
        self.ssh_check_btn.set_sensitive(False)
        self._show_ssh_result(True, _('Comprobando…'))

        def done(result, error):
            self.ssh_check_btn.set_sensitive(True)
            if error:
                self._show_ssh_result(
                    False, _('La comprobación falló: {error}').format(
                        error=error))
                return False
            ok, message = result
            self._show_ssh_result(ok, message,
                                  getattr(result, 'unknown_host', None))
            return False

        _backend.Worker(lambda: self.backend.check_ssh_destination(
            host, port, user, path), done)

    def _show_ssh_result(self, ok, message, unknown_host=None):
        self._pending_host_key = unknown_host
        button = getattr(self, 'ssh_trust_btn', None)
        if button is not None:
            button.set_visible(unknown_host is not None)
        if self.ssh_result is None:
            return
        self.ssh_result.set_visible(True)
        self.ssh_result.set_title(
            _('Todo listo') if ok
            else (_('Servidor desconocido') if unknown_host is not None
                  else _('Hay un problema')))
        self.ssh_result.set_subtitle(message)

    def _offer_host_key(self, _btn=None):
        """Show the fingerprint and write it only if the user says yes.

        The probe used to pass StrictHostKeyChecking=accept-new, so this
        decision was taken silently on the user's behalf, in favour of
        whoever answered the first connection.
        """
        pending = getattr(self, '_pending_host_key', None)
        if not pending:
            return
        prints = pending.get('fingerprints') or pending.get('lines') or []

        def trusted():
            ok, message = self.backend.trust_ssh_host(
                pending['host'], pending['port'], pending.get('lines'))
            self._show_ssh_result(ok, message)
            if ok:
                # The destination still has to be probed: a known key says
                # nothing about rsync or the remote path.
                self._check_ssh()

        return ui.ask_host_key(self, pending['host'], prints, trusted)

    def _save(self):
        try:
            if self.cfg.save() is False:
                if self.backend.config_conflict:
                    # Refused by us and not by the engine: the window
                    # explains it and offers the way out (#522).
                    return False
                # Silent failures left the screen showing a value the
                # config never got - and this was one of them, because
                # only an exception was watched for. The engines
                # distributions ship answer a failed write with a return
                # value: ConfigFile.save() catches the OSError, logs it and
                # returns False (#455). Asked as `is False` so an engine
                # that returns None is not called a refusal.
                return self._save_failed(
                    _('El motor no pudo escribir la configuración. El '
                      'cambio se ve en pantalla pero no se ha guardado.'))
            return True
        except Exception as exc:  # noqa: BLE001
            return self._save_failed(
                _('El cambio se ve en pantalla pero no se ha guardado: '
                  '{error}').format(error=exc))

    def _save_failed(self, body):
        """Say it on screen, and answer False so the caller knows too.

        One place for both ways the engine has of refusing, so the dialog
        cannot drift between them.
        """
        dialog = ui.alert_class()(
            heading=_('No se pudo guardar la configuración'), body=body)
        dialog.add_response('close', _('Cerrar'))
        dialog.set_default_response('close')
        ui.present_dialog(dialog, self)
        self._save_dialog = dialog
        return False

    # ------------------------------------------------------------- helpers
    def _switch_row(self, group, title, subtitle, get, set_, warn=False,
                    on_written=None, register=None):
        """A settings switch.

        ``warn`` marks the row when the caller already knows something is
        wrong with the option itself. ``on_written`` runs after a
        successful write and ``register`` receives this row's own
        resynchronise function, which is how the two cron priority rows
        stop contradicting each other on an engine that stores them as one
        flag (#516).
        """
        unreadable = False
        try:
            value = bool(get())
        except Exception:  # noqa: BLE001
            # Not a silent default. The core parses booleans with a dict
            # lookup - {'true': True, 'false': False}[value.lower()] - so
            # any other stored value raises KeyError, and this drew the
            # switch off: measured, a profile with the pre-restore backup
            # on was shown as having it off, said nothing, and one touch
            # of the switch wrote that off to disk (#420).
            value = False
            unreadable = True
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        if warn:
            row.add_css_class('warning')
        if unreadable:
            row.set_subtitle(_('No se pudo leer esta opción: lo que se '
                               'muestra aquí no es tu configuración'))
            row.add_css_class('warning')
        sw = Gtk.Switch(active=value, valign=Gtk.Align.CENTER)

        # What the config file has, so that putting the switch back after
        # a failed write is told apart from the user moving it. A flag
        # lowered right after set_active() does not work: measured, the
        # nested notify is not delivered inside the handler, so the flag
        # was already down when it arrived and the handler wrote again -
        # 26 entries and counting on one touch.
        applied = [value]

        # Not `_`: that is gettext, and the handler needs it now that it
        # has something to say. Shadowed, the only line that reports the
        # failed write raised TypeError on the GParamSpec instead.
        def on_toggle(b, _pspec):
            wanted = b.get_active()
            if wanted == applied[0]:
                return
            try:
                set_(wanted)
            except Exception as exc:  # noqa: BLE001
                # Swallowed whole until now, so a failed write left the
                # switch sitting in a position the config file never got -
                # the same lie as the one above, written by the app
                # itself rather than found on disk.
                self._profile_toast(
                    _('No se pudo cambiar esta opción: {error}')
                    .format(error=exc))
                b.set_active(applied[0])
                return
            applied[0] = wanted
            self._save()
            if unreadable:
                # The value on screen is the stored one now, so the
                # warning would be the stale claim this time.
                row.set_subtitle(subtitle or '')
                if not warn:
                    row.remove_css_class('warning')
            if on_written is not None:
                on_written()

        def resync():
            """Show what is stored now, without writing it back.

            ``applied`` is moved first on purpose: set_active() emits the
            notify this row listens to, and a handler that wrote again
            would send two rows that share one flag into a volley.
            """
            try:
                now = bool(get())
            except Exception:  # noqa: BLE001
                # The row that could not be read already says so, and
                # guessing here would move a switch nobody touched.
                return
            applied[0] = now
            sw.set_active(now)

        if register is not None:
            register(resync)
        sw.connect('notify::active', on_toggle)
        row.add_suffix(sw)
        row.set_activatable_widget(sw)
        group.add(row)
        return sw

    def _entry_row(self, group, title, get, set_, mono=True):
        """A settings field that keeps what is typed into it.

        An Adw.EntryRow only emits 'apply' on Enter, so for a long time
        everything typed into these four SSH fields and left unconfirmed
        stayed on screen and was never written. Measured on an isolated
        home, with 'viejo.example' stored and 'nuevo.example' typed:

            en pantalla:       'nuevo.example'
            en configuracion:  'viejo.example'
            tras cerrar:       'viejo.example'
            releido de disco:  'viejo.example'

        Worse than a plain loss, because _check_ssh() deliberately reads
        the values *off the screen*: the connection test reported a green
        result for the new server while the copy kept running against the
        old one (#491).

        Two changes, and they answer different halves of it. Writing on
        focus-out stops the loss and matches the settings sheet, which has
        done this since its own version of this bug
        (settings_sheet.py:680). The apply button makes the requirement
        visible for somebody who does press Enter at the end; the same
        file already turns it on for the custom schedule row, so the
        pattern was known here and simply was not applied.

        Measured before trusting 'leave': it fires when the focus moves to
        another row *and* when the window closes, so the typed text
        survives a close too. Safe here because on_apply cannot open a
        dialog - unlike the destination entry, which is handled on its own
        terms.
        """
        row = Adw.EntryRow(title=title)
        try:
            row.set_text(str(get() or ''))
        except Exception:  # noqa: BLE001
            pass

        def on_apply(r):
            try:
                set_(r.get_text())
                self._save()
            except Exception:  # noqa: BLE001
                pass

        row.connect('apply', on_apply)
        row.set_show_apply_button(True)
        focus = Gtk.EventControllerFocus()
        # r=row and fn=on_apply are bound here on purpose: the settings
        # sheet learnt that a bare lambda in a loop calls the last field's
        # closure (settings_sheet.py:682). There is no loop here, but the
        # closure is still what carries the right setter.
        focus.connect('leave', lambda _c, r=row, fn=on_apply: fn(r))
        row.add_controller(focus)
        group.add(row)
        return row

    # ------------------------------------------------------------- general
    # ------------------------------------------------------- profiles
    def _profiles_group(self):
        """Create, rename, switch and delete profiles.

        The window has been called "Gestionar perfiles" since the first
        version and managed exactly none: it showed the settings of
        whichever profile was active, and the only thing that could be done
        to a profile anywhere in the app was switching to one that already
        existed. A profile had to be created with the Qt interface or by
        hand in the config file.
        """
        group = Adw.PreferencesGroup(
            title=_('Perfiles'),
            description=_('Cada perfil guarda su propio destino, sus '
                          'carpetas y su horario.'))
        add = Gtk.Button(icon_name='list-add-symbolic',
                         valign=Gtk.Align.CENTER,
                         tooltip_text=_('Añadir un perfil'))
        add.add_css_class('flat')
        ui.a11y(add, _('Añadir un perfil'))
        add.connect('clicked', self._on_profile_add)
        group.set_header_suffix(add)
        self.profiles_group = group
        self._fill_profiles(group)
        return group

    def _mode_label(self, mode):
        """The label the mode combo uses, not the raw config value.

        MODE_LABELS is the schedule, which is a different list: looking a
        snapshot mode up in it returned the mode id unchanged, so the row
        read "local · /mnt/copias" instead of naming the mode.
        """
        try:
            return self._mode_labels[self._modes.index(mode)]
        except (ValueError, IndexError):
            # A mode that is no longer offered is still a mode a profile
            # can be in, and the row has to name it rather than print the
            # config value (#333).
            return _backend.snapshot_mode_label(mode)

    def _fill_profiles(self, group=None):
        """(Re)build one row per profile, in place."""
        group = group or getattr(self, 'profiles_group', None)
        if group is None:
            return
        for row in getattr(self, '_profile_rows', []):
            group.remove(row)
        self._profile_rows = []

        current = str(self.backend.current_profile())
        profiles = self.backend.profiles()
        for pid, name in profiles:
            mode, path = self.backend.profile_summary(pid)
            row = Adw.ActionRow(title=name,
                                subtitle=f'{self._mode_label(mode)} · {path}')
            if str(pid) == current:
                row.add_prefix(Gtk.Image(icon_name='object-select-symbolic'))
            else:
                use = Gtk.Button(label=_('Usar'), valign=Gtk.Align.CENTER)
                use.add_css_class('flat')
                use.connect('clicked', self._on_profile_use, pid)
                row.add_suffix(use)
            rename = Gtk.Button(icon_name='document-edit-symbolic',
                                valign=Gtk.Align.CENTER,
                                tooltip_text=_('Renombrar'))
            rename.add_css_class('flat')
            ui.a11y(rename, _('Renombrar {name}').format(name=name))
            rename.connect('clicked', self._on_profile_rename, pid, name)
            row.add_suffix(rename)

            delete = Gtk.Button(icon_name='user-trash-symbolic',
                                valign=Gtk.Align.CENTER,
                                tooltip_text=_('Borrar'))
            delete.add_css_class('flat')
            ui.a11y(delete, _('Borrar {name}').format(name=name))
            problem = self.backend.delete_profile_problem(pid)
            if problem:
                # Insensitive with the reason in the tooltip, rather than a
                # button that answers with an error when pressed.
                delete.set_sensitive(False)
                delete.set_tooltip_text(problem)
            delete.connect('clicked', self._on_profile_delete, pid, name)
            row.add_suffix(delete)

            group.add(row)
            self._profile_rows.append(row)
            # The tests find the buttons of a profile through its row.
            row.bit_pid = str(pid)
            row.bit_rename_btn = rename
            row.bit_delete_btn = delete

    def _profiles_changed(self, reload=False):
        """Refresh the list here and, if the active profile moved, the app."""
        self._fill_profiles()
        if not reload:
            return
        window = self.backend_window()
        if window is not None:
            window.profiles_changed()

    def backend_window(self):
        try:
            return self.app.main_window()
        except Exception:                 # noqa: BLE001
            return None

    def _profile_toast(self, text):
        self.add_toast(Adw.Toast(title=text))

    def _on_profile_add(self, *_args):
        def accept(name):
            try:
                pid = self.backend.create_profile(name)
            except ValueError as exc:
                return str(exc)
            except Exception as exc:      # noqa: BLE001
                return _('No se pudo crear el perfil: {error}').format(
                    error=exc)
            self._profiles_changed()
            self._profile_toast(
                _('Perfil «{name}» creado. Pulsa «Usar» para configurarlo.')
                .format(name=name.strip()))
            del pid
            return None

        ui.ask_name(self, _('Añadir un perfil'),
                    _('El perfil nuevo empieza sin destino ni carpetas: '
                      'actívalo con «Usar» y configúralo.'),
                    '', _('Crear'), accept)

    def _on_profile_rename(self, _btn, pid, name):
        def accept(new_name):
            try:
                self.backend.rename_profile(pid, new_name)
            except ValueError as exc:
                return str(exc)
            except Exception as exc:      # noqa: BLE001
                return _('No se pudo renombrar: {error}').format(error=exc)
            # The header of the main window shows the profile name.
            self._profiles_changed(
                reload=str(pid) == str(self.backend.current_profile()))
            return None

        ui.ask_name(self, _('Renombrar el perfil'),
                    _('Solo cambia el nombre: el destino y las copias se '
                      'quedan como están.'),
                    name, _('Renombrar'), accept)

    def _on_profile_use(self, _btn, pid):
        window = self.backend_window()
        if window is not None and window.busy_reason():
            self._profile_toast(window.busy_reason())
            return
        try:
            self.backend.set_current_profile(pid)
        except Exception as exc:          # noqa: BLE001
            self._profile_toast(
                _('No se pudo cambiar de perfil: {error}').format(error=exc))
            return
        if window is not None:
            window.profiles_changed()
        # Every other page of this window was built from the profile that
        # was active when it opened, so leaving it on screen would show one
        # profile's destination under another profile's name. It comes back
        # rebuilt on the profile that is now active.
        self.close()
        self.app.activate_action('advanced-preferences', None)

    def _on_profile_delete(self, _btn, pid, name):
        problem = self.backend.delete_profile_problem(pid)
        if problem:
            self._profile_toast(problem)
            return
        window = self.backend_window()
        if window is not None and window.busy_reason():
            self._profile_toast(window.busy_reason())
            return
        mode, path = self.backend.profile_summary(pid)
        del mode

        def do_delete():
            was_current = str(pid) == str(self.backend.current_profile())
            try:
                self.backend.delete_profile(pid)
            except Exception as exc:      # noqa: BLE001
                self._profile_toast(
                    _('No se pudo borrar el perfil: {error}').format(
                        error=exc))
                return
            self._profiles_changed(reload=was_current)
            self._profile_toast(
                _('Perfil «{name}» borrado. Sus copias siguen en el disco.')
                .format(name=name))
            if was_current:
                # The rest of the window still describes the profile that
                # no longer exists.
                self.close()
                self.app.activate_action('advanced-preferences', None)

        ui.confirm(
            self, _('¿Borrar el perfil «{name}»?').format(name=name),
            _('Se borra la configuración del perfil: destino, carpetas y '
              'horario. Las instantáneas que ya tomó NO se borran, se '
              'quedan en «{path}»; bórralas tú si no las quieres.\n\n'
              'El núcleo reutiliza los números de perfil, así que un perfil '
              'nuevo con el mismo destino puede acabar viendo estas copias '
              'como suyas.').format(path=path),
            _('Borrar el perfil'), do_delete)

    def _general_page(self):
        page = Adw.PreferencesPage(title=_('General'),
                                   icon_name='emblem-system-symbolic')
        page.add(self._profiles_group())

        mode_group = Adw.PreferencesGroup(title=_('Modo'))
        try:
            current_mode = self.cfg.snapshotsMode()
        except Exception:  # noqa: BLE001
            current_mode = 'local'
        mode_row = Adw.ComboRow(title=_('Modo de instantáneas'),
                                subtitle=_('Dónde se guardan las copias'))
        mode_row.set_model(Gtk.StringList.new(self._mode_labels))
        # Set before _mode_index(), which grows the row's model when the
        # profile carries a mode the core does not offer.
        self.mode_row = mode_row
        mode_row.set_selected(self._mode_index(current_mode))
        mode_row.connect('notify::selected', self._on_mode_changed)
        mode_group.add(mode_row)

        self.path_row = Adw.ActionRow(title=_('Guardar instantáneas en'))
        path_row = self.path_row
        self.path_entry = Gtk.Entry(hexpand=True, valign=Gtk.Align.CENTER)
        try:
            self.path_entry.set_text(self.cfg.snapshotsPath())
        except Exception:  # noqa: BLE001
            pass
        choose = Gtk.Button(label=_('Cambiar…'), valign=Gtk.Align.CENTER)
        choose.connect('clicked', self._choose_snapshot_path)
        path_entry = self.path_entry

        self.choose_button = choose

        def apply_path(_entry):
            if not self._destination_editable():
                self._refuse_destination_change()
                return
            text = path_entry.get_text().strip()
            if not text:
                # Silently dropping the text left the entry showing a value
                # the config never got.
                self._destination_problem(
                    _('Escribe una ruta o usa «Cambiar…»'))
                return
            self._set_destination(text)

        def apply_path_on_blur(_controller):
            """Save a destination typed and left without pressing Enter.

            Same loss as the SSH fields (#491): measured, the entry showed
            the new path, the config and the file on disk kept the old one,
            and closing the window changed nothing.

            Deliberately not apply_path(): that one answers with a dialog
            when the field is empty or the profile is encrypted, and
            'leave' fires on a window close and on giving focus to
            «Cambiar…», both measured, so wiring it straight in would pop
            windows nobody asked for - over a window on its way out, at
            that. An empty field is not an intention that can be saved, and
            an encrypted profile cannot change destination at all, so both
            just put the stored path back and say nothing. The complaint
            stays on Enter, which is a deliberate act.

            A real change still goes through _set_destination(), dialogs
            and all: typing a path and clicking elsewhere is the same
            request as typing it and pressing Enter.
            """
            text = path_entry.get_text().strip()
            if not text or not self._destination_editable():
                self._restore_destination_entry()
                return
            try:
                stored = str(self.cfg.snapshotsPath() or '')
            except Exception:  # noqa: BLE001
                # Nothing to compare against, so treat it as a change
                # rather than dropping the text (#422).
                stored = None
            if stored is not None and text == stored.strip():
                return
            self._set_destination(text)

        path_entry.connect('activate', apply_path)
        path_focus = Gtk.EventControllerFocus()
        path_focus.connect('leave', apply_path_on_blur)
        path_entry.add_controller(path_focus)
        path_row.add_suffix(self.path_entry)
        path_row.add_suffix(choose)
        mode_group.add(path_row)
        page.add(mode_group)

        # SSH
        self.ssh_group = Adw.PreferencesGroup(title='SSH')
        # Kept so the connection test can read what is on screen: see
        # _ssh_values_on_screen().
        self.ssh_host_row = self._entry_row(
            self.ssh_group, _('Servidor'),
            self.cfg.sshHost, self.cfg.setSshHost)
        port_row = Adw.ActionRow(title=_('Puerto'))
        port_spin = Gtk.SpinButton(adjustment=Gtk.Adjustment(
            value=22, lower=1, upper=65535, step_increment=1),
            valign=Gtk.Align.CENTER)
        ui.keep_number_when_emptied(port_spin)
        port_unreadable = False
        try:
            port_spin.set_value(int(self.cfg.sshPort()))
        except Exception:  # noqa: BLE001
            # 22 is the worst default available here: it is the commonest
            # port there is, so it cannot be told apart from a profile
            # that really uses it, and a port the core cannot parse is
            # already breaking the scheduled backups this screen was
            # meant to explain (#422).
            port_unreadable = True
            port_row.set_subtitle(_('No se pudo leer esta opción: lo que se '
                                    'muestra aquí no es tu configuración'))
            port_row.add_css_class('warning')

        def on_port(spin):
            nonlocal port_unreadable
            self.cfg.setSshPort(str(spin.get_value_as_int()))
            self._save()
            if port_unreadable:
                # Now it is the user's port, so the warning would be the
                # stale claim this time.
                port_row.set_subtitle('')
                port_row.remove_css_class('warning')
                port_unreadable = False

        port_spin.connect('value-changed', on_port)
        port_row.add_suffix(port_spin)
        self.ssh_port_spin = port_spin
        self.ssh_group.add(port_row)
        self.ssh_user_row = self._entry_row(
            self.ssh_group, _('Usuario'),
            self.cfg.sshUser, self.cfg.setSshUser)
        self.ssh_path_row = self._entry_row(
            self.ssh_group, _('Ruta remota'),
            self.cfg.sshSnapshotsPath, self.cfg.setSshSnapshotsPath)
        self._entry_row(self.ssh_group, _('Clave privada'),
                        self.cfg.sshPrivateKeyFile, self.cfg.setSshPrivateKeyFile)

        check_row = Adw.ActionRow(
            title=_('Probar la conexión'),
            subtitle=_('Comprueba ssh, la ruta remota y que allí haya rsync'))
        self.ssh_check_btn = Gtk.Button(label=_('Probar'))
        self.ssh_check_btn.add_css_class('rw-soft')
        self.ssh_check_btn.set_valign(Gtk.Align.CENTER)
        self.ssh_check_btn.connect('clicked', self._check_ssh)
        check_row.add_suffix(self.ssh_check_btn)
        self.ssh_group.add(check_row)
        self.ssh_result = Adw.ActionRow(title='', visible=False)
        self.ssh_result.set_activatable(False)
        # Only shown when the probe comes back saying the host is not in
        # known_hosts: the key is never written without this click.
        self.ssh_trust_btn = Gtk.Button(label=_('Confiar en el servidor…'))
        self.ssh_trust_btn.add_css_class('rw-soft')
        self.ssh_trust_btn.set_valign(Gtk.Align.CENTER)
        self.ssh_trust_btn.set_visible(False)
        self.ssh_trust_btn.connect('clicked', self._offer_host_key)
        self.ssh_result.add_suffix(self.ssh_trust_btn)
        self.ssh_group.add(self.ssh_result)
        page.add(self.ssh_group)
        self._update_ssh_visibility(current_mode)

        # Schedule
        sched_group = Adw.PreferencesGroup(title=_('Programación'))
        sched_base = _('Entrada de cron gestionada por Back In Time')
        sched_row = Adw.ComboRow(title=_('Programar instantáneas'),
                                 subtitle=sched_base)
        # Per value, not per row: repairing one of two settings that share
        # a row must not clear a warning that is also about the other
        # (#426). Declared here rather than in _build_schedule_details,
        # which runs after this row, because the mode is one of them.
        self._schedule_unreadable = {}
        self._schedule_marked = []
        #: Rows whose base note is a warning in its own right, rather than
        #: neutral text, so _mark_schedule() keeps the style when the
        #: settings themselves read fine (#503).
        self._schedule_warned = set()
        modes = self._schedule_modes()
        # Every mode named through the backend rather than read off itself.
        # 1.5.5 has a bitbase module with no ScheduleMode in it, so
        # _schedule_modes() falls back to the Config constants, which are
        # bare ints there: this row was a list of raw numbers on Debian, and
        # the current mode matched no entry so it opened on the first one,
        # NONE - touching it then turned a working schedule off (#303).
        names = [self.backend.schedule_mode_name(m) for m in modes]
        labels = [MODE_LABELS.get(name, name or str(mode))
                  for name, mode in zip(names, modes)]
        # Entry 0 is «Manual», so a mode that could not be read was drawn as
        # a profile with no automatic copies at all - the same silence the
        # repeat period had when it drew 1 (#426).
        #
        # It gets an entry of its own rather than falling back to that one,
        # because the fallback had a second half to it: the row showed
        # «Manual», and choosing «Manual» - the one thing on screen, and
        # what the warning is asking the user to do something about - is not
        # a change, so notify::selected is never emitted and nothing is
        # written. Measured: `elegir 0 estando ya en 0 emite -> []`. An
        # empty selection would say it better, and Adw.ComboRow does not
        # have one: `set_selected(Gtk.INVALID_LIST_POSITION)` is measured
        # going straight back to 0.
        unreadable = self.backend.schedule_unreadable()
        if unreadable:
            self._schedule_unreadable['mode'] = True
            names = [''] + names
            labels = [_('(no se pudo leer)')] + labels
            modes = [None] + modes
        sched_row.set_model(Gtk.StringList.new(labels))
        cur = self.backend.schedule_mode_name()
        # Before the handler is connected, and that order is what keeps
        # looking at this page from writing to the config: `on_sched`
        # writes on every change, so a row that picked its value with the
        # handler already listening would store whatever it fell back to.
        sched_row.set_selected(
            0 if unreadable else (names.index(cur) if cur in names else 0))
        self._schedule_marked.append((sched_row, ('mode',), sched_base))

        # What this row has written, for telling the user's choice from the
        # echo of our own rebuild. A flag lowered afterwards does not work:
        # the nested notify is not delivered inside the handler (#422).
        applied = [None]
        handler = []

        def on_sched(r, *_):
            index = r.get_selected()
            if not 0 <= index < len(modes):
                # Gtk.INVALID_LIST_POSITION while the model is rebuilt.
                return
            mode = modes[index]
            if mode is None or mode == applied[0]:
                return
            applied[0] = mode
            self.cfg.setScheduleMode(mode)
            self._save()
            self._repaired('mode')
            if modes[0] is None:
                # There is a real value to show now, so the entry that said
                # there was not would be the stale claim - and re-selecting
                # it would write nothing while showing something.
                #
                # Off the handler and onto an idle: replacing the model a
                # row is in the middle of notifying about is measured
                # crashing the process, SIGSEGV, in
                # adw-preferences-group.c.
                def drop_the_placeholder():
                    if modes and modes[0] is None:
                        modes.pop(0)
                        labels.pop(0)
                        # Blocked, not guarded: a new model leaves the row
                        # on index 0, which is now a real mode, so the
                        # handler took its own rebuild for a choice.
                        # Measured, repairing one schedule wrote three
                        # times - [AT_EVERY_BOOT, DISABLED, AT_EVERY_BOOT] -
                        # so the mode the user picked was turned off and
                        # back on again on the way past.
                        if handler:
                            r.handler_block(handler[0])
                        r.set_model(Gtk.StringList.new(labels))
                        r.set_selected(modes.index(mode))
                        if handler:
                            r.handler_unblock(handler[0])
                    return False

                GLib.idle_add(drop_the_placeholder)
            self._update_schedule_visibility()

        handler.append(sched_row.connect('notify::selected', on_sched))
        sched_group.add(sched_row)
        self.schedule_row = sched_row
        self._schedule_mode_list = modes
        self._build_schedule_details(sched_group)
        page.add(sched_group)

        return page

    # ------------------------------------------------------- schedule bits
    def _selected_schedule_name(self):
        """The name of the mode on screen, not the one in the config.

        The dropdown writes the config on every change, but reading the
        widget keeps the controls in step even when that write fails.
        """
        modes = getattr(self, '_schedule_mode_list', None) or []
        row = getattr(self, 'schedule_row', None)
        if row is None or not modes:
            return ''
        index = row.get_selected()
        if index < 0 or index >= len(modes):
            return ''
        # Named through the backend rather than read off the mode. This
        # answered '20' for a daily schedule on 1.5.5, and every caller
        # below compares against names, so _update_schedule_visibility()
        # hid the hour, weekday, day, custom-hour and repeat rows for every
        # mode alike: Preferences offered no way to set the time of a daily
        # copy on the one platform this project ships a .deb for (#303).
        return self.backend.schedule_mode_name(modes[index])

    def _build_schedule_details(self, group):
        """The hour, day and custom-hour controls for the chosen mode.

        The engine has had setScheduleTime, setScheduleWeekday,
        setScheduleDay, setCustomBackupTime and the two repeatedly setters
        all along, and none was wired up: a daily copy ran at whatever hour
        the config happened to carry, and CUSTOM_HOUR and REPEATEDLY were
        selectable with nothing to set their values with.
        """
        cfg = self.cfg

        # Hour of the day. Only read by the core for DAY, WEEK, MONTH and
        # YEAR (config.scheduleTime's own note).
        # Through the backend, which reads scheduleTime() where the newer
        # scheduleHourMinute() is missing. Falling back to 00:00 here
        # meant that on Debian opening this page showed midnight for a
        # schedule set to any other time, and saving wrote midnight back:
        # the setting was lost by looking at it (#301).
        when = self.backend.schedule_hour_minute()
        if when is None:
            # 00:00 is a perfectly ordinary time, which is the whole
            # problem: the fallback drew an unreadable schedule as one set
            # to midnight, and the first touch of the minute spinner wrote
            # that back. The four sibling readers in this same function
            # already mark their row; this one did not (#439).
            self._schedule_unreadable['time'] = True
        hour, minute = when if when else (0, 0)
        self.schedule_time_row = Adw.ActionRow(title=_('Hora'))
        self._schedule_marked.append(
            (self.schedule_time_row, ('time',), ''))
        self.schedule_hour_spin = Gtk.SpinButton(
            adjustment=Gtk.Adjustment(value=hour, lower=0, upper=23,
                                      step_increment=1),
            valign=Gtk.Align.CENTER, numeric=True, wrap=True)
        self.schedule_minute_spin = Gtk.SpinButton(
            adjustment=Gtk.Adjustment(value=minute, lower=0, upper=59,
                                      step_increment=5),
            valign=Gtk.Align.CENTER, numeric=True, wrap=True)
        for spin, label in ((self.schedule_hour_spin, _('Hora')),
                            (self.schedule_minute_spin, _('Minuto'))):
            spin.set_width_chars(2)
            ui.a11y(spin, label)
            ui.keep_number_when_emptied(spin)
            spin.connect('value-changed', self._save_schedule_time)
        self.schedule_time_row.add_suffix(self.schedule_hour_spin)
        self.schedule_time_row.add_suffix(
            Gtk.Label(label=':', valign=Gtk.Align.CENTER))
        self.schedule_time_row.add_suffix(self.schedule_minute_spin)
        group.add(self.schedule_time_row)

        # Day of the week, 1 = Monday to 7 = Sunday in the core.
        self.schedule_weekday_row = Adw.ComboRow(title=_('Día de la semana'))
        self.schedule_weekday_row.set_model(Gtk.StringList.new(
            [_('lunes'), _('martes'), _('miércoles'), _('jueves'),
             _('viernes'), _('sábado'), _('domingo')]))
        # `_schedule_unreadable` and `_schedule_marked` are declared where
        # the mode row is built, which is before this runs: resetting them
        # here would drop the mode's own warning on the floor.
        try:
            weekday = int(cfg.scheduleWeekday())
        except Exception:  # noqa: BLE001
            # 7 is Sunday and 1 is the first of the month, so an
            # unreadable schedule used to be drawn as a perfectly
            # ordinary one.
            weekday = 7
            self._schedule_unreadable['weekday'] = True
        weekday_note = ''
        if weekday == 0:
            # Not an error at all: cron reads 0 as Sunday and the line it
            # builds, `0 3 * * 0`, is accepted. Our list starts at Monday, so
            # min(max(0, 1), 7) - 1 landed on index 0 and the window said
            # «lunes» about a backup that runs on Sunday (#508). Nothing to
            # warn about - the row just has to show the day cron means.
            weekday = 7
        elif weekday < 1 or weekday > 7:
            # Measured (#508): the engine interpolates the stored number
            # straight into the day-of-week field and cron refuses it -
            # `crontab -T` answers «bad day-of-week» for 8, 9, 99 and -1.
            # Since crontab replaces the whole file, that costs *every*
            # profile its schedule while this row reads like an ordinary
            # weekly backup.
            #
            # As with the day of the month, the list is not extended to hold
            # the stored value: the combo keeps showing what it would store
            # and the note says what is stored instead.
            weekday_note = _(
                'Este perfil tiene guardado el día de la semana {weekday}, '
                'que cron no admite: no se programará ninguna copia, de '
                'ningún perfil, hasta que elijas un día de la lista.').format(
                    weekday=weekday)
            self._schedule_warned.add(self.schedule_weekday_row)
        self.schedule_weekday_row.set_selected(min(max(weekday, 1), 7) - 1)
        self._schedule_marked.append(
            (self.schedule_weekday_row, ('weekday',), weekday_note))
        self.schedule_weekday_row.connect(
            'notify::selected', self._save_schedule_weekday)
        group.add(self.schedule_weekday_row)

        # Day of the month. The core caps it at 28 so every month has one.
        self.schedule_day_row = Adw.ActionRow(title=_('Día del mes'))
        try:
            day = int(cfg.scheduleDay())
        except Exception:  # noqa: BLE001
            day = 1
            self._schedule_unreadable['day'] = True
        day_note = ''
        if day < 1 or day > 28:
            # The spin went to min(max(day, 1), 28) and said nothing, so a
            # profile storing day 99 was shown as an ordinary «28». Measured
            # end to end (#505): the engine writes the stored number straight
            # into the crontab, `0 3 99 * * ...`, and cron rejects it -
            # `crontab -T` answers «bad day-of-month». Since crontab replaces
            # the whole file, that costs *every* profile its schedule, not
            # just this one, while the window reports a working monthly
            # backup.
            #
            # The range is deliberately not widened to fit the stored value,
            # which is what #503 does for the repeat unit: there the extra
            # entry is inert, here it would let the user pick another
            # unschedulable day on purpose. The spin keeps showing what it
            # would store and the note says what is stored instead.
            day_note = _(
                'Este perfil tiene guardado el día {day} del mes, que cron '
                'no admite: no se programará ninguna copia, de ningún '
                'perfil, hasta que elijas un día del 1 al 28.').format(
                    day=day)
            self._schedule_warned.add(self.schedule_day_row)
        self._schedule_marked.append(
            (self.schedule_day_row, ('day',), day_note))
        self.schedule_day_spin = Gtk.SpinButton(
            adjustment=Gtk.Adjustment(value=min(max(day, 1), 28), lower=1,
                                      upper=28, step_increment=1),
            valign=Gtk.Align.CENTER, numeric=True)
        ui.a11y(self.schedule_day_spin, _('Día del mes'))
        ui.keep_number_when_emptied(self.schedule_day_spin)
        self.schedule_day_spin.connect(
            'value-changed', self._save_schedule_day)
        self.schedule_day_row.add_suffix(self.schedule_day_spin)
        group.add(self.schedule_day_row)

        # Custom hours: the core takes "8,12,18,23" or "*/3".
        try:
            custom = str(cfg.customBackupTime())
        except Exception:  # noqa: BLE001
            custom = '8,12,18,23'
        self.schedule_custom_row = Adw.EntryRow(title=_('Horas (ej. 8,12,18)'))
        self.schedule_custom_row.set_text(custom)
        self.schedule_custom_row.set_show_apply_button(True)
        self.schedule_custom_row.connect('apply', self._save_custom_hours)
        self.schedule_custom_error = Gtk.Label(xalign=0, wrap=True)
        self.schedule_custom_error.add_css_class('rw-wiz-sub')
        self.schedule_custom_error.set_visible(False)
        if not _backend.cron_hour_field_is_valid(custom):
            # Nothing asked whether the *stored* hours were usable - the
            # validator was only ever called when the field is written - so
            # hours cron refuses were shown as an ordinary schedule (#507).
            # Measured: `crontab -T` answers «bad hour» for 'a,b,c', '25,30'
            # and '*/0', and since crontab replaces the whole file, one such
            # profile means nothing at all gets scheduled - for any profile.
            #
            # cron_hour_field_is_valid() and not custom_hours_are_valid():
            # the second is this app's writing policy and refuses '8,8',
            # '8-12' and '*', which cron accepts. Warning with it said «cron
            # will not accept these hours» about hours cron accepts.
            #
            # Unlike #505's day, this needs no hand-edited config: the Qt
            # dialog validates with tools.checkCronPattern(), which accepts
            # '24' and '*/0'. Measured against the installed engine.
            #
            # The row is only visible in CUSTOM_HOUR mode, so a profile not
            # using these hours is not warned about a value nothing reads.
            self.schedule_custom_error.set_text(
                _('Estas horas no las admite cron: no se programará ninguna '
                  'copia, de ningún perfil, hasta que las corrijas.'))
            self.schedule_custom_error.set_visible(True)
        self.schedule_custom_row.add_suffix(self.schedule_custom_error)
        group.add(self.schedule_custom_row)

        # Repeatedly / udev: a period and its unit.
        self.schedule_repeat_row = Adw.ActionRow(title=_('Repetir cada'))
        try:
            period = int(cfg.scheduleRepeatedPeriod())
        except Exception:  # noqa: BLE001
            period = 1
            self._schedule_unreadable['period'] = True
        self.schedule_period_spin = Gtk.SpinButton(
            adjustment=Gtk.Adjustment(value=max(period, 1), lower=1,
                                      upper=9999, step_increment=1),
            valign=Gtk.Align.CENTER, numeric=True)
        ui.a11y(self.schedule_period_spin, _('Periodo de repetición'))
        ui.keep_number_when_emptied(self.schedule_period_spin)
        self.schedule_period_spin.connect(
            'value-changed', self._save_schedule_period)
        self._repeat_units = [10, 20, 30, 40]
        repeat_labels = [_('horas'), _('días'), _('semanas'), _('meses')]
        repeat_note = ''
        try:
            unit = cfg.scheduleRepeatedUnit()
            unit = int(getattr(unit, 'value', unit))
        except Exception:  # noqa: BLE001
            # This reader converts twice, TimeUnit and then int, and the
            # fallback is days - which the combo then showed for a profile
            # storing anything else.
            unit = 20
            self._schedule_unreadable['unit'] = True
        if unit not in self._repeat_units:
            # The combo offered hours, days, weeks and months and fell back
            # to index 1 for anything else, so a profile repeating every N
            # years was shown as "every N days" with nothing on screen
            # saying otherwise - over a profile that takes no backups at
            # all, because the engine's crossed_at_least_units() raises
            # RuntimeError for TimeUnit.YEAR instead of answering. Measured
            # against the installed engine (#503). The stored unit is kept
            # as an entry of its own, the same way the retention dropdown
            # does it, so nothing is rewritten unless the user picks
            # another one on purpose.
            #
            # A unit that is not a TimeUnit at all does not come through
            # here: the engine's reader raises ValueError for 55, 0 or
            # 'dias' and the except above already marks the row unreadable.
            self._repeat_units = self._repeat_units + [unit]
            repeat_labels = repeat_labels + [
                _backend.retention_unit_label(unit)]
            # As the row's base note, not through set_subtitle():
            # _mark_schedule() runs afterwards and rewrites the subtitle from
            # base + "could not be read", and the unit here *was* read
            # perfectly well, so a direct set_subtitle() would be wiped along
            # with the warning class the moment that ran (#426 built this
            # mechanism for exactly that reason).
            # Not «repite cada {unit}»: the labels are plurals, so that read
            # «repite cada años».
            repeat_note = _(
                'Este perfil usa {unit} como unidad de repetición y el motor '
                'no sabe programar copias con ella: no se hará ninguna copia '
                'hasta que elijas horas, días, semanas o meses.').format(
                    unit=_backend.retention_unit_label(unit))
            # The base notes were neutral text until now, so _mark_schedule()
            # cleared the warning class whenever the settings read fine. This
            # one is a warning on a row that read fine, which is a state that
            # did not exist before.
            self._schedule_warned.add(self.schedule_repeat_row)
        self._schedule_marked.append(
            (self.schedule_repeat_row, ('period', 'unit'), repeat_note))
        self.schedule_unit_combo = Gtk.DropDown.new_from_strings(repeat_labels)
        self.schedule_unit_combo.set_selected(
            self._repeat_units.index(unit))
        self.schedule_unit_combo.set_valign(Gtk.Align.CENTER)
        ui.a11y(self.schedule_unit_combo, _('Unidad de repetición'))
        self.schedule_unit_combo.connect(
            'notify::selected', self._save_schedule_unit)
        self.schedule_repeat_row.add_suffix(self.schedule_period_spin)
        self.schedule_repeat_row.add_suffix(self.schedule_unit_combo)
        group.add(self.schedule_repeat_row)

        self._mark_schedule()
        self._update_schedule_visibility()

    def _mark_schedule(self):
        """Say which of these the core could not read, and stop saying it.

        One row carries two settings, so the note is composed from the
        values it shows rather than kept as a flag of its own: repairing
        the period while the unit is still unreadable has to leave the
        warning standing (#426).
        """
        for row, keys, base in self._schedule_marked:
            bad = any(self._schedule_unreadable.get(key) for key in keys)
            said = _('No se pudo leer esta opción: lo que se muestra aquí '
                     'no es tu configuración') if bad else ''
            row.set_subtitle(' '.join(part for part in (base, said) if part))
            if bad or row in self._schedule_warned:
                row.add_css_class('warning')
            else:
                row.remove_css_class('warning')

    def _update_schedule_visibility(self):
        """Show only the controls the chosen mode actually uses."""
        name = self._selected_schedule_name()
        self.schedule_time_row.set_visible(
            name in ('DAY', 'WEEK', 'MONTH', 'YEAR'))
        self.schedule_weekday_row.set_visible(name == 'WEEK')
        self.schedule_day_row.set_visible(name in ('MONTH', 'YEAR'))
        self.schedule_custom_row.set_visible(name == 'CUSTOM_HOUR')
        self.schedule_repeat_row.set_visible(name in ('REPEATEDLY', 'UDEV'))

    def _save_schedule_time(self, *_args):
        hour = self.schedule_hour_spin.get_value_as_int()
        minute = self.schedule_minute_spin.get_value_as_int()
        self.cfg.setScheduleTime(hour * 100 + minute)
        self._save()
        self._repaired('time')

    def _repaired(self, key):
        """What is stored is now what is on screen, for this value only."""
        if self._schedule_unreadable.pop(key, None):
            self._mark_schedule()

    def _save_schedule_weekday(self, *_args):
        self.cfg.setScheduleWeekday(
            self.schedule_weekday_row.get_selected() + 1)
        self._save()
        self._repaired('weekday')
        # Whatever the combo stores is inside 1..7, so the warning about an
        # unschedulable stored day has nothing left to describe (#508).
        # Unconditional, like the day of the month's and unlike the repeat
        # unit's, whose extra entry stays unschedulable after a write.
        self._drop_schedule_warning(self.schedule_weekday_row)

    def _save_schedule_day(self, *_args):
        self.cfg.setScheduleDay(self.schedule_day_spin.get_value_as_int())
        self._save()
        self._repaired('day')
        # Whatever the spin stores is inside 1..28, so the warning has
        # nothing left to describe. Unconditional, unlike the repeat unit's:
        # that one has entries that remain unschedulable after a write.
        self._drop_schedule_warning(self.schedule_day_row)

    def _save_custom_hours(self, *_args):
        text = self.schedule_custom_row.get_text().strip()
        if not _backend.custom_hours_are_valid(text):
            # Writing it anyway leaves a crontab the core cannot build, and
            # the copy silently stops running.
            self.schedule_custom_error.set_text(
                _('Escribe horas de 0 a 23 separadas por comas, o */N'))
            self.schedule_custom_error.set_visible(True)
            return
        self.schedule_custom_error.set_visible(False)
        self.cfg.setCustomBackupTime(text)
        self._save()

    def _save_schedule_period(self, *_args):
        """Only the period.

        This and the unit used to share one handler connected to both
        controls, so either one wrote both settings. With the period
        unreadable, choosing a unit stored a period the user never chose,
        taken from a spin that was showing the fallback (#426).
        """
        self.cfg.setScheduleRepeatedPeriod(
            self.schedule_period_spin.get_value_as_int())
        self._save()
        self._repaired('period')

    def _save_schedule_unit(self, *_args):
        chosen = self._repeat_units[self.schedule_unit_combo.get_selected()]
        self.cfg.setScheduleRepeatedUnit(chosen)
        self._save()
        self._repaired('unit')
        self._clear_repeat_note(chosen)

    def _clear_repeat_note(self, chosen):
        """Drop the unsupported-unit warning once a supported one is picked.

        Without this the note outlived the problem: _repaired() only clears
        notes that came from a value the core could not read, and this one
        comes from a value it read perfectly well (#503).

        The unsupported entry stays in the dropdown, the same as in the
        retention row. Taking it out would renumber the list the handlers
        index into, and leaving it costs nothing: it is the only honest way
        to show what a profile still stores.
        """
        if chosen not in (10, 20, 30, 40):
            return
        self._drop_schedule_warning(self.schedule_repeat_row)

    def _drop_schedule_warning(self, row):
        """Withdraw a row's own warning once its stored value is usable.

        Shared by the repeat unit (#503) and the day of the month (#505),
        which need the same two steps and got them wrong in the same way:
        _repaired() only clears notes that came from a value the core could
        not read, and both of these come from values it read perfectly well.
        """
        if row not in self._schedule_warned:
            return
        self._schedule_warned.discard(row)
        self._schedule_marked = [
            (r, keys, '' if r is row else base)
            for r, keys, base in self._schedule_marked]
        self._mark_schedule()

    def _schedule_modes(self):
        """Every schedule mode the loaded core knows about."""
        c = self.cfg
        enum = getattr(_backend.bitbase_module, 'ScheduleMode', None)
        if enum is None:
            names = ('NONE', 'HOUR', 'DAY', 'WEEK', 'MONTH', 'UDEV',
                     'REPEATEDLY', 'CUSTOM_HOUR')
            return [getattr(c, n, None) for n in names
                    if getattr(c, n, None) is not None]
        out = []
        for member in enum:
            out.append(getattr(c, member.name, member))
        return out

    def _mode_index(self, mode):
        """Index of a mode, adding an unknown one to the list and the model.

        A mode the core does not offer still has to be shown rather than
        silently turned into 'local', and the row's model has to grow with
        the list or the selection stops meaning the same thing.
        """
        if mode and mode not in self._modes:
            label = _backend.snapshot_mode_label(mode)
            self._modes.append(mode)
            self._mode_labels.append(label)
            row = getattr(self, 'mode_row', None)
            model = row.get_model() if row is not None else None
            if model is not None:
                model.append(label)
        return self._modes.index(mode) if mode in self._modes else 0

    def _on_mode_changed(self, row, *_args):
        selected = row.get_selected()
        if not 0 <= selected < len(self._modes):
            # Gtk.INVALID_LIST_POSITION while the model is being rebuilt.
            return
        mode = self._modes[selected]
        current = self.backend.profile_mode()
        if mode != current and mode in ('local_gocryptfs', 'ssh_gocryptfs'):
            row.set_selected(self._mode_index(current))
            # An encrypted profile cannot change sides. Said here, because
            # the dialog cannot offer the switch for an existing store and
            # opening it anyway left the user applying the side they did
            # not ask for.
            problem = _backend.Backend.encryption_side_problem(current, mode)
            if problem:
                dialog = ui.alert_class()(
                    heading=_('Cambiar el cifrado de sitio'), body=problem)
                dialog.add_response('close', _('Cerrar'))
                ui.present_dialog(dialog, self)
                return
            from .encryption import EncryptionSetupDialog
            # The mode is not written here: an encrypted profile needs a
            # destination, a password and a working mount, and the dialog is
            # what checks all three before touching the config.
            self.encryption_dialog = EncryptionSetupDialog(
                self, on_done=self._encryption_applied,
                remote=(mode == 'ssh_gocryptfs'))
            self.encryption_dialog.present()
            return
        if mode != current and ('gocryptfs' in mode or 'encfs' in mode):
            # Only EncFS can get here now, and only on a 1.x core: 2.0
            # deletes those profiles at startup.
            row.set_selected(self._mode_index(current))
            dialog = ui.alert_class()(
                heading=_('Cifrado EncFS'),
                body=_('Este modo necesita un flujo guiado que todavía no está '
                       'disponible. Usa Gestionar perfiles con un perfil '
                       'existente o crea uno nuevo antes de cambiar el modo.'))
            dialog.add_response('close', _('Cerrar'))
            ui.present_dialog(dialog, self)
            return
        self.cfg.setSnapshotsMode(mode)
        self._save()
        self._update_ssh_visibility(mode)

    def _encryption_applied(self, destination):
        self.mode_row.set_selected(
            self._mode_index(self.backend.profile_mode()))
        self.path_entry.set_text(destination)
        # The setup mounts the destination to check it and lets go at the
        # end. When it could not, that was a log line and nothing else,
        # so the folder stayed mounted with no hint anywhere (#213).
        stayed = self.backend.take_unmount_error()
        if stayed:
            self._profile_toast(
                _('El cifrado quedó listo, pero el destino sigue montado: '
                  '{reason}').format(reason=stayed))
        self._update_ssh_visibility(self.backend.profile_mode())

    def _update_ssh_visibility(self, mode):
        ssh = 'ssh' in str(mode)
        self.ssh_group.set_visible(ssh)
        # The local folder row is meaningless for an SSH destination, which
        # keeps its own remote path.
        if getattr(self, 'path_row', None) is not None:
            self.path_row.set_visible(not ssh)
        self._update_destination_editable(mode)

    def _destination_editable(self):
        """Only a plain local profile may be repointed from here.

        setup_local_gocryptfs refuses it outright and the settings sheet
        honours that by disabling its button: an encrypted profile moved to
        a folder with no gocryptfs.conf, while the keyring still holds the
        password of the previous destination, cannot be mounted at all and
        hides the snapshots that were there.
        """
        return str(self.backend.profile_mode()) == 'local'

    def _update_destination_editable(self, mode):
        row = getattr(self, 'path_row', None)
        if row is None:
            return
        editable = str(mode) == 'local'
        self.path_entry.set_editable(editable)
        if getattr(self, 'choose_button', None) is not None:
            self.choose_button.set_sensitive(editable)
        row.set_subtitle(
            '' if editable else
            _('El destino de un perfil cifrado no se cambia desde aquí: crea '
              'un perfil nuevo para conservar las copias anteriores.'))

    def _destination_problem(self, message):
        dialog = ui.alert_class()(
            heading=_('No se pudo cambiar el destino'), body=message)
        dialog.add_response('ok', _('Entendido'))
        ui.present_dialog(dialog, self)

    def _restore_destination_entry(self):
        """Put the entry back on the destination that is actually stored."""
        try:
            self.path_entry.set_text(self.cfg.snapshotsPath())
        except Exception:  # noqa: BLE001
            pass

    def _refuse_destination_change(self):
        self._destination_problem(
            _('Este perfil está cifrado. Crea un perfil nuevo para no '
              'ocultar las copias que ya tiene.'))
        self._restore_destination_entry()

    def _set_destination(self, path, confirmed=False):
        """Write the destination, telling the user when it does not stick.

        Both ways in (Enter in the entry and the folder chooser) land here,
        and both reach it only for a plain local profile, so the folder can
        be checked as a local one.
        """
        if not confirmed:
            problem = _backend.destination_write_problem(path)
            if problem:
                self._destination_problem(problem)
                self._restore_destination_entry()
                return False
            # Only the list: with it unreadable this check cannot be made at
            # all, and the folders page already says so.
            known, _unreadable = self._includes()
            source = _backend.destination_inside_include(path, known)
            if source is not None:
                ui.confirm(self, _('El destino está dentro de la copia'),
                           ui.destination_warning(path, source),
                           _('Usarla igualmente'),
                           lambda: self._set_destination(path,
                                                         confirmed=True),
                           on_cancel=self._restore_destination_entry)
                return False
        try:
            self.backend.set_destination_path(path)
        except Exception as exc:  # noqa: BLE001
            self._destination_problem(str(exc))
            self._restore_destination_entry()
            return False
        return self._save()

    def _choose_snapshot_path(self, *_args):
        if not self._destination_editable():
            self._refuse_destination_change()
            return
        def on_path(path):
            self.path_entry.set_text(path)
            # A failure here used to be swallowed by the main loop,
            # leaving the entry showing a path that was never saved.
            self._set_destination(path)

        ui.choose_folder(self, _('Elegir carpeta de destino'), on_path)

    # ------------------------------------------------------------- include
    def _include_page(self):
        page = Adw.PreferencesPage(title=_('Incluir'),
                                   icon_name='folder-symbolic')
        group = Adw.PreferencesGroup(
            title=_('Carpetas y archivos a respaldar'),
            description=_('rsync enlaza los archivos sin cambios: no ocupan '
                          'espacio extra.'))
        self.include_group = group
        page.add(group)
        self._fill_include()

        add_row = Adw.ActionRow(title=_('Añadir…'))
        box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        folder_btn = Gtk.Button(label=_('Carpeta…'))
        # 0 and 1 are the include types the core stores, so the button says
        # what it adds instead of saying which dialog to open.
        folder_btn.connect('clicked', self._add_include, 0)
        file_btn = Gtk.Button(label=_('Archivo…'))
        file_btn.connect('clicked', self._add_include, 1)
        box.append(folder_btn)
        box.append(file_btn)
        add_row.add_suffix(box)
        group.add(add_row)
        return page

    def _includes(self):
        """The folders this profile copies, and whether they could be read.

        The second half is the point. An empty list used to mean both "this
        profile backs up nothing" and "we have no idea what it backs up",
        and the caller that adds a folder builds the new list from this one,
        so the second meaning deleted the entries nobody had seen (#415).
        """
        try:
            return list(self.cfg.include()), False
        except Exception:  # noqa: BLE001
            return [], True

    def _fill_include(self):
        # remove previous list rows (all but the last "add" row is rebuilt)
        for row in list(self._include_rows if hasattr(self, '_include_rows') else []):
            self.include_group.remove(row)
        self._include_rows = []
        entries, unreadable = self._includes()
        if unreadable:
            row = Adw.ActionRow(
                title=_('No se pudo leer la lista de carpetas'),
                subtitle=_('Lo que se muestra aquí no es tu configuración: '
                           'este perfil puede estar copiando carpetas que no '
                           'aparecen. Revisa el archivo de configuración '
                           'antes de cambiar nada.'))
            row.add_css_class('warning')
            self.include_group.add(row)
            self._include_rows.append(row)
        # One stat per entry, here rather than in a worker: this page is
        # built when it is opened and the list is short, while the front
        # page repaints on every reload and had to go off-thread (#527).
        gone = set(_backend.Backend.missing_includes(entries))
        # On the instance, not the module: this one has to read the
        # engine's symlink setting, so unlike missing_includes() it cannot
        # be a static call.
        linked = set(self.backend.linked_includes(entries) or ())
        for path, ftype in entries:
            row = Adw.ActionRow(
                title=path,
                subtitle=_('carpeta') if ftype == 0 else _('archivo'))
            if path in gone:
                # The row said «carpeta» over a folder that is not there,
                # exactly like the ones that are, so the page the user
                # opens to check what is being copied confirmed something
                # untrue. A dangling symlink is not in this set: measured,
                # rsync copies it.
                row.set_subtitle(_('Ya no está en el disco: la copia no '
                                   'incluye esta ruta'))
                row.add_css_class('warning')
            elif path in linked:
                # Two sentences because rsync does two different things,
                # measured: a link declared as a folder leaves nothing in
                # the destination at all, while one declared as a file
                # leaves the link without the bytes behind it. Neither
                # puts the user's data in the backup, and saying the wrong
                # one of the two would be inventing detail.
                row.set_subtitle(
                    _('Es un enlace: la copia no guarda nada de esta '
                      'carpeta') if ftype == 0 else
                    _('Es un enlace: la copia guarda el enlace, no el '
                      'archivo al que apunta'))
                row.add_css_class('warning')
            rm = Gtk.Button(icon_name='user-trash-symbolic',
                            valign=Gtk.Align.CENTER, has_frame=False,
                            tooltip_text=_('Quitar de la copia'))
            # Named one by one on purpose: a profile with eight folders
            # has eight identical buttons in a column, each removing a
            # different one.
            ui.a11y(rm, _('Quitar «{path}» de la copia').format(path=path))
            rm.connect('clicked', self._remove_include, path, ftype)
            row.add_suffix(rm)
            self.include_group.add(row)
            self._include_rows.append(row)

    def _add_include_path(self, path, ftype):
        """Add one entry to the stored list, or refuse and say why.

        Refusing is the difference with #413. There the policy is replaced
        whole by definition, so writing on touch was the only way to repair
        an unparseable value and was kept. Here a write deletes entries
        nobody has seen: measured, a profile with three folders ended up
        with one, and the next scheduled copy covered one directory (#415).
        """
        entries, unreadable = self._includes()
        if unreadable:
            self._profile_toast(
                _('No se pudo leer la lista de carpetas: añadir ahora '
                  'borraría las que no se han podido leer'))
            return
        entries, added = _backend.with_include(entries, path, ftype)
        if not added:
            # Already listed: nothing to write, and the row the user is
            # looking for is right there.
            return
        self.cfg.setInclude(entries)
        self._save()
        self._fill_include()
        self._fill_exclude()

    def _add_include(self, _btn, ftype):
        pick = ui.choose_folder if ftype == 0 else ui.choose_file
        pick(self, _('Añadir a la copia'),
             lambda path: self._add_include_path(path, ftype))

    def _remove_include(self, _btn, path, ftype):
        entries = [e for e in self.cfg.include() if e != (path, ftype)]
        self.cfg.setInclude(entries)
        self._save()
        self._fill_include()
        self._fill_exclude()

    # ------------------------------------------------------------- exclude
    def _exclude_page(self):
        page = Adw.PreferencesPage(title=_('Excluir'),
                                   icon_name='action-unavailable-symbolic')
        group = Adw.PreferencesGroup(
            title=_('Patrones de exclusión'),
            description=_('Comodines de rsync: * dentro de un nivel, '
                          '** a cualquier profundidad.'))
        self.exclude_group = group
        page.add(group)
        self._fill_exclude()

        add_row = Adw.EntryRow(title=_('Nuevo patrón o ruta…'))
        add_row.connect('apply', self._add_exclude)
        group.add(add_row)

        size_group = Adw.PreferencesGroup(title=_('Por tamaño'))
        # Through the backend, which reads the konfig property instead of
        # excludeBySize(): on 2.0 that reader answers the switch, so a
        # profile storing 2000 MiB drew 1 - True is 1 in a Gtk.Adjustment
        # - and the first touch of either control wrote that 1 back
        # (#425).
        enabled = self.backend.exclude_by_size_enabled()
        value = self.backend.exclude_by_size()
        unreadable = enabled is None or value is None
        mangled = self.backend.engine_mangles_size_limit()
        row = Adw.ActionRow(title=_('Excluir archivos mayores de'))
        row.set_subtitle_lines(0)

        def notes(is_on, keeping, shown):
            """Compose the row's warnings, and withdraw what is fixed.

            Everything it needs arrives as an argument rather than being
            read from the widgets, which are built below (#512).
            """
            said = []
            if mangled:
                # Stays whatever the user does: it is about the engine,
                # not about this value.
                said.append(_('Este motor no sabe aplicar un límite de '
                              'tamaño: si lo activas, la copia falla'))
            if unreadable:
                said.append(_('No se pudo leer esta opción: lo que se '
                              'muestra aquí no es tu configuración'))
            if keeping != shown:
                # Same sentence the age row uses, and the same reason: the
                # spin cannot show the number, so the profile keeps it.
                said.append(
                    _('Este perfil tiene guardado el valor {stored}, que '
                      'este control no puede mostrar: se mantendrá {stored} '
                      'mientras no cambies este número.').format(
                          stored=keeping))
            if is_on and keeping == 0:
                # Measured with rsync 3.5.2: --max-size=0M copies only
                # empty files, while --max-size=1M - what this spin used to
                # draw over a stored 0 - copies everything up to a mebibyte.
                # Opposite ends of the setting, so the number matters (#515).
                said.append(_('Con este valor solo se copiarán los archivos '
                              'vacíos.'))
            row.set_subtitle(' '.join(said))
            if said:
                row.add_css_class('warning')
            else:
                row.remove_css_class('warning')

        sw = Gtk.Switch(active=bool(enabled), valign=Gtk.Align.CENTER)
        spin = Gtk.SpinButton(adjustment=Gtk.Adjustment(
            value=500 if value is None else value, lower=1, upper=999999,
            step_increment=50))
        spin.set_valign(Gtk.Align.CENTER)
        ui.keep_number_when_emptied(spin)
        # What the profile had, kept until the user sets this field, as the
        # age row does (#511) and the four smart-remove spins do (#518).
        # Measured, this row clipped both ends of what the engine stores and
        # wrote the clipped number at the first touch of either control: a
        # stored 0 became 1, and a stored 50000000 - which the Qt GUI
        # reaches, setRange(0, 100000000) - became 999999, a limit fifty
        # times tighter that silently stops copying large files (#515).
        stored_value = 500 if value is None else int(value)
        value_chosen = False
        notes(bool(enabled), stored_value, spin.get_value_as_int())

        # Not save_size(*_): the parameter would shadow gettext inside the
        # body, and ruff does not see it (#420).
        def save_size(*_args):
            nonlocal unreadable
            value_now = (int(spin.get_value()) if value_chosen
                         else stored_value)
            self.cfg.setExcludeBySize(sw.get_active(), value_now)
            self._save()
            # What is stored is now what is on screen, so a warning about
            # not having been able to read it would be the stale claim.
            unreadable = False
            notes(sw.get_active(), value_now, spin.get_value_as_int())

        def chose_size(*_args):
            """Only now is the number on screen this profile's."""
            nonlocal value_chosen
            value_chosen = True
            save_size()

        sw.connect('notify::active', save_size)
        spin.connect('value-changed', chose_size)
        row.add_suffix(spin)
        row.add_suffix(sw)
        size_group.add(row)
        page.add(size_group)
        return page

    def _fill_exclude(self):
        for row in getattr(self, '_exclude_rows', []):
            self.exclude_group.remove(row)
        self._exclude_rows = []
        try:
            entries = self.cfg.exclude()
        except Exception:  # noqa: BLE001
            entries = []
        inert = _backend.inert_excludes(entries, self._includes()[0])
        for pattern in entries:
            row = Adw.ActionRow(title=pattern)
            if pattern in inert:
                row.set_subtitle(_backend.inert_exclude_text())
                row.set_subtitle_lines(0)
                row.add_css_class('warning')
            rm = Gtk.Button(icon_name='user-trash-symbolic',
                            valign=Gtk.Align.CENTER, has_frame=False,
                            tooltip_text=_('Quitar esta exclusión'))
            ui.a11y(rm, _('Quitar la exclusión «{pattern}»').format(
                pattern=pattern))
            rm.connect('clicked', self._remove_exclude, pattern)
            row.add_suffix(rm)
            self.exclude_group.add(row)
            self._exclude_rows.append(row)

    def _add_exclude(self, row):
        pattern = row.get_text().strip()
        if not pattern:
            return
        entries, added = _backend.with_pattern(self.cfg.exclude(), pattern)
        if not added:
            row.set_text('')
            return
        self.cfg.setExclude(entries)
        self._save()
        row.set_text('')
        self._fill_exclude()

    def _remove_exclude(self, _btn, pattern):
        entries = [e for e in self.cfg.exclude() if e != pattern]
        self.cfg.setExclude(entries)
        self._save()
        self._fill_exclude()

    # ---------------------------------------------------------- auto-remove
    def _autoremove_page(self):
        page = Adw.PreferencesPage(title=_('Autoeliminar'),
                                   icon_name='user-trash-symbolic')
        cfg = self.cfg

        old_group = Adw.PreferencesGroup(title=_('Antigüedad'))
        unreadable = False
        try:
            enabled, value, unit = cfg.removeOldSnapshots()
        except Exception:  # noqa: BLE001
            # Not (True, 10, 80). That drew a switch that was on, a spin at
            # 10 and "años", indistinguishable from a profile really set
            # that way - and `save_old` below hangs off all three controls,
            # so a single touch wrote a ten-year deletion rule nobody had
            # chosen (#402). The switch stays off instead, so a stray touch
            # falls to the side that deletes nothing, and the row says the
            # values on screen are not the stored ones.
            enabled, value, unit = False, 10, 80
            unreadable = True
        # Read by notes() below, so it is bound before notes() is defined:
        # the AST check of #512 flagged the version that assigned it further
        # down, and it was right to - the function only worked because every
        # call happened to come later.
        supported_units = [value for name, value, _label
                           in _backend.RETENTION_UNITS
                           if name in _backend.RETENTION_SUPPORTED]
        row = Adw.ActionRow(title=_('Eliminar instantáneas más antiguas de'))
        row.set_subtitle_lines(0)

        def notes(current_unit, is_on, keeping, shown):
            """Compose the row's warnings, and withdraw them once fixed.

            Both notes used to call set_subtitle() on their own, so the
            second overwrote the first, and neither was ever taken back:
            after choosing a policy the row still said it could not be read,
            and after choosing days it still said the profile used months -
            both measured, both false by then (#514). The size-limit row a
            hundred lines up already works this way, including the reason:
            once the write has happened, the warning is the stale claim.

            Everything it needs arrives as an argument rather than being
            read from the widgets, which are built below: the AST check
            added by #512 is right to call that a bug waiting to happen.
            """
            said = []
            if unreadable:
                said.append(
                    _('No se pudo leer la política guardada de este perfil: '
                      'lo que se muestra aquí no es tu configuración. Elige '
                      'una para escribirla.'))
            if current_unit not in supported_units:
                said.append(
                    _('Este perfil usa {unit} y el motor no borra con esa '
                      'unidad: no se eliminará nada hasta que elijas días, '
                      'semanas o años.').format(
                          unit=_backend.retention_unit_label(current_unit)))
            if keeping != shown:
                said.append(
                    _('Este perfil tiene guardado el valor {stored}, que '
                      'este control no puede mostrar: se mantendrá {stored} '
                      'mientras no cambies este número.').format(
                          stored=keeping))
            if is_on and keeping <= 0:
                # Measured: 0 puts the engine's cutoff at today and -5 puts
                # it five days into the future, and either way everything
                # older than the cutoff goes. The engine keeps the newest
                # one ("Keep min one backup" in snapshots.py), so this says
                # what really happens rather than "every copy" (#511).
                said.append(
                    _('Con este valor se eliminarán todas las copias salvo '
                      'la más reciente.'))
            row.set_subtitle(' '.join(said))
            if said:
                row.add_css_class('warning')
            else:
                row.remove_css_class('warning')

        sw = Gtk.Switch(active=enabled, valign=Gtk.Align.CENTER)
        # lower was 1 while the core stores 0 perfectly well, so a stored 0
        # was shown as 1 and written back as 1 at the first touch.
        spin = Gtk.SpinButton(adjustment=Gtk.Adjustment(
            value=value, lower=0, upper=9999, step_increment=1))
        spin.set_valign(Gtk.Align.CENTER)
        ui.keep_number_when_emptied(spin)
        # A copy, because this one grows below to hold whatever the profile
        # already had, while supported_units stays as the engine's list:
        # notes() asks that one whether the unit now selected is acted on, so
        # picking the stored month back brings the warning back with it.
        units = list(supported_units)
        labels = [label for name, _value, label in _backend.RETENTION_UNITS
                  if name in _backend.RETENTION_SUPPORTED]
        try:
            unit_val = int(unit.value if hasattr(unit, 'value') else unit)
        except Exception:  # noqa: BLE001
            unit_val = 80
        if unit_val not in units:
            # The dropdown offered days, weeks and years and fell back to
            # index 2 for anything else, so a profile set to months or hours
            # showed "years" and the first touch of any control in the row
            # wrote 80: "10 months", which the engine never acts on, became
            # "10 years", which it does. The stored unit is kept as an entry
            # of its own so nothing is rewritten unless the user picks
            # another one on purpose.
            units.append(unit_val)
            labels.append(_backend.retention_unit_label(unit_val))
        combo = Gtk.DropDown.new_from_strings(labels)
        combo.set_selected(units.index(unit_val))
        combo.set_valign(Gtk.Align.CENTER)
        # What the profile had, kept until the user sets this field, like the
        # four smart-remove spins (#518). The Qt GUI stores 1..1000 here, so
        # a negative needs an unusual config - but a stored -5 drew 0, and
        # writing that 0 was no rescue: measured, -5 puts the engine's cutoff
        # five days into the future and 0 puts it at today, and both wipe
        # everything but the newest snapshot (#511).
        stored_value = value
        value_chosen = False
        notes(unit_val, enabled, stored_value, spin.get_value_as_int())

        def save_old(*_):
            nonlocal unreadable
            unit_now = units[combo.get_selected()]
            value_now = (int(spin.get_value()) if value_chosen
                         else stored_value)
            # Through retention_unit_to_store(), because this list is built
            # from RETENTION_UNITS and from whatever the profile already had,
            # and a bare number raises on 1.7.0 (#320).
            cfg.setRemoveOldSnapshots(
                sw.get_active(), value_now,
                _backend.retention_unit_to_store(unit_now))
            self._save()
            # What is stored is now what is on screen, measured: the engine
            # reads the written policy back. Leaving the note up told the
            # user their choice had not taken (#514).
            unreadable = False
            notes(unit_now, sw.get_active(), value_now,
                  spin.get_value_as_int())

        def chose_value(*_args):
            """Only now is the number on screen this profile's."""
            nonlocal value_chosen
            value_chosen = True
            save_old()

        sw.connect('notify::active', save_old)
        spin.connect('value-changed', chose_value)
        combo.connect('notify::selected', save_old)
        for w in (spin, combo, sw):
            row.add_suffix(w)
        old_group.add(row)
        page.add(old_group)

        smart_group = Adw.PreferencesGroup(
            title=_('Eliminación inteligente'),
            description=_('Tras cada instantánea se aplica este patrón de '
                          'conservación.'))
        smart_unreadable = False
        try:
            smart = cfg.smartRemove()
        except Exception:  # noqa: BLE001
            # The same refusal the age group above makes, and for the same
            # reason. These numbers are not the profile's, `save_smart`
            # below hangs off the switch and all four spins, and nothing on
            # screen said a word: measured, one touch of the months spin
            # turned a stored (True, 5, 30, 12, 60) into
            # (False, 2, 7, 4, 25), switch included (#413). The switch
            # staying off is deliberate, so a stray touch falls to the side
            # that deletes nothing.
            smart = (False, 2, 7, 4, 24)
            smart_unreadable = True
        enabled, keep_all, keep_day, keep_week, keep_month = smart

        row_sw = Adw.ActionRow(
            title=_('Eliminación inteligente'),
            subtitle=_('Conservar solo lo que indica el patrón'))
        if smart_unreadable:
            row_sw.set_subtitle(
                _('No se pudo leer la política guardada de este perfil: lo '
                  'que se muestra aquí no es tu configuración. Elige una '
                  'para escribirla.'))
            row_sw.add_css_class('warning')
        # smart_sw, not sw. The age policy above builds its own `sw` and
        # `save_old` reads that name *when it runs*, which is always after
        # this line: every write of the age policy carried this switch's
        # state instead of its own (#512). Measured - turning automatic
        # deletion off left the switch off on screen and the engine still
        # deleting, and adjusting the number of days flipped the policy in
        # whichever direction happened to be wrong.
        smart_sw = Gtk.Switch(active=enabled, valign=Gtk.Align.CENTER)
        row_sw.add_suffix(smart_sw)
        row_sw.set_activatable_widget(smart_sw)
        smart_group.add(row_sw)

        spins = {}
        # What the profile had, kept per field, and which fields the user has
        # since changed. The official Qt GUI stores up to 10000 in three of
        # these (setRange(1, 10000)) while our spins stop at 999, so a stored
        # 5000 drew 999 - and because save_smart read every spin, setting any
        # one field wrote that 999 over the 5000 nobody had touched (#518).
        # Measured over 244 snapshots: 999 deletes 122 copies that 5000
        # keeps.
        stored = {'all': keep_all, 'day': keep_day,
                  'week': keep_week, 'month': keep_month}
        chosen = set()

        def save_smart(*_):
            cfg.setSmartRemove(
                smart_sw.get_active(),
                *(spins[key].get_value_as_int() if key in chosen
                  else stored[key]
                  for key in ('all', 'day', 'week', 'month')))
            self._save()

        smart_sw.connect('notify::active', save_smart)

        def spin_row(key, title, value):
            r = Adw.ActionRow(title=title)
            r.set_subtitle_lines(0)
            spin = Gtk.SpinButton(adjustment=Gtk.Adjustment(
                value=value, lower=0, upper=999, step_increment=1),
                valign=Gtk.Align.CENTER)
            ui.keep_number_when_emptied(spin)
            shown = spin.get_value_as_int()
            if shown != value:
                # Not a wider range: the number on screen is still what would
                # be written, exactly as #505 settled it for the day of the
                # month. What changes is that it is not written behind the
                # user's back.
                r.set_subtitle(
                    _('Este perfil tiene guardado {stored} y este control '
                      'solo llega a {shown}: se conservará {stored} mientras '
                      'no cambies este número.').format(stored=value,
                                                        shown=shown))
                r.add_css_class('warning')

            def chose(*_args):
                # Only now is the number on screen the user's: the note goes
                # and save_smart starts reading this spin.
                chosen.add(key)
                r.set_subtitle('')
                r.remove_css_class('warning')
                save_smart()

            spin.connect('value-changed', chose)
            r.add_suffix(spin)
            smart_group.add(r)
            spins[key] = spin

        spin_row('all', _('Conservar todas durante (días)'), keep_all)
        spin_row('day', _('Conservar una al día durante (días)'), keep_day)
        spin_row('week', _('Conservar una a la semana durante (semanas)'), keep_week)
        spin_row('month', _('Conservar una al mes durante (meses)'), keep_month)
        page.add(smart_group)
        return page

    # ------------------------------------------------------------- options
    def _options_page(self):
        page = Adw.PreferencesPage(title=_('Opciones'),
                                   icon_name='emblem-system-symbolic')

        notif = Adw.PreferencesGroup(title=_('Notificaciones'))
        self._maybe_switch(notif, _('Notificar errores y avisos'), '',
                           'notify', 'setNotify')
        self._add_if_filled(page, notif)

        perf = Adw.PreferencesGroup(title=_('Rendimiento'))
        # Measured on 2.0.0-rc2: both readers and the nice setter answer
        # p.ionice_on_cron, so snapshots.cron.nice is never read or
        # written and the cron line prefixes both commands from the one
        # remaining flag. Turning either switch on turned both on while the
        # other row went on saying "off" - until it was reopened, when a
        # setting nobody had touched appeared enabled (#516).
        merged = self.backend.engine_merges_cron_priorities()
        together = _(' Este motor aplica las dos juntas: al cambiar una '
                     'cambia la otra.') if merged else ''
        resyncs = []

        def both_rows(*_args):
            for resync in list(resyncs):
                resync()

        self._maybe_switch(perf, _('Ejecutar cron con nice -n19'),
                           _('Menor prioridad de CPU') + together,
                           'niceOnCron', 'setNiceOnCron', warn=merged,
                           on_written=both_rows if merged else None,
                           register=resyncs.append if merged else None)
        self._maybe_switch(perf, _('Ejecutar cron con ionice -c2 -n7'),
                           _('Menor prioridad de E/S') + together,
                           'ioniceOnCron', 'setIoniceOnCron', warn=merged,
                           on_written=both_rows if merged else None,
                           register=resyncs.append if merged else None)
        self._add_if_filled(page, perf)

        rest = Adw.PreferencesGroup(title=_('Restauración y archivos'))
        self._maybe_switch(rest, _('Copia de seguridad antes de restaurar'),
                           'archivo.backup.YYYYMMDD',
                           'backupOnRestore', 'setBackupOnRestore')
        self._maybe_switch(rest, _('Continuar aunque haya errores'),
                           _('Conserva instantáneas incompletas'),
                           'continueOnErrors', 'setContinueOnErrors')
        self._maybe_switch(rest, _('Usar sumas de comprobación'),
                           _('Más lento, pero más fiable que fecha+tamaño'),
                           'useChecksum', 'setUseChecksum')
        self._maybe_switch(rest, _('Copiar enlaces simbólicos como archivos'), '',
                           'copyLinks', 'setCopyLinks')
        self._maybe_switch(rest, _('Preservar ACL'), '',
                           'preserveAcl', 'setPreserveAcl')
        self._maybe_switch(rest, _('Preservar atributos extendidos (xattr)'), '',
                           'preserveXattr', 'setPreserveXattr')
        self._add_if_filled(page, rest)
        return page

    def _maybe_switch(self, group, title, subtitle, getter, setter,
                      warn=False, on_written=None, register=None):
        """Add a switch row only if the Config version has this option."""
        get = getattr(self.cfg, getter, None)
        set_ = getattr(self.cfg, setter, None)
        if not callable(get) or not callable(set_):
            return False
        self._switch_row(group, title, subtitle, get, set_, warn=warn,
                         on_written=on_written, register=register)
        self._group_rows[group] = self._group_rows.get(group, 0) + 1
        return True

    def _add_if_filled(self, page, group):
        """Add ``group`` only when _maybe_switch() kept at least one row.

        The 2.0 core dropped fullRsync entirely (no fullRsync, no
        setFullRsync, no fullRsyncWithChecksum), so both rows of the "rsync"
        group were dropped and the group was added anyway: the advanced page
        showed a heading with nothing under it, which reads as a broken
        dialog rather than as an option this core does not have.
        """
        if self._group_rows.get(group):
            page.add(group)

    # -------------------------------------------------------------- expert
    def _expert_page(self):
        page = Adw.PreferencesPage(title=_('Avanzado'),
                                   icon_name='utilities-terminal-symbolic')

        rsync_group = Adw.PreferencesGroup(title='rsync')
        self._maybe_switch(rsync_group, _('Modo rsync completo'),
                           _('Una sola pasada; más fiel pero más lento'),
                           'fullRsync', 'setFullRsync')
        self._maybe_switch(rsync_group, _('Sumas de comprobación en rsync completo'),
                           '', 'fullRsyncWithChecksum',
                           'setFullRsyncWithChecksum')
        self._add_if_filled(page, rsync_group)

        ssh_group = Adw.PreferencesGroup(title='SSH')
        self._maybe_switch(ssh_group, _('Comprobar comandos en el remoto'), '',
                           'sshCheckCommands', 'setSshCheckCommands')
        self._maybe_switch(ssh_group,
                           _('Comprobar que el remoto está en línea (ping)'),
                           '', 'sshCheckPingHost', 'setSshCheckPingHost')
        self._maybe_switch(ssh_group, _('Guardar contraseña en el llavero'), '',
                           'passwordSave', 'setPasswordSave')
        self._maybe_switch(ssh_group, _('Usar caché de contraseña'), '',
                           'passwordUseCache', 'setPasswordUseCache')
        self._add_if_filled(page, ssh_group)

        log_group = Adw.PreferencesGroup(title=_('Registro y cron'))
        self._maybe_switch(log_group, _('Redirigir stdout a /dev/null en cron'), '',
                           'redirectStdoutInCron', 'setRedirectStdoutInCron')
        self._maybe_switch(log_group, _('Redirigir stderr a /dev/null en cron'), '',
                           'redirectStderrInCron', 'setRedirectStderrInCron')
        self._maybe_switch(log_group, _('No copiar con batería'), '',
                           'noSnapshotOnBattery', 'setNoSnapshotOnBattery')
        self._add_if_filled(page, log_group)
        return page
