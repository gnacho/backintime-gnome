"""Restore, log-view and diff dialogs."""
import difflib
import collections
import os

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk  # noqa: E402

from . import backend as _backend  # noqa: E402
from bitgnome import ui as _ui  # noqa: E402
from bitgnome.i18n import _, ngettext  # noqa: E402


class ProgressDialog(Adw.Window):
    """What a long operation shows while it runs: stage, stop, background.

    The backup had this and the restore had nothing but a toast, even
    though the restore is the one that *writes over the user's files*. The
    shell is the same for both, so it lives here once; what differs stays
    with the caller, which owns the timers and knows what stopping costs.

    Not modal and closing it does not stop the work: both operations keep
    running in the background on purpose.
    """

    def __init__(self, parent, title, stage, stop_label, note=None):
        super().__init__(transient_for=parent, modal=False, title=title,
                         default_width=440, resizable=False)
        _ui.apply_theme(self)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(24)
        box.set_margin_bottom(20)
        box.set_margin_start(24)
        box.set_margin_end(24)

        self.spinner = Gtk.Spinner(spinning=True, width_request=32,
                                   height_request=32,
                                   halign=Gtk.Align.CENTER)
        box.append(self.spinner)

        self.stage = Gtk.Label(label=stage)
        self.stage.set_wrap(True)
        self.stage.set_max_width_chars(52)
        box.append(self.stage)

        # Hidden until there is a real percentage: an empty bar reads as a
        # copy that is not advancing.
        self.bar = Gtk.ProgressBar(show_text=True, visible=False)
        box.append(self.bar)

        if note:
            self.note = Gtk.Label(label=note)
            self.note.set_wrap(True)
            self.note.set_max_width_chars(52)
            self.note.add_css_class('dim-label')
            self.note.add_css_class('caption')
            box.append(self.note)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self.stop_btn = Gtk.Button(label=stop_label)
        self.stop_btn.add_css_class('rw-danger')
        self.background_btn = Gtk.Button(label=_('Seguir en segundo plano'))
        self.background_btn.add_css_class('rw-soft')
        buttons.append(self.stop_btn)
        buttons.append(self.background_btn)
        box.append(buttons)
        self.set_content(box)

        # The names the window and its tests already use.
        self.bit_stop_btn = self.stop_btn
        self.bit_background_btn = self.background_btn

    def set_stage(self, text):
        self.stage.set_text(text)

    def set_percent(self, percent, detail=''):
        """Show the bar, or leave it hidden when there is no number."""
        if percent is None:
            return
        self.bar.set_fraction(max(0, min(100, percent)) / 100)
        self.bar.set_text(detail or f'{percent}%')
        self.bar.set_visible(True)

    def stopping(self, text):
        """Said once: the buttons go dead and the spinner keeps turning."""
        self.set_stage(text)
        self.stop_btn.set_sensitive(False)
        self.background_btn.set_sensitive(False)


class RestoreDialog(Adw.Window):
    """Options dialog for restoring paths from a snapshot."""

    def __init__(self, parent, backend, sid, rel_path, other_location=False):
        super().__init__(transient_for=parent, modal=True, title=_('Restaurar'),
                         default_width=460)
        _ui.apply_theme(self)
        self.backend = backend
        self.sid = sid
        self.rel = rel_path
        self.on_confirm = None

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(20)
        box.set_margin_bottom(16)
        box.set_margin_start(20)
        box.set_margin_end(20)
        self.set_content(box)

        head = Gtk.Box(spacing=12)
        img = Gtk.Image(icon_name='edit-undo-symbolic', pixel_size=32)
        img.add_css_class('accent')
        head.append(img)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        title = Gtk.Label(
            label=_('Restaurar «{name}»').format(
                name=os.path.basename(rel_path)), xalign=0)
        title.add_css_class('title-3')
        try:
            snap_name = sid.displayName
        except Exception:  # noqa: BLE001
            snap_name = str(sid)
        sub = Gtk.Label(
            label=_('Desde la instantánea «{name}»').format(name=snap_name),
            xalign=0)
        sub.add_css_class('dim-label')
        labels.append(title)
        labels.append(sub)
        head.append(labels)
        box.append(head)

        dest_group = Adw.PreferencesGroup(title=_('Destino'))
        self.orig_check = Gtk.CheckButton(label=_('Ubicación original'))
        self.orig_check.set_active(not other_location)
        orig_row = Adw.ActionRow(title=_('Ubicación original'),
                                 subtitle=rel_path if rel_path.startswith('/') else '/' + rel_path)
        orig_row.add_prefix(self.orig_check)
        orig_row.set_activatable_widget(self.orig_check)
        dest_group.add(orig_row)

        self.other_check = Gtk.CheckButton(group=self.orig_check)
        self.other_check.set_active(other_location)
        self.other_row = Adw.ActionRow(title=_('Otra carpeta…'))
        self.other_entry = Gtk.Entry(placeholder_text=_('/ruta/destino'),
                                     hexpand=True, valign=Gtk.Align.CENTER,
                                     sensitive=other_location)
        self.other_check.connect('toggled', lambda b:
                                 self.other_entry.set_sensitive(b.get_active()))
        self.other_row.add_prefix(self.other_check)
        self.other_row.add_suffix(self.other_entry)
        self.other_row.set_activatable_widget(self.other_check)
        dest_group.add(self.other_row)
        box.append(dest_group)

        opts = Adw.PreferencesGroup(title=_('Opciones'))
        self.sw_backup = self._switch_row(
            opts, _('Crear copia de los archivos existentes'),
            _('Renombra los actuales a archivo.backup.YYYYMMDD'), True)
        self.sw_only_new = self._switch_row(
            opts, _('Restaurar solo archivos nuevos o más recientes'),
            _('Equivale a rsync --update'), False)
        self.sw_delete = self._switch_row(
            opts, _('Eliminar archivos que no están en la instantánea'),
            _('Peligroso: borra archivos posteriores a la copia'), False)
        box.append(opts)

        btns = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label=_('Cancelar'))
        cancel.connect('clicked', lambda *_: self.close())
        self.ok_btn = Gtk.Button(label=_('Restaurar'))
        self.ok_btn.connect('clicked', self._confirm)
        btns.append(cancel)
        btns.append(self.ok_btn)
        box.append(btns)
        # The switch turns the restore into rsync --delete over the original
        # location, which removes everything created since the snapshot. The
        # button has to look like what it does; the rest of the app already
        # does this (wizard.py uses ResponseAppearance.DESTRUCTIVE).
        self.sw_delete.connect('notify::active',
                               lambda *_a: self._update_ok_appearance())
        self._update_ok_appearance()

    def _update_ok_appearance(self):
        destructive = self.sw_delete.get_active()
        self.ok_btn.remove_css_class(
            'suggested-action' if destructive else 'destructive-action')
        self.ok_btn.add_css_class(
            'destructive-action' if destructive else 'suggested-action')

    def _switch_row(self, group, title, subtitle, active):
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        sw = Gtk.Switch(active=active, valign=Gtk.Align.CENTER)
        row.add_suffix(sw)
        row.set_activatable_widget(sw)
        group.add(row)
        return sw

    def _confirm(self, *_args):
        restore_to = ''
        if self.other_check.get_active():
            restore_to = self.other_entry.get_text().strip()
            if not restore_to:
                self.other_entry.add_css_class('error')
                self.other_entry.set_placeholder_text(
                    _('Elige una carpeta de destino'))
                return
            # Typed by hand - there is no browse button here - and handed
            # to rsync by the engine with no shell, so `~` is expanded by
            # nobody and a relative path resolves against this process's
            # working directory. Measured: a relative path *succeeds*
            # there, and `_restore_misses()` joins the same relative path
            # and finds it, so the restore is reported as done while the
            # files are not where they were asked for (#472).
            expanded = os.path.expanduser(restore_to)
            if expanded != restore_to:
                # Shown, not just used: the folder about to be written to,
                # and named by the delete confirmation, has to be the one
                # on screen.
                self.other_entry.set_text(expanded)
                restore_to = expanded
            if not os.path.isabs(restore_to):
                self.other_entry.add_css_class('error')
                # On the row rather than the placeholder: what was typed
                # stays - throwing away a long path to make room for the
                # complaint is a worse answer - and a placeholder behind
                # text says nothing.
                self.other_row.set_subtitle(
                    _('Escribe la ruta completa, empezando por «/»'))
                return
            overlap = self._destination_overlap(restore_to)
            if overlap is not None:
                self.other_entry.add_css_class('error')
                self.other_row.set_subtitle(
                    _('Ahí están tus copias: restaurar con borrado las '
                      'eliminaría todas')
                    if overlap in ('same', 'above') else
                    _('Esa carpeta está dentro del destino de las copias'))
                return
            self.other_row.set_subtitle('')
            self.other_entry.remove_css_class('error')
        if self.sw_delete.get_active():
            # Everything else here is recoverable; this one is not. Asking
            # once, in the same dialog that offers the switch, was not
            # asking: the switch can be flipped and the button pressed
            # without ever reading its subtitle.
            self._ask_before_deleting(restore_to)
            return
        self._do_restore(restore_to)

    def _destination_overlap(self, restore_to):
        """Whether ``restore_to`` lands on this profile's snapshot store.

        Skipped for SSH profiles: there the destination is a path on the
        other machine, and a local folder of the same name is a different
        place. Comparing them would refuse a restore that is perfectly
        safe, which is worse than the warning is worth (#473).

        The backend is asked rather than trusted to exist: this dialog is
        built with whatever backend the caller has, and a profile whose
        destination cannot be read answers None, which is "no overlap
        known" and must not become "overlap".
        """
        backend = getattr(self, 'backend', None)
        if backend is None:
            return None
        try:
            if 'ssh' in str(backend.profile_mode()):
                return None
            destination = backend.destination_path()
        except Exception:                     # noqa: BLE001
            return None
        return _backend.restore_overlaps_destination(restore_to, destination)

    def _ask_before_deleting(self, restore_to):
        where = restore_to or (self.rel if self.rel.startswith('/')
                               else '/' + self.rel)
        body = _('Se borrará de {where} todo lo que no esté en la '
                 'instantánea, incluido lo que hayas creado después de la '
                 'copia. Esto no se puede deshacer.').format(where=where)
        if not self.sw_backup.get_active():
            body += '\n\n' + _('Además has desactivado la copia de '
                               'seguridad de los archivos existentes, así '
                               'que no quedará ningún archivo .backup.')
        dialog = _ui.alert_class()(
            heading=_('¿Borrar los archivos que no están en la '
                      'instantánea?'),
            body=body)
        dialog.add_response('cancel', _('Cancelar'))
        dialog.add_response('restore', _('Restaurar y borrar'))
        dialog.set_response_appearance('restore',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        dialog.connect(
            'response',
            lambda _dlg, response: (self._do_restore(restore_to)
                                    if response == 'restore' else None))
        # Kept so a test can answer it; nothing else reads it. It matters
        # more than usual here: this is the only confirmation standing
        # between a click and deleting the user's files, so the suite
        # answers this object rather than hunting for a window.
        self._delete_confirmation = dialog
        _ui.present_dialog(dialog, self)

    def _do_restore(self, restore_to):
        if self.on_confirm:
            self.on_confirm(self.sid, self.rel, restore_to,
                            self.sw_delete.get_active(),
                            self.sw_backup.get_active(),
                            self.sw_only_new.get_active())
        self.close()


class LogViewDialog(Adw.Window):
    """Snapshot log viewer with level filter."""

    def __init__(self, parent, backend, source=None, title=None):
        """Show ``source``, or the snapshot log when none is given.

        A restore is not written to the snapshot log: the engine logs it
        through logger.info(), so the «Ver registro» offered after a
        restore that brought nothing back used to open the log of the last
        backup, with not one line about what had just failed (#448).
        """
        super().__init__(transient_for=parent, modal=False,
                         title=title or _('Registro de instantáneas'),
                         default_width=760, default_height=520)
        self.backend = backend
        self.source = source
        self.filter = 'all'
        _ui.apply_theme(self)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_content(box)

        header = Adw.HeaderBar()
        chips = Gtk.Box(spacing=6)
        chips.set_margin_start(6)
        self.chip_buttons = {}
        for key, label in (('all', _('Todo')), ('I', _('Info')),
                           ('W', _('Avisos')), ('E', _('Errores'))):
            b = Gtk.ToggleButton(label=label)
            b.add_css_class('pill')
            if key == 'all':
                b.set_active(True)
            b.connect('toggled', self._on_chip, key)
            chips.append(b)
            self.chip_buttons[key] = b
        header.pack_start(chips)
        box.append(header)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.view = Gtk.TextView(editable=False, monospace=True,
                                 top_margin=10, bottom_margin=10,
                                 left_margin=12, right_margin=12)
        self.view.add_css_class('osd')
        scroll.set_child(self.view)
        box.append(scroll)

        # Created once, here, rather than on every _fill(): the buffer keeps
        # its tag table across set_text(), so pressing a filter chip used to
        # add 'i' and 'e' again and GTK answered with "A tag named 'i' is
        # already in the tag table" and then a gtk_text_buffer_apply_tag
        # assertion, after which info and error lines lost their colour.
        buffer = self.view.get_buffer()
        self._tags = {
            'I': self._tag(buffer, 'i', '#8ad8a0'),
            'W': self._tag(buffer, 'w', '#f8d07a'),
            'E': self._tag(buffer, 'e', '#ff8a8a'),
        }

        self._load()

    @staticmethod
    def _tag(buffer, name, colour):
        """The tag, creating it only if this buffer has none by that name."""
        return (buffer.get_tag_table().lookup(name)
                or buffer.create_tag(name, foreground=colour))

    def _on_chip(self, btn, key):
        if not btn.get_active():
            return
        self.filter = key
        for k, b in self.chip_buttons.items():
            if k != key:
                b.set_active(False)
        self._load()

    #: How many lines are painted at most.
    #:
    #: Measured here, painting with insert_with_tags line by line:
    #:
    #:      5 000 ->  40 ms      50 000 -> 264 ms
    #:     10 000 ->  69 ms     100 000 -> 534 ms
    #:     20 000 -> 141 ms   1 000 000 -> 5 580 ms
    #:
    #: 20 000 keeps it under the tenth of a second where a window starts
    #: to feel stuck, and is already far more log than anyone reads. The
    #: engine's default log level is 3, which records every file, so the
    #: first copy of a home directory is the large end of that table
    #: rather than the small one (#366).
    MAX_LINES = 20000

    @staticmethod
    def _level(line):
        """'E', 'W' or 'I' for a log line.

        rsync writes its own verdict in lower case and without a level
        marker - «rsync error: some files/attrs were not transferred ...
        (code 23)» - so in a restore log the one line that explains the
        failure was filed as information and the «Errores» chip hid it
        (#448).
        """
        if line.startswith('[E]') or 'ERROR' in line \
                or line.startswith('rsync error'):
            return 'E'
        if line.startswith('[W]') or 'WARNING' in line \
                or line.startswith('rsync warning'):
            return 'W'
        return 'I'

    def _read(self):
        """Read and filter the log. Runs on the worker thread.

        This used to be ``Worker(self.backend.snapshot_log, ...)``, and
        snapshot_log is a *generator function*, so the thread returned a
        generator without reading anything and the whole read happened in
        _fill, on the main loop. Measured: the callback ran on the main
        thread and the window was unresponsive for the duration (#366).

        Filtered here rather than while painting so the chips keep
        answering about the whole log. Each chip press reloads, so the
        work is done again with the new filter instead of being done once
        over an already-truncated view - a cap that silently changed what
        «Errores» means would be worse than no cap.

        Returns ``(lines, total)`` with the *last* MAX_LINES of them: a
        copy that went wrong went wrong at the end.
        """
        kept = collections.deque(maxlen=self.MAX_LINES)
        total = 0
        # Every line the log had, before the filter. `total` answers about
        # the chip; this answers about the file, and "the log is empty" is
        # a claim about the file - with the chip's count it would have said
        # "empty" for a log full of info lines under «Errores».
        seen = 0
        wanted = self.filter
        for line in (self.source() if self.source is not None
                     else self.backend.snapshot_log()):
            seen += 1
            level = self._level(line)
            if wanted != 'all' and level != wanted:
                continue
            total += 1
            kept.append((line, level))
        # Asked on the worker thread, with the read, because it opens the
        # file: see Backend.snapshot_log_problem for why the read itself
        # cannot answer this.
        problem = None
        try:
            if self.source is None:
                problem = self.backend.snapshot_log_problem()
        except Exception:                 # noqa: BLE001
            # A viewer that cannot even check must still show the log.
            problem = None
        if problem is None and not seen:
            problem = ('empty', None)
        return list(kept), total, problem

    def _load(self):
        buf = self.view.get_buffer()
        buf.set_text(_('cargando…'))
        from bitgnome.backend import Worker
        token = getattr(self, '_load_token', 0) + 1
        self._load_token = token
        Worker(self._read,
               lambda result, error: self._fill(result, error, token))

    def _fill(self, result, error, token):
        if token != getattr(self, '_load_token', 0):
            return False
        buf = self.view.get_buffer()
        buf.set_text('')
        tags = self._tags
        end = buf.get_end_iter()
        if error or result is None:
            lines, total, problem = [(_('No se pudo leer el registro: '
                                       '{error}').format(error=error), 'E')], \
                0, None
        else:
            lines, total, problem = result
        if problem is not None:
            # Said outside the filter, like the truncation notice below and
            # for the same reason: no chip may turn a read that failed into
            # an empty panel. The engine's own message for this arrives as
            # an Info line and "Errores" drops it (#404).
            kind, detail = problem
            if kind == 'missing':
                notice, tag = _('Todavía no hay registro: no se ha hecho '
                                'ninguna copia aún'), 'W'
            elif kind == 'empty':
                # Readable and genuinely empty, which is neither of the
                # other two.
                notice, tag = _('El registro está vacío'), 'W'
            else:
                notice, tag = _('No se pudo leer el registro: {error}')\
                    .format(error=detail), 'E'
            buf.insert_with_tags(end, notice + '\n\n', tags.get(tag))
            end = buf.get_bounds()[1]
        if total > len(lines):
            # Said out loud rather than truncated quietly. The problem
            # with a limit is not that it exists (#354).
            buf.insert_with_tags(
                end,
                _('Mostrando las últimas {shown} líneas de {total}.')
                .format(shown=len(lines), total=total) + '\n\n',
                tags.get('W'))
            end = buf.get_bounds()[1]
        for line, level in lines:
            buf.insert_with_tags(end, line + '\n', tags.get(level))
            end = buf.get_bounds()[1]
        return False


class DiffDialog(Adw.Window):
    """Unified diff between the file in a snapshot and the previous one
    (or the live file when comparing «Ahora»)."""

    def __init__(self, parent, sid, rel_path, prev_sid):
        name = os.path.basename(rel_path.rstrip('/')) or rel_path
        super().__init__(transient_for=parent, modal=False,
                         title=_('Cambios - {name}').format(name=name),
                         default_width=820, default_height=560)
        _ui.apply_theme(self)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_content(box)
        box.append(Adw.HeaderBar())

        scroll = Gtk.ScrolledWindow(vexpand=True)
        view = Gtk.TextView(editable=False, monospace=True,
                            top_margin=8, bottom_margin=8,
                            left_margin=10, right_margin=10)
        scroll.set_child(view)
        box.append(scroll)
        buf = view.get_buffer()
        tag_add = buf.create_tag('add', background='rgba(46,194,126,0.25)')
        tag_del = buf.create_tag('del', background='rgba(224,27,36,0.22)')
        tag_h = buf.create_tag('h', foreground='#7aa2d8')

        def snapshot_path(snap, rel):
            return snap.pathBackup(rel) if rel else snap.pathBackup()

        try:
            new_path = snapshot_path(sid, rel_path)
        except Exception:  # noqa: BLE001
            new_path = None
        old_path = None
        if prev_sid is not None:
            try:
                old_path = snapshot_path(prev_sid, rel_path)
            except Exception:  # noqa: BLE001
                old_path = None

        limit = 2 * 1024 * 1024

        def read(p):
            """The lines, or why not: 'absent', 'too-big' or None.

            This used to answer None both for a file that was not there
            and for a file that could not be opened, and the caller turned
            both into "no existía en la instantánea anterior (es nuevo)" -
            telling someone their previous backup lacked a file that is
            sitting in it (#406). `OSError` is not only absence: it is
            also `PermissionError` on the 0600 files rsync -a faithfully
            reproduces inside the snapshots, `EIO` on a failing disk and
            `ENOTCONN` when an sshfs destination has dropped.

            Absence is `FileNotFoundError` and nothing else. `os.path.
            exists()` would have been the obvious way to ask and the wrong
            one: it answers False when the *parent* cannot be searched,
            which is the very case this is here to tell apart.
            """
            try:
                size = os.path.getsize(p)
            except FileNotFoundError:
                return 'absent'
            except OSError:
                return None
            if size > limit:
                return 'too-big'
            try:
                with open(p, 'rb') as f:
                    head = f.read(8192)
            except OSError:
                return None
            if b'\x00' in head:
                # What grep and git do, and for the same reason: an
                # extension is not evidence. A .txt can be binary and a
                # .bin can be text, while a NUL byte in real text is
                # essentially unheard of. Only the head is read, because a
                # NUL thousands of lines in would still arrive before
                # anybody could read that far.
                return 'binary'
            try:
                with open(p, encoding='utf-8', errors='replace') as f:
                    return f.readlines()
            except OSError:
                return None

        new_lines = read(new_path) if new_path else None
        old_lines = read(old_path) if old_path else None

        if new_lines == 'too-big' or old_lines == 'too-big':
            buf.set_text(
                _('El archivo es demasiado grande para el diff interno '
                  '(más de 2 MB).'))
            return
        if new_lines is None or new_lines == 'absent':
            # Already honest: it does not claim anything about what the
            # backup contains, which is the whole of #406.
            buf.set_text(_('No se puede leer el archivo en la instantánea.'))
            return
        if prev_sid is None:
            buf.set_text(
                _('No hay una instantánea anterior con la que comparar: '
                  'este es el punto más antiguo.'))
            return
        if old_lines == 'absent':
            buf.set_text(_('El archivo no existía en la instantánea anterior '
                           '(es nuevo).'))
            return
        if old_lines is None:
            # "(es nuevo)" is a statement about the previous backup, and
            # this is the case where there is no evidence for it (#406).
            buf.set_text(_('El archivo está en la instantánea anterior, pero '
                           'no se puede abrir, así que no se sabe qué ha '
                           'cambiado.'))
            return

        if 'binary' in (new_lines, old_lines):
            # Last of the cascade on purpose, so the more specific answers
            # win: a binary file with no previous snapshot is told it is
            # the oldest point, and one that was not there before is told
            # it is new. Both say more than "it is binary".
            #
            # Before difflib rather than after, and not only for the
            # mojibake: 'binary' is a string, so handing it over would make
            # difflib compare character by character against a list of
            # lines.
            #
            # One sentence for the three shapes this takes - both sides
            # binary, or either side binary against text - because naming
            # which side it is would be three strings for a distinction
            # that only shows up when a text file is replaced by a photo
            # under the same name. The sizes are offered because they are
            # the one honest thing left to say about the change (#493).
            sizes = []
            for label, path in ((_('Anterior'), old_path),
                                (_('Actual'), new_path)):
                try:
                    sizes.append('{0}: {1}'.format(
                        label, _backend.format_size(os.path.getsize(path))))
                except (OSError, TypeError):
                    # TypeError is for a path of None, which cannot happen
                    # from here - the cascade above has already answered
                    # for a missing previous snapshot - but a gate that
                    # moved this block above the cascade raised it rather
                    # than failing an assertion, and a size is never worth
                    # a traceback.
                    pass
            body = _('No se puede comparar línea a línea: el contenido es '
                     'binario.')
            if sizes:
                body += '\n\n' + '\n'.join(sizes)
            buf.set_text(body)
            return

        diff = difflib.unified_diff(old_lines, new_lines,
                                    fromfile=_('anterior ({sid})').format(
                                        sid=prev_sid),
                                    tofile=_('actual ({sid})').format(sid=sid),
                                    lineterm='')
        out = list(diff)
        if not out:
            buf.set_text(_('Sin diferencias con la instantánea anterior.'))
            return
        for line in out:
            it = buf.get_end_iter()
            if line.startswith(('+++', '---', '@@')):
                buf.insert_with_tags(it, line + '\n', tag_h)
            elif line.startswith('+'):
                buf.insert_with_tags(it, line + '\n', tag_add)
            elif line.startswith('-'):
                buf.insert_with_tags(it, line + '\n', tag_del)
            else:
                buf.insert(it, line + '\n')


class RetentionDialog(Adw.Window):
    """What the retention policy would remove, and what that would cost."""

    def __init__(self, parent, result, on_settings=None):
        super().__init__(transient_for=parent, modal=True, title=_('Retención'),
                         default_width=760, default_height=620)
        _ui.apply_theme(self)
        # Kept for _buttons(), which every branch ends with, so the free
        # space and inode rules are listed whichever way the report goes.
        self._result = result
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_content(box)
        box.append(Adw.HeaderBar())

        scroll = Gtk.ScrolledWindow(vexpand=True)
        box.append(scroll)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        body.set_margin_top(16)
        body.set_margin_bottom(16)
        body.set_margin_start(18)
        body.set_margin_end(18)
        scroll.set_child(body)

        if result.get('age_disabled'):
            intro = Gtk.Label(
                label=_('El borrado por antigüedad está desactivado, pero el '
                        'motor sigue borrando instantáneas por su cuenta.'),
                xalign=0, wrap=True)
            intro.add_css_class('heading')
            body.append(intro)
            self._buttons(body, on_settings)
            return

        if not result.get('doomed') and not result.get('engine_inert') \
                and result.get('complete', True):
            intro = Gtk.Label(
                label=_('Ninguna instantánea queda fuera de la retención por '
                        'antigüedad ({label}).').format(label=result["label"]),
                xalign=0, wrap=True)
            intro.add_css_class('heading')
            body.append(intro)
            self._buttons(body, on_settings)
            return

        if result.get('engine_inert'):
            # Only the age rule: the others still delete. Measured, 31 of 43
            # snapshots gone under «No se borrará ninguna» (#546).
            if result.get('unsupported_unit'):
                intro_text = _(
                    'La retención está configurada en {label}, una unidad que '
                    'el motor no soporta: solo aplica días, semanas y años. '
                    'Por antigüedad no se borrará nada.').format(
                        label=result["label"])
                note_text = _(
                    'Cambia la conservación a 2 semanas, 1 año o 2 años para '
                    'que el borrado automático funcione.')
            else:
                intro_text = _(
                    'La retención está configurada en {label}, pero este '
                    'núcleo de Back In Time no la aplica: '
                    'removeOldSnapshotsDate() devuelve 1/1/1, así que por '
                    'antigüedad no se borrará nada.').format(
                        label=result["label"])
                note_text = _(
                    'No es un problema de esta aplicación: el motor instalado '
                    'no aplica la regla de antigüedad.')
            intro = Gtk.Label(label=intro_text, xalign=0, wrap=True)
            intro.add_css_class('heading')
            body.append(intro)
            note = Gtk.Label(label=note_text, xalign=0, wrap=True)
            note.add_css_class('dim-label')
            body.append(note)
            self._buttons(body, on_settings)
            return

        if not result.get('complete', True) and result.get('reason') == \
                'unreadable' and not result.get('doomed'):
            intro = Gtk.Label(
                label=_(
                    'La retención está en {label}, pero ahora mismo no se '
                    'puede leer el destino, así que no se puede saber qué '
                    'instantáneas se borrarían ni qué archivos se '
                    'perderían.').format(label=result["label"]),
                xalign=0, wrap=True)
            intro.add_css_class('heading')
            body.append(intro)
            note = Gtk.Label(xalign=0, wrap=True)
            note.add_css_class('dim-label')
            note.set_text(
                _('Conecta el destino y vuelve a revisar la retención. Las '
                  'instantáneas con nombre no se borran nunca.'))
            body.append(note)
            self._buttons(body, on_settings)
            return

        cutoff = result['cutoff']
        count = len(result['doomed'])
        intro = Gtk.Label(
            label=ngettext(
                '{count} instantánea anterior al {cutoff:%d/%m/%Y} '
                '(retención: {label}) se eliminará en la próxima copia.',
                '{count} instantáneas anteriores al {cutoff:%d/%m/%Y} '
                '(retención: {label}) se eliminarán en la próxima copia.',
                count).format(count=count, cutoff=cutoff,
                              label=result["label"]),
            xalign=0, wrap=True)
        intro.add_css_class('heading')
        body.append(intro)

        lost = result['lost']
        complete = result.get('complete', True)
        title = Gtk.Label(xalign=0, wrap=True)
        title.set_markup(
            ngettext('<b>Solo existe ahí: {n} archivo</b>',
                     '<b>Solo existen ahí: {n} archivos</b>',
                     len(lost)).format(n=len(lost)))
        body.append(title)
        if not complete:
            warn = Gtk.Label(xalign=0, wrap=True)
            warn.add_css_class('dim-label')
            if result.get('reason') == 'unreadable':
                warn.set_text(
                    _('No se pudo leer todo el contenido (permisos o destino '
                      'sin montar). No se puede asegurar qué se perdería.'))
            else:
                warn.set_text(
                    _('Hay más archivos de los que se pueden analizar de una '
                      'vez. No se puede asegurar qué se perdería; lista '
                      'incompleta.'))
            body.append(warn)
        elif lost:
            hint = Gtk.Label(xalign=0, wrap=True)
            hint.add_css_class('dim-label')
            hint.set_text(
                _('Si se borran esas instantáneas, estos archivos se pierden. '
                  'No hay versión más reciente de ellos.'))
            body.append(hint)
            body.append(self._path_list(lost))
        else:
            ok = Gtk.Label(xalign=0, wrap=True)
            ok.add_css_class('dim-label')
            ok.set_text(
                _('Todos los archivos de esas instantáneas existen en alguna '
                  'instantánea que se conserva.'))
            body.append(ok)

        mine = Gtk.Label(xalign=0, wrap=True)
        mine.set_markup(
            _('Con versión en una instantánea que se conserva: <b>{n}</b>')
            .format(n=result["superseded"]))
        body.append(mine)
        self._buttons(body, on_settings)

    def _space_rules(self, body):
        """The rules the engine applies besides the age one.

        Snapshots.freeSpace() also removes until there is enough free space
        and enough free inodes, both on by default in the core, so a report
        that only covers the age rule has to say so.
        """
        rules = (self._result or {}).get('space_rules') or []
        if not rules:
            return
        title = Gtk.Label(xalign=0, wrap=True)
        title.set_markup(_('<b>El motor borra además por estas reglas</b>'))
        body.append(title)
        for rule in rules:
            item = Gtk.Label(label=f'• {rule["text"]}', xalign=0, wrap=True)
            item.add_css_class('dim-label')
            body.append(item)
        going = (self._result or {}).get('smart')
        if going:
            more = Gtk.Label(xalign=0, wrap=True)
            more.set_text(ngettext(
                'Con las instantáneas de hoy, el borrado inteligente '
                'eliminaría {count} más.',
                'Con las instantáneas de hoy, el borrado inteligente '
                'eliminaría {count} más.', going).format(count=going))
            body.append(more)
        note = Gtk.Label(xalign=0, wrap=True)
        note.add_css_class('dim-label')
        # The note is the sentence that says the count above is incomplete,
        # so its list cannot be narrower than the heading three labels up:
        # smart removal is neither space nor inodes and deletes snapshots
        # the count does not include (#484). Named only when the profile
        # actually carries the rule, because naming a policy that is off
        # implies it applies. An unreadable policy counts as carrying it:
        # not knowing whether it deletes is a reason to mention it, not a
        # reason to leave it out.
        smart = any(rule.get('kind') == 'smart_remove' for rule in rules)
        note.set_text(
            _('Los archivos que solo estén en las que elimine el borrado '
              'inteligente no se analizan. El motor también puede borrar '
              'más instantáneas para liberar espacio o inodos.')
            if going is not None and smart else
            _('Este informe solo analiza la regla de antigüedad: en la misma '
              'pasada el motor puede borrar más instantáneas por el borrado '
              'inteligente o para liberar espacio o inodos.') if smart else
            _('Este informe solo analiza la regla de antigüedad: en la misma '
              'pasada el motor puede borrar más instantáneas para liberar '
              'espacio o inodos.'))
        body.append(note)

    def _buttons(self, body, on_settings):
        self._space_rules(body)
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        if on_settings is not None:
            settings_btn = Gtk.Button(label=_('Abrir ajustes'))
            settings_btn.add_css_class('rw-soft')
            settings_btn.connect('clicked', lambda *_: (
                self.close(), on_settings()))
            buttons.append(settings_btn)
        close = Gtk.Button(label=_('Entendido'))
        close.add_css_class('rw-primary')
        close.connect('clicked', lambda *_: self.close())
        buttons.append(close)
        body.append(buttons)

    @staticmethod
    def _path_list(paths, limit=300):
        text = '\n'.join('/' + path for path in paths[:limit])
        if len(paths) > limit:
            extra = len(paths) - limit
            # The only caller lists lost files, so the noun is not guesswork:
            # "… y {n} más" had no plural to get wrong in Spanish or English,
            # which is exactly why naming the thing is worth more here than a
            # pair of identical forms.
            text += ngettext('\n… y {n} archivo más',
                             '\n… y {n} archivos más',
                             extra).format(n=extra)
        return _text_view(text)


class PasswordDialog(Adw.Window):
    """Ask for the password of an encrypted profile.

    The core would otherwise read it from stdin (``getpass``), which in a GTK
    app hangs or fails the mount.
    """

    def __init__(self, parent, on_accept, on_dismiss=None):
        super().__init__(transient_for=parent, modal=True,
                         title=_('Desbloquear el perfil cifrado'),
                         default_width=420, resizable=False)
        _ui.apply_theme(self)
        self.on_accept = on_accept
        self.on_dismiss = on_dismiss
        # Cancel and the window button have to tell the caller as well:
        # otherwise it keeps a reference to a destroyed dialog and never
        # asks for the password again.
        self.connect('close-request', self._dismissed)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(20)
        box.set_margin_bottom(18)
        box.set_margin_start(20)
        box.set_margin_end(20)
        self.set_content(box)

        title = Gtk.Label(label=_('Este perfil guarda las copias cifradas'),
                          xalign=0, wrap=True)
        title.add_css_class('heading')
        box.append(title)
        hint = Gtk.Label(label=_('Escribe la contraseña del perfil para leer '
                                 'las instantáneas.'), xalign=0, wrap=True)
        hint.add_css_class('dim-label')
        box.append(hint)

        self.entry = Gtk.PasswordEntry(show_peek_icon=True)
        self.entry.set_property('placeholder-text', _('Contraseña'))
        self.entry.connect('activate', lambda *_: self._accept())
        box.append(self.entry)

        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        cancel = Gtk.Button(label=_('Cancelar'))
        cancel.connect('clicked', lambda *_: self.close())
        accept = Gtk.Button(label=_('Desbloquear'))
        accept.add_css_class('suggested-action')
        accept.connect('clicked', lambda *_: self._accept())
        buttons.append(cancel)
        buttons.append(accept)
        box.append(buttons)

    def _dismissed(self, *_args):
        # _accept() clears on_accept before closing, so a pending callback
        # means the dialog was dismissed without a password.
        if self.on_accept is not None and self.on_dismiss is not None:
            callback, self.on_dismiss = self.on_dismiss, None
            callback()
        return False

    def _accept(self):
        password = self.entry.get_text()
        if not password:
            self.entry.add_css_class('error')
            return
        self.entry.remove_css_class('error')
        callback, self.on_accept = self.on_accept, None
        self.close()
        if callback:
            callback(password)


def _text_view(text):
    view = Gtk.TextView(editable=False, monospace=True, top_margin=6,
                        bottom_margin=6, left_margin=8, right_margin=8)
    view.get_buffer().set_text(text)
    view.add_css_class('rw-mono')
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    scroll.set_size_request(-1, 260)
    scroll.set_child(view)
    return scroll
