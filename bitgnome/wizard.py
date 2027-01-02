"""First-run wizard: folders, frequency, destination, summary, first backup.

Writes the profile through ``config.Config`` and then runs the real
``Snapshots.backup()`` while polling the message file. It never replaces the
existing include list: the folders are shown and can be removed, the single
files are preserved, and the destination is written
through the setter of the profile's current mode.
"""
import os

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import backend as _backend  # noqa: E402
from . import retention  # noqa: E402
from . import ui  # noqa: E402
from .backend import Worker  # noqa: E402
from .encryption import (destination_is_empty_or_initialized,  # noqa: E402
                         destination_unreadable, encrypted_folder_for)
from bitgnome.i18n import _, upper  # noqa: E402

SCHEDULE_CHOICES = [
    ('hour', _('Cada hora'), _('Para trabajo intenso')),
    ('day', _('Cada día'), _('El equilibrio perfecto')),
    ('week', _('Cada semana'), _('Si cambian poco')),
    ('none', _('Solo cuando yo diga'), _('Control total')),
]
SCHEDULE_NAMES = {'HOUR': 'hour', 'DAY': 'day', 'WEEK': 'week',
                  'DISABLED': 'none'}
SCHEDULE_CONST = {'hour': 'HOUR', 'day': 'DAY', 'week': 'WEEK',
                  'none': 'DISABLED'}

# A setting that could not be read, which is not the same as one that read
# as None: there is nothing truthful to put back for it (#463).
_UNREAD = object()


class FirstRunWizard(Adw.Window):
    def __init__(self, app, on_done=None, on_problem=None):
        super().__init__(transient_for=app.get_active_window(), modal=True,
                         title=_('Primera copia'), default_width=760,
                         default_height=640)
        self.app = app
        self.backend = app.backend
        self.cfg = app.backend.cfg
        self.on_done = on_done
        # Separate from on_done because on_done is called with no arguments
        # inside a swallow, so widening its signature would turn every
        # caller that still takes none into a silently skipped reload. This
        # one carries what the user must still be told when the wizard is
        # closing and cannot say it itself (#466).
        self.on_problem = on_problem
        self.step = 1
        self.folders = set()
        self.preserved = []
        self.frequency = 'day'
        self.destination = ''
        # The destination the user was warned about and kept anyway. Cleared
        # whenever the folder list changes, because the warning was about
        # that list.
        self.destination_confirmed = ''
        # (chosen folder, folder for the encrypted store), see _target().
        self._encrypted_target = None
        # How long copies are kept: a key of retention.CHOICES, 'custom', or
        # None when it could not be read. Only written if it was chosen here,
        # so a profile that already had one keeps it (#582).
        self.retention = '2y'
        self.retention_policy = None
        self.retention_chosen = True
        self._notice = None
        self.encrypt = False
        self.password = ''
        self.password_confirm_value = ''
        self.remember_password = True
        self._running = False
        self._stop_requested = False
        self._stop_attempts = 0
        self._applied = False
        self._applying = False        # the encrypted setup is in its worker
        self._frequency_ready = False
        self._closing = False
        self._escalate_source = None
        self._closed_after_run = False
        self._pulse = None
        self._newest_before = None

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        ui.apply_theme(self)
        header = Adw.HeaderBar()
        header.add_css_class('flat')
        root.append(header)
        self.set_content(root)
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.card.add_css_class('rw-wiz-card')
        self.card.set_halign(Gtk.Align.CENTER)
        self.card.set_valign(Gtk.Align.CENTER)
        self.card.set_vexpand(True)
        self.card.set_size_request(560, -1)
        root.append(self.card)

        self.connect('close-request', self._on_close_request)
        self._preselect()
        self._render()

    # ------------------------------------------------------------- choices
    def _preselect(self):
        self.include_unreadable = False
        try:
            entries = list(self.cfg.include())
        except Exception:  # noqa: BLE001
            # `preserved` below is what keeps the entries this assistant
            # does not manage, so an empty list here meant finishing it
            # wrote the chosen folders over everything else (#415).
            entries = []
            self.include_unreadable = True
        self.folders = {path for path, ftype in entries if not ftype}
        # Single files, which this assistant does not manage.
        self.preserved = [(path, ftype) for path, ftype in entries if ftype]
        try:
            self.destination = self.backend.destination_path() or ''
            is_new = not self.destination
        except Exception:  # noqa: BLE001
            self.destination = ''
            is_new = False
        if is_new:
            # Nowhere to copy to, so no copy depends on the age yet, and what
            # the engine answers is its own default of ten years.
            return
        try:
            self.retention_policy = self.cfg.removeOldSnapshots()
        except Exception:  # noqa: BLE001
            self.retention_policy = retention.UNREADABLE
        self.retention = retention.choice_for(self.retention_policy)
        self.retention_chosen = False

    def _preselect_frequency(self):
        if self._frequency_ready:
            return
        self._frequency_ready = True
        # Named rather than read off the mode: on 1.5.5 it is a bare int, so
        # an existing schedule preselected 'none' here (#303).
        name = self.backend.schedule_mode_name()
        self.frequency = SCHEDULE_NAMES.get(name, 'none')

    # -------------------------------------------------------------- render
    def _render(self):
        if getattr(self, 'password_entry', None) is not None:
            self.password = self.password_entry.get_text()
            self.password_confirm_value = self.password_confirm.get_text()
        if getattr(self, 'remember_check', None) is not None:
            # The page is rebuilt on every step, so the choice has to
            # survive the widget that carries it, like the password does.
            self.remember_password = self.remember_check.get_active()
        while child := self.card.get_first_child():
            self.card.remove(child)
        self._notice = None
        if self.step in (3, 4):
            self._refresh_target()

        steps = [self._step_folders, self._step_frequency,
                 self._step_destination, self._step_summary]
        if self.step <= len(steps):
            steps[self.step - 1]()
            self._nav()
        else:
            self._step_progress()

    def _title(self, eyebrow, title, subtitle=None):
        label = Gtk.Label(label=upper(eyebrow), xalign=0)
        label.add_css_class('rw-wiz-eyebrow')
        self.card.append(label)
        heading = Gtk.Label(label=title, xalign=0)
        heading.add_css_class('rw-wiz-title')
        heading.set_wrap(True)
        self.card.append(heading)
        if subtitle:
            sub = Gtk.Label(label=subtitle, xalign=0)
            sub.add_css_class('rw-wiz-sub')
            sub.set_wrap(True)
            self.card.append(sub)

    def _step_folders(self):
        self._title(_('Paso 1 de 3'), _('¿Qué quieres proteger?'),
                    _('Elige las carpetas que no querrías perder jamás. '
                      'Puedes cambiarlo cuando quieras.'))
        if self.folders:
            rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            rows.add_css_class('boxed-list')
            for path in sorted(self.folders):
                rows.append(self._folder_row(path))
            # Many folders must not push the buttons off the window.
            scroll = Gtk.ScrolledWindow(
                hscrollbar_policy=Gtk.PolicyType.NEVER,
                propagate_natural_height=True, max_content_height=260)
            scroll.set_child(rows)
            self.card.append(scroll)
        if self.preserved:
            names = ', '.join(os.path.basename(p.rstrip('/')) or p
                              for p, _t in self.preserved[:4])
            more = '' if len(self.preserved) <= 4 else _(' y más')
            note = Gtk.Label(
                label=_('Se mantienen además: {names}{more}').format(
                    names=names, more=more), xalign=0, wrap=True)
            note.add_css_class('rw-wiz-sub')
            self.card.append(note)

    def _folder_row(self, path):
        home = os.path.expanduser('~')
        shown = '~' + path[len(home):] if path.startswith(home + '/') else path
        row = Adw.ActionRow(title=os.path.basename(path.rstrip('/')) or path,
                            subtitle=shown, use_markup=False)
        remove = Gtk.Button(icon_name='window-close-symbolic',
                            valign=Gtk.Align.CENTER)
        remove.add_css_class('flat')
        name = _('Quitar {label}').format(label=row.get_title())
        remove.set_tooltip_text(name)
        ui.a11y(remove, name)
        remove.connect('clicked', self._remove_folder, path)
        row.add_suffix(remove)
        return row

    def _remove_folder(self, _btn, path):
        self.folders.discard(path)
        self.destination_confirmed = ''
        self._render()

    def _choose_folder(self, _btn):
        def on_path(path):
            self.folders.add(path)
            self.destination_confirmed = ''
            self._render()

        ui.choose_folder(self, _('Añadir a la copia'), on_path)

    def _step_frequency(self):
        self._preselect_frequency()
        self._title(_('Paso 2 de 3'), _('¿Cada cuánto hacemos copia?'),
                    _('Back In Time trabaja solo en segundo plano. Cada punto '
                      'en el tiempo ocupa poco: lo que no cambió no se duplica.'))
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_max_children_per_line(2)
        flow.set_column_spacing(8)
        flow.set_row_spacing(8)
        group = None
        self._freq_buttons = {}
        for key, title, sub in SCHEDULE_CHOICES:
            btn = Gtk.ToggleButton()
            btn.add_css_class('rw-choice')
            btn.set_active(key == self.frequency)
            if group is not None:
                btn.set_group(group)
            group = btn
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            head = Gtk.Label(label=title, xalign=0)
            head.add_css_class('rw-choice-title')
            detail = Gtk.Label(label=sub, xalign=0)
            detail.add_css_class('rw-choice-sub')
            box.append(head)
            box.append(detail)
            btn.set_child(box)
            btn.connect('clicked', self._on_frequency, key)
            self._freq_buttons[key] = btn
            flow.insert(btn, -1)
        self.card.append(flow)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(6)
        head = Gtk.Label(label=_('Conservar copias durante'), xalign=0)
        head.add_css_class('rw-choice-title')
        box.append(head)
        control = ui.segmented(retention.CHOICES, self.retention,
                               self._on_retention)
        control.set_halign(Gtk.Align.START)
        self.retention_control = control
        box.append(control)
        if self.retention == 'custom':
            text = _('Ahora: {label}').format(label=self._retention_text())
        elif self.retention is None:
            text = self._retention_text()
        else:
            text = _('Las más antiguas se eliminan solas para hacer hueco')
        note = Gtk.Label(label=text, xalign=0, wrap=True)
        note.add_css_class('rw-wiz-sub')
        box.append(note)
        self.card.append(box)

    def _on_frequency(self, _btn, key):
        self.frequency = key

    def _on_retention(self, key):
        self.retention = key
        self.retention_chosen = True

    def _retention_text(self):
        """How long copies are kept, for the summary."""
        if self.retention is None:
            return _('No se pudo leer. Se queda como está')
        if self.retention == 'custom':
            _on, value, unit = self.retention_policy
            name = _backend.retention_unit_name(unit)
            return retention.unit_label(name, value) if name else str(value)
        return dict(retention.CHOICES)[self.retention]

    def _on_encrypt_toggled(self, btn):
        self.encrypt = btn.get_active()
        self._render()

    def _target(self):
        """The folder the copies really go to.

        The chosen one, except when encrypting into a folder that already has
        files: then it is a new one inside (#583). Worked out once and kept,
        so what gets created is what the pages showed.
        """
        if not self.encrypt:
            return self.destination
        known = self._encrypted_target
        if known is None or known[0] != self.destination:
            known = (self.destination, encrypted_folder_for(self.destination))
            self._encrypted_target = known
        return known[1]

    def _refresh_target(self):
        """Look again, unless the folder already shown still does."""
        if self.encrypt and not destination_is_empty_or_initialized(
                self._target()):
            self._encrypted_target = None

    def _destination_editable(self):
        return 'local' in self.backend.profile_mode()

    def _step_destination(self):
        self._title(_('Paso 3 de 3'), _('¿Dónde lo guardamos?'),
                    _('Un disco externo es la opción más segura. También vale '
                      'otro equipo de tu red (se configura en Ajustes).'))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        btn = Gtk.Button(
            label=self.destination or _('Elegir carpeta o disco…'))
        btn.add_css_class('rw-choice')
        btn.set_halign(Gtk.Align.FILL)
        btn.set_sensitive(self._destination_editable())
        btn.connect('clicked', self._choose_destination)
        box.append(btn)
        note = Gtk.Label(xalign=0, wrap=True)
        note.add_css_class('rw-wiz-sub')
        if self._destination_editable():
            self._say_destination(note)
        else:
            note.set_text(
                _('Este perfil usa el modo {mode}: el destino se cambia en '
                  'Ajustes.').format(mode=self.backend.profile_mode()))
        self.destination_note = note
        box.append(note)
        if self.encrypt and self._target() != self.destination:
            inside = Gtk.Label(
                label=_('La carpeta elegida ya tiene archivos, así que crearé '
                        'esta otra dentro para la copia cifrada. No tocaré '
                        'lo demás.'), xalign=0, wrap=True)
            inside.add_css_class('rw-wiz-sub')
            box.append(inside)
        local = self.backend.profile_mode() in ('local', 'local_gocryptfs')
        if local and _backend.can_set_up_gocryptfs():
            encrypt = Gtk.CheckButton(label=_('Cifrar la copia'))
            encrypt.set_active(self.encrypt)
            encrypt.connect('toggled', self._on_encrypt_toggled)
            box.append(encrypt)
        elif local:
            # Offering encryption here promised something that could not
            # be delivered. Said out loud rather than hidden: the option
            # disappearing with no explanation looks like a bug.
            #
            # No version number here on purpose. Saying "needs 2.0" was
            # wrong: 1.7.0 implements gocryptfs too, measured in a clean
            # container, so the advice sent people to an rc they did not
            # need (#248).
            #
            # And the sentence is about us now, not about the core (#274).
            # The previous wording blamed the core for not implementing
            # gocryptfs. It does implement it - Fedora's 1.7.0 reports
            # local_gocryptfs - and the app is what cannot drive its mount
            # API. Blaming the core sends someone hunting for a different
            # one, which would not have helped.
            # And since #275 there are two reasons, owned by two different
            # people, so the sentence is chosen rather than written here.
            missing = Gtk.Label(
                label=_backend.gocryptfs_refusal_text(),
                xalign=0, wrap=True)
            missing.add_css_class('rw-wiz-sub')
            box.append(missing)
        if self.encrypt:
            detail = Gtk.Label(label=_('Cifrado con {engine}').format(
                engine='Gocryptfs'), xalign=0)
            detail.add_css_class('rw-wiz-sub')
            box.append(detail)
            box.append(Gtk.Label(label=_('Contraseña'), xalign=0))
            self.password_entry = Gtk.PasswordEntry()
            self.password_entry.set_text(self.password)
            ui.a11y(self.password_entry, _('Contraseña del cifrado'))
            box.append(self.password_entry)
            box.append(Gtk.Label(label=_('Confirmar contraseña'), xalign=0))
            self.password_confirm = Gtk.PasswordEntry()
            self.password_confirm.set_text(self.password_confirm_value)
            ui.a11y(self.password_confirm,
                    _('Confirmar contraseña del cifrado'))
            box.append(self.password_confirm)
            for entry in (self.password_entry, self.password_confirm):
                entry.connect('changed', lambda *_: self._clear_notice())
            warning = Gtk.Label(
                label=_('Guarda la contraseña en un lugar seguro: sin ella no '
                        'podrás restaurar tus copias.'), xalign=0, wrap=True)
            warning.add_css_class('rw-wiz-sub')
            box.append(warning)
            # Not a decision to take on the user's behalf: besides the
            # keyring, the password goes to the pw-cache daemon, a separate
            # long lived process holding the plaintext.
            self.remember_check = Gtk.CheckButton(
                label=_('Recordar la contraseña en este equipo'))
            self.remember_check.set_active(self.remember_password)
            box.append(self.remember_check)
            remember_note = Gtk.Label(
                label=_('Se guarda en el llavero y en el proceso de '
                        'contraseñas de Back In Time. Si lo desactivas '
                        'tendrás que escribirla en cada copia, y las copias '
                        'programadas no podrán ejecutarse solas.'),
                xalign=0, wrap=True)
            remember_note.add_css_class('rw-wiz-sub')
            box.append(remember_note)
        self.card.append(box)

    def _say_destination(self, note):
        """Name the destination and, once measured, the room it has.

        Only the figure: whether it is enough depends on what the folders
        weigh, and finding that out took 13 s for one of them (#497).
        """
        path = self.destination
        text = _('Destino actual: {folder}').format(
            folder=self._target() or _('sin configurar'))
        note.set_text(text)
        if not path:
            return

        def done(room, error):
            # Another folder or a refusal may have been written meanwhile.
            if error or not room or not room[1] or note.get_text() != text:
                return False
            note.set_text(_('{destination} · {free} libres de {total}').format(
                destination=text, free=_backend.format_size(room[0]),
                total=_backend.format_size(room[1])))
            return False

        Worker(lambda: _backend.room_at(path), done)

    def _folder_entries(self):
        """The include list as it stands in the wizard, newest shape first."""
        return [(path, 0) for path in self.folders]

    def _choose_destination(self, btn):
        def accept(path, confirmed=False):
            self.destination = path
            if confirmed:
                self.destination_confirmed = path
            self._clear_notice()
            if self.encrypt:
                # The folder inside it, and the line about it, may change.
                self._render()
                return
            btn.set_label(path)
            self._say_destination(self.destination_note)

        def on_path(path):
            problem = _backend.destination_write_problem(path)
            if problem:
                # Said here and not three hours later as a failed backup.
                self.destination_note.set_text(problem)
                return
            source = _backend.destination_inside_include(
                path, self._folder_entries())
            if source is not None:
                ui.confirm(self, _('El destino está dentro de la copia'),
                           ui.destination_warning(path, source),
                           _('Usarla igualmente'),
                           lambda: accept(path, confirmed=True))
                return
            accept(path)

        ui.choose_folder(self, _('Carpeta de destino'), on_path)

    def _step_summary(self):
        self._title(_('Todo listo'), _('Esto es lo que haré'))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        freq = {key: title for key, title, _sub in SCHEDULE_CHOICES}
        folders = ' · '.join(os.path.basename(p.rstrip('/')) or p
                             for p in sorted(self.folders))
        rows = [(_('Carpetas'), folders or _('ninguna')),
                (_('Frecuencia'), freq.get(self.frequency, '')),
                (_('Destino'), self._target() or _('sin configurar'))]
        if self.encrypt:
            # Always Gocryptfs: it is the only setup the app has, and
            # saying EncFS on a 1.x core named an engine it was never
            # going to use.
            rows.append((_('Cifrado'), 'Gocryptfs'))
        rows.append((_('Conservación'), self._retention_text()))
        for title, value in rows:
            box.append(ui.row(title, value))
        self.card.append(box)

    def _nav(self):
        nav = Gtk.Box(spacing=10)
        nav.set_margin_top(6)

        # Leaving is the close button of the window. Nothing is written until
        # _apply(), so it saves nothing.
        if self.step == 1:
            first = Gtk.Button(label=_('Elegir otra carpeta…') if self.folders
                               else _('Elegir carpeta…'))
            first.connect('clicked', self._choose_folder)
        else:
            first = Gtk.Button(label=_('Atrás'))
            first.connect('clicked', lambda *_: self._go(self.step - 1))
        first.add_css_class('rw-soft')
        nav.append(first)

        dots = Gtk.Box(spacing=6, hexpand=True, halign=Gtk.Align.CENTER)
        dots.add_css_class('rw-wiz-dots')
        for i in range(1, 5):
            dot = Gtk.Label(label='●')
            if i == self.step:
                dot.add_css_class('on')
            dots.append(dot)
        nav.append(dots)

        next_btn = Gtk.Button(label=_('Crear mi primera copia')
                              if self.step == 4 else _('Continuar'))
        next_btn.add_css_class('rw-primary')
        next_btn.connect('clicked', lambda *_: self._go(self.step + 1))
        # The encrypted setup runs in a worker and leaves this screen up, so
        # the button has to say no while it works.
        next_btn.set_sensitive(
            not self._applying and bool(self.step != 1 or self.folders))
        self.next_button = next_btn
        nav.append(next_btn)

        self.card.append(nav)

    def _go(self, step):
        if step >= 5:
            if self._apply() is not True:
                return
            if self.encrypt:
                # The encrypted setup runs in a worker and advances by itself
                return
        if self.step == 3 and step == 4 and not self._destination_ready():
            # Said on the page where it can be put right (#583).
            return
        self.step = step
        self._render()

    # -------------------------------------------------------------- finish
    def _config_snapshot(self, with_destination=True):
        """What the apply is about to overwrite, so a refusal can undo it.

        The file promises that nothing is written until _apply(), and a
        refused _apply() used to break that promise: setInclude(),
        setScheduleMode() and setRemoveOldSnapshots() had already landed in
        the in-memory Config when ui.save() answered that none of it could
        be written, and the next save by any other screen would have
        persisted them. The retention is the one that matters - it replaced
        an existing «10 years» with «2 years», which decides when snapshots
        get deleted (#463).

        Not transplantable from backend._save_config(), which re-reads
        instead: _reload_config() is konfig.Konfig().load(), which only
        exists on 2.0, and 1.5.5 and 1.7.0 are exactly the engines whose
        save() returns False.

        ``with_destination`` is False for the encrypted branch, where the
        destination belongs to setup_local_gocryptfs()'s own rollback -
        putting it back from here would undo half of a setup that worked.
        """
        def ask(read):
            try:
                return read()
            except Exception:  # noqa: BLE001
                return _UNREAD

        snapshot = {
            'include': ask(lambda: [(path, ftype)
                                    for path, ftype in self.cfg.include()]),
            'schedule': ask(self.cfg.scheduleMode),
            'retention': ask(self.cfg.removeOldSnapshots),
        }
        if with_destination:
            snapshot['destination'] = ask(self.backend.destination_path)
        return snapshot

    def _restore_config(self, snapshot):
        """Put back what _config_snapshot() read, after a refused apply."""
        writers = {
            'include': lambda value: self.cfg.setInclude(value),
            'schedule': lambda value: self.cfg.setScheduleMode(value),
            'retention': lambda value: self.cfg.setRemoveOldSnapshots(*value),
            # `or ''`: destination_path() answers None for a destination
            # that was never set, and handing that straight back raises
            # «TypeError: option values must be strings». Measured: '' is
            # accepted and reads back as None, so it is the same answer.
            'destination': lambda value: self.backend.set_destination_path(
                value or ''),
        }
        for name, value in snapshot.items():
            if value is _UNREAD:
                # Never read, so there is nothing truthful to put back, and
                # writing a guess would be worse than leaving it alone.
                continue
            try:
                writers[name](value)
            except Exception:  # noqa: BLE001
                # Deliberate, unlike the `pass` of #458: this runs on the
                # way to telling the user the save failed, and that is the
                # message they need. A rollback that cannot finish must not
                # replace it, nor stop the other three from being undone.
                #
                # It is only safe because the tests assert the values that
                # came back rather than the calls that were made: this
                # `continue` did hide a real TypeError while this was being
                # written, and what caught it was a failing assertion about
                # the destination, not an exception anybody saw.
                continue

    def _destination_ready(self):
        """Whether the destination will do. Says what is wrong when not."""
        if self._destination_editable() and not self.destination:
            self._toast(_('Elige un destino para las copias'))
            return False
        if self._destination_editable() and self.destination:
            # Checked again here and not only at the chooser: the folder
            # list can be changed after the destination was picked by going
            # back a step, and that is exactly the case nobody notices.
            source = _backend.destination_inside_include(
                self.destination, self._folder_entries())
            if source is not None and \
                    self.destination_confirmed != self.destination:
                self._toast(
                    _('El destino está dentro de «{folder}», que vas a '
                      'respaldar. Elige una carpeta fuera, o vuelve a '
                      'elegirla para confirmar.').format(folder=source))
                return False
        if self._destination_editable() and self.destination \
                and not self.encrypt:
            # Probed here and not only at the chooser: self.destination also
            # comes from _preselect(), which reads it straight out of the
            # stored configuration, and the wizard can be reopened at any
            # time, so a destination that has since gone read-only reaches
            # this point without the chooser ever having seen it (#461).
            #
            # Above the writes below rather than next to
            # set_destination_path(): bailing out from inside that try would
            # leave setInclude() and setScheduleMode() in the configuration
            # the app is holding, with nothing saved to disk (#458).
            #
            # Not for the encrypted branch: destination_write_problem()
            # refuses a folder that is not there - «a typo must be reported,
            # not turned into a new empty directory» - while the encrypted
            # setup creates it on purpose, through write_probe()'s
            # mkdir(parents=True, exist_ok=True). That branch has its own
            # checks and reports its own failures through _apply_done().
            problem = _backend.destination_write_problem(self.destination)
            if problem:
                self._toast(problem)
                return False
        if self.encrypt:
            target = self._target()
            unreadable = destination_unreadable(target)
            if unreadable is not None:
                # Same distinction as the settings dialog: this is the
                # last step of the first run, and the button used to do
                # nothing at all here (#438).
                self._toast(
                    _('No se puede abrir la carpeta de destino: {error}')
                    .format(error=unreadable.strerror or unreadable))
                return False
            problem = _backend.destination_filesystem_problem(target)
            if problem:
                self._toast(problem)
                return False
            if not destination_is_empty_or_initialized(target):
                self._toast(
                    _('Elige una carpeta nueva o vacía para cifrar'))
                return False
            password = self.password_entry.get_text()
            if not password:
                self._toast(_('Escribe una contraseña para el cifrado'))
                return False
            if password != self.password_confirm.get_text():
                self._toast(_('Las contraseñas no coinciden'))
                return False
        return True

    def _apply(self):
        if self._applying or self._applied:
            # The encrypted branch leaves the summary up while its worker
            # runs, so a second click used to pass every validation again
            # and start a second setSnapshotsMode/save()/MountManager.mount()
            # on the same destination.
            return False
        if not self.folders:
            self._toast(_('Elige al menos una carpeta'))
            return False
        if not self._destination_ready():
            return False
        if self.encrypt:
            # gocryptfs -init plus a FUSE mount measured at 1.7 s: on the main
            # loop it froze the wizard with a modal dialog open.
            self._apply_password = self.password_entry.get_text()
            self._toast(_('Preparando el cifrado…'))
            self._applying = True
            if getattr(self, 'next_button', None) is not None:
                self.next_button.set_sensitive(False)
            Worker(self._apply_encrypted, self._apply_done)
            return True
        snapshot = self._config_snapshot()
        try:
            entries = self._include_entries()
            if entries is None:
                self._toast(
                    _('No se pudo leer la lista de carpetas de este perfil: '
                      'no se ha cambiado para no borrar las que no se han '
                      'podido leer'))
            else:
                self.cfg.setInclude(entries)
            const = SCHEDULE_CONST.get(self.frequency, 'DISABLED')
            mode = getattr(self.cfg, const, self.cfg.NONE)
            self.cfg.setScheduleMode(mode)
            if self.retention_chosen:
                retention.store_choice(self.cfg, self.retention)
            if self._destination_editable() and self.destination:
                self.backend.set_destination_path(self.destination)
            if not ui.save(self.cfg):
                self._restore_config(snapshot)
                self._toast(_('No se pudo guardar la configuración'))
                return False
            self._applied = True
        except Exception as exc:  # noqa: BLE001
            # The other failure of the same try: setInclude() succeeds and
            # the next write raises, leaving the first one behind.
            self._restore_config(snapshot)
            self._toast(_('No se pudo guardar: {error}').format(error=exc))
            return False
        Worker(self.backend.apply_automation, lambda *_: None)
        return True

    def _apply_encrypted(self):
        """Slow half of the apply: gocryptfs setup plus the config writes.

        The setup goes first. It can refuse for half a dozen reasons (not a
        local profile, a profile that already has snapshots, a destination
        that is not empty, gocryptfs missing, a failed write probe) and its
        own rollback only restores mode, path and password: includes,
        schedule and retention written before it would have stayed changed
        in the in-memory Config, for the next save by any other screen to
        persist. The file promises that nothing is written until _apply().

        Ordering it that way closed that hole for a setup that refuses. It
        did not close it for the save below refusing, which is the one
        failure this branch shares with the plain one, hence the rollback
        (#463). Without the destination: that one is the setup's to own,
        and putting it back here would undo half of a setup that worked.
        """
        snapshot = self._config_snapshot(with_destination=False)
        try:
            return self._apply_encrypted_writes()
        except Exception:
            self._restore_config(snapshot)
            raise

    def _apply_encrypted_writes(self):
        """The writes themselves, so the rollback above wraps all of them."""
        self.backend.setup_local_gocryptfs(
            self._target(), self._apply_password,
            save_in_keyring=self.remember_password and bool(getattr(
                _backend.tools, 'KEYRING_SUPPORTED', False)),
            use_ram_cache=self.remember_password)
        entries = self._include_entries()
        if entries is not None:
            self.cfg.setInclude(entries)
        const = SCHEDULE_CONST.get(self.frequency, 'DISABLED')
        mode = getattr(self.cfg, const, self.cfg.NONE)
        self.cfg.setScheduleMode(mode)
        if self.retention_chosen:
            retention.store_choice(self.cfg, self.retention)
        # The unencrypted branch saves; this one used to rely on the save
        # inside setup_local_gocryptfs, which runs before these writes.
        if not ui.save(self.cfg):
            raise RuntimeError(_('No se pudo guardar la configuración'))
        return True

    def _apply_done(self, result, error):
        self._applying = False
        if error or not result:
            self._toast(_('No se pudo preparar el cifrado: {error}').format(
                error=error or _('sin detalle')))
            if getattr(self, 'next_button', None) is not None:
                self.next_button.set_sensitive(True)
            return False
        self._applied = True
        Worker(self.backend.apply_automation, lambda *_: None)
        self.step = 5
        self._render()
        return False

    def _step_progress(self):
        self._title(_('Trabajando'), _('Primera copia en marcha'),
                    _('Los archivos que no cambian no se duplican: solo se '
                      'enlazan.'))
        self.bar = Gtk.ProgressBar(show_text=False)
        self.bar.set_pulse_step(0.08)
        self.card.append(self.bar)
        self.file_label = Gtk.Label(label=_('Preparando…'), xalign=0,
                                    wrap=True)
        self.file_label.add_css_class('rw-wiz-sub')
        self.card.append(self.file_label)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self.stop_btn = Gtk.Button(label=_('Parar la copia'))
        self.stop_btn.add_css_class('rw-danger')
        self.stop_btn.connect('clicked', self._stop_backup)
        buttons.append(self.stop_btn)
        self.card.append(buttons)

        if self.backend.busy_backup:
            self._fail(
                _('Ya hay otra copia en curso. Espera a que termine.'))
            return
        self._newest_before = None
        self._fresh_after = []
        self._running = True
        self.backend.busy_backup = True
        self.backend.busy_owner = 'wizard'
        self._pulse = GLib.timeout_add(400, self._tick)

        def work():
            # Asked here rather than above because list_snapshots() enters
            # `with self.mounted()` and scans the destination, and the
            # destination was configured seconds ago in this very wizard -
            # if it is remote, this is the first and slowest time anything
            # mounts it. On the UI thread it held the window for the whole
            # call, and the pulse below had not been installed yet, so the
            # first backup opened with a frozen window and a still bar.
            # _done runs after this returns, so it still sees the value.
            self._newest_before = _backend.newest_snapshot_path(
                self.backend.list_snapshots())
            try:
                return self.backend.take_snapshot()
            finally:
                # The same question _done used to ask on the UI thread, and
                # it has to be asked whether or not the backup raised: the
                # point of it is finding out whether a snapshot was left
                # behind anyway. In the `finally` so a failure still answers.
                self._fresh_after = self.backend.list_snapshots()

        Worker(work, self._done)

    def _tick(self):
        self.bar.pulse()
        try:
            message = self.backend.take_snapshot_message()
            if message and message[1]:
                self.file_label.set_text(message[1][-110:])
        except Exception:  # noqa: BLE001
            pass
        return True

    def _stop_backup(self, *_args):
        self._stop_requested = True
        self._stop_attempts = 0
        if hasattr(self, 'file_label'):
            self.file_label.set_text(_('Deteniendo la copia…'))
        if hasattr(self, 'stop_btn'):
            self.stop_btn.set_sensitive(False)
        self._attempt_stop()
        if self._escalate_source is None:
            self._escalate_source = GLib.timeout_add_seconds(
                6, self._escalate_stop)

    def _attempt_stop(self):
        if not self._stop_requested or not self._running:
            return False
        if not self.backend.stop_snapshot() and self._stop_attempts < 4:
            self._stop_attempts += 1
            GLib.timeout_add(1000, self._attempt_stop)
        return False

    def _escalate_stop(self):
        self._escalate_source = None
        if self._running and self._stop_requested:
            import signal
            self.backend.stop_snapshot(signal.SIGKILL)
        return False

    def _done(self, error_message, error):
        self._stop_pulse()
        self._running = False
        if self._escalate_source is not None:
            GLib.source_remove(self._escalate_source)
            self._escalate_source = None
        if self.backend.busy_owner == 'wizard':
            self.backend.busy_backup = False
            self.backend.busy_owner = None
        stopped = getattr(self, '_stop_requested', False)
        fresh = self._fresh_after
        created = _backend.snapshot_was_created(
            self._newest_before, fresh)
        discard_error = None
        if stopped and created:
            newest = fresh[0]
            if getattr(newest, 'failed', False):
                try:
                    self.backend.delete_snapshot(newest)
                    created = False
                except Exception as exc:  # noqa: BLE001
                    # `created = False` lives inside this try, and
                    # delete_snapshot() raises on purpose when the engine
                    # removed nothing, so the one case caught here is the
                    # one where `created` must not stay True. With a bare
                    # `pass` it did, and a first backup the user stopped,
                    # whose leftover could not be deleted, was announced as
                    # «Primera copia terminada» - full bar, and the wizard
                    # closing itself over a destination it had just failed
                    # to clean up (#459).
                    discard_error = str(exc)

        # notify after discarding the partial snapshot, or the window would
        # list a point that no longer exists on disk
        self._notify()
        if self._closing:
            if discard_error:
                # #459 gave this answer to the user who presses «Parar la
                # copia»; «Detener y salir» reaches the same discard and
                # used to drop it, because this branch is answered above
                # the discard_error one below. _fail() is no use here - it
                # writes into a file_label that is about to be destroyed,
                # and staying open would refuse the exit that was asked
                # for - so it goes to whoever opened the wizard, in the
                # sentence window.py already uses for this (#466).
                self._report_problem(
                    _('No se pudo descartar la copia parcial: {error}')
                    .format(error=discard_error))
            self.close()
            return
        if stopped and not created:
            self._fail(_('Copia detenida. No se guardó nada.'))
            return
        if discard_error:
            # Composed with what the engine said rather than repeating it:
            # its own message already names the two usual causes, a
            # read-only destination and missing permissions.
            self._fail(_('Copia detenida, pero la copia incompleta sigue en '
                         'el destino. {error}').format(error=discard_error))
            return
        if error or error_message:
            detail = str(error or error_message)
            self._fail(_('La primera copia falló: {detail}').format(
                detail=detail[:300]))
            return

        self.stop_btn.set_visible(False)
        self.bar.set_fraction(1.0)
        self.file_label.set_text(_('Primera copia terminada'))
        GLib.timeout_add(900, self._close_after)

    def _fail(self, message):
        # Nothing left to stop.
        self.stop_btn.set_visible(False)
        self.bar.set_fraction(0.0)
        self.file_label.set_text(message)
        row = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        retry = Gtk.Button(label=_('Reintentar'))
        retry.add_css_class('rw-primary')
        retry.connect('clicked', lambda *_: self._retry())
        close = Gtk.Button(label=_('Cerrar'))
        close.add_css_class('rw-soft')
        close.connect('clicked', lambda *_: self.close())
        row.append(close)
        row.append(retry)
        self.card.append(row)

    def _retry(self):
        self._stop_requested = False
        self.step = 5
        self._render()

    def _stop_pulse(self):
        if self._pulse is not None:
            GLib.source_remove(self._pulse)
            self._pulse = None

    def _report_problem(self, message):
        """Hand a message to whoever opened this wizard.

        For the one case where the wizard knows something the user needs
        and is closing, so it cannot show it itself.
        """
        if not self.on_problem:
            return
        try:
            self.on_problem(message)
        except Exception:  # noqa: BLE001
            # Deliberate: this runs on the way to honouring a close the
            # user asked for, and a channel that cannot deliver must not
            # keep the window open instead. Safe only next to tests that
            # assert the window did close (#466).
            pass

    def _notify(self):
        if self._applied and self.on_done:
            callback, self.on_done = self.on_done, None
            try:
                callback()
            except Exception:  # noqa: BLE001
                pass

    def _close_after(self):
        self._closed_after_run = True
        self._notify()
        self.close()
        return False

    def _on_close_request(self, *_args):
        if not self._running:
            self._notify()
            return False
        dialog = ui.alert_class()(
            heading=_('La primera copia sigue en marcha'),
            body=_('Si cierras ahora, la copia se quedará a medias.'))
        dialog.add_response('cancel', _('Cancelar'))
        dialog.add_response('stop', _('Detener y salir'))
        dialog.set_response_appearance('stop',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response('cancel')

        def on_response(_d, response):
            if response != 'stop':
                return
            # keep _running True so the stop keeps retrying and escalating;
            # _done closes the window after discarding the partial snapshot
            self._closing = True
            self._stop_backup()

        dialog.connect('response', on_response)
        ui.present_dialog(dialog, self)
        return True

    def _include_entries(self):
        """The list of folders to write, or None if it must not be written.

        `preserved` carries the entries this assistant does not manage, and
        with the stored list unreadable it is empty, so writing would delete
        folders nobody has seen. Refusing leaves the chosen folders unset,
        which is why the caller says so rather than failing quietly: the
        repair belongs in the config file, not in a blind overwrite (#415).
        """
        if getattr(self, 'include_unreadable', False):
            return None
        entries, seen = [], set()
        for item in self.preserved + [(p, 0) for p in sorted(self.folders)]:
            if item in seen:
                continue
            seen.add(item)
            entries.append(item)
        return entries

    def _toast(self, message):
        """Say it under the buttons. One message at a time (#585)."""
        if self._notice is None:
            self._notice = Gtk.Label(xalign=0, wrap=True)
            self._notice.add_css_class('rw-wiz-sub')
            self.card.append(self._notice)
        self._notice.set_text(message)

    def _clear_notice(self):
        if self._notice is not None:
            self.card.remove(self._notice)
            self._notice = None
