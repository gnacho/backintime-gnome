"""Settings sheet: the common options first, the expert ones folded away.

Everything here writes through ``config.Config`` setters and ``cfg.save()``.
The complete profile editor (encryption modes, udev, ssh keys, custom
schedules...) stays reachable from the "Perfiles" expander, so the sheet
simplifies the UI without removing options.
"""
import os

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk  # noqa: E402

from . import backend as _backend  # noqa: E402
from . import ui  # noqa: E402
from .i18n import _  # noqa: E402

MODE_LABELS = {
    'DISABLED': _('Manual'), 'AT_EVERY_BOOT': _('Al arrancar'),
    'MINUTES_5': _('Cada 5 minutos'), 'MINUTES_10': _('Cada 10 minutos'),
    'MINUTES_30': _('Cada 30 minutos'), 'HOUR': _('Cada hora'),
    'HOURS_2': _('Cada 2 horas'), 'HOURS_4': _('Cada 4 horas'),
    'HOURS_6': _('Cada 6 horas'), 'HOURS_12': _('Cada 12 horas'),
    'CUSTOM_HOUR': _('Horas personalizadas'), 'DAY': _('Cada día'),
    'REPEATEDLY': _('Repetidamente (anacron)'), 'UDEV': _('Al conectar la unidad'),
    'WEEK': _('Cada semana'), 'MONTH': _('Cada mes'), 'YEAR': _('Cada año'),
}
# The core only removes snapshots for days, weeks and years; months and
# hours resolve to "never", so they are not offered. This comes from
# backend.RETENTION_UNITS so this file and prefs.py cannot drift.
RETENTION_UNSUPPORTED = tuple(
    name for name, _value, _label in _backend.RETENTION_UNITS
    if name not in _backend.RETENTION_SUPPORTED)
def _safe(getter, default=None):
    try:
        return getter()
    except Exception:  # noqa: BLE001
        return default


SCHEDULE_MODES = [
    ('hour', _('Cada hora')),
    ('day', _('Cada día')),
    ('week', _('Cada semana')),
    ('none', _('Manual')),
]


def cron_status_text(status, error):
    """The line under «Estado», for every answer cron_status() can give.

    Pulled out of the worker callback it used to live inside so that it can
    be read without a main loop: it had no checks at all, and the reason it
    needed one is that `needs_cron` grew a third answer. A mode that could
    not be read returns None there, and `not None` is true, so the sentence
    this panel showed for it was «No depende de cron» - about a profile with
    a schedule written on disk.
    """
    status = status if isinstance(status, dict) else {}
    if error or not status:
        return _('No se pudo comprobar el estado de cron')
    if status.get('problem') == 'udev':
        return _('Al conectar la unidad no está disponible')
    if status.get('needs_cron') is None:
        return _('No se pudo leer la programación')
    if not status.get('needs_cron'):
        return _('No depende de cron')
    if status.get('problem') == 'binary':
        return _('No hay cron instalado: no se ejecutará')
    if status.get('problem') == 'service':
        return _('Cron instalado pero su servicio está parado')
    return _('Listo: cron está activo')


class SettingsSheet(Adw.Window):
    def __init__(self, app, on_change=None):
        super().__init__(transient_for=app.get_active_window(), modal=True,
                         title=_('Ajustes'), default_width=660, default_height=720)
        self.app = app
        self.backend = app.backend
        self.cfg = app.backend.cfg
        self.on_change = on_change
        self.schedule_status = None
        ui.apply_theme(self)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.add_css_class('rw-sheet')
        self.set_content(root)

        head = Gtk.Box(spacing=8)
        head.add_css_class('rw-sheet-head')
        title = Gtk.Label(label=_('Ajustes'), xalign=0, hexpand=True)
        title.add_css_class('rw-sheet-title')
        head.append(title)
        close = Gtk.Button(icon_name='window-close-symbolic')
        close.add_css_class('rw-ghost')
        ui.a11y(close, _('Cerrar ajustes'))
        close.connect('clicked', lambda *_: self.close())
        head.append(close)
        root.append(head)

        scrolled = Gtk.ScrolledWindow(vexpand=True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        root.append(scrolled)
        # Built here rather than after the sections below, because
        # `_show_error` checks it for None and the sections *are* a place
        # where reading the configuration can fail: the warning #415 raises
        # while filling the folder list was dropped on the floor until this
        # moved up. It is still appended to the body further down, so it
        # keeps its place at the bottom of the sheet.
        self._error_label = Gtk.Label(xalign=0, wrap=True)
        self._error_label.add_css_class('rw-srow-sub')
        self._error_label.set_margin_top(10)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.body.set_margin_top(6)
        self.body.set_margin_bottom(22)
        self.body.set_margin_start(20)
        self.body.set_margin_end(20)
        scrolled.set_child(self.body)

        if self.cfg is None:
            self.body.append(ui.row(_('Núcleo de Back In Time no disponible'),
                                    self.backend.error or ''))
            return

        self._build_folders()
        self._build_schedule()
        self._build_destination()
        self._build_retention()
        self._build_advanced()
        # Created at the top of __init__, appended here: anything the
        # sections above reported is already in it.
        self.body.append(self._error_label)

    # ---------------------------------------------------------------- save
    def _parent_busy(self):
        """Refuse before writing anything, not after.

        The window cannot reload while an operation runs, so changing the
        profile first left the engine on one profile and the list on another.
        """
        parent = self.get_transient_for()
        check = getattr(parent, 'busy_reason', None)
        if check is None:
            return False
        reason = check()
        if reason:
            self._show_error(_('{reason}: no se ha cambiado nada').format(
                reason=reason))
            return True
        return False

    def _show_error(self, message):
        if self._error_label is not None:
            self._error_label.set_text(message)

    def _save(self, notify=True):
        """Write the configuration, and say so unless the caller will.

        Callers that follow the save with a richer notification
        (on_change(reload=True) or on_change(retention=True)) pass
        notify=False: emitting both meant two full passes of
        _refresh_cron() + _update_hero() + render_files(), the first of them
        with the window still pointing at the old destination.
        """
        ok = ui.save(self.cfg)
        if self._error_label is not None:
            self._error_label.set_text('' if ok
                                       else _('No se pudo guardar la configuración'))
        if notify and self.on_change:
            self.on_change()
        return ok

    # ------------------------------------------------------------- folders
    def _build_folders(self):
        self.body.append(ui.group_title(_('Qué se copia')))
        self.folders_box = Gtk.FlowBox()
        self.folders_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self.folders_box.set_max_children_per_line(4)
        self.folders_box.set_column_spacing(6)
        self.folders_box.set_row_spacing(6)
        self.body.append(self.folders_box)
        self._fill_folders()

    def _fill_folders(self):
        while child := self.folders_box.get_first_child():
            self.folders_box.remove(child)
        entries, unreadable = self._includes()
        if unreadable:
            self._show_error(
                _('No se pudo leer la lista de carpetas de este perfil: lo '
                  'que se muestra aquí no es tu configuración'))
        for path, ftype in entries:
            name = os.path.basename(path.rstrip('/')) or path
            self.folders_box.insert(
                ui.chip(name, path, lambda p=path, t=ftype: self._remove_include(p, t)), -1)
        add = Gtk.Button(label=_('+ Añadir carpeta'))
        add.add_css_class('rw-chip')
        add.connect('clicked', self._add_include)
        self.folders_box.insert(add, -1)

    def _add_include_path(self, path, ftype=0):
        """Add one entry, or refuse: writing would delete what was not read.

        Same refusal as prefs.py, and for the same measured reason (#415).
        """
        entries, unreadable = self._includes()
        if unreadable:
            self._show_error(
                _('No se pudo leer la lista de carpetas: añadir ahora '
                  'borraría las que no se han podido leer'))
            return
        entries, added = _backend.with_include(entries, path, ftype)
        if not added:
            self._show_error(_('Esa carpeta ya está en la lista'))
            return
        self.cfg.setInclude(entries)
        self._save()
        self._fill_folders()
        self._fill_excludes()

    def _add_include(self, _btn):
        ui.choose_folder(self, _('Añadir a la copia'),
                         lambda path: self._add_include_path(path, 0))

    def _remove_include(self, path, ftype):
        entries = [e for e in self.cfg.include() if e != (path, ftype)]
        self.cfg.setInclude(entries)
        self._save()
        self._fill_folders()
        self._fill_excludes()

    # ------------------------------------------------------------- schedule
    SCHEDULE_KEYS = {'HOUR': 'hour', 'DAY': 'day', 'WEEK': 'week',
                     'DISABLED': 'none'}

    def _schedule_mode_name(self):
        # This answered '20' for a daily copy on 1.5.5, and '20' is in no key
        # of SCHEDULE_KEYS, so the frequency control read "never" while the
        # crontab had a daily entry in it (#303).
        return self.backend.schedule_mode_name()

    def _current_schedule(self):
        return self.SCHEDULE_KEYS.get(self._schedule_mode_name(), 'none')

    def _build_schedule(self):
        self.body.append(ui.group_title(_('Cada cuánto')))
        current = self._current_schedule()
        mode_name = self._schedule_mode_name()
        known = mode_name in self.SCHEDULE_KEYS
        control = ui.segmented(
            [(key, label) for key, label in SCHEDULE_MODES],
            current if known else '__none__',
            self._on_schedule_changed)
        subtitle = _('Cuándo crear puntos de restauración')
        if not known and mode_name:
            subtitle = _('Ahora: {mode}').format(
                mode=MODE_LABELS.get(mode_name, mode_name))
        # An unreadable mode also names no key, so the control selects
        # nothing - which looks exactly like a profile that has not chosen
        # yet. Elige una para escribirla, as in the policy and the notify
        # switch below.
        unreadable = self.backend.schedule_unreadable()
        if unreadable:
            subtitle = _('No se pudo leer esta opción: lo que se muestra '
                         'aquí no es tu configuración')
        frequency_row = ui.row(_('Frecuencia'), subtitle, control)
        if unreadable:
            frequency_row.add_css_class('warning')
        self.body.append(frequency_row)

        self.schedule_status = ui.row(_('Estado'),
                                      _('Comprobando el servicio de cron…'), None)
        self.body.append(self.schedule_status)
        self._refresh_schedule_status()

        notify, unreadable = self._get_state(self.cfg.notify, True)
        switch = Gtk.Switch(active=notify, valign=Gtk.Align.CENTER)
        # `_pspec` and not `_`: the handler would shadow gettext, which is
        # how the one line reporting a failed write in prefs.py came to
        # raise TypeError on the GParamSpec instead of saying anything.
        switch.connect('notify::active', lambda sw, _pspec: (
            self.cfg.setNotify(sw.get_active()), self._save()))
        subtitle = _('Notificaciones del escritorio')
        if unreadable:
            # The default here is True, so the silent version claimed
            # notifications were on for a profile that had turned them
            # off. Elige una para escribirla, as in the policy above.
            subtitle = _('No se pudo leer esta opción: lo que se muestra '
                         'aquí no es tu configuración')
        notify_row = ui.row(_('Avisar si una copia falla'), subtitle, switch)
        if unreadable:
            notify_row.add_css_class('warning')
        self.body.append(notify_row)

    def _on_schedule_changed(self, key):
        mode = {
            'hour': getattr(self.cfg, 'HOUR', None),
            'day': getattr(self.cfg, 'DAY', None),
            'week': getattr(self.cfg, 'WEEK', None),
            'none': getattr(self.cfg, 'NONE', None),
        }.get(key)
        if mode is None:
            return
        try:
            self.cfg.setScheduleMode(mode)
            self._save()
            _backend.Worker(self.backend.apply_automation,
                            lambda *_: self._refresh_schedule_status())
        except Exception:  # noqa: BLE001
            pass

    def _refresh_schedule_status(self):
        """Say plainly whether the chosen schedule will run."""
        def done(status, error):
            if self.schedule_status is None or self.schedule_status.subtitle \
                    is None:
                return False
            self.schedule_status.subtitle.set_text(
                cron_status_text(status, error))
            return False

        _backend.Worker(self.backend.cron_status, done)

    # ---------------------------------------------------------- destination
    def _build_destination(self):
        self.body.append(ui.group_title(_('Dónde')))
        mode, path = self.backend.profile_summary()
        local = self.backend.profile_mode() == 'local'
        change = Gtk.Button(label=_('Cambiar…'))
        change.add_css_class('rw-soft')
        change.set_sensitive(local)
        change.connect('clicked', self._change_destination)
        subtitle = path or _('sin configurar')
        if not local:
            subtitle = _('Perfil en modo {mode}: la ruta se edita en '
                         'Gestionar perfiles').format(mode=mode)
        self.destination_row = ui.row(_('Destino ({mode})').format(mode=mode),
                                      subtitle, change)
        self.body.append(self.destination_row)
        encrypted = ('gocryptfs' in mode or 'encfs' in mode)
        if encrypted:
            backend = 'EncFS' if 'encfs' in mode else 'Gocryptfs'
            encrypt_subtitle = _('Cifrado activo ({backend})').format(
                backend=backend)
            encrypt_label = _('Configurar cifrado…')
        else:
            encrypt_subtitle = _('Protege el contenido de las copias')
            encrypt_label = _('Cifrar copia…')
        encrypt = Gtk.Button(label=encrypt_label)
        encrypt.add_css_class('rw-soft')
        encrypt.connect('clicked', self._open_encryption_setup)
        if encrypted and 'ssh' in mode:
            encrypt_subtitle = _('Cifrado Gocryptfs en un servidor por SSH')
        if encrypted and 'encfs' in mode:
            # EncFS has no guided flow and never will: the 2.0 core deletes
            # those profiles at startup, so this can only be a 1.x core.
            encrypt.set_sensitive(False)
            encrypt_subtitle = _('Cifrado EncFS legado; usa Gestionar '
                                 'perfiles')
        self.body.append(ui.row(_('Cifrado'), encrypt_subtitle, encrypt))

    def _open_encryption_setup(self, _btn):
        from .encryption import EncryptionSetupDialog
        self.encryption_dialog = EncryptionSetupDialog(
            self, on_done=self._encryption_applied)
        self.encryption_dialog.present()

    def _encryption_applied(self, destination):
        if self.destination_row.subtitle is not None:
            self.destination_row.subtitle.set_text(destination)
        if self.on_change:
            self.on_change(reload=True)

    def _includes(self):
        """The folders this profile copies, and whether they could be read.

        See prefs.py `_includes()`: an empty list meant both "nothing is
        copied" and "we could not read what is copied", and the second one
        deleted entries nobody had seen (#415).
        """
        try:
            return list(self.cfg.include()), False
        except Exception:  # noqa: BLE001
            return [], True

    def _change_destination(self, _btn):
        if self._parent_busy():
            return

        def write(path):
            try:
                self.backend.set_destination_path(path)
                self._save(notify=False)
                if self.destination_row.subtitle is not None:
                    self.destination_row.subtitle.set_text(path)
                if self.on_change:
                    self.on_change(reload=True)
            except Exception as exc:  # noqa: BLE001
                # Every other failure in this file is shown; this one was
                # the only silent pass.
                self._show_error(
                    _('No se pudo cambiar el destino: {error}').format(
                        error=exc))

        def on_path(path):
            # The folder chooser is asynchronous: a scheduled copy, or one
            # the user started from the window, can begin while it is open.
            # Checking only before opening it meant the new destination was
            # written mid-copy and the window refused the reload afterwards,
            # leaving the engine on one destination and the list on another.
            if self._parent_busy():
                return
            problem = _backend.destination_write_problem(path)
            if problem:
                self._show_error(problem)
                return
            # Only the list, for the reason given in prefs.py.
            known, _unreadable = self._includes()
            source = _backend.destination_inside_include(path, known)
            if source is not None:
                ui.confirm(self, _('El destino está dentro de la copia'),
                           ui.destination_warning(path, source),
                           _('Usarla igualmente'),
                           lambda: write(path))
                return
            write(path)

        ui.choose_folder(self, _('Elegir carpeta de destino'), on_path)

    # ------------------------------------------------------------ retention
    def _build_retention(self):
        from . import retention
        self.body.append(ui.group_title(_('Conservación')))
        policy = self._retention()
        unreadable = policy is retention.UNREADABLE
        enabled, value, unit = (False, 0, None) if unreadable else policy
        # Named rather than read off the unit: 1.5.5 answers a bare int, so
        # this was '' for every unit alike and a retention that had been set
        # was shown as "custom" with no unit in the subtitle (#307).
        unit_name = _backend.retention_unit_name(unit)
        if unreadable:
            # No option selected: ui.segmented leaves every button off for
            # a value none of them carries, which is the only honest state
            # for a policy that could not be read.
            current = None
        elif not enabled:
            current = 'forever'
        elif unit_name == 'WEEK' and value == 2:
            current = '2w'
        elif unit_name == 'YEAR' and value == 1:
            current = '1y'
        elif unit_name == 'YEAR' and value == 2:
            current = '2y'
        else:
            current = 'custom'
        options = [('2w', _('2 semanas')), ('1y', _('1 año')),
                   ('2y', _('2 años')), ('forever', _('Siempre'))]
        control = ui.segmented(options, current, self._on_retention_changed)
        # Kept so a change that could not be written can be undone on screen.
        self._retention_control = control
        self._retention_key = current
        subtitle = _('Las más antiguas se eliminan solas para hacer hueco')
        if unreadable:
            subtitle = _('No se pudo leer la política guardada de este '
                         'perfil. Elige una para escribirla')
        elif current == 'custom':
            # A whole text per unit: number and unit joined here read
            # "1 semanas" (#561).
            subtitle = _('Ahora: {label}').format(
                label=retention.unit_label(unit_name, value)
                if unit_name else value)
            if unit_name in RETENTION_UNSUPPORTED:
                subtitle += ' ' + _('(el motor no borra con esta unidad)')
        self.body.append(ui.row(_('Conservar copias durante'), subtitle, control))

    def _retention(self):
        """What the profile keeps, or ``UNREADABLE`` when it cannot be read.

        This used to answer ``(False, 0, None)``, which lands on
        ``current = 'forever'`` and selects "Siempre": a policy nobody
        could read, presented as a promise that nothing will be deleted
        (#342, and #400 on the front-page card). Worse here than on a
        label, because this is a control - someone who wants "Siempre"
        sees it already chosen and correctly concludes there is nothing to
        do (#402).
        """
        from . import retention
        try:
            return self.cfg.removeOldSnapshots()
        except Exception:  # noqa: BLE001
            return retention.UNREADABLE

    def _revert_retention(self, message):
        """Undo the selection on screen and say why it did not apply.

        The control marks what was clicked before the handler runs, so
        swallowing the failure left the sheet claiming a retention that was
        never written: the next time the sheet opens the old value is back,
        with nothing having said so.
        """
        control = getattr(self, '_retention_control', None)
        previous = getattr(self, '_retention_key', None)
        select = getattr(control, 'select_value', None)
        if select is not None and previous is not None:
            select(previous)
        self._show_error(message)

    def _on_retention_changed(self, key):
        # The number, not a TimeUnit member. 2.0 calls TimeUnit(unit) and
        # takes either, while 1.5.5 hands the same argument to an int setter
        # that stores str(value): the config file ended up with
        # unit=TimeUnit.WEEK, which reads back as the default of a year, so
        # copies asked to go after two weeks were kept for two (#307).
        week = _backend.retention_unit_for('WEEK')
        year = _backend.retention_unit_for('YEAR')
        try:
            if key == 'forever':
                self.cfg.setRemoveOldSnapshots(False, 0, year)
            elif key == '2w':
                self.cfg.setRemoveOldSnapshots(True, 2, week)
            elif key == '1y':
                self.cfg.setRemoveOldSnapshots(True, 1, year)
            else:
                self.cfg.setRemoveOldSnapshots(True, 2, year)
            self._save(notify=False)
        except Exception:  # noqa: BLE001
            self._revert_retention(_('No se pudo cambiar la conservación'))
            return
        self._retention_key = key
        if self.on_change:
            self.on_change(retention=True)

    # ------------------------------------------------------------- advanced
    def _build_advanced(self):
        self.body.append(ui.group_title(_('Avanzado')))
        self.body.append(self._exclude_expander())
        self.body.append(self._ssh_expander())
        self.body.append(self._smart_expander())
        self.body.append(self._rsync_expander())
        self.body.append(self._profiles_expander())

    def _expander(self, title):
        expander = Gtk.Expander(label=title)
        expander.add_css_class('rw-srow')
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(6)
        box.set_margin_start(8)
        box.set_margin_end(8)
        box.set_margin_bottom(10)
        expander.set_child(box)
        return expander, box

    def _exclude_expander(self):
        expander, box = self._expander(_('Excluir archivos o patrones'))
        self.excludes_flow = Gtk.FlowBox()
        self.excludes_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.excludes_flow.set_max_children_per_line(3)
        self.excludes_flow.set_column_spacing(6)
        self.excludes_flow.set_row_spacing(6)
        box.append(self.excludes_flow)
        self.excludes_note = Gtk.Label(xalign=0, wrap=True)
        self.excludes_note.add_css_class('warning')
        box.append(self.excludes_note)
        self._fill_excludes()

        add_row = Gtk.Box(spacing=8)
        # One example, because one pattern is what «Añadir» adds. The hint
        # used to read «*/node_modules, *.tmp…», which reads as a format:
        # typed as written it becomes a single pattern with a comma in it,
        # and rsync then excludes exactly what no pattern at all excludes -
        # measured, the same silent no-op as #477, reached by following the
        # app's own example (#479).
        #
        # Splitting on commas was the other option and is worse: a comma is
        # legal in a filename, so «informe,final.pdf» is a pattern somebody
        # may need, and splitting would quietly turn it into two that match
        # nothing.
        entry = Gtk.Entry(placeholder_text=_('*/node_modules'),
                          hexpand=True)
        entry.add_css_class('rw-entry')
        entry.add_css_class('rw-mono')
        button = Gtk.Button(label=_('Añadir'))
        button.add_css_class('rw-soft')

        def add_pattern(*_):
            pattern = entry.get_text().strip()
            if not pattern:
                return
            try:
                patterns = list(self.cfg.exclude())
            except Exception:  # noqa: BLE001
                patterns = []
            patterns, added = _backend.with_pattern(patterns, pattern)
            if not added:
                self._show_error(_('Ese patrón ya está en la lista'))
                return
            self.cfg.setExclude(patterns)
            self._save()
            entry.set_text('')
            self._fill_excludes()

        button.connect('clicked', add_pattern)
        entry.connect('activate', add_pattern)
        add_row.append(entry)
        add_row.append(button)
        box.append(add_row)
        return expander

    def _fill_excludes(self):
        while child := self.excludes_flow.get_first_child():
            self.excludes_flow.remove(child)
        try:
            patterns = list(self.cfg.exclude())
        except Exception:  # noqa: BLE001
            patterns = []
        # Under the chips and not in a tooltip: nobody hovers over a chip
        # to ask whether it works (#531).
        inert = _backend.inert_excludes(patterns, self._includes()[0])
        self.excludes_note.set_visible(bool(inert))
        self.excludes_note.set_text('\n'.join(
            f'{p}: {_backend.inert_exclude_text()}' for p in inert))
        if not patterns:
            empty = Gtk.Label(label=_('Sin exclusiones'), xalign=0)
            empty.add_css_class('rw-srow-sub')
            self.excludes_flow.insert(empty, -1)
            return
        for pattern in patterns:
            self.excludes_flow.insert(
                ui.chip(pattern, pattern,
                        lambda p=pattern: self._remove_exclude(p)), -1)

    def _remove_exclude(self, pattern):
        patterns = [p for p in self.cfg.exclude() if p != pattern]
        self.cfg.setExclude(patterns)
        self._save()
        self._fill_excludes()

    def _ssh_expander(self):
        expander, box = self._expander(_('Equipo remoto (SSH)'))
        # The flag marks the port field. Comparing the bound setter with
        # ``is`` never matched: every attribute access builds a new bound
        # method object, so the validation below was dead code and any text
        # reached the core, where sshPort() then raised ValueError, breaking
        # scheduled backups too.
        fields = [
            (_('Servidor'), self.cfg.sshHost, self.cfg.setSshHost, False),
            (_('Puerto'), self.cfg.sshPort, self.cfg.setSshPort, True),
            (_('Usuario'), self.cfg.sshUser, self.cfg.setSshUser, False),
            (_('Ruta remota'), self.cfg.sshSnapshotsPath,
             self.cfg.setSshSnapshotsPath, False),
        ]
        for title, getter, setter, is_port in fields:
            entry = Gtk.Entry()
            entry.add_css_class('rw-entry')
            entry.set_width_chars(22)
            ui.a11y(entry, title)
            unreadable = False
            try:
                entry.set_text(str(getter() or ''))
            except Exception:  # noqa: BLE001
                # Only the port can get here: the core returns host, user
                # and remote path raw, with no conversion, so those reads
                # cannot fail. An empty field on a profile that has a port
                # is a different wrong answer from 22, not a smaller one
                # (#422).
                unreadable = True

            def apply(e, set_=setter, get=getter, port=is_port):
                text = e.get_text().strip()
                # 'leave' fires on every focus change, so tabbing through
                # the four fields used to write the configuration four
                # times over with the same values.
                if text == str(_safe(get) or '').strip():
                    return
                if port:
                    if not text.isdigit() or not 1 <= int(text) <= 65535:
                        e.set_text(str(_safe(get) or '22'))
                        if self._error_label is not None:
                            self._error_label.set_text(_('Puerto SSH no válido'))
                        return
                    # The core stores str(value) and reads it back with
                    # int(), so hand it a number, not the raw text.
                    text = int(text)
                try:
                    set_(text)
                    self._save()
                except Exception:  # noqa: BLE001
                    pass

            entry.connect('activate', apply)
            focus = Gtk.EventControllerFocus()
            # fn=apply, not the bare name: the loop rebinds it, so the
            # lambda used to call the last field's closure. Every blur
            # wrote its text into the remote path and skipped the port
            # validation, which lives in the port field's own closure.
            focus.connect('leave', lambda _c, e=entry, fn=apply: fn(e))
            entry.add_controller(focus)
            srow = ui.row(title, _('No se pudo leer esta opción: lo que se '
                                   'muestra aquí no es tu configuración')
                          if unreadable else None, entry)
            if unreadable:
                srow.add_css_class('warning')
            box.append(srow)
        return expander

    def _smart_expander(self):
        expander, box = self._expander(_('Conservación inteligente'))
        state, unreadable = self._smart()
        enabled, keep_all, per_day, per_week, per_month = state
        switch = Gtk.Switch(active=enabled, valign=Gtk.Align.CENTER)
        subtitle = _('Una copia al día, otra a la semana…')
        if unreadable:
            subtitle = _('No se pudo leer la política guardada de este '
                         'perfil. Elige una para escribirla')
        switch_row = ui.row(_('Activa'), subtitle, switch)
        if unreadable:
            switch_row.add_css_class('warning')
        box.append(switch_row)

        spins = {}
        for key, title, value, unit in (
                ('all', _('Conservar todas durante'), keep_all, _('días')),
                ('day', _('Una al día durante'), per_day, _('días')),
                ('week', _('Una a la semana durante'), per_week, _('semanas')),
                ('month', _('Una al mes durante'), per_month, _('meses'))):
            spin = Gtk.SpinButton(adjustment=Gtk.Adjustment(
                value=value, lower=0, upper=3650, step_increment=1),
                valign=Gtk.Align.CENTER, width_chars=5)
            ui.keep_number_when_emptied(spin)
            spins[key] = spin
            box.append(ui.row(title, unit, spin))

        def write(*_):
            try:
                self.cfg.setSmartRemove(
                    switch.get_active(),
                    spins['all'].get_value_as_int(),
                    spins['day'].get_value_as_int(),
                    spins['week'].get_value_as_int(),
                    spins['month'].get_value_as_int())
                self._save()
            except Exception:  # noqa: BLE001
                pass

        switch.connect('notify::active', write)
        for spin in spins.values():
            spin.connect('value-changed', write)
        return expander

    def _smart(self):
        """The stored policy, and whether it could be read at all.

        The second half is the point: the numbers below are the core's
        defaults, not this profile's, and the controls write all five of
        them on the first touch. Returning them bare passed them off as
        the stored policy, which is the same defect #402 fixed one screen
        over (#413).
        """
        try:
            return self.cfg.smartRemove(), False
        except Exception:  # noqa: BLE001
            return (False, 2, 7, 4, 24), True

    def _rsync_expander(self):
        expander, box = self._expander(_('rsync y registro'))
        for title, subtitle, getter, setter in (
                (_('Sumas de comprobación'),
                 _('Detecta cambios por contenido, no por fecha'),
                 self.cfg.useChecksum, self.cfg.setUseChecksum),
                (_('Preservar ACL'), _('Atributos de control de acceso'),
                 self.cfg.preserveAcl, self.cfg.setPreserveAcl),
                (_('Preservar atributos extendidos'),
                 _('xattrs del sistema de archivos'),
                 self.cfg.preserveXattr, self.cfg.setPreserveXattr)):
            value, unreadable = self._get_state(getter, False)
            switch = Gtk.Switch(active=value, valign=Gtk.Align.CENTER)
            switch.connect('notify::active', lambda sw, _s, set_=setter: (
                set_(sw.get_active()), self._save()))
            if unreadable:
                subtitle = _('No se pudo leer esta opción: lo que se '
                             'muestra aquí no es tu configuración')
            row = ui.row(title, subtitle, switch)
            if unreadable:
                row.add_css_class('warning')
            box.append(row)

        level = 3
        unreadable = False
        try:
            level = int(self.cfg.logLevel())
        except Exception:  # noqa: BLE001
            # «Todo» is the most reassuring of the three, and it was shown
            # for a profile logging anything else (#426).
            unreadable = True
        control = ui.segmented([(1, _('Solo errores')), (2, _('Cambios')),
                                (3, _('Todo'))], level, self._set_log_level)
        said = _('Detalle del takesnapshot.log')
        if unreadable:
            said = said + ' ' + _('No se pudo leer esta opción: lo que se '
                                  'muestra aquí no es tu configuración')
        self._log_row = ui.row(_('Nivel de registro'), said, control)
        if unreadable:
            self._log_row.add_css_class('warning')
        box.append(self._log_row)
        return expander

    def _set_log_level(self, level):
        try:
            self.cfg.setLogLevel(level)
            self._save()
        except Exception:  # noqa: BLE001
            return
        row = getattr(self, '_log_row', None)
        if row is not None and 'warning' in row.get_css_classes():
            # Stored is now what is on screen, so the warning would be the
            # stale claim this time (#426).
            row.remove_css_class('warning')
            if row.subtitle is not None:
                row.subtitle.set_label(_('Detalle del takesnapshot.log'))

    def _profiles_expander(self):
        expander, box = self._expander(_('Perfiles'))
        current = self.backend.current_profile()
        # Kept so a click that changed nothing can be undone on screen.
        self._profile_buttons = {}
        self._profile_current = current
        for pid, name in self.backend.profiles():
            btn = Gtk.ToggleButton(label=name)
            self._profile_buttons[pid] = btn
            btn.add_css_class('rw-soft')
            btn.set_active(pid == current)
            btn.connect('clicked', self._on_profile_chosen, pid)
            box.append(btn)
        manage = Gtk.Button(label=_('Gestionar perfiles…'))
        manage.add_css_class('rw-soft')
        manage.set_halign(Gtk.Align.START)
        manage.connect('clicked', lambda *_: (
            self.close(), self.app.activate_action('advanced-preferences', None)))
        box.append(manage)
        return expander

    def _restore_profile_buttons(self):
        """Mark the profile that is actually active.

        The button marks itself the moment it is clicked, so returning
        early left the list pointing at a profile the engine never switched
        to: the sheet and the window disagreed until it was reopened.
        set_active() emits 'toggled' and not 'clicked', so this does not
        re-enter the handler.
        """
        buttons = getattr(self, '_profile_buttons', None) or {}
        active = getattr(self, '_profile_current', None)
        for pid, btn in buttons.items():
            btn.set_active(pid == active)

    def _on_profile_chosen(self, _btn, pid):
        if self._parent_busy():     # says why through _show_error
            self._restore_profile_buttons()
            return
        try:
            self.backend.set_current_profile(pid)
        except Exception:  # noqa: BLE001
            self._restore_profile_buttons()
            self._show_error(_('No se pudo cambiar de perfil'))
            return
        self._profile_current = pid
        if self.on_change:
            self.on_change(reload=True)
        self.close()

    # ---------------------------------------------------------------- utils
    @staticmethod
    def _get_state(getter, default):
        """A stored boolean, and whether it could be read at all.

        The core raises KeyError on anything that is not `true` or `false`,
        and returning the default on its own passed that default off as the
        user's setting: measured, a profile with the pre-restore backup on
        was drawn as having it off, in silence (#420). The direction of the
        lie changes with the default - «Notificar» defaults to True, so
        there it claims notifications are on - and that it is a lie does
        not.
        """
        try:
            return bool(getter()), False
        except Exception:  # noqa: BLE001
            return default, True
