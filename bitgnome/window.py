"""Main window.

Present mode answers "is everything protected?", time mode answers "what
did my files look like three days ago?". A timeline scrubber at the bottom
moves between snapshots; the browser above it shows the content at that
point with badges for what changed afterwards.

Layout (Adw 1.2 / GTK 4.8 baseline):
    Adw.ApplicationWindow
      Adw.HeaderBar (brand, search, settings, primary action)
      Adw.ToastOverlay
        Gtk.Overlay
          Gtk.Box
            Gtk.ScrolledWindow -> content (hero, date head, browser)
            timeline bar (pinned at the bottom)
          floating selection action bar
"""
import datetime
import os

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from bitgnome import APP_ID, ui  # noqa: E402
from bitgnome.backend import (Worker, format_size, newest_snapshot_path,
                              snapshot_was_created)  # noqa: E402
from bitgnome.i18n import _, ngettext  # noqa: E402
from bitgnome.timeline import Timeline  # noqa: E402

FILE_ICONS = {
    '.jpg': 'image-x-generic-symbolic',
    '.jpeg': 'image-x-generic-symbolic',
    '.png': 'image-x-generic-symbolic',
    '.gif': 'image-x-generic-symbolic',
    '.mp3': 'audio-x-generic-symbolic',
    '.flac': 'audio-x-generic-symbolic',
    '.ogg': 'audio-x-generic-symbolic',
    '.mp4': 'video-x-generic-symbolic',
    '.mkv': 'video-x-generic-symbolic',
    '.pdf': 'x-office-document-symbolic',
    '.odt': 'x-office-document-symbolic',
    '.ods': 'x-office-spreadsheet-symbolic',
    '.md': 'text-x-generic-symbolic',
}


def _icon_for(name, is_dir):
    if is_dir:
        return 'folder-symbolic'
    ext = os.path.splitext(name)[1].lower()
    return FILE_ICONS.get(ext, 'text-x-generic-symbolic')


# How many entries a folder listing really builds (#368).
#
# Gtk.ListBox and Gtk.FlowBox are not virtualised: every child is really
# constructed and really laid out, and the layout is the larger half.
# Measured on the real window under xvfb, construction against the moment
# the main loop comes back. Medians of three passes, warming the renderer
# with 50 rows before each timing. Both of those matter: without the
# warm-up the first size pays for CSS and the theme, and a single pass of
# 2000 entries came out anywhere between 350 and 546 ms. Measuring once,
# cold, is how this comment came to claim 200 ms for 2000 entries (#373).
#
#      500 entradas -> construir    31 ms | total     97 ms
#     1000 entradas -> construir    60 ms | total    206 ms
#     2000 entradas -> construir    97 ms | total    378 ms
#     3000 entradas -> construir   163 ms | total    481 ms
#     5000 entradas -> construir   243 ms | total    774 ms
#    10000 entradas -> construir   481 ms | total   1762 ms
#    20000 entradas -> construir   985 ms | total   3156 ms
#
# Reading the folder is not what costs: _iter_dir over 20 000 real files
# takes 88 ms, so moving this to a thread would buy nothing. Same
# conclusion as #366.
#
# So 2000 is a judgement call on those numbers, not a free win: it costs a
# visible pause of 378 ms. 500 is the only cap that stays under 100 ms and
# 1000 is already 206 ms, and on a home directory of 926 779 files both
# truncate the same 59 visible folders while 2000 truncates 23. The cap is
# here to turn a three-second freeze into a short wait, not to make every
# large folder instant, so halving it would double how often the notice
# appears without getting back under the threshold where a pause goes
# unnoticed. The folders that do hit it are the case this is for: a camera
# dump of 5 207 entries is about 774 ms of dead window.
#
# Not a migration to Gtk.ListView with a model, which would remove the
# ceiling entirely: that rewrites both renderers, the selection handling
# and the badges, and these numbers do not justify the risk on their own.
MAX_RENDERED_ENTRIES = 2000


AUTOMATION_ERRORS = {
    'no crontab installed': _('No hay cron instalado'),
    'cron service not running': _('El servicio de cron no está corriendo'),
    'crontab not updated': _('El crontab no se pudo actualizar'),
}


NEXT_COPY_TEXT = {
    'DISABLED': _('sin copias automáticas'),
    'AT_EVERY_BOOT': _('cuando arranques el equipo'),
    'MINUTES_5': _('en menos de 5 minutos'),
    'MINUTES_10': _('en menos de 10 minutos'),
    'MINUTES_30': _('en menos de 30 minutos'),
    'HOUR': _('en menos de una hora'),
    'HOURS_2': _('en menos de 2 horas'),
    'HOURS_4': _('en menos de 4 horas'),
    'HOURS_6': _('en menos de 6 horas'),
    'HOURS_12': _('en menos de 12 horas'),
    'CUSTOM_HOUR': _('a la hora configurada'),
    'REPEATEDLY': _('cuando el equipo lleve un rato encendido'),
    'WEEK': _('la semana que viene'),
    'MONTH': _('el mes que viene'),
    'YEAR': _('el año que viene'),
    'UDEV': _('cuando conectes la unidad'),
}


def next_copy_text(mode_name, when=None, unreadable=False, installed=True):
    """Human answer for "when is the next copy" for every schedule mode.

    The enum names do not nest the way substring matching assumed: HOURS_2
    contains "hour" and MINUTES_5 contains nothing, so the card used to
    promise "in less than an hour" for a two hourly schedule and "no
    automatic copies" for a five minute one.

    ``unreadable`` is not the same as an empty ``mode_name``, which is why
    it is a second argument rather than a value of the first. '' means the
    mode has no name on this engine, which is #303 and still answers «sin
    programación»; ``unreadable`` means the stored value never became a
    mode at all. Saying «sin programación» there described the user's
    setting when the only thing that was certain was our own failure.

    ``installed`` is a third distinct state: the schedule was read without
    trouble and the system refused to write its cron entry, so the setting
    exists and nothing will run. Answering with the hour there promised a
    copy that was not scheduled anywhere (#444). ``unreadable`` wins,
    because a schedule nobody could read cannot be claimed to be missing
    from the crontab either.
    """
    if unreadable:
        return _('la próxima, no se pudo leer la programación')
    if not installed:
        return _('la próxima, ninguna: la programación no está instalada')
    mode_name = (mode_name or '').upper()
    if mode_name == 'DAY' and when:
        hour, minute = when
        return _('la próxima, mañana a las {hour:02d}:{minute:02d}').format(
            hour=hour, minute=minute)
    text = NEXT_COPY_TEXT.get(mode_name)
    return (_('la próxima, {text}').format(text=text) if text
            else _('sin programación'))


def cron_warning(status):
    """Banner text for a schedule that cannot run, or None when fine."""
    if not status or not status.get('problem'):
        return None
    if status['problem'] == 'binary':
        return _('No hay cron instalado: las copias automáticas no se '
                 'ejecutarán')
    if status['problem'] == 'udev':
        return _('El modo «al conectar la unidad» no está disponible en esta '
                 'instalación: no hay servicio udev del núcleo.')
    if status['problem'] == 'mode':
        return _('No se pudo leer la programación de este perfil: elige una '
                 'en Preferencias para dejarla escrita.')
    if status['problem'] == 'write':
        # Cron is installed and running, so neither of the two texts above
        # fits: what failed is writing the entry. Without this the banner
        # stayed hidden and the front page went on promising a copy that
        # nothing would run (#444).
        return _('El sistema no ha aceptado la entrada de cron: la '
                 'programación no está instalada y las copias automáticas '
                 'no se ejecutarán')
    return _('El servicio de cron está parado: las copias automáticas no se '
             'ejecutarán')


def cron_fix_text(status):
    """Exact commands for the problem reported in ``status``."""
    status = status or {}
    if status.get('problem') == 'binary':
        return _('Instala un gestor de cron y actívalo:\n\n'
                   '    sudo pacman -S --needed cronie\n'
                   '    sudo systemctl enable --now cronie.service\n\n'
                   'Vuelve a abrir la ventana para que se escriba la entrada '
                   'de las copias automáticas.')
    if status.get('problem') == 'service':
        return _('El paquete de cron está instalado pero su servicio no se '
                   'está ejecutando:\n\n'
                   '    sudo systemctl enable --now cronie.service\n\n'
                   'En Debian y Ubuntu el paquete es cron y la unidad '
                   'cron.service. Con fcron, fcron.service.\n\n'
                   'Comprueba el estado con:\n\n'
                   '    systemctl is-active cronie.service')
    if status.get('problem') == 'write':
        return _('El gestor de cron está instalado y en marcha, pero ha '
                   'rechazado escribir la entrada. Comprueba si tu usuario '
                   'puede usarlo:\n\n'
                   '    crontab -l\n\n'
                   'Si responde que no tienes permiso, tu usuario está en '
                   '/etc/cron.deny o falta en /etc/cron.allow: pide que lo '
                   'corrijan quien administre el equipo.\n\n'
                   'Si responde con normalidad, revisa la hora de la '
                   'programación en Preferencias: una hora fuera de rango '
                   'genera una línea que el crontab no acepta.')
    if status.get('problem') == 'udev':
        return _('Las copias al conectar la unidad las programa el paquete '
                   'Qt de Back In Time mediante un servicio udev por D-Bus, '
                   'que no está instalado.\n\n'
                   'Opciones:\n\n'
                   '  - Cambia la programación a una basada en cron (cada '
                   'hora, cada día o cada semana).\n'
                   '  - Instala el paquete Qt del núcleo si quieres ese modo.')
    if status.get('problem') == 'mode':
        return _('El valor guardado para la programación de este perfil no '
                   'es ninguno de los modos que el núcleo conoce, así que no '
                   'se puede saber cada cuánto debería copiarse.\n\n'
                   'La entrada de cron, si la hay, sigue donde estaba: esto '
                   'no la borra ni la cambia.\n\n'
                   'Elige una frecuencia en Preferencias › General y se '
                   'guardará encima del valor ilegible.')
    return ''


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=_('Back In Time para GNOME'))
        self.set_default_size(1160, 780)
        self.app = app
        self.backend = app.backend
        self.cfg = app.backend.cfg

        # state
        self.sids = []          # newest first, as returned by the core
        self.chrono = []        # oldest first, timeline order
        self.index = None       # index into chrono; None = "Ahora"
        self.rel = ''           # path inside the backup, '' = roots
        self.view = 'grid'
        self.selected = None    # (name, is_dir)
        self._snap_worker_running = False
        self._quit_when_done = False
        self._request_stop = None
        self._close_dialog = None
        self._closing_after_foreign_stop = False
        self._busy_ops = 0
        self._busy_label = ''
        self._preparing = False       # a profile preparation is in flight
        self._prepare_again = False   # and another one was asked for
        self._delta_cache = {}
        self._delta_pending = set()
        self._delta_token = 0
        self._failed_count = 0        # snapshots marked failed, counted
        self._failed_key = None       # for the list it was counted over
        self._failed_pending = None   # a count already on its way
        self._missing_includes = None  # sources not on disk, None = not asked
        self._missing_key = None      # for the list it was asked about
        self._missing_pending = None  # an answer already on its way
        self._missing_asked = 0.0     # when, so the answer can expire
        self._linked_includes = None  # sources that are links, None = unasked
        self._reload_token = 0        # the reload whose result may land
        self._disk_free = None        # last measured, refreshed off-thread
        self._disk_total = None
        self._disk_checked = 0.0
        self._disk_worker = False
        self._disk_token = 0          # the measurement whose answer may land
        self._pending_index = None
        self._seek_source = None
        self._search_source = None
        self._search_token = 0
        self._retention_result = None
        self._retention_sig = None
        self._retention_last = 0.0
        self._retention_token = 0
        self._playing = False
        self._play_source = None
        # Set while playback skips the search: see _refresh_search().
        self._search_stale = False

        self._load_css()
        self._build_ui()
        self._build_shortcuts()
        self.connect('close-request', self._on_close_request)
        self._conflict_dialog = None
        self._settings_sheet = None
        # A copy saves from its own thread, hence the idle.
        self.backend.on_config_conflict = (
            lambda: GLib.idle_add(self._config_conflict))
        ui.apply_theme(self)

        if self.backend.error:
            self._show_backend_error(self.backend.error)
        else:
            self._prepare_profile()
            GLib.idle_add(self._maybe_wizard)

    # ------------------------------------------------------------------ UI
    def _load_css(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            'style.css')
        provider = Gtk.CssProvider()
        try:
            provider.load_from_path(path)
        except GLib.Error:
            return
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def _build_ui(self):
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.add_css_class('rw-root')
        self.set_content(root)
        self.body = root

        root.append(self._build_header())

        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_vexpand(True)
        root.append(self.toast_overlay)

        # Either the two ways to start, or the backups.
        self.pages = Gtk.Stack()
        self.toast_overlay.set_child(self.pages)
        self.pages.add_named(self._build_welcome(), 'welcome')
        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.pages.add_named(main, 'main')

        main.append(self._build_cron_banner())
        main.append(self._build_tools())
        self.overlay = Gtk.Overlay(vexpand=True)
        main.append(self.overlay)

        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.overlay.set_child(column)

        self.scrolled = Gtk.ScrolledWindow(vexpand=True)
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        column.append(self.scrolled)

        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.content.add_css_class('rw-content')
        self.scrolled.set_child(self.content)

        self._build_hero()
        self._build_date_head()
        self._build_section()
        self._build_crumbs()
        self._build_browser()

        self._build_actionbar()
        main.append(self._build_timeline())
        self._show_page()

    def _build_header(self):
        header = Adw.HeaderBar()
        header.add_css_class('rw-header')

        brand = Gtk.Box(spacing=10)
        self.brand = brand
        brand.set_valign(Gtk.Align.CENTER)
        if ui.has_icon(APP_ID):
            logo = Gtk.Image(icon_name=APP_ID, pixel_size=28)
            logo.set_valign(Gtk.Align.CENTER)
        else:
            logo = Gtk.Box()
            logo.add_css_class('rw-logo')
            logo.set_valign(Gtk.Align.CENTER)
            logo.set_halign(Gtk.Align.CENTER)
            image = Gtk.Image(icon_name='edit-undo-symbolic', pixel_size=16)
            image.set_valign(Gtk.Align.CENTER)
            image.set_halign(Gtk.Align.CENTER)
            logo.append(image)
        brand.append(logo)

        self.title_main = Gtk.Label(label='Back In Time', xalign=0)
        self.title_main.add_css_class('rw-title')
        brand.append(self.title_main)
        header.pack_start(brand)
        # Without this the bar repeats the title of the window in the middle.
        header.set_title_widget(Gtk.Box())

        menu = Gio.Menu()
        menu.append(_('Tomar instantánea'), 'app.take-snapshot')
        menu.append(_('Restaurar…'), 'app.restore')
        menu.append(_('Restaurar en otra ubicación…'), 'app.restore-to')
        section = Gio.Menu()
        section.append(_('Registro de la instantánea'), 'app.log-view')
        section.append(_('Comparar con la anterior'), 'app.diff')
        section.append(_('Nombrar esta instantánea…'), 'app.name-snapshot')
        section.append(_('Eliminar esta instantánea'), 'app.delete-snapshot')
        section.append(_('Revisar retención'), 'app.retention')
        menu.append_section(None, section)
        section2 = Gio.Menu()
        section2.append(_('Asistente de configuración'), 'app.first-run')
        section2.append(_('Gestionar perfiles'), 'app.advanced-preferences')
        section2.append(_('Atajos de teclado'), 'app.shortcuts')
        section2.append(_('Acerca de Back In Time'), 'app.about')
        menu.append_section(None, section2)

        self.menu = menu
        # Nothing to restore, compare or delete before the first backup.
        self.welcome_menu = Gio.Menu()
        self.welcome_menu.append(_('Gestionar perfiles'),
                                 'app.advanced-preferences')
        self.welcome_menu.append(_('Atajos de teclado'), 'app.shortcuts')
        self.welcome_menu.append(_('Acerca de Back In Time'), 'app.about')
        menu_btn = Gtk.MenuButton(icon_name='open-menu-symbolic',
                                  menu_model=menu)
        menu_btn.add_css_class('rw-ghost')
        menu_btn.set_tooltip_text(_('Menú principal'))
        ui.a11y(menu_btn, _('Menú principal'))
        header.pack_end(menu_btn)
        self.menu_btn = menu_btn
        return header

    def _build_tools(self):
        """Search, settings and the backup button, above the files.

        Outside the scrolled area, so they stay in reach while scrolling and
        while looking at the past.
        """
        bar = Gtk.Box(spacing=10)
        bar.add_css_class('rw-tools')

        # Through the property rather than set_placeholder_text(), which
        # Gtk.SearchEntry only grew in 4.10 while the property has been
        # there all along. The setter crashed the whole window on the GTK
        # this frontend states as its baseline, and the crash was in
        # _build_ui, so the app died before showing anything (#324).
        self.search = Gtk.SearchEntry(
            placeholder_text=_('Buscar en el tiempo…'))
        ui.a11y(self.search, _('Buscar en el tiempo'))
        self.search.add_css_class('rw-search')
        self.search.set_hexpand(True)
        self.search.connect('search-changed', self._on_search_changed)
        bar.append(self.search)

        primary = Gtk.Button(label=_('Crear copia ahora'))
        primary.add_css_class('rw-primary')
        primary.set_tooltip_text(_('Tomar una instantánea ahora (Ctrl+S)'))
        primary.connect('clicked', lambda *_: self.take_snapshot())
        self.snap_btn = primary

        self.settings_btn = Gtk.Button(icon_name='emblem-system-symbolic')
        self.settings_btn.add_css_class('rw-ghost')
        self.settings_btn.set_tooltip_text(_('Ajustes (Ctrl+,)'))
        ui.a11y(self.settings_btn, _('Ajustes'))
        self.settings_btn.connect('clicked', lambda *_: self.open_settings())
        bar.append(self.settings_btn)
        bar.append(self.snap_btn)
        return bar

    def _build_welcome(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        icon = Gtk.Image(
            icon_name=APP_ID if ui.has_icon(APP_ID)
            else 'document-open-recent-symbolic', pixel_size=192)
        icon.set_margin_bottom(30)
        box.append(icon)
        self.setup_btn = Gtk.Button(label=_('Configurar mi primer respaldo'))
        self.setup_btn.add_css_class('suggested-action')
        self.setup_btn.connect('clicked', lambda *_: self.open_wizard())
        self.connect_btn = Gtk.Button(label=_('Conectar con un respaldo'))
        self.connect_btn.connect('clicked', lambda *_: self.connect_backup())
        for button in (self.setup_btn, self.connect_btn):
            button.add_css_class('pill')
            box.append(button)
        return box

    def _needs_setup(self, loaded):
        """Whether there is nothing to show yet.

        Without folders but with snapshots there is: they can be browsed and
        restored. ``loaded`` says whether the list has been read.
        """
        if self.backend.error or self.cfg is None:
            return False
        try:
            if not self.backend.destination_path():
                return True
            return loaded and not self.sids and not self.cfg.include()
        except Exception:  # noqa: BLE001
            return False

    def _show_page(self, loaded=False):
        welcome = self._needs_setup(loaded)
        self.pages.set_visible_child_name('welcome' if welcome else 'main')
        self.brand.set_visible(not welcome)
        self.menu_btn.set_menu_model(
            self.welcome_menu if welcome else self.menu)
        if welcome:
            self.add_css_class('welcome')
        else:
            self.remove_css_class('welcome')

    def _build_cron_banner(self):
        """Persistent warning for a schedule that cannot run.

        A 4 second toast at startup was the only signal before, which is easy
        to miss and says nothing when cron is installed but stopped.
        """
        self._cron_status = {}
        self._cron_token = 0
        # No refusal known yet, so a healthy start does not redraw (#444).
        self._write_refused = False
        self._password_dialog = None
        self.cron_label = Gtk.Label(xalign=0, wrap=True)
        self.cron_label.add_css_class('rw-cron-text')
        self.cron_label.set_hexpand(True)
        icon = Gtk.Image(icon_name='dialog-warning-symbolic')
        icon.add_css_class('rw-cron-icon')
        button = Gtk.Button(label=_('Cómo arreglarlo'))
        button.add_css_class('rw-soft')
        button.connect('clicked', lambda *_: self._explain_cron())
        ui.a11y(button, _('Cómo arreglar las copias automáticas'))
        box = Gtk.Box(spacing=10)
        box.add_css_class('rw-cron-banner')
        box.append(icon)
        box.append(self.cron_label)
        box.append(button)
        self.cron_revealer = Gtk.Revealer()
        self.cron_revealer.set_transition_type(
            Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.cron_revealer.set_child(box)
        self.cron_revealer.set_reveal_child(False)
        return self.cron_revealer

    def _refresh_cron(self):
        """Re-read the schedule state off the main loop."""
        self._cron_token += 1
        token = self._cron_token

        def done(status, error):
            if token != self._cron_token:
                return False
            self._cron_status = status if isinstance(status, dict) else {}
            text = cron_warning(self._cron_status)
            if text:
                self.cron_label.set_text(text)
            self.cron_revealer.set_reveal_child(bool(text))
            return False

        Worker(self.backend.cron_status, done)

    def _explain_cron(self):
        text = cron_fix_text(self._cron_status)
        if not text:
            return
        dialog = ui.alert_class()(
            heading=_('Copias automáticas'), body=text)
        dialog.add_css_class('rw-dialog')
        dialog.add_response('close', _('Cerrar'))
        dialog.set_default_response('close')
        # The only one of the sixteen that was never modal: this is the
        # automatic backup schedule, read while looking at the window
        # behind it. Making it modal here would be a behaviour change
        # smuggled in behind a deprecation fix (#316).
        ui.present_dialog(dialog, self, modal=False)
        self._cron_dialog = dialog

    def _build_hero(self):
        self.hero = Gtk.Box(spacing=22)
        self.hero.add_css_class('rw-hero')
        self.content.append(self.hero)

        ring = Gtk.Overlay()
        ring.set_valign(Gtk.Align.CENTER)
        area = Gtk.DrawingArea()
        area.set_content_width(82)
        area.set_content_height(82)
        area.set_draw_func(self._draw_ring)
        ring.set_child(area)
        check = Gtk.Image(icon_name='object-select-symbolic', pixel_size=26)
        check.set_halign(Gtk.Align.CENTER)
        check.set_valign(Gtk.Align.CENTER)
        ring.add_overlay(check)
        self.ring_check = check
        self.ring_area = area
        self.hero.append(ring)

        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texts.set_valign(Gtk.Align.CENTER)
        texts.set_hexpand(True)
        self.hero_title = Gtk.Label(xalign=0)
        self.hero_title.add_css_class('rw-hbig')
        self.hero_sub = Gtk.Label(xalign=0)
        self.hero_sub.add_css_class('rw-hsub')
        self.hero_sub.set_wrap(True)
        self.hero_sub.set_max_width_chars(64)
        texts.append(self.hero_title)
        texts.append(self.hero_sub)
        self.hero.append(texts)

        meta = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        meta.set_valign(Gtk.Align.CENTER)
        self.meta_dest = Gtk.Label(xalign=1)
        self.meta_dest.add_css_class('rw-meta')
        self.meta_ret = Gtk.Label(xalign=1)
        self.meta_ret.add_css_class('rw-meta')
        meta.append(self.meta_dest)
        meta.append(self.meta_ret)
        self.hero.append(meta)

    def _build_date_head(self):
        self.date_head = Gtk.Box(spacing=16)
        self.date_head.set_margin_bottom(6)
        self.date_big = Gtk.Label(xalign=0)
        self.date_big.add_css_class('rw-date')
        self.date_rel = Gtk.Label(xalign=0)
        self.date_rel.add_css_class('rw-date-rel')
        self.date_rel.set_valign(Gtk.Align.END)
        self.date_head.append(self.date_big)
        self.date_head.append(self.date_rel)
        self.date_head.set_visible(False)
        self.content.append(self.date_head)

    def _build_section(self):
        section = Gtk.Box(spacing=12)
        section.set_valign(Gtk.Align.CENTER)
        section.set_margin_top(18)
        section.set_margin_bottom(10)
        self.section_title = Gtk.Label(label=_('Tus carpetas protegidas'),
                                       xalign=0)
        self.section_title.add_css_class('rw-section-title')
        self.section_hint = Gtk.Label(label=_('Doble clic para entrar'),
                                      xalign=0)
        self.section_hint.add_css_class('rw-hint')
        grow = Gtk.Box()
        grow.set_hexpand(True)
        section.append(self.section_title)
        section.append(self.section_hint)
        section.append(grow)

        toggle = Gtk.Box(spacing=2)
        toggle.add_css_class('rw-seg')
        self.grid_btn = Gtk.ToggleButton(icon_name='view-grid-symbolic')
        self.grid_btn.set_active(True)
        self.grid_btn.set_tooltip_text(_('Cuadrícula'))
        ui.a11y(self.grid_btn, _('Vista de cuadrícula'))
        self.grid_btn.connect('toggled', self._on_view_toggled, 'grid')
        self.list_btn = Gtk.ToggleButton(icon_name='view-list-symbolic')
        self.list_btn.set_tooltip_text(_('Lista'))
        ui.a11y(self.list_btn, _('Vista de lista'))
        self.list_btn.connect('toggled', self._on_view_toggled, 'list')
        self.list_btn.set_group(self.grid_btn)
        toggle.append(self.grid_btn)
        toggle.append(self.list_btn)
        section.append(toggle)
        self.content.append(section)

    def _build_crumbs(self):
        self.crumbs = Gtk.Box(spacing=4)
        self.crumbs.add_css_class('rw-crumbs')
        self.content.append(self.crumbs)

    def _build_browser(self):
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.content.append(self.stack)

        self.grid = Gtk.FlowBox()
        self.grid.add_css_class('rw-grid')
        self.grid.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.grid.set_max_children_per_line(8)
        self.grid.set_min_children_per_line(1)
        self.grid.set_homogeneous(True)
        self.grid.set_column_spacing(10)
        self.grid.set_row_spacing(10)
        self.grid.connect('selected-children-changed', self._on_grid_selected)
        self.grid.connect('child-activated', self._on_grid_activated)
        self.stack.add_named(self.grid, 'grid')

        self.file_list = Gtk.ListBox()
        self.file_list.add_css_class('rw-list')
        self.file_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.file_list.set_valign(Gtk.Align.START)
        self.file_list.connect('row-selected', self._on_list_selected)
        self.file_list.connect('row-activated', self._on_list_activated)
        self.stack.add_named(self.file_list, 'list')

        empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        empty.add_css_class('rw-empty')
        empty.set_halign(Gtk.Align.CENTER)
        self.empty_title = Gtk.Label(label=_('Nada por aquí'))
        self.empty_title.add_css_class('rw-empty-title')
        self.empty_hint = Gtk.Label(label=_('Carpeta vacía en este momento'))
        empty.append(self.empty_title)
        empty.append(self.empty_hint)
        self.stack.add_named(empty, 'empty')

    def _build_timeline(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bar.add_css_class('rw-timeline')

        top = Gtk.Box(spacing=12)
        self.play_btn = Gtk.Button(icon_name='media-playback-start-symbolic')
        self.play_btn.add_css_class('rw-play')
        self.play_btn.set_tooltip_text(_('Reproducir el paso del tiempo'))
        ui.a11y(self.play_btn, _('Reproducir el paso del tiempo'))
        self.play_btn.connect('clicked', lambda *_: self.toggle_play())
        top.append(self.play_btn)

        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.tl_label = Gtk.Label(label=_('Ahora'), xalign=0)
        self.tl_label.add_css_class('rw-tl-label')
        self.tl_sub = Gtk.Label(label=_('Estado actual de tus archivos'),
                                xalign=0)
        self.tl_sub.add_css_class('rw-tl-sub')
        labels.append(self.tl_label)
        labels.append(self.tl_sub)
        top.append(labels)

        grow = Gtk.Box()
        grow.set_hexpand(True)
        top.append(grow)

        self.present_btn = Gtk.Button(label=_('Volver al presente'))
        self.present_btn.add_css_class('rw-soft')
        self.present_btn.connect('clicked', lambda *_: self.set_snapshot(None))
        self.present_btn.set_visible(False)
        top.append(self.present_btn)
        bar.append(top)

        self.timeline = Timeline()
        self.timeline.connect('seek', lambda _w, index: self._queue_seek(index))
        bar.append(self.timeline)
        return bar

    def _build_actionbar(self):
        bar = Gtk.Box(spacing=4)
        bar.add_css_class('rw-actionbar')
        bar.set_halign(Gtk.Align.CENTER)
        bar.set_valign(Gtk.Align.END)
        bar.set_margin_bottom(16)
        self.actionbar_name = Gtk.Label(label='', xalign=0)
        self.actionbar_name.add_css_class('rw-actionbar-name')
        bar.append(self.actionbar_name)

        self.restore_btn = Gtk.Button(label=_('Restaurar'))
        self.restore_btn.add_css_class('rw-primary')
        self.restore_btn.connect('clicked', lambda *_: self.restore_selection())
        bar.append(self.restore_btn)

        changes = Gtk.Button(label=_('Ver cambios'))
        changes.add_css_class('rw-soft')
        changes.connect('clicked', lambda *_: self.show_diff())
        bar.append(changes)

        forget = Gtk.Button(label=_('Dejar de copiar'))
        forget.add_css_class('rw-soft')
        forget.connect('clicked', lambda *_: self.forget_selection())
        bar.append(forget)

        self.actionbar = bar
        self.overlay.add_overlay(bar)
        bar.set_visible(False)

    def _build_shortcuts(self):
        controller = Gtk.ShortcutController()
        triggers = [
            (Gtk.KeyvalTrigger.new(Gdk.keyval_from_name('Left'), 0),
             self._on_left),
            (Gtk.KeyvalTrigger.new(Gdk.keyval_from_name('Right'), 0),
             self._on_right),
            (Gtk.KeyvalTrigger.new(Gdk.keyval_from_name('Escape'), 0),
             self._on_escape),
        ]
        for trigger, action in triggers:
            controller.add_shortcut(Gtk.Shortcut.new(
                trigger, Gtk.CallbackAction.new(action)))
        self.add_controller(controller)

    def _text_focused(self):
        focus = self.get_focus()
        return isinstance(focus, (Gtk.Entry, Gtk.SearchEntry, Gtk.Text))

    def _on_left(self, *_):
        if self._text_focused():
            return False
        self._step_snapshot(-1)
        return True

    def _on_right(self, *_):
        if self._text_focused():
            return False
        self._step_snapshot(1)
        return True

    def _on_escape(self, *_):
        if self.search.get_text():
            self.search.set_text('')
            return True
        self.set_snapshot(None)
        return True

    # --------------------------------------------------------------- utils
    def toast(self, message, action_label=None, action=None):
        toast = Adw.Toast(title=message, timeout=4)
        if action_label and action:
            toast.set_button_label(action_label)
            toast.connect('button-clicked', lambda *_: action())
        self.toast_overlay.add_toast(toast)

    def _prepare_profile(self):
        """Mount (if needed) and load the snapshots of the current profile."""
        if not self.backend.password_available():
            if self.backend.password_settings_unreadable():
                # Asking here would be asking for something that cannot be
                # stored: the core reads passwordSave and passwordUseCache
                # before it writes the password (password.py:356), so the
                # dialog could only end in «No se pudo guardar la
                # contraseña: 'x'». The switches that repair it are in
                # Preferences, and touching either one writes a valid
                # value (#420), so this says where to go (#436).
                self._password_settings_problem()
                return
            self._ask_password()
            return
        if self._preparing:
            # Two overlapping preparations (switching profile twice, or a
            # password accepted while startup is still mounting) used to
            # run release_mount() + ensure_mounted() against each other and
            # leave the mount manager pointing at an unmounted manager,
            # while the consumers of done() walked a tree being unmounted.
            self._prepare_again = True
            return
        self._preparing = True

        def work():
            self.backend.release_mount()
            return self.backend.ensure_mounted()

        def done(result, error):
            self._preparing = False
            if self._prepare_again:
                # Whatever changed while we were mounting wins; its own
                # run will reload the snapshots and the rest.
                self._prepare_again = False
                self._prepare_profile()
                return False
            ok, message = result if result else (False, str(error))
            if not ok:
                self.toast(_('No se pudo montar el destino: {message}')
                           .format(message=message))
            # The profile that was left behind had to be unmounted first.
            # When that failed the reason was only written down, never
            # shown, so the previous destination stayed mounted with
            # nothing on screen about it (#213).
            stayed = self.backend.take_unmount_error()
            if stayed:
                self.toast(_('El destino anterior sigue montado: {reason}')
                           .format(reason=stayed))
            self.reload_snapshots()
            self._schedule_retention()
            Worker(self.backend.apply_automation, self._automation_done)
            return False

        Worker(work, done)

    def _password_settings_problem(self):
        """Say what is wrong and offer the screen that repairs it.

        «Guardar contraseña en el llavero» and «Usar caché de contraseña»
        are in the advanced preferences, where a switch whose value could
        not be read already carries a warning and writes a valid value the
        moment it is touched (#420). So the fix is two clicks away, which
        is worth a button rather than a sentence about a menu.
        """
        self.toast(
            _('No se pudo leer la configuración de contraseñas de este '
              'perfil, así que no se puede desbloquear. Revísala en '
              'Preferencias.'),
            _('Preferencias'), self._open_advanced_preferences)

    def _open_advanced_preferences(self):
        app = self.get_application()
        if app is not None:
            app.activate_action('advanced-preferences', None)

    def _ask_password(self):
        # get_visible() like open_wizard does: a dialog that was cancelled or
        # closed must not block every later request, which left an encrypted
        # profile unreadable until the app was restarted.
        existing = self._password_dialog
        if existing is not None and existing.get_visible():
            existing.present()
            return
        from bitgnome.dialogs import PasswordDialog
        dialog = PasswordDialog(self, self._on_password_entered,
                                on_dismiss=self._on_password_dismissed)
        self._password_dialog = dialog
        dialog.present()

    def _on_password_dismissed(self):
        self._password_dialog = None
        self.toast(_('El perfil cifrado sigue bloqueado. Vuelve a intentarlo '
                     'cuando quieras ver las copias'))

    def _on_password_entered(self, password):
        self._password_dialog = None
        try:
            self.backend.set_profile_password(password)
        except Exception as exc:          # noqa: BLE001
            self.toast(_('No se pudo guardar la contraseña: {error}')
                       .format(error=exc))
            return
        self._prepare_profile()

    def _automation_done(self, created, error):
        self._refresh_cron()
        # The front page is composed before this attempt is made, so a
        # refusal discovered here arrives after the card already promised
        # an hour. Redrawn once per transition - reload_snapshots() does
        # not schedule automation, so there is no loop (#444).
        refused = self.backend.automation_write_failed is True
        if refused != self._write_refused:
            self._write_refused = refused
            self.reload_snapshots()
        if error:
            reason = AUTOMATION_ERRORS.get(
                str(self.backend.last_automation_error), str(error))
            self.toast(_('No se pudo programar la copia: {reason}')
                       .format(reason=reason))
        elif created is False:
            self.toast(_('No se pudo programar la copia automática'))
        return False

    def _maybe_wizard(self):
        if self.backend.error or self.cfg is None:
            return False
        if getattr(self.app, 'force_wizard', False):
            self.open_wizard()
            return False
        return False

    def open_wizard(self):
        if self._snap_worker_running or self.backend.busy_backup \
                or self._busy_ops:
            self.toast(_('Espera a que termine la operación para abrir '
                         'el asistente'))
            return None
        existing = getattr(self, '_wizard', None)
        if existing is not None and existing.get_visible():
            existing.present()
            return existing
        from bitgnome.wizard import FirstRunWizard
        wizard = FirstRunWizard(self.app, on_done=self._wizard_done,
                                on_problem=self.toast)
        self._wizard = wizard
        wizard.present()
        return wizard

    def connect_backup(self):
        """Look for backups in a folder and take over the one chosen."""
        from bitgnome import connect

        def found(backups, error):
            self.connect_btn.set_sensitive(True)
            if isinstance(error, connect.EncryptedBackup):
                self._connect_problem(
                    _('Este respaldo está cifrado'),
                    _('Para usarlo, abre «Gestionar perfiles» en el menú y '
                      'elige el modo cifrado con esta carpeta y su '
                      'contraseña.'))
            elif error:
                self._connect_problem(_('No se pudo leer la carpeta'),
                                      str(error))
            elif not backups:
                self._connect_problem(
                    _('No hay copias de Back In Time en esa carpeta'),
                    _('Elige la carpeta o el disco donde se guardaban. '
                      'Dentro tiene que haber una carpeta llamada '
                      '«backintime».'))
            else:
                connect.ConnectDialog(self, backups, accept).present()
            return False

        def accept(backup):
            try:
                connect.adopt(self.backend, backup)
            except Exception as error:  # noqa: BLE001
                self._connect_problem(_('No se pudo guardar la configuración'),
                                      str(error))
                return
            self._on_settings_changed(reload=True)

        def chosen(path):
            self.connect_btn.set_sensitive(False)
            Worker(lambda: connect.find_backups(path), found)

        ui.choose_folder(self, _('Elige dónde están las copias'), chosen)

    def _connect_problem(self, heading, body):
        dialog = ui.alert_class()(heading=heading, body=body)
        dialog.add_response('close', _('Cerrar'))
        dialog.set_default_response('close')
        ui.present_dialog(dialog, self)
        self._connect_dialog = dialog

    def _wizard_done(self):
        self.reload_snapshots()
        self._refresh_cron()

    def open_settings(self):
        from bitgnome.settings_sheet import SettingsSheet
        sheet = SettingsSheet(self.app, on_change=self._on_settings_changed)
        self._settings_sheet = sheet
        sheet.present()


    def _config_conflict(self):
        """Somebody else wrote the configuration: offer to read it again.

        Nothing was overwritten, so the only thing at stake is the change
        the user just made, and the dialog says so (#522).
        """
        if self._conflict_dialog is not None \
                or not self.backend.config_conflict:
            return False
        dialog = ui.alert_class()(
            heading=_('Otro programa ha cambiado la configuración'),
            body=_('Tu último cambio no se ha guardado, para no borrar lo '
                   'que ese programa ha escrito. Recarga la configuración y '
                   'vuelve a hacerlo.'))
        dialog.add_response('later', _('Ahora no'))
        dialog.add_response('reload', _('Recargar'))
        dialog.set_response_appearance(
            'reload', Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('reload')
        dialog.set_close_response('later')
        dialog.connect('response', self._on_config_conflict_answer)
        self._conflict_dialog = dialog
        ui.present_dialog(dialog, self.app.get_active_window() or self)
        return False

    def _on_config_conflict_answer(self, _dialog, response):
        self._conflict_dialog = None
        if response != 'reload':
            return
        if self.busy_reason():
            # The engine is working with this very configuration.
            self.toast(self.busy_reason())
            return
        # Closed first: they show the values that are about to go.
        for view in (getattr(self.app, 'preferences', None),
                     self._settings_sheet):
            if view is not None:
                view.close()
        self.app.preferences = self._settings_sheet = None
        if not self.backend.adopt_config():
            self.toast(_('No se pudo leer la configuración'))
            return
        self._on_settings_changed(reload=True)
        self.toast(_('Configuración recargada'))

    def busy_reason(self):
        """Why a reload cannot happen right now, or None.

        The settings sheet needs this before it writes anything: mutating the
        profile first and asking later left the engine on one profile and the
        window listing another.
        """
        if self._snap_worker_running or self.backend.busy_backup \
                or self._busy_ops:
            return _('Espera a que termine la operación en curso')
        return None

    def _busy_guard(self, what):
        """True when another operation is running, with a toast for it."""
        reason = self.busy_reason()
        if reason:
            self.toast(_('{reason} para {what}').format(
                reason=reason, what=what))
            return True
        return False

    @staticmethod
    def _progress_detail(reported):
        """The text on the bar: the percentage, with the eta when there is
        one.

        Shared by the backup and the restore so the two do not word the
        same number differently. The speed is left out on purpose: it
        changes on every poll and the bar is 400 pixels wide.
        """
        detail = '{percent}%'.format(percent=reported['percent'])
        if reported['eta']:
            detail += '  ' + reported['eta']
        return detail

    def profiles_changed(self):
        """The profile list or the active profile moved: start over.

        Same path a profile switch from the settings sheet takes, named so
        the preferences window does not have to reach for a callback that
        belongs to another dialog.
        """
        self._on_settings_changed(reload=True)

    def _on_settings_changed(self, reload=False, retention=False):
        # Before anything repaints: both branches below reach _update_hero,
        # and a destination change inside one profile arrives here too
        # (settings_sheet calls on_change(reload=True)).
        self._forget_disk_usage()
        self._refresh_cron()
        self._show_page(loaded=not reload)
        if retention:
            self._retention_result = None
            self._retention_sig = None
            self._schedule_retention(force=True)
        if not reload:
            self._update_hero()
            self.render_files()
            return
        if self.busy_reason():
            self.toast(_('Espera a que termine la operación para cambiar '
                         'de perfil o destino'))
            return
        self._stop_play()
        self.index = None
        self.rel = ''
        self.selected = None
        self._retention_result = None
        self._retention_sig = None
        self._prepare_profile()

    # ------------------------------------------------------------ snapshots
    def reload_snapshots(self, sids=None):
        """Reload the snapshot list without blocking the interface.

        ``list_snapshots()`` enters ``with self.mounted()`` and can spawn a
        gocryptfs or sshfs mount, so running it from a signal handler froze
        the window for seconds, or indefinitely with an unreachable remote
        destination. A caller holding a fresh list (the backup handler
        already asked for one) passes it in instead of paying for a second
        walk of the same tree.
        """
        self._delta_cache = {}
        self._delta_pending = set()
        self._delta_token += 1
        if sids is not None:
            self._apply_snapshots(sids)
            return
        self._reload_token += 1
        token = self._reload_token

        def done(result, error):
            if token != self._reload_token:
                return False    # a newer reload already owns the view
            self._apply_snapshots([] if error else (result or []))
            return False

        Worker(self.backend.list_snapshots, done)

    def _apply_snapshots(self, sids):
        """Put a freshly read list on screen. Main thread only."""
        current = self._current_sid()
        self.sids = sids
        self.chrono = list(reversed(self.sids))
        if current is not None:
            anchor = None
            try:
                key = current.path()
            except Exception:  # noqa: BLE001
                key = None
            for i, sid in enumerate(self.chrono):
                try:
                    if key is not None and sid.path() == key:
                        anchor = i
                        break
                except Exception:  # noqa: BLE001
                    continue
            self.index = anchor
            if anchor is None:
                self.rel = ''
                self.selected = None
        self._show_page(loaded=True)
        self.timeline.set_count(len(self.chrono))
        self._update_hero()
        self._apply_mode()
        self.render_files()
        self._refresh_search()

    def _current_sid(self):
        if self.index is None or not self.chrono:
            return None
        return self.chrono[self.index]

    def _newer_sid(self):
        """Snapshot right after the selected point, None when it is 'now'."""
        if self.index is None:
            return None
        if self.index + 1 < len(self.chrono):
            return self.chrono[self.index + 1]
        return None

    def _step_snapshot(self, delta):
        total = len(self.chrono)
        if total == 0:
            return
        if self.index is None:
            if delta < 0:
                self.set_snapshot(total - 1)
            return
        target = self.index + delta
        if target >= total:
            self.set_snapshot(None)
        elif target < 0:
            self.set_snapshot(0)
        else:
            self.set_snapshot(target)

    def _refresh_search(self):
        """Keep the results in sync with the point being shown.

        This used to run the search right away, and it is reached from
        set_snapshot(), which play calls every 650 ms and the timeline
        slider calls on every flush. Each call starts a walk of the
        destination (200 results, depth 8) in a worker, and the search token
        only discards the *painting*, never the work, so the walks piled up
        over a destination that may well be remote.

        Playback skips the search altogether and the results are refreshed
        once when it stops: repainting the list 1.5 times a second was not
        something anyone could read anyway.
        """
        text = self.search.get_text().strip()
        if len(text) < 2:
            return
        if self._playing:
            self._search_stale = True
            return
        self._search_token += 1
        token = self._search_token
        if self._search_source is not None:
            GLib.source_remove(self._search_source)
            self._search_source = None
        # Same coalescing window as typing: a burst of snapshot changes
        # ends in one walk, not one per change.
        self._search_source = GLib.timeout_add(
            250, lambda: (self._run_search(text, token), False)[1])

    def _on_search_changed(self, *_):
        text = self.search.get_text().strip()
        self._search_token += 1
        if self._search_source is not None:
            GLib.source_remove(self._search_source)
            self._search_source = None
        if len(text) < 2:
            self.render_files()
            return
        token = self._search_token
        self._search_source = GLib.timeout_add(
            250, lambda: (self._run_search(text, token), False)[1])

    def _run_search(self, text, token):
        self._search_source = None

        def work():
            return self._search_tree(text.lower())

        def done(payload, error):
            if error or token != self._search_token:
                return False
            results, limits = payload
            self._show_results(results, text, limits)
            return False

        Worker(work, done)

    def _display_path(self, rel):
        """Path relative to the copied folder, not the absolute path."""
        for path, _ftype in self._include_roots():
            root = path.lstrip('/')
            name = os.path.basename(path.rstrip('/')) or path
            if rel == root:
                return name
            if rel.startswith(root + '/'):
                return f'{name}/{rel[len(root) + 1:]}'
        return rel

    def _search_tree(self, query, max_results=200, max_depth=8):
        """Matches, and what was left unlooked at getting them (#354).

        Both limits are deliberate: this runs on every keystroke after a
        250 ms debounce, over a FUSE mount when the backup is encrypted,
        so walking a whole snapshot per keystroke is not an option. What
        was wrong is that they were invisible, and the caller could not
        tell "there is nothing" from "I stopped looking" - so the window
        said the file was not there. On a real home directory that is a
        claim about roughly a third of the files:

            find . -type f            -> 926779
            find . -mindepth 10 -type f -> 342209

        The second return value is what the walk knows and used to throw
        away. None of it changes the search; it changes what we are
        willing to state.
        """
        sid = self._current_sid()
        results = []
        limits = {'max_results': max_results, 'max_depth': max_depth,
                  'capped': False, 'deeper': False, 'unreadable': 0,
                  'roots_unreadable': False}
        # `unreadable` below counts folders that could not be opened. This
        # one is worse and was invisible: the list of folders to walk is
        # itself unreadable, so the walk covers nothing and used to report
        # «Nada llamado X en este punto · Búsqueda en todo el perfil».
        roots, limits['roots_unreadable'] = self._include_roots_state()
        for path, ftype in roots:
            if ftype != 0:
                continue
            root_rel = path.lstrip('/')
            try:
                base = self._sid_path(sid, root_rel) if sid is not None else path
            except Exception:  # noqa: BLE001
                continue
            if not os.path.isdir(base):
                continue
            stack = [(base, root_rel, 0)]
            while stack and len(results) < max_results:
                dir_path, dir_rel, depth = stack.pop()
                try:
                    entries = sorted(os.scandir(dir_path), key=lambda e: e.name)
                except OSError:
                    # A folder we could not open is also a folder we did
                    # not search, which is the whole point of this dict.
                    limits['unreadable'] += 1
                    continue
                for entry in entries:
                    if len(results) >= max_results:
                        limits['capped'] = True
                        break
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_dir = False
                    if query in entry.name.lower():
                        results.append({'name': entry.name, 'is_dir': is_dir,
                                        'rel': f'{dir_rel}/{entry.name}',
                                        'parent_rel': dir_rel, 'size': None,
                                        'mtime': 0})
                    if is_dir:
                        if depth < max_depth:
                            stack.append((entry.path,
                                          f'{dir_rel}/{entry.name}',
                                          depth + 1))
                        else:
                            limits['deeper'] = True
            if stack:
                # Left the loop with folders still queued, which only
                # happens on the result cap.
                limits['capped'] = True
        return results, limits

    def _show_results(self, results, text, limits=None):
        while row := self.file_list.get_first_child():
            self.file_list.remove(row)
        while child := self.grid.get_first_child():
            self.grid.remove(child)
        limits = limits or {}
        depth = limits.get('max_depth')
        if not results:
            if limits.get('roots_unreadable'):
                # First, because it is the most complete failure of the
                # three: nothing was searched at all.
                hint = _('No se ha podido leer la lista de carpetas '
                         'copiadas, así que no se ha buscado en ninguna.')
                scope = _('No se pudo leer la lista de carpetas')
            elif limits.get('deeper'):
                hint = _('Nada llamado «{text}» en los primeros {depth} '
                         'niveles de carpetas. Más abajo no se ha '
                         'mirado.').format(text=text, depth=depth)
                scope = _('Búsqueda hasta {depth} niveles de '
                          'carpetas').format(depth=depth)
            elif limits.get('unreadable'):
                hint = _('Nada llamado «{text}» en lo que se ha podido '
                         'leer: {count} carpetas no se han podido '
                         'abrir.').format(text=text,
                                          count=limits['unreadable'])
                # Not "the whole profile", which is what this said while
                # the body text admitted the opposite.
                scope = _('Búsqueda incompleta')
            else:
                hint = _('Nada llamado «{text}» en este punto.').format(
                    text=text)
                scope = _('Búsqueda en todo el perfil')
            self._show_empty(_('Sin resultados'), hint)
            self.section_hint.set_text(scope)
            return
        if limits.get('capped'):
            self.section_hint.set_text(
                _('Primeros {count} resultados; hay más').format(
                    count=len(results)))
        elif limits.get('deeper'):
            self.section_hint.set_text(
                _('Resultados hasta {depth} niveles de carpetas '
                  '({count})').format(depth=depth, count=len(results)))
        elif limits.get('unreadable'):
            # The figure in brackets has no noun after it, so only the
            # folder count needs agreeing (#419).
            self.section_hint.set_text(
                ngettext('Resultados ({count}); {missing} carpeta sin leer',
                         'Resultados ({count}); {missing} carpetas sin leer',
                         limits['unreadable'])
                .format(count=len(results), missing=limits['unreadable']))
        else:
            self.section_hint.set_text(
                _('Resultados en todo el perfil ({count})').format(
                    count=len(results)))
        self.stack.set_visible_child_name('list')
        for entry in results:
            row = Gtk.ListBoxRow()
            box = Gtk.Box(spacing=10)
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            box.set_margin_start(10)
            box.set_margin_end(10)
            icon = Gtk.Image(
                icon_name=_icon_for(entry['name'], entry['is_dir']),
                pixel_size=18)
            box.append(icon)
            labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            labels.set_hexpand(True)
            name = Gtk.Label(label=entry['name'], xalign=0)
            name.add_css_class('rw-row-name')
            path = Gtk.Label(label=self._display_path(entry['parent_rel']),
                             xalign=0)
            path.add_css_class('rw-row-dim')
            path.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            labels.append(name)
            labels.append(path)
            box.append(labels)
            row.set_child(box)
            row.bit_entry = entry
            self.file_list.append(row)
        self.selected = None
        self._update_actionbar()

    def _open_result(self, entry):
        self.search.set_text('')
        self.rel = entry['parent_rel']
        self.selected = None
        self.render_files()

    def _queue_seek(self, index):
        self._pending_index = index
        if self._seek_source is None:
            self._seek_source = GLib.timeout_add(80, self._flush_seek)

    def _flush_seek(self):
        self._seek_source = None
        index = self._pending_index
        self._pending_index = None
        if index is not None or self.index is not None:
            self.set_snapshot(index)
        return False

    def set_snapshot(self, index, stop_play=True):
        previous = self.index
        if index is None or not self.chrono:
            target = None
        else:
            target = max(0, min(int(index), len(self.chrono) - 1))
        if target != previous:
            self.rel = ''
            self.selected = None
        if stop_play:
            self._stop_play()
        self.index = target
        self._apply_mode()
        self.render_files()
        self._refresh_search()

    def _browse_hint(self):
        """The hint under the section title while browsing, in one place.

        Two callers need the same answer: `_apply_mode` sets it when the
        mode changes, and `render_files` has to put it back after a capped
        folder replaced it with its own notice (#368). Written once so the
        two cannot drift, which is how the capped notice would otherwise
        survive a walk into a small folder.
        """
        if self.index is not None:
            return _('Lo que cambió después lleva etiqueta')
        return _('Doble clic para entrar')

    def _apply_mode(self):
        in_time = self.index is not None
        if in_time:
            self.add_css_class('time')
        else:
            self.remove_css_class('time')
        self.hero.set_visible(not in_time)
        self.date_head.set_visible(in_time)
        self.present_btn.set_visible(in_time)
        self.timeline.set_current(self.index)
        self.timeline.set_time_mode(in_time)

        if in_time:
            sid = self._current_sid()
            when = self.backend.snapshot_label(sid) if sid is not None else None
            if isinstance(when, datetime.datetime):
                self.section_title.set_text(_('Así se veían tus carpetas'))
                self.section_hint.set_text(self._browse_hint())
                self.date_big.set_text(ui.day_label(when))
                self.date_rel.set_markup(
                    _('Así estaba todo <b>{ago}</b> a las {time}').format(
                        ago=ui.ago_label(when), time=ui.time_label(when)))
                self.tl_label.set_text(
                    _('{day} · {time}').format(
                        day=ui.day_label(when), time=ui.time_label(when)))
                self.tl_sub.set_text(self._point_subtitle(sid))
            else:
                # snapshot_label() answers None for a snapshot whose name
                # cannot be parsed, and for any failure reading it. Without
                # this branch the header kept the date of the point shown
                # before, so the window offered to restore one moment while
                # naming another one.
                name = getattr(sid, 'displayName', None) or ''
                self.section_title.set_text(_('Así se veían tus carpetas'))
                self.section_hint.set_text(self._browse_hint())
                self.date_big.set_text(_('Fecha desconocida'))
                self.date_rel.set_text(
                    _('No se pudo leer la fecha de este punto'))
                self.tl_label.set_text(str(name) or _('Punto sin fecha'))
                self.tl_sub.set_text(self._point_subtitle(sid))
        else:
            self.section_title.set_text(_('Tus carpetas protegidas'))
            self.section_hint.set_text(self._browse_hint())
            self.tl_label.set_text(_('Ahora'))
            self.tl_sub.set_text(_('Estado actual de tus archivos'))
        self._update_actionbar()

    # ---------------------------------------------------------------- hero
    def _disk_usage(self):
        """The last measured free/total space, never measured from here.

        ``os.statvfs`` (and ``os.path.isdir`` before it) hangs indefinitely
        on a dead sshfs mount, and this is reached from ``_update_hero`` on
        the main thread, so the measurement happens in a worker and the hero
        paints the previous answer until a new one arrives.
        """
        self._refresh_disk_usage()
        return self._disk_free, self._disk_total

    def _forget_disk_usage(self):
        """Drop the measurement, because it was about another destination.

        The figure is cached for 30 s and nothing invalidated it when the
        destination changed, so the front page of a profile that had just
        been activated stated the free space of the disk the previous one
        used - under the word «Destino», and for up to half a minute.
        Measured: 900 GiB free shown over a destination with 1 GiB (#469).

        That is the number a person reads before pressing «Copiar ahora»,
        which is why it is cleared on the event rather than left to the
        timer. The paint already has an answer for "not measured yet": it
        shows the destination's name instead of a figure, so there is no
        empty state to invent.

        The token is for the measurement that was already in flight. It
        finishes against the old destination and its ``done`` sets
        ``_disk_checked``, which would lock the wrong figure in for another
        30 s - the same reason the reloads, searches, deltas, retention and
        cron in this file each carry one.
        """
        self._disk_token += 1
        self._disk_free = None
        self._disk_total = None
        self._disk_checked = 0.0

    def _refresh_disk_usage(self):
        import time
        if self._disk_worker:
            return
        now = time.monotonic()
        if self._disk_checked and now - self._disk_checked < 30:
            return
        self._disk_worker = True
        token = self._disk_token

        def work():
            # Even asking for the path goes through the config, and the
            # isdir() below is already a syscall on a possibly dead mount.
            path = self.backend.destination_path()
            if not path or not os.path.isdir(path):
                return None, None
            try:
                usage = os.statvfs(path)
            except OSError:
                return None, None
            return (usage.f_bavail * usage.f_frsize,
                    usage.f_blocks * usage.f_frsize)

        def done(result, error):
            self._disk_worker = False
            if token != self._disk_token:
                # Measured against a destination that is no longer in force.
                return False
            self._disk_checked = time.monotonic()
            if error or result is None:
                return False
            if tuple(result) != (self._disk_free, self._disk_total):
                self._disk_free, self._disk_total = result
                # The 30 s window above keeps this from looping.
                self._update_hero()
            return False

        Worker(work, done)

    def _update_hero(self):
        count = len(self.chrono)
        free, total = self._disk_usage()
        includes_unreadable = False
        try:
            includes = self.cfg.include() if self.cfg else []
        except Exception:  # noqa: BLE001
            # len([]) is 0, and this line used to print it: a profile with
            # three stored folders was told «0 carpetas vigiladas», on the
            # first screen of the app and next to a ring in the ok state
            # (#417). Same collapse as #415, one screen over.
            includes = []
            includes_unreadable = True
        failed = bool(getattr(self._last_sid(), 'failed', False)) if count else False
        # Counted in a worker, not here (#381). SID.failed is a property
        # that stats a marker file, so the comprehension this replaces was
        # one filesystem call per snapshot on the UI thread, every refresh:
        # 17 ms for 17520 snapshots on a local disk, but 41-85 us per call
        # over sshfs against loopback - 40 to 80 times the local cost with
        # no network latency at all, and _update_hero runs again on every
        # reload, settings change and disk refresh. The one above stays:
        # it is a single stat and it drives the warning on this page.
        self._schedule_failed_count()
        failed_count = self._failed_count
        overdue = self._schedule_overdue() if count else None
        # Asked off this thread, so the first paint has no answer yet and
        # shows what it always showed. None is "not asked", [] is "asked,
        # nothing missing": the two cannot collapse, or a profile whose
        # folders are all there would warn for one frame.
        self._schedule_missing_includes(includes if not includes_unreadable
                                        else None)
        missing = self._missing_includes or []
        # A link is not missing - #527 keeps links out of that set because
        # rsync does copy dangling ones - so this is a second, different
        # claim about the same rows, asked in the same worker.
        linked = [path for path in (self._linked_includes or [])
                  if path not in missing]

        problem = getattr(self.backend, 'destination_problem', None)
        if problem:
            # An unreachable destination is not "no copies yet": saying that
            # over a disk with years of snapshots on it is a lie.
            self.hero_title.set_text(_('No se puede leer el destino'))
            self.hero_sub.set_text(problem.splitlines()[0])
            self.ring_check.set_from_icon_name('dialog-warning-symbolic')
            self.ring_state = 'warn'
        elif self.cfg and not includes and not includes_unreadable:
            # Above everything the snapshots could say, because the engine
            # answers «Not configured» and copies nothing while this list
            # is empty: «crea la primera copia» would be advice that cannot
            # work, and an older snapshot does not mean the next one is
            # coming. Only for a list that was read: an unreadable one has
            # its own sentence (#417, #533).
            self.hero_title.set_text(_('No hay nada que copiar'))
            self.hero_sub.set_text(_(
                'Añade al menos una carpeta o un archivo en Preferencias: '
                'hasta entonces no se harán copias nuevas.'))
            self.ring_check.set_from_icon_name('dialog-warning-symbolic')
            self.ring_state = 'warn'
        elif count == 0:
            self.hero_title.set_text(_('Sin copias todavía'))
            self.hero_sub.set_text(_('Crea la primera copia para empezar a '
                                     'viajar en el tiempo.'))
            self.ring_check.set_from_icon_name('dialog-warning-symbolic')
            self.ring_state = 'warn'
        elif failed:
            self.hero_title.set_text(_('Última copia con errores'))
            self.hero_sub.set_text(
                ngettext(
                    '{count} punto en el tiempo · revisa el registro',
                    '{count} puntos en el tiempo · revisa el registro',
                    count).format(count=count))
            self.ring_check.set_from_icon_name('dialog-warning-symbolic')
            self.ring_state = 'warn'
        elif overdue is not None:
            # The failure this interface was worst at showing: nothing
            # went wrong, so everything looked fine, and the copies just
            # got older. A schedule set to daily that had not run in a
            # month still read «Todo protegido» (#360).
            self.hero_title.set_text(_('La copia programada no se ejecuta'))
            self.hero_sub.set_text(
                _('Última copia {last} · la programación debería haberla '
                  'hecho ya · revisa la configuración').format(
                      last=self._last_copy_text()))
            self.ring_check.set_from_icon_name('dialog-warning-symbolic')
            self.ring_state = 'warn'
        elif missing:
            # Below the four above on purpose: each of those is a worse
            # state, and an unreachable destination makes every source look
            # fine or missing depending on nothing. This one is the quiet
            # failure the folder count was hiding: measured, a profile with
            # one of its three folders renamed away still read «Todo
            # protegido» over «3 carpetas vigiladas» and a green ring, so
            # the screen that exists to answer "am I covered" answered yes
            # while the backup had silently narrowed (#527, the same lie as
            # #417 with the count going the other way).
            self.hero_title.set_text(ngettext(
                'Falta una carpeta de la copia',
                'Faltan {count} carpetas de la copia',
                len(missing)).format(count=len(missing)))
            # Named, not just counted: a profile with eight folders cannot
            # act on a number, and this is the screen the user is on.
            names = ' · '.join(missing[:2])
            if len(missing) > 2:
                names = _('{names} y {count} más').format(
                    names=names, count=len(missing) - 2)
            self.hero_sub.set_text(ngettext(
                '{names}\nya no está en el disco, así que la copia no la '
                'incluye',
                '{names}\nya no están en el disco, así que la copia no las '
                'incluye',
                len(missing)).format(names=names))
            self.ring_check.set_from_icon_name('dialog-warning-symbolic')
            self.ring_state = 'warn'
        elif linked:
            # Below the missing folders because a folder that is not there
            # cannot be copied at all, while this one has data that could
            # be: measured with the engine's own recipe, a linked folder
            # leaves nothing in the destination - not even the link - and
            # a linked file leaves the link without the bytes. Either way
            # the user's data is not in the backup while this screen used
            # to say «Todo protegido» (#530).
            self.hero_title.set_text(ngettext(
                'El contenido de un enlace no se copia',
                'El contenido de {count} enlaces no se copia',
                len(linked)).format(count=len(linked)))
            names = ' · '.join(linked[:2])
            if len(linked) > 2:
                names = _('{names} y {count} más').format(
                    names=names, count=len(linked) - 2)
            # Says what to do about it, because unlike a renamed folder
            # this one is fixed by a setting that is already in the app.
            self.hero_sub.set_text(_(
                '{names}\nactiva «Copiar enlaces simbólicos como archivos» '
                'en Preferencias para incluir lo que hay dentro').format(
                    names=names))
            self.ring_check.set_from_icon_name('dialog-warning-symbolic')
            self.ring_state = 'warn'
        else:
            self.hero_title.set_text(_('Todo protegido'))
            extra = (_(' · {count} con errores').format(count=failed_count)
                     if failed_count else '')
            if includes_unreadable:
                # Not a figure, because there is no figure to give. Says
                # what the folders page says, word for word, so the two
                # screens agree and no new sentence enters the catalogue.
                folders = _('No se pudo leer la lista de carpetas')
            else:
                # A profile that copies only the user's home has one
                # folder, and that is the common case rather than an edge:
                # this sentence used to open on «1 carpetas vigiladas»
                # (#419).
                folders = self._watched_text(includes)
            # Composed in rather than pluralising the whole sentence,
            # which already carries the folder phrase and both dates.
            points = ngettext('{count} punto en el tiempo',
                              '{count} puntos en el tiempo',
                              count).format(count=count)
            self.hero_sub.set_text(
                _('Última copia {last} · {next}\n{folders}'
                  ' · {points}{extra}').format(
                      last=self._last_copy_text(),
                      next=self._next_copy_text(), folders=folders,
                      points=points, extra=extra))
            self.ring_check.set_from_icon_name('object-select-symbolic')
            self.ring_state = 'ok'

        if free is not None and total:
            pct = int(free * 100 / total) if total else 0
            self.meta_dest.set_markup(
                _('Destino · <b>{free} libres</b> ({pct}%)').format(
                    free=format_size(free), pct=pct))
        else:
            dest = self.backend.destination_path()
            if dest:
                name = os.path.basename(dest.rstrip('/')) or dest
                self.meta_dest.set_markup(
                    _('Destino · <b>{name}</b>').format(
                        name=GLib.markup_escape_text(name)))
            else:
                self.meta_dest.set_text(_('Destino · sin configurar'))
        self.meta_ret.set_markup(self._retention_text())
        self.ring_area.queue_draw()

    def _point_subtitle(self, sid):
        """"punto 3 de 12", plus the name when the point carries one.

        Without this the protection is invisible: a named point looks
        exactly like one retention is about to remove.
        """
        text = _('punto {index} de {total}').format(
            index=self.index + 1, total=len(self.chrono))
        name = self.backend.snapshot_name(sid) if sid is not None else ''
        if name:
            text = _('{text} · protegido: «{name}»').format(
                text=text, name=name)
        return text

    def _last_sid(self):
        return self.chrono[-1] if self.chrono else None

    def _newest_path(self):
        """The path of the newest point on screen, or None when there is none.

        Asked through _last_sid() rather than by handing a list to
        newest_snapshot_path(): that function takes the list the core
        returns, newest first, and the window keeps the reverse of it in
        self.chrono - «oldest first, timeline order». Passing the wrong one
        is invisible until there are two copies, and from the second one
        onwards it made every copy look like it had created a point (#452).

        The sid is wrapped rather than asked for its path here so the one
        place that swallows a path() that raises stays the one place.
        """
        sid = self._last_sid()
        return newest_snapshot_path([sid] if sid is not None else [])

    def _schedule_overdue(self):
        """Seconds the schedule is late by, or None when nothing is known.

        Kept apart from the hero so the decision can be measured without
        a window, and so the hero keeps its single job of saying what the
        backend already worked out.
        """
        sid = self._last_sid()
        when = self.backend.snapshot_label(sid) if sid is not None else None
        try:
            return self.backend.schedule_overdue(when)
        except Exception:  # noqa: BLE001
            # The hero is drawn on every reload. A profile whose schedule
            # cannot be read must not take the whole screen down with it.
            return None

    def _last_copy_text(self):
        sid = self._last_sid()
        when = self.backend.snapshot_label(sid) if sid is not None else None
        if not isinstance(when, datetime.datetime):
            return _('sin fecha')
        return _('{ago} a las {time}').format(
            ago=ui.ago_label(when), time=ui.time_label(when))

    def _next_copy_text(self):
        # Named through the backend: on 1.5.5 scheduleMode() answers a bare
        # int, so this read '' for every mode and the card promised nothing
        # for a schedule that was really installed (#303). next_copy_text()
        # answers 'sin programación' for '' on its own.
        mode = self.backend.schedule_mode_name()
        when = None
        if mode == 'DAY':
            # Via the backend: scheduleHourMinute() is absent on 1.5.5, so
            # this said "every day" with no time on Debian (#301).
            when = self.backend.schedule_hour_minute()
        return next_copy_text(
            mode, when, unreadable=self.backend.schedule_unreadable(),
            # `is not True` rather than falsy: None means the entry has
            # not been attempted yet, which is not a refusal (#444).
            installed=self.backend.automation_write_failed is not True)

    def _retention_text(self):
        """What the engine would remove, in one line.

        Asked of ``retention.state()`` rather than re-read here. That
        function keeps "the rule is off" and "the engine would not answer"
        apart on purpose, because conflating them turns a failed read into
        a promise that nothing will be deleted (#342), and this card used
        to make exactly that conflation - measured, an unreadable policy
        and a disabled one produced the same "sin límite" (#400).

        The age rule is also not the only one. ``space_rules()`` exists
        because the core runs three more and ships two of them enabled
        (``minFreeSpace() -> (True, 1, 20)`` on a clean config), so "sin
        límite" over an armed destination was the same false reassurance
        its docstring describes this frontend having given before.
        """
        from bitgnome import retention
        state = retention.state(self.cfg)
        if state is retention.UNREADABLE:
            return _('Retención · <b>no se pudo leer</b>')
        if state is None:
            rules = retention.space_rules(self.cfg)
            if any(rule.get('unreadable') for rule in rules):
                # Same refusal as above, for the same reason. An armed rule
                # whose threshold would not parse used to leave this list
                # empty, and «sin límite» over an armed destination is the
                # promise #342 was about: measured, one unparseable value
                # turned «solo por espacio libre» into «sin límite» while
                # minFreeSpaceEnabled() still answered True (#412).
                return _('Retención · <b>no se pudo leer</b>')
            if rules:
                return _('Retención · <b>solo por espacio libre</b>')
            return _('Retención · <b>sin límite</b>')
        # One table, in retention.py, rather than a copy of the numbers
        # here: this card used to carry a second copy of the same ngettext
        # forms, which is the shape of mistake #307 was about.
        return _('Retención · <b>{label}</b>').format(label=state['label'])

    def _draw_ring(self, area, cr, width, height):
        state = getattr(self, 'ring_state', 'warn')
        color = (0.078, 0.722, 0.651, 1) if state == 'ok' \
            else (0.851, 0.467, 0.024, 1)
        if self.has_css_class('time'):
            color = (0.176, 0.831, 0.749, 1) if state == 'ok' \
                else (0.984, 0.749, 0.141, 1)
        import math
        cx, cy = width / 2, height / 2
        radius = min(cx, cy) - 6
        cr.set_line_width(7)
        cr.set_source_rgba(0.5, 0.5, 0.5, 0.18)
        cr.arc(cx, cy, radius, 0, 2 * math.pi)
        cr.stroke()
        if state == 'ok':
            cr.set_source_rgba(*color)
            cr.set_line_cap(1)  # round
            cr.arc(cx, cy, radius, -math.pi / 2, 1.5 * math.pi)
            cr.stroke()

    # ------------------------------------------------------------- browser
    def _include_roots_state(self):
        """The copied folders, and whether they could be read at all.

        Kept apart from `_include_roots()` on purpose: most callers here
        only navigate - breadcrumbs, display names, the root list - and an
        empty list degrades them harmlessly. The two that *state* something
        about the profile or *write* to it cannot live with that, because
        an empty list made them say the search covered the whole profile
        and turned "stop copying this folder" into "add an exclusion"
        (#417). Changing the shared signature instead would have touched
        five callers to no benefit, and that is how a tuple ends up handed
        to something expecting a list.
        """
        try:
            return [(path, ftype) for path, ftype in self.cfg.include()], False
        except Exception:  # noqa: BLE001
            return [], True

    def _include_roots(self):
        entries, _unreadable = self._include_roots_state()
        return entries

    @staticmethod
    def _sid_path(sid, rel):
        # 2.0's pathBackup() rejects an empty string argument
        return sid.pathBackup(rel) if rel else sid.pathBackup()

    def _current_dir(self):
        """Filesystem directory for the current point and path."""
        if not self.rel:
            return None
        sid = self._current_sid()
        if sid is not None:
            return self._sid_path(sid, self.rel)
        return '/' + self.rel

    def _root_entries(self):
        entries = []
        for path, ftype in self._include_roots():
            name = os.path.basename(path.rstrip('/')) or path
            entries.append({'name': name, 'is_dir': ftype == 0,
                            'size': None, 'mtime': 0,
                            'rel': path.lstrip('/')})
        entries.sort(key=lambda e: (not e['is_dir'], e['name'].lower()))
        return entries

    def _iter_dir(self, base):
        """The entries, and whether the directory could be read at all.

        It used to return [] for both, and the caller turned an empty
        list into "Carpeta vacía en este momento" - so a folder we could
        not open was reported as a folder with nothing in it (#355). For
        a backup tool that is the worst possible wording: the user opens
        a folder in a snapshot, is told it is empty, and concludes the
        backup never covered it. Restore is not even offered, because
        there is nothing to select.

        Reachable without anything unusual happening. rsync -a keeps the
        original modes, so a profile that backs up /etc as root and is
        browsed as a normal user meets 0700 directories inside its own
        snapshots:

            os.path.isdir(sub)  -> True   (so the guard above lets it through)
            os.scandir(sub)     -> PermissionError

        The check in render_files() only stats the directory, which
        succeeds on the parent's permissions; the failure happens one
        level further in, when its contents are listed.
        """
        try:
            with os.scandir(base) as it:
                entries = list(it)
        except OSError:
            return [], False
        out = []
        for entry in entries:
            rel = f'{self.rel}/{entry.name}' if self.rel else entry.name
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                # Kept, not dropped. The name came from scandir and is a
                # real file; it is the size and date that are unknown, and
                # the listing already copes with an unknown size -
                # _root_entries builds its entries with size None.
                #
                # Dropping it was worse than it looks: when every stat
                # fails the list comes back empty while `readable` stays
                # True, so the guard below sends it to "Carpeta vacía en
                # este momento" - the #355 sentence, through the one door
                # #355 did not close. Measured, a directory with read but
                # without execute does exactly that: scandir lists the
                # names and every stat on a child raises, because stat
                # has to traverse the parent (#408).
                #
                # is_dir is still asked, because it is answered from the
                # directory entry's own d_type without a syscall, and
                # measured it survives exactly the case that kills stat.
                # Assuming False would have turned a folder into a file,
                # which is a smaller version of the same lie. Where the
                # filesystem does not fill d_type it falls back to stat
                # and raises, and then False is all there is.
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    is_dir = False
                out.append({'name': entry.name,
                            'is_dir': is_dir, 'size': None, 'mtime': 0,
                            'rel': rel, 'unreadable': True})
                continue
            out.append({'name': entry.name,
                        'is_dir': entry.is_dir(follow_symlinks=False),
                        'size': st.st_size, 'mtime': st.st_mtime,
                        'rel': rel, 'unreadable': False})
        out.sort(key=lambda e: (not e['is_dir'], e['name'].lower()))
        return out, True

    def _delta_key(self):
        sid = self._current_sid()
        if sid is None:
            return None
        try:
            return (sid.path(), self.rel)
        except Exception:  # noqa: BLE001
            return None

    def _deltas(self, entry_count=0):
        """Cached badges for the current point and folder, never computed.

        Every folder is left to ``_schedule_deltas``: a small one still cost
        two ``os.scandir`` plus a ``stat`` per entry, possibly over sshfs, on
        the UI thread on every single navigation.
        """
        key = self._delta_key()
        if key is None:
            return set(), set()
        return self._delta_cache.get(key) or (set(), set())

    def _compute_deltas(self, sid, newer, rel):
        """Names that changed or disappeared after a given snapshot.

        The point and folder are arguments, not reads of ``self``: this runs
        in a worker, and a timeline move or a navigation while a big folder
        was being scanned used to make it compare folder A against the
        "newer" directory of folder B.
        """
        if sid is None or not rel:
            return set(), set()
        try:
            cur_entries = {e.name: e for e in os.scandir(
                self._sid_path(sid, rel))}
        except OSError:
            return set(), set()
        if newer is None:
            new_dir = '/' + rel
        else:
            new_dir = self._sid_path(newer, rel)
        try:
            new_entries = {e.name: e for e in os.scandir(new_dir)}
        except FileNotFoundError:
            # The folder really is not there any more, so its files really
            # are gone: the loop below is right to say so.
            new_entries = {}
        except OSError:
            # Anything else is a folder we could not read, and «Se borró
            # después» is a claim about what happened to the user's data
            # after this backup. A failed read is no evidence for it, and
            # the loop below would have made that claim about every single
            # file in the folder - the worse the failure, the more
            # confident the lie. The older side above already refuses to
            # guess from the same kind of failure; this is the same
            # refusal (#410).
            return set(), set()

        changed, gone = set(), set()
        for name, entry in cur_entries.items():
            other = new_entries.get(name)
            if other is None:
                gone.add(name)
                continue
            try:
                a = entry.stat(follow_symlinks=False)
                b = other.stat(follow_symlinks=False)
                if a.st_size != b.st_size or int(a.st_mtime) != int(b.st_mtime):
                    changed.add(name)
            except OSError:
                pass
        # The cache is written by the callback, on the main thread: this
        # runs in a worker and used to mutate it from there.
        return changed, gone

    def _schedule_deltas(self, entries):
        """Scan the folder in a worker instead of blocking the UI."""
        key = self._delta_key()
        if key is None or key in self._delta_cache or not entries:
            return
        if key in self._delta_pending:
            return
        token = self._delta_token
        # Freeze what the walk is about before it starts: the badges say
        # something about the user's data and can drive a restore.
        sid = self._current_sid()
        newer = self._newer_sid()
        rel = self.rel
        self._delta_pending.add(key)

        def work():
            return self._compute_deltas(sid, newer, rel)

        def done(result, error):
            self._delta_pending.discard(key)
            if error or token != self._delta_token:
                return False
            if key not in self._delta_cache:
                self._delta_cache[key] = result
                # Only repaint if there is something new to draw (#377).
                # The first paint already ran with no badges, because
                # _deltas() returns empty sets on a cache miss, so an
                # empty answer means the repaint would rebuild every row
                # - up to MAX_RENDERED_ENTRIES of them, measured at 137
                # ms for 2000 in list view - to produce the same pixels.
                # The cache is still written, so nothing recomputes.
                if any(result):
                    self.render_files()
            return False

        Worker(work, done)

    def _schedule_failed_count(self):
        """Count the failed snapshots in a worker instead of on this thread.

        ``SID.failed`` is a property that stats a marker file, so counting
        them is one filesystem call per snapshot. Reading the identifiers
        to build the key is plain attribute access, no syscalls, so the
        part that stays here does not touch the destination at all.
        """
        chrono = self.chrono
        if not chrono:
            self._failed_count = 0
            self._failed_key = ()
            return
        # Hash, not the tuple: the key is kept for the lifetime of the
        # window and there can be tens of thousands of snapshots.
        try:
            key = hash(tuple(getattr(sid, 'sid', id(sid)) for sid in chrono))
        except Exception:  # noqa: BLE001
            key = None
        if key is not None and key in (self._failed_key, self._failed_pending):
            return
        self._failed_pending = key
        sids = list(chrono)

        def work():
            return sum(1 for sid in sids
                       if getattr(sid, 'failed', False))

        def done(result, error):
            if self._failed_pending == key:
                self._failed_pending = None
            if error or result is None:
                return False
            changed = result != self._failed_count
            self._failed_count = result
            self._failed_key = key
            # Only redraw when the number is new (#377): _update_hero
            # rewrites the front page, and calling it again when the count
            # has not moved repaints it to produce the same pixels. It
            # also calls back into here, where the key now matches and
            # stops the walk, so this cannot loop.
            if changed:
                self._update_hero()
            return False

        Worker(work, done)

    def _schedule_missing_includes(self, entries):
        """Ask which sources are gone, off this thread.

        One stat per entry, and the entries can be anywhere: a path on a
        hung mount blocks until its timeout, which on the UI thread is the
        whole window. #381 measured 41-85 us per stat over sshfs against
        loopback with no latency at all, so the cheap-looking call is only
        cheap on a local disk.

        ``entries`` is None when the list could not be read, which is a
        different warning that already has its own sentence: no claim is
        made about folders nobody could list.
        """
        if entries is None:
            self._missing_includes = None
            self._linked_includes = None
            self._missing_key = None
            return
        key = tuple(str(entry[0]) for entry in entries
                    if isinstance(entry, (tuple, list)) and entry)
        if key == self._missing_pending:
            return
        # Not cached on the key alone, which is the mistake this was
        # written with first: the stored list does not change when a folder
        # is renamed away, so keying on it meant the answer was computed
        # once and never again - measured, the front page kept saying «3
        # carpetas vigiladas · Todo protegido» after the folder was gone,
        # which is the defect itself. What changes is the disk, so the
        # answer expires. Five seconds, short enough that a folder removed
        # while the window is open shows up on the next repaint, long
        # enough to absorb the burst of repaints one event produces - the
        # same reasoning as the 300 s window in _check_retention, with a
        # cheaper question behind it.
        import time
        now = time.time()
        if key == self._missing_key and now - self._missing_asked < 5:
            return
        self._missing_asked = now
        self._missing_pending = key
        backend = self.backend

        # Not called work() like its neighbours: several test files capture
        # every Worker the page starts and read jobs[0] as the failed
        # count, which held only while that was the single worker. A name
        # lets them tell the two apart without running the job, and
        # running it is not free there - CountingSid counts how many times
        # the page asks (#381).
        def look_for_missing():
            # Both questions in one pass: each is a stat per entry and the
            # expensive part is reaching the filesystem at all, not which
            # call is made once there (#381).
            return (backend.missing_includes(entries),
                    backend.linked_includes(entries))

        def done(result, error):
            if self._missing_pending == key:
                self._missing_pending = None
            if error or result is None:
                # Not [] on failure: that would be the claim "every folder
                # is there", made from a question that was never answered.
                return False
            result, linked = result
            changed = (result != self._missing_includes
                       or linked != self._linked_includes)
            self._missing_includes = result
            self._linked_includes = linked
            self._missing_key = key
            # Same guard as the failed count (#377): _update_hero calls
            # back into here, the key matches, and the walk stops.
            if changed:
                self._update_hero()
            return False

        Worker(look_for_missing, done)

    def _crumb_parts(self):
        """[(label, rel)] for the include root we are under, if any."""
        for path, _ftype in self._include_roots():
            root_rel = path.lstrip('/')
            if self.rel == root_rel:
                return [(os.path.basename(path.rstrip('/')) or path, root_rel)]
            if self.rel.startswith(root_rel + '/'):
                rest = self.rel[len(root_rel) + 1:].split('/')
                parts = [(os.path.basename(path.rstrip('/')) or path, root_rel)]
                for i, segment in enumerate(rest):
                    parts.append((segment, root_rel + '/' + '/'.join(rest[:i + 1])))
                return parts
        return []

    def _render_crumbs(self):
        while child := self.crumbs.get_first_child():
            self.crumbs.remove(child)

        def add(label, rel, current=False):
            btn = Gtk.Button(label=label)
            btn.add_css_class('rw-crumb')
            if current:
                btn.add_css_class('current')
            btn.connect('clicked', lambda *_: self._crumb_to(rel))
            self.crumbs.append(btn)

        add(_('Tus carpetas'), '', current=not self.rel)
        parts = self._crumb_parts()
        for i, (label, rel) in enumerate(parts):
            sep = Gtk.Label(label='›')
            sep.add_css_class('rw-crumb-sep')
            self.crumbs.append(sep)
            add(label, rel, current=i == len(parts) - 1)

    def _crumb_to(self, rel):
        self.rel = rel
        self.selected = None
        self.render_files()

    def _on_view_toggled(self, btn, view):
        if not btn.get_active():
            return
        self.view = view
        # The rows about to be replaced are not the ones the selection was
        # made on.
        self.selected = None
        self.render_files()

    def render_files(self):
        if self.cfg is None and self.backend.error:
            return
        self._render_crumbs()

        if self.rel:
            base = self._current_dir()
            if not base or not os.path.isdir(base):
                self._show_unavailable()
                return
            entries, readable = self._iter_dir(base)
            if not readable:
                # The folder exists and we cannot look inside it, which
                # is the same answer as above and emphatically not an
                # empty folder (#355).
                self._show_unavailable()
                return
        else:
            entries = self._root_entries()

        query = self.search.get_text().strip().lower()
        if len(query) >= 2:
            # A search owns the list: _show_results() paints it, always as a
            # list, over the whole profile. Navigating with the crumbs or
            # toggling the view used to repaint the crumbs and return here,
            # so the window claimed to be somewhere else while showing the
            # previous results, and self.selected still pointed at rows from
            # the old path, which is what Restore would have acted on.
            self.selected = None
            self._update_actionbar()
            self._refresh_search()
            return
        if query:
            entries = [e for e in entries if query in e['name'].lower()]
        changed, gone = self._deltas(len(entries))
        self._schedule_deltas(entries)

        if not entries:
            self._show_empty(_('Nada por aquí'),
                             _('Prueba con otro nombre.') if query
                             else _('Carpeta vacía en este momento.'))
            return

        # The cap is announced, never applied quietly (#354, #366): the
        # problem with a limit is not that it exists, it is that it is
        # invisible. Here the FIRST entries are the right ones to keep,
        # unlike a log where the end is what matters, because a listing is
        # sorted by name and the user is looking for something.
        total = len(entries)
        if total > MAX_RENDERED_ENTRIES:
            entries = entries[:MAX_RENDERED_ENTRIES]
            self.section_hint.set_text(
                _('Primeros {count} de {total}').format(
                    count=MAX_RENDERED_ENTRIES, total=total))
        else:
            self.section_hint.set_text(self._browse_hint())

        self.stack.set_visible_child_name(self.view)
        if self.view == 'grid':
            self._render_grid(entries, changed, gone)
        else:
            self._render_list(entries, changed, gone)
        self.selected = None
        self._update_actionbar()

    def _show_unavailable(self):
        """The folder is there and its contents are not available to us.

        One wording for both reasons on purpose: from the user's side
        "it is not there" and "I am not allowed to look" are the same
        situation, and the one thing that must not be said is that the
        folder is empty.
        """
        self._show_empty(
            _('Carpeta no disponible'),
            _('No existe o no hay permisos: {path}').format(
                path=self._display_path(self.rel)))

    def _show_empty(self, title, hint):
        while child := self.grid.get_first_child():
            self.grid.remove(child)
        while row := self.file_list.get_first_child():
            self.file_list.remove(row)
        self.empty_title.set_text(title)
        self.empty_hint.set_text(hint)
        # Walking from a capped folder into an empty one would otherwise
        # keep the previous folder's «Primeros N de M» over a list with
        # nothing in it (#368). `_show_results` sets its own scope right
        # after calling this, so search is not affected.
        self.section_hint.set_text(self._browse_hint())
        self.stack.set_visible_child_name('empty')
        self.selected = None
        self._update_actionbar()

    def _badge(self, entry, changed, gone):
        name = entry['name'] if isinstance(entry, dict) else entry
        if isinstance(entry, dict) and entry.get('unreadable'):
            # First, because it is about this row's own data: the deltas
            # come from a different scan and cannot be trusted about an
            # entry whose stat failed. Without it the listing looks
            # complete while the size and date columns quietly say "-"
            # (#408).
            return (_('No se pudo leer'), 'rw-badge-unreadable')
        if name in gone:
            return (_('Se borró después'), 'rw-badge-gone')
        if name in changed:
            return (_('Cambió después'), 'rw-badge-changed')
        return None

    def _render_grid(self, entries, changed, gone):
        while child := self.grid.get_first_child():
            self.grid.remove(child)
        for entry in entries:
            name, is_dir = entry['name'], entry['is_dir']
            child = Gtk.FlowBoxChild()
            child.set_valign(Gtk.Align.START)
            tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            tile.add_css_class('rw-tile')
            tile.set_size_request(-1, 104)
            tile.set_valign(Gtk.Align.START)

            icon = Gtk.Image(icon_name=_icon_for(name, is_dir), pixel_size=32)
            icon.set_halign(Gtk.Align.CENTER)
            tile.append(icon)

            label = Gtk.Label(label=name, xalign=0.5)
            label.add_css_class('rw-tile-name')
            label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            label.set_max_width_chars(18)
            tile.append(label)

            detail = Gtk.Label(xalign=0.5)
            detail.add_css_class('rw-tile-size')
            if is_dir:
                detail.set_text(_('carpeta'))
            elif entry['size'] is None:
                detail.set_text('')
            else:
                detail.set_text(format_size(entry['size']))
            tile.append(detail)

            badge = self._badge(entry, changed, gone)
            if badge is not None:
                b = Gtk.Label(label=badge[0])
                b.add_css_class('rw-badge')
                b.add_css_class(badge[1])
                b.set_halign(Gtk.Align.CENTER)
                tile.append(b)

            child.set_child(tile)
            child.bit_entry = entry
            self.grid.append(child)

    def _render_list(self, entries, changed, gone):
        while row := self.file_list.get_first_child():
            self.file_list.remove(row)
        for entry in entries:
            name, is_dir = entry['name'], entry['is_dir']
            row = Gtk.ListBoxRow()
            box = Gtk.Box(spacing=10)
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            box.set_margin_start(10)
            box.set_margin_end(10)

            icon = Gtk.Image(icon_name=_icon_for(name, is_dir), pixel_size=18)
            box.append(icon)

            label = Gtk.Label(label=name, xalign=0, hexpand=True)
            label.add_css_class('rw-row-name')
            label.set_ellipsize(Pango.EllipsizeMode.END)
            box.append(label)

            badge = self._badge(entry, changed, gone)
            if badge is not None:
                b = Gtk.Label(label=badge[0])
                b.add_css_class('rw-badge')
                b.add_css_class(badge[1])
                box.append(b)

            if is_dir or entry['size'] is None:
                size_text = '-'
            else:
                size_text = format_size(entry['size'])
            size_label = Gtk.Label(label=size_text, xalign=1)
            size_label.add_css_class('rw-row-dim')
            size_label.set_size_request(90, -1)
            box.append(size_label)

            if entry['mtime']:
                when = datetime.datetime.fromtimestamp(entry['mtime'])
                time_text = f'{when:%d/%m/%Y %H:%M}'
            else:
                time_text = ''
            time_label = Gtk.Label(label=time_text, xalign=1)
            time_label.add_css_class('rw-row-dim')
            time_label.set_size_request(130, -1)
            box.append(time_label)

            row.set_child(box)
            row.bit_entry = entry
            self.file_list.append(row)

    def _on_grid_selected(self, flow):
        children = flow.get_selected_children()
        if children and hasattr(children[0], 'bit_entry'):
            self.selected = children[0].bit_entry
        else:
            self.selected = None
        self._update_actionbar()

    def _on_grid_activated(self, _flow, child):
        if hasattr(child, 'bit_entry'):
            self._activate(child.bit_entry)

    def _on_list_selected(self, _list, row):
        if row is not None and hasattr(row, 'bit_entry'):
            self.selected = row.bit_entry
        else:
            self.selected = None
        self._update_actionbar()

    def _on_list_activated(self, _list, row):
        if hasattr(row, 'bit_entry'):
            entry = row.bit_entry
            if entry.get('parent_rel') is not None:
                self._open_result(entry)
            else:
                self._activate(entry)

    def _activate(self, entry):
        if entry['is_dir']:
            self.rel = entry['rel']
            self.selected = None
            self.render_files()
        elif self._current_sid() is not None:
            self.show_diff(entry['rel'])

    def _update_actionbar(self):
        if not self.selected:
            self.actionbar.set_visible(False)
            return
        name = self.selected['name']
        self.actionbar_name.set_text(name)
        in_time = self._current_sid() is not None
        self.restore_btn.set_sensitive(in_time)
        self.restore_btn.set_label(_('Restaurar esta versión') if in_time
                                   else _('Restaurar'))
        self.actionbar.set_visible(True)

    # ------------------------------------------------------------ retention
    def _schedule_retention(self, force=False):
        sids = list(self.sids)
        if not sids or self.cfg is None:
            return
        import time
        now = time.time()
        if not force and now - self._retention_last < 300:
            return
        self._retention_last = now
        self._retention_token += 1
        token = self._retention_token

        def work():
            from bitgnome import retention
            return retention.audit(self.cfg, sids,
                                   engine=self.backend._snapshots_obj)

        def done(result, error):
            from bitgnome import retention
            if token != self._retention_token:
                return False
            if error or result is None \
                    or result is retention.UNREADABLE:
                # UNREADABLE is a sentinel object(), not a dict, so leaving
                # it in meant storing it and then subscripting it. No toast
                # for it either: this check only speaks when it has
                # something to report, and an empty cache is what lets
                # review_retention ask again and say "could not check"
                # instead of opening a dialog on a sentinel.
                self._retention_result = None
                return False
            self._retention_result = result
            if not result['doomed'] and not result.get('engine_inert') \
                    and result.get('complete', True):
                # Only the free space and inode rules apply: that belongs in
                # the report when the user opens it, not in a toast.
                return False
            signature = (result.get('engine_inert'), tuple(result['doomed']),
                         len(result['lost']), result['superseded'],
                         result.get('complete', True))
            if signature == self._retention_sig:
                return False
            self._retention_sig = signature
            self._announce_retention(result)
            return False

        Worker(work, done)

    def _announce_retention(self, result):
        if result.get('engine_inert'):
            self.toast(
                _('La retención ({label}) no se aplica: por antigüedad no se '
                  'borra nada').format(label=result['label']),
                _('Ver detalle'), self._show_retention)
            return
        doomed = len(result['doomed'])
        if not result.get('complete', True):
            self.toast(
                ngettext(
                    '{count} instantánea fuera de retención; no se pudo '
                    'analizar todo el contenido',
                    '{count} instantáneas fuera de retención; no se pudo '
                    'analizar todo el contenido',
                    doomed).format(count=doomed),
                _('Ver detalle'), self._show_retention)
            return
        # Two figures in one sentence, and gettext agrees on one number at
        # a time. The file clause is composed in as a whole phrase, with
        # its own verb, so the outer sentence keeps its punctuation and
        # word order in the catalogue (#419).
        lost = len(result['lost'])
        self.toast(
            ngettext('{count} instantánea fuera de retención: {lost}',
                     '{count} instantáneas fuera de retención: {lost}',
                     doomed).format(
                         count=doomed,
                         lost=ngettext('{n} archivo solo existe ahí',
                                       '{n} archivos solo existen ahí',
                                       lost).format(n=lost)),
            _('Ver detalle'), self._show_retention)

    def review_retention(self):
        if self._retention_result is not None:
            self._show_retention()
            return
        sids = list(self.sids)
        problem = getattr(self.backend, 'destination_problem', None)
        if problem and not sids:
            # list_snapshots() swallows a destination that will not answer:
            # it sets destination_problem and returns []. So an empty list
            # is either "no backups" or "cannot see the backups", and the
            # front page already refuses to confuse the two
            # (_update_hero). Saying "no snapshots yet" about an external
            # disk with years of history on it is a lie, and this is the
            # button someone presses to ask what is about to be deleted.
            self.toast(_('No se puede leer el destino'))
            return
        if not sids or self.cfg is None:
            self.toast(_('Todavía no hay instantáneas'))
            return
        self._retention_token += 1
        token = self._retention_token

        def work():
            from bitgnome import retention
            return retention.audit(self.cfg, sids,
                                   engine=self.backend._snapshots_obj)

        def done(result, error):
            from bitgnome import retention
            if token != self._retention_token:
                return False
            if error or result is retention.UNREADABLE:
                # Not the sentence below. These two mean the policy could
                # not be read, and saying that nothing will be deleted is
                # a claim about the user's data made from no evidence at
                # all - on an app that supports three engine generations
                # whose config API has moved between them (#342).
                self.toast(_('No se pudo comprobar qué borraría el motor'))
                return False
            if result is None:
                self.toast(_('El motor no borrará ninguna instantánea'))
                return False
            self._retention_result = result
            self._show_retention()
            return False

        Worker(work, done)

    def _show_retention(self):
        from bitgnome import retention
        result = self._retention_result
        if result is retention.UNREADABLE:
            # The same sentence review_retention says, and for the same
            # reason (#342): the policy could not be read, so "nothing is
            # out of retention" would be a claim about the user's data
            # made from no evidence.
            self.toast(_('No se pudo comprobar qué borraría el motor'))
            return
        if result is None:
            self.toast(_('No hay instantáneas fuera de retención'))
            return
        from bitgnome.dialogs import RetentionDialog
        dialog = RetentionDialog(self, result, on_settings=self.open_settings)
        dialog.present()

    # -------------------------------------------------------------- actions
    def take_snapshot(self):
        if self._snap_worker_running or self.backend.busy_backup:
            self.toast(_('Ya hay una instantánea en curso'))
            return
        if self._busy_guard(_('crear una copia')):
            return
        if self.backend.error:
            # The header bar is not emptied by _show_backend_error(), so
            # this button answers in states where the content area is
            # already explaining the problem. Saying "no engine" when the
            # engine is right there sent the user after the wrong fix
            # (#442); the same wording as the screen behind it does not.
            self.toast(_('Núcleo no disponible')
                       if getattr(self.backend, 'core_missing', True)
                       else _('No se pudo leer la configuración'))
            return
        self._snap_worker_running = True
        self.backend.busy_backup = True
        self.backend.busy_owner = 'window'
        # The progress file is shared by every rsync of the profile: without
        # this the first poll shows the percentage of the previous operation
        # and the copy looks like it started at 87%.
        self.backend.clear_rsync_progress()
        # The path of the newest point, not the count: see
        # snapshot_was_created(). Asked through _newest_path(), because
        # self.chrono runs the other way and newest_snapshot_path() cannot
        # tell which list it was given (#452).
        self._newest_before_take = self._newest_path()
        self.snap_btn.set_sensitive(False)
        self.snap_btn.set_label(_('Copiando…'))

        from bitgnome.dialogs import ProgressDialog
        dialog = ProgressDialog(self, _('Tomando instantánea'),
                                _('Iniciando rsync…'), _('Parar la copia'))
        stage = dialog.stage
        stop_btn = dialog.stop_btn
        background_btn = dialog.background_btn
        dialog.present()
        self._snapshot_dialog = dialog

        state = {'stopped': False, 'background': False, 'attempts': 0,
                 'finished': False, 'sources': set()}

        def arm(delay, callback, seconds=False):
            """Arm a timer that belongs to THIS snapshot.

            The stop timers used to gate on self._snap_worker_running, which
            is window global, and their source ids were never kept. Starting
            a new copy within six seconds of a stop made the old escalate()
            send SIGKILL to the new rsync, so the second backup died on its
            own. done() now cancels every timer it armed.
            """
            holder = {}

            def run():
                state['sources'].discard(holder.get('id'))
                return callback()

            holder['id'] = (GLib.timeout_add_seconds(delay, run) if seconds
                            else GLib.timeout_add(delay, run))
            state['sources'].add(holder['id'])
            return holder['id']

        def escalate():
            if state['finished'] or not state['stopped']:
                return False
            import signal
            self.backend.stop_snapshot(signal.SIGKILL)
            return False

        def attempt_stop():
            if state['finished'] or not state['stopped']:
                return False
            pids = self.backend.stop_snapshot()
            if not pids and state['attempts'] < 4:
                state['attempts'] += 1
                arm(1000, attempt_stop)
            return False

        def stop_clicked(*_args):
            if state['stopped']:
                return
            state['stopped'] = True
            stage.set_text(_('Deteniendo la copia…'))
            stop_btn.set_sensitive(False)
            background_btn.set_sensitive(False)
            attempt_stop()
            arm(6, escalate, seconds=True)

        def to_background(*_args):
            state['background'] = True
            dialog.close()
            self.toast(_('La copia sigue en segundo plano. Te aviso al '
                         'terminar'))

        state.setdefault('closing', False)
        stop_btn.connect('clicked', stop_clicked)
        background_btn.connect('clicked', to_background)
        def on_close(*_args):
            # closing the window keeps the copy running, like the button.
            # A programmatic close (the copy finished) must not say that.
            if state.get('closing'):
                return False
            if not state['background']:
                state['background'] = True
                self.toast(_('La copia sigue en segundo plano. Te aviso al '
                             'terminar'))
            return False

        dialog.connect('close-request', on_close)
        self._request_stop = stop_clicked


        def poll():
            if state['background'] or state['stopped']:
                self._snap_poll_source = None
                return False
            message = self.backend.take_snapshot_message()
            if message and message[1]:
                stage.set_text(message[1][-140:])
            # takeSnapshotMessage() carries a stage and never a number, so
            # the dialog said "Creating backup" for however long the copy
            # took. The percentage is in the progress file, written by the
            # same filter for every rsync the core runs: the backup is a
            # single rsync over all the included folders (one
            # tools.Execute, snapshots.py:1500), so progress2 counts the
            # whole copy and the bar does not restart.
            reported = self.backend.rsync_progress()
            if reported:
                dialog.set_percent(reported['percent'],
                                   self._progress_detail(reported))
            return True

        self._snap_poll_source = GLib.timeout_add(400, poll)

        def done(error_message, error):
            # This snapshot is over: no timer of its own may outlive it and
            # reach the next rsync.
            state['finished'] = True
            for source in list(state['sources']):
                GLib.source_remove(source)
            state['sources'].clear()
            self._snap_worker_running = False
            if self.backend.busy_owner == 'window':
                self.backend.busy_backup = False
                self.backend.busy_owner = None
            self._request_stop = None
            if self._snap_poll_source is not None:
                GLib.source_remove(self._snap_poll_source)
                self._snap_poll_source = None
            self.snap_btn.set_sensitive(True)
            self.snap_btn.set_label(_('Crear copia ahora'))
            state['closing'] = True
            dialog.close()
            if self._close_dialog is not None:
                ui.dismiss(self._close_dialog)
                self._close_dialog = None
            def after():
                """Read the result of the backup, off the main thread.

                list_snapshots() walks the destination (and may mount it)
                and delete_snapshot() removes a whole tree: both used to run
                here, in the callback, freezing the window right when the
                user was watching the copy finish.
                """
                fresh = self.backend.list_snapshots()
                created = snapshot_was_created(
                    self._newest_before_take, fresh)
                discard_error = None
                if state['stopped'] and created:
                    # rsync returns 20 on SIGTERM and the core keeps the
                    # partial snapshot marked as failed. Discard it: the
                    # user asked to stop.
                    newest = fresh[0]
                    if getattr(newest, 'failed', False):
                        try:
                            self.backend.delete_snapshot(newest)
                            created = False
                            fresh = self.backend.list_snapshots()
                        except Exception as exc:  # noqa: BLE001
                            discard_error = exc
                if not created:
                    state['not_copied'] = self._why_nothing_was_copied()
                return fresh, created, discard_error

            def after_done(result, read_error):
                fresh, created, discard_error = (
                    result if result is not None else (None, False, read_error))
                if discard_error is not None:
                    # The partial snapshot is still in the destination, so
                    # "nothing was saved" would be a lie on top of a failure.
                    self.toast(
                        _('No se pudo descartar la copia parcial: {error}')
                        .format(error=discard_error))
                elif state['stopped'] and not created:
                    self.toast(_('Copia detenida. No se guardó nada'))
                elif state['stopped'] and created:
                    self.toast(_('La copia terminó antes de poder detenerla'))
                elif error:
                    self.toast(_('Error en la instantánea: {error}').format(
                        error=error))
                elif error_message:
                    # The backend already writes a full sentence and knows
                    # whether the snapshot exists or not.
                    self.toast(error_message)
                elif not created:
                    # The engine does not write a snapshot identical to the
                    # previous one: it removes the candidate and reports
                    # success (2.0.0-rc2, snapshots.py:1049-1082). Saying
                    # "point in time created" there is false, and the list
                    # shows nothing new, so the user cannot tell a lie from
                    # a broken backup. `created` was already computed above.
                    #
                    # A read that failed also leaves `created` False, and
                    # "nothing changed" is a second false claim on top of a
                    # failure. That was once reasoned away as belonging to
                    # the branch above, because `fresh is None` only happens
                    # when the worker raised - which is true, and is why
                    # guarding for None could not fail. The shape this has
                    # is `fresh == []` with destination_problem set and no
                    # exception at all: list_snapshots() swallows a
                    # destination that will not answer (#454). Measured: a
                    # copy whose mount was gone afterwards was announced
                    # with this very sentence.
                    problem = getattr(
                        self.backend, 'destination_problem', None)
                    if problem:
                        # The engine reported no error, so the copy itself
                        # ran; what is unknown is its result, and the
                        # backend's text is a full sentence that says why.
                        self.toast(
                            _('La copia terminó, pero no se pudo comprobar '
                              'el resultado. {error}').format(error=problem))
                    elif state.get('not_copied'):
                        self.toast(state['not_copied'])
                    else:
                        self.toast(_('Nada que copiar: no ha cambiado nada '
                                     'desde la última copia'))
                else:
                    self.toast(_('Punto en el tiempo creado'), _('Ver ahora'),
                               lambda: self.set_snapshot(None))
                # The list was already read in the worker: a second walk of
                # the same tree bought nothing.
                self.reload_snapshots(fresh)
                self._schedule_retention(force=True)
                if self._quit_when_done:
                    GLib.idle_add(self._close_now)
                return False

            Worker(after, after_done)

        Worker(self.backend.take_snapshot, done)

    @staticmethod
    def _watched_text(entries):
        """How many folders and files the profile copies, by their names.

        Three loose files read «3 carpetas vigiladas» (#529). The type is
        the engine's own: 0 is a folder and 1 is a file.
        """
        files = sum(1 for entry in entries if entry[1] == 1)
        folders = len(entries) - files
        if not files:
            return ngettext(
                '{folders} carpeta vigilada',
                '{folders} carpetas vigiladas',
                folders).format(folders=folders)
        if not folders:
            return ngettext(
                '{files} archivo vigilado',
                '{files} archivos vigilados',
                files).format(files=files)
        return _('{folders} y {files} vigilados').format(
            folders=ngettext('{count} carpeta', '{count} carpetas',
                             folders).format(count=folders),
            files=ngettext('{count} archivo', '{count} archivos',
                           files).format(count=files))

    def _why_nothing_was_copied(self):
        """A sentence when sources were left out of the copy, or None.

        The engine reports success for a source that is not on disk and for
        a link it does not follow, exactly as for a copy with no changes.
        Measured with either as the only folder: no snapshot, no error, and
        the app said nothing had changed «desde la última copia» without
        there being one (#536).

        One stat per entry, so call it off the main thread (#381).
        """
        try:
            entries = self.backend.cfg.include()
            missing = self.backend.missing_includes(entries)
            linked = self.backend.linked_includes(entries)
        except Exception:                  # noqa: BLE001
            return None
        # A folder that is gone comes first, as on the front page (#530).
        paths = missing or linked
        if not paths:
            return None
        names = ' · '.join(os.path.basename(path) or path
                           for path in paths[:2])
        if len(paths) > 2:
            names = _('{names} y {count} más').format(
                names=names, count=len(paths) - 2)
        if missing:
            return _('Sin copia nueva. No se encontró en el disco: '
                     '{names}').format(names=names)
        return _('Sin copia nueva. El contenido de los enlaces no se copia: '
                 '{names}').format(names=names)

    def _op_started(self, label):
        self._busy_ops += 1
        self._busy_label = label

    def _op_finished(self):
        self._busy_ops = max(0, self._busy_ops - 1)
        if self._busy_ops == 0 and self._quit_when_done \
                and not self._snap_worker_running:
            GLib.idle_add(self._close_now)

    def _on_close_request(self, *_args):
        if self._closing_after_foreign_stop:
            self.backend.release_mount()
            return False
        if not self._snap_worker_running:
            if self._busy_ops:
                return self._operation_close()
            if self.backend.busy_backup:
                return self._foreign_backup_close()
            self.backend.release_mount()
            return False
        if self._close_dialog is not None:
            return True
        dialog = ui.alert_class()(
            heading=_('Hay una copia en curso'),
            body=_('Si sales ahora, la copia se quedará a medias.'))
        dialog.add_response('cancel', _('Cancelar'))
        dialog.add_response('wait', _('Esperar'))
        dialog.add_response('stop', _('Detener y salir'))
        dialog.set_response_appearance('stop',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('wait')
        dialog.set_close_response('cancel')
        dialog.connect('response', self._on_close_response)
        self._close_dialog = dialog
        ui.present_dialog(dialog, self)
        return True

    def _foreign_backup_close(self):
        """A backup started by the wizard is running; the window does not own
        its worker, so it can only ask or stop it."""
        if self._close_dialog is not None:
            return True
        dialog = ui.alert_class()(
            heading=_('Hay una copia en curso'),
            body=_('La está ejecutando el asistente. Si sales ahora se '
                   'quedará a medias.'))
        dialog.add_response('cancel', _('Cancelar'))
        dialog.add_response('stop', _('Detener y salir'))
        dialog.set_response_appearance('stop',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response('cancel')

        def on_response(dlg, response):
            self._close_dialog = None
            ui.dismiss(dlg)
            if response != 'stop':
                return
            self.backend.stop_snapshot()
            self.toast(_('Deteniendo la copia y saliendo…'))
            self._wait_foreign_and_close()

        dialog.connect('response', on_response)
        self._close_dialog = dialog
        ui.present_dialog(dialog, self)
        return True

    def _operation_close(self):
        if self._close_dialog is not None:
            return True
        dialog = ui.alert_class()(
            heading=_('Hay una operación en curso'),
            body=_('Se está ejecutando una {operation}. Si sales ahora '
                   'se quedará a medias.').format(operation=self._busy_label))
        dialog.add_response('cancel', _('Cancelar'))
        dialog.add_response('wait', _('Esperar'))
        dialog.add_response('stop', _('Detener y salir'))
        dialog.set_response_appearance('stop',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('wait')
        dialog.set_close_response('cancel')

        def on_response(dlg, response):
            self._close_dialog = None
            ui.dismiss(dlg)
            if response == 'cancel':
                self._quit_when_done = False
                return
            self._quit_when_done = True
            if response == 'stop':
                self.backend.stop_snapshot()
                GLib.timeout_add_seconds(6, self._escalate_operation)
            if not self._busy_ops and not self._snap_worker_running:
                GLib.idle_add(self._close_now)

        dialog.connect('response', on_response)
        self._close_dialog = dialog
        ui.present_dialog(dialog, self)
        return True

    def _escalate_operation(self):
        if self._busy_ops:
            import signal
            self.backend.stop_snapshot(signal.SIGKILL)
        return False

    def _wait_foreign_and_close(self, tries=0):
        if not self.backend.busy_backup or tries >= 24:
            self._closing_after_foreign_stop = True
            self.close()
            return False
        if tries == 8:
            import signal
            self.backend.stop_snapshot(signal.SIGKILL)
        GLib.timeout_add(500, self._wait_foreign_and_close, tries + 1)
        return False

    def _on_close_response(self, dialog, response):
        self._close_dialog = None
        ui.dismiss(dialog)
        if response == 'cancel':
            self._quit_when_done = False
            return
        if response == 'stop' and self._request_stop is not None:
            self._request_stop()
        self._quit_when_done = True
        self.toast(_('Se cerrará al terminar la copia') if response == 'wait'
                   else _('Deteniendo la copia y saliendo…'))
        if not self._snap_worker_running:
            GLib.idle_add(self._close_now)

    def _close_now(self):
        if self._busy_ops:
            return False
        self._quit_when_done = False
        self.backend.release_mount()
        self.close()
        return False

    def restore_selection(self, other_location=False):
        if self._busy_guard(_('restaurar')):
            return
        sid = self._current_sid()
        if sid is None:
            self.toast(_('Viaja a un punto en el tiempo para restaurar'))
            return
        if not self.selected:
            self.toast(_('Selecciona un archivo o carpeta'))
            return
        # BiT restores from absolute paths in both 1.6.x and 2.0
        rel = '/' + self.selected['rel']
        from bitgnome.dialogs import RestoreDialog
        dialog = RestoreDialog(self, self.backend, sid, rel, other_location)
        dialog.on_confirm = self._on_restore_confirmed
        dialog.present()

    def _on_restore_confirmed(self, sid, rel, restore_to, delete, backup,
                              only_new):
        """Restore with the progress and the stop the backup already had.

        It used to be a toast and nothing else: no stage, no percentage and
        no way to stop, on the one operation that writes over the user's
        own files. Stopping is not as clean as stopping a backup, so the
        dialog says what it leaves behind before the button is pressed.
        """
        self._op_started(_('restauración'))
        # Otherwise the first poll shows the percentage left over from the
        # previous rsync, which reads as a restore that began at 87%.
        self.backend.clear_rsync_progress()

        from bitgnome.dialogs import ProgressDialog
        dialog = ProgressDialog(
            self, _('Restaurando'), _('Iniciando rsync…'),
            _('Parar la restauración'),
            note=_('Si la paras, los archivos que ya se hayan escrito se '
                   'quedan como están.'))
        dialog.present()
        self._restore_dialog = dialog

        state = {'stopped': False, 'background': False, 'attempts': 0,
                 'finished': False, 'sources': set()}

        def arm(delay, fn, seconds=False):
            """A timer that belongs to THIS restore and dies with it.

            Same reason as in take_snapshot(): a stop timer that outlives
            its operation reaches the next rsync and kills that one.
            """
            holder = {}

            def run():
                state['sources'].discard(holder.get('id'))
                return fn()

            holder['id'] = (GLib.timeout_add_seconds(delay, run) if seconds
                            else GLib.timeout_add(delay, run))
            state['sources'].add(holder['id'])
            return holder['id']

        def escalate():
            if state['finished'] or not state['stopped']:
                return False
            import signal
            self.backend.stop_restore(signal.SIGKILL)
            return False

        def attempt_stop():
            if state['finished'] or not state['stopped']:
                return False
            pids = self.backend.stop_restore()
            if not pids and state['attempts'] < 4:
                state['attempts'] += 1
                arm(1000, attempt_stop)
            return False

        def stop_clicked(*_args):
            if state['stopped']:
                return
            state['stopped'] = True
            dialog.stopping(_('Deteniendo la restauración…'))
            attempt_stop()
            arm(6, escalate, seconds=True)

        def to_background(*_args):
            state['background'] = True
            dialog.close()
            self.toast(_('La restauración sigue en segundo plano. Te aviso '
                         'al terminar'))

        state['closing'] = False
        dialog.stop_btn.connect('clicked', stop_clicked)
        dialog.background_btn.connect('clicked', to_background)

        def on_close(*_args):
            if state['closing']:
                return False
            if not state['background']:
                state['background'] = True
                self.toast(_('La restauración sigue en segundo plano. Te '
                             'aviso al terminar'))
            return False

        dialog.connect('close-request', on_close)

        def poll():
            if state['finished'] or state['background'] or state['stopped']:
                return False
            reported = self.backend.rsync_progress()
            if reported:
                dialog.set_percent(reported['percent'],
                                   self._progress_detail(reported))
            return True

        arm(400, poll)

        def report(message, _user_data=None):
            """Show an rsync line. Runs on the worker thread.

            The core calls this from two places with different arities, and
            the first thing it sends is the whole rsync command line, which
            is useless here and hundreds of characters long.
            """
            text = (message or '').strip()
            if not text or text.startswith(('rsync', 'nocache')):
                return

            def show():
                if not state['finished'] and not state['stopped']:
                    dialog.set_stage(text[-140:])
                return False

            GLib.idle_add(show)

        def work():
            return self.backend.restore(sid, rel, restore_to=restore_to,
                                        delete=delete, backup=backup,
                                        only_new=only_new, callback=report)

        def done(result, error):
            state['finished'] = True
            for source in list(state['sources']):
                GLib.source_remove(source)
            state['sources'].clear()
            self._op_finished()
            state['closing'] = True
            dialog.close()
            self._restore_dialog = None
            if error:
                self.toast(_('Error al restaurar: {error}').format(
                    error=error))
                return
            # The log offered here is the restore's own: the engine writes
            # restores to logger.info() and never to the snapshot log, so
            # «Ver registro» used to open the log of the last backup, which
            # has no line about the restore that just failed (#448).
            if state['stopped']:
                # Honest about what a stopped restore leaves behind: the
                # core does not undo the files rsync already wrote.
                self.toast(_('Restauración detenida. Los archivos ya '
                             'restaurados se quedan como están'),
                           _('Ver registro'), self.show_restore_log)
                return
            missing, checked = result if result else ([], 0)
            if missing and len(missing) >= checked:
                # The engine raised nothing and wrote nothing. Saying
                # «Restaurado» here is the one lie this application must
                # not tell: the user stops looking (#361).
                self.toast(_('No se ha restaurado nada: los archivos no '
                             'están en su sitio'),
                           _('Ver registro'), self.show_restore_log)
            elif missing:
                self.toast(
                    _('Restaurado a medias: {count} de {total} no han '
                      'vuelto').format(count=len(missing), total=checked),
                    _('Ver registro'), self.show_restore_log)
            else:
                self.toast(_('Restaurado'), _('Ver registro'),
                           self.show_restore_log)

        Worker(work, done)

    def forget_selection(self):
        if not self.selected:
            return
        # The progress dialog is not modal, so the window stays usable during
        # a backup. Without this guard the includes were rewritten and saved
        # on the very config the engine is running with, and reload_snapshots()
        # built a second MountManager from the GTK thread while take_snapshot
        # had released the mount.
        if self._busy_guard(_('dejar de copiar una carpeta')):
            return
        name = self.selected['name']
        absolute = '/' + self.selected['rel']
        entries, unreadable = self._include_roots_state()
        if unreadable:
            # Measured: with the list unreadable this method took the other
            # branch and wrote an exclusion for a folder that stayed in the
            # include list, so the profile ended up copying it and
            # excluding it at once, and the toast said «dejará de copiarse»
            # instead of «ya no se copiará». The two branches do different
            # things to the configuration, and which one is right cannot be
            # decided without the list (#417).
            self.toast(_('No se pudo leer la lista de carpetas copiadas: no '
                         'se puede saber si «{name}» es una de ellas')
                       .format(name=name))
            return
        roots = {path.lstrip('/') for path, _t in entries}
        if self.selected['rel'] in roots:
            old = list(self.cfg.include())
            new = [e for e in old if e[0].lstrip('/') != self.selected['rel']]
            try:
                self.cfg.setInclude(new)
                if not ui.save(self.cfg):
                    self.cfg.setInclude(old)
                    self.toast(_('No se pudo guardar el cambio'))
                    return
            except Exception as exc:  # noqa: BLE001
                self.cfg.setInclude(old)
                self.toast(_('No se pudo quitar la carpeta: {error}')
                           .format(error=exc))
                return
            self.toast(_('«{name}» ya no se copiará').format(name=name),
                       _('Deshacer'),
                       lambda: self._undo_remove_include(old))
            self.reload_snapshots()
            return
        try:
            patterns = list(self.cfg.exclude())
        except Exception:  # noqa: BLE001
            patterns = []
        if absolute in patterns:
            self.toast(_('«{name}» ya estaba excluido').format(name=name))
            return
        patterns.append(absolute)
        try:
            self.cfg.setExclude(patterns)
            if not ui.save(self.cfg):
                self.cfg.setExclude(patterns[:-1])
                self.toast(_('No se pudo guardar la exclusión'))
                return
        except Exception as exc:  # noqa: BLE001
            self.toast(_('No se pudo excluir: {error}').format(error=exc))
            return
        self.toast(_('«{name}» dejará de copiarse').format(name=name),
                   _('Deshacer'), lambda: self._undo_exclude(absolute))

    def _undo_remove_include(self, entries):
        # The undo lives in a toast and outlives the action: a backup may
        # have started in the meantime.
        if self._busy_guard(_('volver a copiar una carpeta')):
            return
        try:
            # Read before writing, so a refused save can put it back. The
            # sibling below already did this and this one did not: it
            # announced the failure and left the folder in the list the app
            # navigates and searches, while the file on disk did not have
            # it, so the search said it covered a folder the next backup
            # was not going to copy (#458).
            previous = [(path, ftype) for path, ftype in self.cfg.include()]
            self.cfg.setInclude(entries)
            if ui.save(self.cfg):
                self.toast(_('Vuelve a estar protegida'))
                self.reload_snapshots()
            else:
                self.cfg.setInclude(previous)
                self.toast(_('No se pudo guardar el cambio'))
        except Exception as exc:  # noqa: BLE001
            # Not `pass`: this is a button the user pressed, and swallowing
            # the failure made it do nothing and say nothing.
            self.toast(_('No se pudo deshacer: {error}').format(error=exc))

    def _undo_exclude(self, absolute):
        if self._busy_guard(_('volver a copiar un archivo')):
            return
        try:
            patterns = [p for p in self.cfg.exclude() if p != absolute]
            self.cfg.setExclude(patterns)
            if ui.save(self.cfg):
                self.toast(_('Sigue protegido'))
            else:
                self.cfg.setExclude(patterns + [absolute])
                self.toast(_('No se pudo guardar el cambio'))
        except Exception as exc:  # noqa: BLE001
            # Same as the sibling above: a button that does nothing and
            # says nothing is worse than one that explains itself (#458).
            self.toast(_('No se pudo deshacer: {error}').format(error=exc))

    def name_current_snapshot(self):
        """Name the selected point so retention leaves it alone.

        retention.py already honours dontRemoveNamedSnapshots, so naming
        was the one protection the engine offers that the app had no way of
        enabling: the SID.name setter had zero uses here.
        """
        if self._busy_guard(_('nombrar una instantánea')):
            return
        sid = self._current_sid()
        if sid is None:
            self.toast(_('Elige un punto en el tiempo primero'))
            return
        when = self.backend.snapshot_label(sid)
        label = ui.short_label(when) if isinstance(when, datetime.datetime) \
            else str(sid)
        dialog = ui.alert_class()(
            heading=_('Nombrar este punto en el tiempo'),
            body=_('Un punto con nombre no se elimina automáticamente por '
                   'antigüedad. Deja el nombre vacío para quitarle la '
                   'protección.\n\nInstantánea del {label}.').format(
                       label=label))
        entry = Gtk.Entry(hexpand=True)
        entry.set_text(self.backend.snapshot_name(sid))
        ui.a11y(entry, _('Nombre de la instantánea'))
        entry.set_activates_default(True)
        dialog.set_extra_child(entry)
        dialog.add_response('cancel', _('Cancelar'))
        dialog.add_response('save', _('Guardar'))
        dialog.set_response_appearance('save',
                                       Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('save')
        dialog.set_close_response('cancel')
        self.name_entry = entry
        dialog.connect('response', self._on_name_response, sid, entry)
        ui.present_dialog(dialog, self)

    def _on_name_response(self, _dialog, response, sid, entry):
        if response != 'save':
            return
        name = entry.get_text().strip()

        self._op_started(_('nombrado'))

        def work():
            self.backend.set_snapshot_name(sid, name)

        def done(_result, error):
            self._op_finished()
            if error:
                self.toast(_('Error al nombrar: {error}').format(error=error))
                return
            self.toast(_('Punto protegido de la eliminación automática')
                       if name else _('Nombre quitado'))
            self.render()
            self._schedule_retention(force=True)

        Worker(work, done)

    def delete_current_snapshot(self):
        if self._busy_guard(_('borrar una instantánea')):
            return
        sid = self._current_sid()
        if sid is None:
            self.toast(_('Elige un punto en el tiempo primero'))
            return
        when = self.backend.snapshot_label(sid)
        label = ui.short_label(when) if isinstance(when, datetime.datetime) \
            else str(sid)
        dialog = ui.alert_class()(
            heading=_('¿Eliminar este punto en el tiempo?'),
            body=_('Se eliminará permanentemente la instantánea del {label}. '
                   'Esta acción no se puede deshacer.').format(label=label))
        dialog.add_response('cancel', _('Cancelar'))
        dialog.add_response('delete', _('Eliminar'))
        dialog.set_response_appearance('delete',
                                       Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect('response', self._on_delete_response, sid)
        ui.present_dialog(dialog, self)

    def _on_delete_response(self, _dialog, response, sid):
        if response != 'delete':
            return

        self._op_started(_('eliminación'))
        def work():
            self.backend.delete_snapshot(sid)

        def done(_result, error):
            self._op_finished()
            if error:
                self.toast(_('Error al eliminar: {error}').format(
                    error=error))
                return
            self.toast(_('Punto en el tiempo eliminado'))
            self.index = None
            self.reload_snapshots()
            self._schedule_retention(force=True)

        Worker(work, done)

    def show_log(self):
        from bitgnome.dialogs import LogViewDialog
        LogViewDialog(self, self.backend).present()

    def show_restore_log(self):
        """The log of the restore that just ran, not the backup's.

        The engine logs restores through logger.info(), so the snapshot log
        has no line about them: offering it after a restore that brought
        nothing back sent the user to read about the last copy instead
        (#448).
        """
        from bitgnome.dialogs import LogViewDialog
        LogViewDialog(self, self.backend,
                      source=self.backend.restore_log,
                      title=_('Registro de la restauración')).present()

    def show_diff(self, rel=None):
        sid = self._current_sid()
        if sid is None:
            self.toast(_('«Ahora» no tiene con qué comparar: elige un '
                         'punto'))
            return
        if rel is None:
            if not self.selected:
                self.toast(_('Selecciona un archivo para comparar'))
                return
            if self.selected['is_dir']:
                self.toast(_('La comparación funciona con archivos, no '
                             'carpetas'))
                return
            rel = self.selected['rel']
        older = self.chrono[self.index - 1] if self.index else None
        from bitgnome.dialogs import DiffDialog
        DiffDialog(self, sid, rel, older).present()

    # ---------------------------------------------------------------- play
    def toggle_play(self):
        if self._playing:
            self._stop_play()
            return
        if not self.chrono:
            return
        self.set_snapshot(0)
        self._playing = True
        self.play_btn.set_icon_name('media-playback-pause-symbolic')
        self._play_source = GLib.timeout_add(650, self._play_tick)

    def _play_tick(self):
        if not self._playing or self.index is None:
            self._stop_play()
            return False
        if self.index + 1 >= len(self.chrono):
            self._stop_play()
            return False
        try:
            self.set_snapshot(self.index + 1, stop_play=False)
        except Exception as exc:  # noqa: BLE001
            self._stop_play()
            self.toast(_('No se pudo reproducir el historial: {error}')
                       .format(error=exc))
            return False
        return True

    def _stop_play(self):
        was_playing = self._playing
        self._playing = False
        if self._play_source is not None:
            GLib.source_remove(self._play_source)
            self._play_source = None
        self.play_btn.set_icon_name('media-playback-start-symbolic')
        if was_playing and self._search_stale:
            # The results belong to the point playback started from, so they
            # are brought up to date now that it stopped.
            self._search_stale = False
            self._refresh_search()

    # --------------------------------------------------------------- error
    def _show_backend_error(self, error):
        while child := self.content.get_first_child():
            self.content.remove(child)
        if getattr(self.backend, 'core_missing', True):
            title = _('Núcleo de Back In Time no disponible')
            description = _('{error}\n\nInstala el paquete backintime (o '
                            'backintime-common) o define BACKINTIME_COMMON '
                            'apuntando a la carpeta common/ del código '
                            'fuente.').format(error=error)
        else:
            # The engine imported fine and the config is what failed, so
            # the install advice above would send the user to reinstall a
            # package that is already there (#442). Measured causes: the
            # file left owned by root after Back In Time's own root mode,
            # a save cut short by a power loss or a full disk, a file
            # replaced by a directory.
            title = _('No se pudo leer la configuración')
            description = _(
                '{error}\n\nEl núcleo de Back In Time está instalado: lo '
                'que no se ha podido leer es el archivo de configuración '
                '«{path}». Revisa sus permisos o restáuralo desde una '
                'copia.').format(error=error,
                                 path=self.backend.config_path() or
                                 _('(ruta desconocida)'))
        page = Adw.StatusPage(
            title=title, description=description,
            icon_name='dialog-warning-symbolic', vexpand=True)
        self.content.append(page)
        self.hero.set_visible(False)
