"""Small widget helpers shared by the window, the settings sheet and the wizard."""
import datetime
import weakref

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango  # noqa: E402

from bitgnome.i18n import _, ngettext, upper  # noqa: E402


def has_icon(name):
    """Whether the icon theme knows ``name`` (the app artwork may be absent)."""
    try:
        display = Gdk.Display.get_default()
        if display is None:
            return False
        return Gtk.IconTheme.get_for_display(display).has_icon(name)
    except Exception:  # noqa: BLE001
        return False


def a11y(widget, label):
    """Accessible name, with the tooltip as a fallback on GTK 4.8."""
    if not widget.get_tooltip_text():
        widget.set_tooltip_text(label)
    try:
        prop = getattr(Gtk, 'AccessibleProperty', None)
        if prop is not None:
            widget.update_property([prop.LABEL], [label])
    except Exception:  # noqa: BLE001
        pass


def keep_number_when_emptied(spin):
    """A number field that is left blank keeps the value it had.

    Clearing a spin button and clicking away wrote a value nobody chose, and
    it reached the config file. Measured in Preferences, emptying each field
    and letting GTK do its implicit update:

        Excluir archivos mayores de      antes=   500  vacio->     1
        Conservar una al mes durante     antes=    24  vacio->     0
        Puerto                           antes=    22  vacio->     1

    Seven of the eleven fields moved, and the config file moved with them:
    smartRemove went from (False, 2, 7, 4, 24) to (False, 2, 7, 4, 0). The
    way in is not typing letters into a number field, it is clearing it in
    order to type a different number and losing the focus first (#501).

    Three other fixes were measured and rejected before this one:

      - set_update_policy(IF_VALID) rescues 'abc', '  ', '12abc' and '-5'
        but not '', which GTK parses as a valid zero, and it also stops
        clamping so 999999 no longer becomes the maximum.
      - Refusing the text from the `input` signal has no effect on the
        empty case at all.
      - Remembering what was typed does not work either: by the time
        `value-changed` runs, GTK has already rewritten the text to '0', so
        an emptied field and a deliberate zero are the same event.

    `leave` is the one place where the distinction still exists, measured:

        leave          texto=''     valor=24
        value-changed  texto='0'    valor=0

    A deliberate zero is still accepted - it arrives as the text '0', not as
    an empty field - so this refuses nothing the user actually asked for.
    """
    def on_leave(_controller):
        if spin.get_text().strip():
            return
        # Writing the text, not the value. set_value() with the same number
        # was measured to work just as well - GTK repaints the entry from
        # the value either way - but the text is what GTK is about to parse,
        # so putting it back is the smaller statement about why this works.
        spin.set_text(str(spin.get_value_as_int()))

    controller = Gtk.EventControllerFocus()
    controller.connect('leave', on_leave)
    spin.add_controller(controller)


MONTHS = [_('enero'), _('febrero'), _('marzo'), _('abril'), _('mayo'),
          _('junio'), _('julio'), _('agosto'), _('septiembre'), _('octubre'),
          _('noviembre'), _('diciembre')]
SHORT_MONTHS = [_('ene'), _('feb'), _('mar'), _('abr'), _('may'), _('jun'),
                _('jul'), _('ago'), _('sep'), _('oct'), _('nov'), _('dic')]
DAYS = [_('lunes'), _('martes'), _('miércoles'), _('jueves'), _('viernes'),
        _('sábado'), _('domingo')]


def save(cfg):
    """True when the configuration was written, as the engine reports it.

    Watching only for an exception read "the engine refused" as success.
    The engines distributions ship answer a failed write with a *return
    value*: ConfigFile.save() catches the OSError, logs it, calls
    notifyError() and returns False (1.7.0 and 1.5.5,
    common/configfile.py), and Config.save() forwards that. Its docstring
    says so - «Returns bool: True if successful». The 2.0 engine hides it,
    because Konfig.save() ends in `return True` and lets write_text()
    raise, so the try was enough there and nowhere else (#455).

    Asked as `is not False` rather than `bool(...)`: this reacts to the
    refusal the engines document and does not invent a failure out of an
    engine that returns None, which would be the same lie pointing the
    other way.
    """
    try:
        return cfg.save() is not False
    except Exception:  # noqa: BLE001
        return False


def day_label(when):
    """'martes 4 de noviembre'."""
    return _('{day} {number} de {month}').format(
        day=DAYS[when.weekday()], number=when.day,
        month=MONTHS[when.month - 1])


def short_label(when):
    """'4 nov, 09:00'."""
    return _('{number} {month}, {time}').format(
        number=when.day, month=SHORT_MONTHS[when.month - 1],
        time=f'{when:%H:%M}')


def time_label(when):
    return f'{when:%H:%M}'


def ago_label(when):
    today = datetime.date.today()
    days = (today - when.date()).days
    if days <= 0:
        when_time = _('hoy')
    elif days == 1:
        when_time = _('ayer')
    elif days < 7:
        when_time = ngettext('hace {n} día', 'hace {n} días',
                             days).format(n=days)
    elif days < 30:
        weeks = days // 7
        when_time = ngettext('hace {n} semana', 'hace {n} semanas',
                             weeks).format(n=weeks)
    elif days < 365:
        months = days // 30
        when_time = ngettext('hace {n} mes', 'hace {n} meses',
                             months).format(n=months)
    else:
        years = days // 365
        when_time = ngettext('hace {n} año', 'hace {n} años',
                             years).format(n=years)
    return when_time


def chip(label, tooltip, on_close):
    box = Gtk.Box(spacing=4)
    box.add_css_class('rw-chip')
    text = Gtk.Label(label=label, ellipsize=Pango.EllipsizeMode.END)
    text.set_tooltip_text(tooltip or label)
    close = Gtk.Button(icon_name='window-close-symbolic')
    close.add_css_class('rw-chip-close')
    close.set_tooltip_text(_('Quitar'))
    a11y(close, _('Quitar {label}').format(label=label))
    close.connect('clicked', lambda *_: on_close())
    box.append(text)
    box.append(close)
    return box


def row(title, subtitle=None, suffix=None):
    """Plain settings row: title (and subtitle) on the left, widget right."""
    box = Gtk.Box(spacing=12)
    box.add_css_class('rw-srow')
    box.title_label = None
    box.subtitle = None
    labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
    labels.set_hexpand(True)
    head = Gtk.Label(label=title, xalign=0)
    head.add_css_class('rw-srow-title')
    labels.append(head)
    box.title_label = head
    if subtitle:
        sub = Gtk.Label(label=subtitle, xalign=0, wrap=True)
        sub.add_css_class('rw-srow-sub')
        labels.append(sub)
        box.subtitle = sub
    box.append(labels)
    if suffix is not None:
        box.append(suffix)
    return box


def group_title(text):
    label = Gtk.Label(label=upper(text), xalign=0)
    label.add_css_class('rw-group-title')
    return label


def apply_theme(window):
    """Make any window follow the desktop theme.

    The stylesheet is written for a light desktop, so the dark surfaces hang
    off the ``rw-dark`` class. Doing it only on the main window left the
    settings sheet, the profile manager and every dialog painted light over
    dark libadwaita widgets.

    The callback holds the window weakly on purpose. It is connected to the
    *global* style manager, which outlives every window, so a strong
    reference there kept each window alive for the whole session: the
    manager held the window, the window was never finalised, GTK never
    emitted ``destroy``, and the handler was never disconnected, a cleanup
    that depended on the very thing it prevented.
    """
    manager = Adw.StyleManager.get_default()
    reference = weakref.ref(window)

    def sync(*_args):
        target = reference()
        if target is None:
            return
        if manager.get_dark():
            target.add_css_class('rw-dark')
        else:
            target.remove_css_class('rw-dark')

    sync()
    handler = manager.connect('notify::dark', sync)

    def forget(*_args):
        if manager.handler_is_connected(handler):
            manager.disconnect(handler)

    # Both ends: 'destroy' for the usual case, and the finaliser for a window
    # that is dropped without it, so the manager is never left holding a
    # handler for a window that is gone.
    window.connect('destroy', forget)
    weakref.finalize(window, forget)
    window._theme_handler = handler
    return window


def segmented(options, current, on_change):
    """Pill segment control. ``options`` is [(value, label), ...].

    The returned box carries ``select_value(value)``, which moves the
    selection without calling ``on_change``. A handler that could not
    apply what was clicked needs it: otherwise the control keeps showing a
    setting that was never written.
    """
    box = Gtk.Box(spacing=2)
    box.add_css_class('rw-seg')
    buttons = {}
    state = {'value': current}

    def select(value, notify=True):
        changed = value != state['value']
        state['value'] = value
        for val, btn in buttons.items():
            btn.set_active(val == value)
        if notify and changed:
            on_change(value)

    for value, label in options:
        btn = Gtk.ToggleButton(label=label)
        btn.connect('clicked', lambda b, v=value: (
            b.set_active(True), select(v)))
        box.append(btn)
        buttons[value] = btn
    select(current, notify=False)
    box.set_halign(Gtk.Align.END)
    # Kept on the wrapper, so whoever stores the box can undo a selection.
    box.select_value = lambda value: select(value, notify=False)
    return box


def window_for(widget):
    """The ``Gtk.Window`` a widget belongs to, or ``None``.

    Needed because not everything that can be a parent is a window any
    more. A ``Gtk.Window`` is its own answer; an ``Adw.Dialog`` is inside
    one, and ``get_root()`` is how it says which:

        Adw.PreferencesDialog.get_root()
          before present()  -> None
          after present(w)  -> w

    This is what the file choosers and the windows this application
    defines itself need, because they really do take a ``Gtk.Window`` and
    say so:

        TypeError: argument self: Expected Gtk.Window, but got
                   bitgnome.prefs.PreferencesWindow

    which is what opening the destination chooser from Preferences became
    the moment Preferences stopped being a window (#316). ``None`` is a
    valid answer and means unparented, which is what an unpresented dialog
    can honestly say.
    """
    if isinstance(widget, Gtk.Window):
        return widget
    root = widget.get_root() if widget is not None else None
    return root if isinstance(root, Gtk.Window) else None


def preferences_base():
    """``Adw.PreferencesDialog`` where libadwaita has it, the window where
    it does not.

    Unlike the other two families this one is a base class, so it is
    resolved once when ``bitgnome.prefs`` is imported and cannot be
    intercepted afterwards: a class statement runs at import time. That is
    a property of Python and not a shortcut taken here, which is why the
    tests for this one reload the module instead of patching.
    """
    return getattr(Adw, 'PreferencesDialog', Adw.PreferencesWindow)


def size_kwargs(cls, width, height):
    """How to ask ``cls`` for a size, since the two spell it differently.

    A window has ``default-width``/``default-height``, inherited from
    ``Gtk.Window``. An ``Adw.Dialog`` has ``content-width`` and
    ``content-height`` instead, which are not the same idea - they size
    the content and let the dialog decide the rest.

    Neither accepts the other's spelling, and both say so loudly, which is
    a relief after a day of properties that are accepted and ignored:

        AdwPreferencesDialog doesn't support property default_width
        AdwPreferencesWindow doesn't support property content_width

    So the size cannot be passed blind. Measured off ``Gtk.Window`` rather
    than off a version number, the same question the rest of #316 asks.
    """
    if issubclass(cls, Gtk.Window):
        return {'default_width': width, 'default_height': height}
    return {'content_width': width, 'content_height': height}


def alert_class():
    """``Adw.AlertDialog`` where libadwaita has it, ``Adw.MessageDialog``
    where it does not.

    Sixteen call sites ask for this, so it is worth being exact about why
    it is a function and not a module constant: ``bitgnome.ui`` is
    imported before the tests get a chance to substitute either class, and
    a constant resolved at import time cannot be intercepted afterwards.
    Asking each time also means one suite can pretend to be libadwaita 1.2
    without the rest of the run inheriting it.
    """
    return getattr(Adw, 'AlertDialog', Adw.MessageDialog)


def about_class():
    """``Adw.AboutDialog`` where libadwaita has it, ``Adw.AboutWindow`` where
    it does not.

    Asked rather than assumed so that Debian 12, which ships libadwaita
    1.2 and has no ``Adw.AboutDialog`` at all, keeps working. Declaring
    1.5 instead would drop it, and handing bookworm a package it cannot
    start is the bug #324 was about.
    """
    return getattr(Adw, 'AboutDialog', Adw.AboutWindow)


def present_dialog(dialog, parent, modal=True):
    """Show a dialog, handing the parent over the way its class wants it.

    libadwaita 1.5 replaced the dialog windows with ``Adw.Dialog``, which
    is not a window at all: it has neither a transient-for nor a modal
    property, and it takes the parent in ``present()`` instead of in the
    constructor. So this is not a rename of the class - every call site
    has to move the parent, which is why #316 touches eighteen of them.

    Which shape it is gets decided by what the object is and not by a
    version number: the deprecated ones are ``Gtk.Window`` subclasses and
    the replacements are not. That single question answers for all three
    families - alert, about and preferences - and cannot fall out of step
    with whichever libadwaita is installed, which a version comparison
    eventually would.

    ``modal`` only reaches the old classes. The new ones are modal within
    the window they are presented in by construction, with no property to
    turn that off, so passing it would be describing something that is
    not happening.
    """
    if isinstance(dialog, Gtk.Window):
        if parent is not None:
            dialog.set_transient_for(parent)
        dialog.set_modal(modal)
        dialog.present()
    else:
        dialog.present(parent)
    return dialog


def dismiss(dialog):
    """Take a dialog off the screen without asking it anything.

    Used from inside a response handler, where the dialog has already
    answered and the only thing left is for it to go away. ``close()`` is
    the wrong call there: on both classes it emits a response, so a
    handler that closed its own dialog would be answered twice.

    ``Adw.MessageDialog`` is a window and is torn down with ``destroy()``,
    which ``Adw.AlertDialog`` does not have at all - it is not a window:

        AttributeError: 'AlertDialog' object has no attribute 'destroy'

    That would have been an exception on the path where someone quits
    while a backup is running, on every libadwaita from 1.5 up, which is
    all of them but Debian 12's. The matching call there is
    ``force_close()``, and asking the object which one it has keeps both
    working (#316).

    The two do not behave the same, though, which is the part worth
    writing down - measured, with a handler connected:

        MessageDialog.destroy()      emits nothing
        AlertDialog.force_close()    emits the close response

    So closing one of the new dialogs from outside its own handler would
    answer it on the way out. Here that is the path where a backup
    finishes while the "quit when it is done" question is still on
    screen: the question is taken away, and a bare ``force_close()``
    would then deliver a ``cancel`` to the handler and undo the quit the
    user had already asked for. The response is blocked for the duration
    so that taking a dialog away stays silent on both.
    """
    closer = getattr(dialog, 'force_close', None)
    if closer is None:
        dialog.destroy()
        return
    signal_id = GObject.signal_lookup('response', type(dialog))
    if not signal_id:
        # Not every Adw.Dialog answers with a response: Adw.PreferencesDialog
        # has no such signal at all and the lookup returns zero. Blocking by
        # an id of zero turns out to be harmless here - measured, it neither
        # raises nor warns - so this is about saying what is meant rather
        # than about a crash: there is no response to silence, so close.
        closer()
        return
    GObject.signal_handlers_block_matched(
        dialog, GObject.SignalMatchType.ID, signal_id, 0, None, None, None)
    try:
        closer()
    finally:
        GObject.signal_handlers_unblock_matched(
            dialog, GObject.SignalMatchType.ID, signal_id, 0, None, None,
            None)


def confirm(parent, heading, body, label, on_confirm, on_cancel=None):
    """Ask before accepting something the user probably did not mean.

    Shared so the three destination choosers warn with the same words
    instead of each one inventing its own, or none of them warning at all.
    """
    dialog = alert_class()(heading=heading, body=body)
    dialog.add_response('cancel', _('Cancelar'))
    dialog.add_response('confirm', label)
    dialog.set_response_appearance('confirm',
                                   Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response('cancel')
    dialog.set_close_response('cancel')

    def on_response(dlg, response):
        dlg.close()
        if response == 'confirm':
            on_confirm()
        elif on_cancel is not None:
            # Saying no has to put the screen back: leaving the entry on a
            # path that was refused shows a setting that was never written.
            on_cancel()

    dialog.connect('response', on_response)
    return present_dialog(dialog, parent)


def ask_name(parent, heading, body, value, label, on_name):
    """Ask for a name and hand it to ``on_name``; nothing happens on cancel.

    ``on_name`` returns None when it accepted the name, or the sentence
    saying why it did not, and then the dialog comes back with the text
    still in it. Retyping a name because one character was wrong is the
    kind of thing that makes people give up on renaming anything.
    """
    dialog = alert_class()(heading=heading, body=body)
    entry = Gtk.Entry(hexpand=True)
    entry.set_text(value or '')
    entry.set_activates_default(True)
    a11y(entry, heading)
    dialog.set_extra_child(entry)
    dialog.add_response('cancel', _('Cancelar'))
    dialog.add_response('accept', label)
    dialog.set_response_appearance('accept',
                                   Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response('accept')
    dialog.set_close_response('cancel')
    # The tests reach the entry through the dialog they were handed.
    dialog.bit_entry = entry

    def on_response(dlg, response):
        text = entry.get_text()
        dlg.close()
        if response != 'accept':
            return
        problem = on_name(text)
        if problem:
            ask_name(parent, heading, problem, text, label, on_name)

    dialog.connect('response', on_response)
    return present_dialog(dialog, parent)


def ask_host_key(parent, host, fingerprints, on_trust):
    """Show a server's fingerprint and write it only if the user says yes.

    Shared by the SSH probe in preferences and the guided encrypted setup:
    the same decision, asked in the same words, so there is one answer to
    audit and one string in the catalogue. Before this existed the probe
    passed ``StrictHostKeyChecking=accept-new``, which took the decision
    silently in favour of whoever answered the first connection.

    With nothing to show it does not ask: it used to paint
    ``'\n'.join(fingerprints or [])``, so an empty list left a dialog that
    said «compare this fingerprint» over an empty space and kept the button
    that writes the key (#449). ``ssh_key_fingerprints()`` comes back empty
    for four different reasons - no ssh-keygen, no lines, a subprocess that
    raised, and lines ssh-keygen does not parse - and none of them is a
    reason to trust anything.
    """
    shown = [line for line in (fingerprints or []) if str(line).strip()]
    if not shown:
        dialog = alert_class()(
            heading=_('No se puede comprobar la identidad de {host}').format(
                host=host),
            body=_('No se ha podido obtener ninguna huella del servidor, '
                   'así que no hay nada que comparar. Comprueba que '
                   'ssh-keygen está instalado y que el servidor responde, '
                   'y vuelve a intentarlo.'))
        dialog.add_response('cancel', _('Cancelar'))
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')
        # Not just the missing button: the response signal can be emitted
        # with any string, so the decision is refused here as well.
        dialog.connect('response', lambda dlg, _response: dlg.close())
        return present_dialog(dialog, parent)

    dialog = alert_class()(
        heading=_('¿Confiar en {host}?').format(host=host),
        body=_('Compara esta huella con la del servidor antes de '
               'aceptarla. Si no coincide, alguien puede estar '
               'suplantándolo.\n\n{prints}').format(
                   prints='\n'.join(shown)))
    dialog.add_response('cancel', _('Cancelar'))
    dialog.add_response('trust', _('Confiar'))
    dialog.set_response_appearance('trust',
                                   Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response('cancel')
    dialog.set_close_response('cancel')

    def answered(dlg, response):
        dlg.close()
        if response == 'trust':
            on_trust()

    dialog.connect('response', answered)
    return present_dialog(dialog, parent)


def destination_warning(path, source):
    """The words used when the destination sits inside a backed up folder."""
    return (_('Vas a guardar las copias dentro de «{folder}», una de las '
              'carpetas que respaldas. Las copias y los originales acabarán '
              'en el mismo disco, y una restauración las devolverá dentro de '
              'sí mismas. Mejor elige una carpeta fuera, o en otro disco.')
            .format(folder=source))


def _choose(parent, title, pick, action, on_path):
    """Ask for a path and hand it to ``on_path``; nothing happens on cancel.

    ``Gtk.FileChooserNative`` has been deprecated since GTK 4.10 in favour
    of ``Gtk.FileDialog``, which is asynchronous: instead of a ``response``
    signal it takes a callback and returns the ``GFile`` through
    ``<pick>_finish()``. Dismissing it is reported by raising
    ``GLib.Error`` (``GTK_DIALOG_ERROR_DISMISSED``), not by returning None,
    so the cancel path is an except branch and not a response comparison.

    The old class is kept for GTK 4.8, the baseline this frontend states,
    where ``Gtk.FileDialog`` does not exist yet.

    Both shapes want a ``Gtk.Window`` and refuse anything else, so the
    parent is resolved rather than passed through: since #316 the caller
    can be Preferences, which is an ``Adw.Dialog`` and lives inside a
    window instead of being one.
    """
    parent = window_for(parent)
    if not hasattr(Gtk, 'FileDialog'):
        dialog = Gtk.FileChooserNative(title=title, transient_for=parent,
                                       action=action)

        def on_response(dlg, response):
            chosen = dlg.get_file() if response == Gtk.ResponseType.ACCEPT \
                else None
            if chosen is not None and chosen.get_path():
                on_path(chosen.get_path())

        dialog.connect('response', on_response)
        dialog.show()
        return dialog

    dialog = Gtk.FileDialog(title=title, modal=True)
    finish = getattr(dialog, f'{pick}_finish')

    def on_done(_dialog, result, *_args):
        try:
            chosen = finish(result)
        except GLib.Error:
            # The user closed it: that is not a failure to report.
            return
        if chosen is not None and chosen.get_path():
            on_path(chosen.get_path())

    getattr(dialog, pick)(parent, None, on_done)
    return dialog


def choose_folder(parent, title, on_path):
    """Folder chooser; calls on_path(path) with the folder that was picked."""
    return _choose(parent, title, 'select_folder',
                   Gtk.FileChooserAction.SELECT_FOLDER, on_path)


def choose_file(parent, title, on_path):
    """File chooser; calls on_path(path) with the file that was picked."""
    return _choose(parent, title, 'open', Gtk.FileChooserAction.OPEN, on_path)
