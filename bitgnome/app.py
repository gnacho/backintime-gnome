"""Adw.Application wiring: actions, shortcuts, about."""
import sys

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from bitgnome import APP_ID, __version__  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.i18n import _  # noqa: E402


class BackInTimeApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.backend = Backend()
        self._add_action('quit', self._quit, ['<Control>q'])
        self._add_action('preferences', lambda *_: self._win('open_settings'),
                         ['<Control>comma'])
        self._add_action('advanced-preferences', self._advanced_preferences)
        self._add_action('about', self._about)
        self._add_action('shortcuts', self._shortcuts)
        self._add_action('first-run', lambda *_: self._win('open_wizard'))
        self._add_action('delete-snapshot',
                         lambda *_: self._win('delete_current_snapshot'))
        self._add_action('name-snapshot',
                         lambda *_: self._win('name_current_snapshot'))
        self._add_action('retention', lambda *_: self._win('review_retention'))
        self._add_action('take-snapshot', lambda *_: self._win('take_snapshot'),
                         ['<Control>s'])
        self._add_action('restore', lambda *_: self._win('restore_selection'),
                         ['<Control>r'])
        self._add_action('restore-to', lambda *_: self._win('restore_selection', True))
        self._add_action('log-view', lambda *_: self._win('show_log'))
        self._add_action('diff', lambda *_: self._win('show_diff'))

    def _quit(self, *_):
        # Quitting has to close the main window even when a dialog holds the
        # focus: closing the dialog is not what Ctrl+Q was asked to do.
        win = self.main_window()
        if win is not None:
            win.close()
        else:
            self.quit()

    def main_window(self):
        """The main window, not whichever dialog happens to have focus.

        Every dialog here is an Adw.Window of its own (the settings sheet,
        the wizard, restore, log, diff, retention, password), so while one
        is open get_active_window() returns the dialog, which has none of
        the methods the actions below call. Without focus it returns None,
        and menu actions would do nothing at all.
        """
        from bitgnome.window import MainWindow
        active = self.get_active_window()
        if isinstance(active, MainWindow):
            return active
        for win in self.get_windows():
            if isinstance(win, MainWindow):
                return win
        return None

    def _win(self, method, *args):
        win = self.main_window()
        handler = getattr(win, method, None)
        if handler is None:
            # Better a shortcut that does nothing than an AttributeError
            # raised inside a GAction handler, where nothing catches it.
            return
        handler(*args)

    def _add_action(self, name, callback, shortcuts=None):
        action = Gio.SimpleAction.new(name, None)
        action.connect('activate', callback)
        self.add_action(action)
        if shortcuts:
            self.set_accels_for_action(f'app.{name}', shortcuts)

    def do_activate(self):
        from bitgnome.window import MainWindow
        # A second launch (another `backintime-gnome`, with or without `--first-run`) has to
        # present the main window already open instead of creating another
        # one, and has to find it even when a dialog has the focus.
        win = self.main_window() or MainWindow(self)
        win.present()

    def do_command_line(self, command_line):
        args = command_line.get_arguments() or []
        self.activate()
        if '--first-run' in args:
            self._win('open_wizard')
        return 0

    def _preferences(self, *_):
        self._win('open_settings')

    def _advanced_preferences(self, *_):
        from bitgnome import ui
        from bitgnome.prefs import PreferencesWindow
        # The parent moved out of the constructor: Adw.PreferencesDialog
        # has no transient-for and takes it here instead (#316).
        self.preferences = PreferencesWindow(self)
        ui.present_dialog(self.preferences, self.get_active_window())

    @staticmethod
    def _engine_line():
        """Which Back In Time is driving this, for the About window.

        The app behaves differently depending on what the engine can do,
        and engines differ more than their version numbers suggest, so
        naming the loaded one is the only way to read a bug report.

        Degrades honestly rather than printing None: Debian packages the
        engine without its VERSION file, so "found but unnamed" is a real
        state and says so.
        """
        from bitgnome import backend as engine
        engine._locate_common()
        path = engine.common_path()
        if not path:
            return _('Núcleo de Back In Time: no encontrado')
        version = engine.bit_version()
        if not version:
            return _('Núcleo de Back In Time: instalado, versión desconocida')
        return _('Núcleo de Back In Time: {version}').format(version=version)

    def _about(self, *_args):
        from bitgnome import backend as engine
        from bitgnome import ui
        from bitgnome.ui import has_icon
        icon = APP_ID if has_icon(APP_ID) else 'document-revert-symbolic'
        # Adw.AboutDialog on libadwaita 1.5 and newer, Adw.AboutWindow on
        # Debian 12, which has no such class. The parent is handed over by
        # ui.present_dialog instead of in the constructor, because the new
        # one is not a window and has no transient-for (#316).
        dialog = ui.about_class()(
            application_name=_('Back In Time para GNOME'),
            application_icon=icon,
            version=__version__,
            developer_name=_('Equipo de Back In Time · front GNOME'),
            license_type=Gtk.License.GPL_2_0,
            website='https://backintime.cloudless.club/',
            issue_url='https://github.com/gnacho/backintime-gnome/issues',
            comments=_('Interfaz GTK4 + libadwaita sobre el núcleo de Back In '
                       'Time.') + '\n\n' + self._engine_line(),
        )
        # The engine is theirs; problems with this window are not (#591).
        dialog.add_link('Back In Time',
                        'https://github.com/bit-team/backintime')
        # Where the copy button in Troubleshooting points: the path is what
        # makes a bug report answerable when the wrong core is loaded.
        dialog.set_debug_info('\n'.join((
            f'backintime-gnome {__version__}',
            self._engine_line(),
            f'common/: {engine.common_path() or "-"}',
        )))
        # Not modal: the About box was never modal here, and the point of
        # Troubleshooting is copying a path out of it while looking at the
        # window behind.
        ui.present_dialog(dialog, self.get_active_window(), modal=False)

    def _shortcuts(self, *_args):
        builder = Gtk.Builder()
        # The window is built from XML, so every title goes through gettext
        # before it reaches the builder.
        builder.add_from_string('''
<interface>
  <object class="GtkShortcutsWindow" id="win">
    <property name="modal">True</property>
    <child>
      <object class="GtkShortcutsSection">
        <child>
          <object class="GtkShortcutsGroup">
            <property name="title">{general}</property>
            <child><object class="GtkShortcutsShortcut">
              <property name="title">{snapshot}</property>
              <property name="accelerator">&lt;Control&gt;s</property>
            </object></child>
            <child><object class="GtkShortcutsShortcut">
              <property name="title">{restore}</property>
              <property name="accelerator">&lt;Control&gt;r</property>
            </object></child>
            <child><object class="GtkShortcutsShortcut">
              <property name="title">{settings}</property>
              <property name="accelerator">&lt;Control&gt;comma</property>
            </object></child>
            <child><object class="GtkShortcutsShortcut">
              <property name="title">{previous}</property>
              <property name="accelerator">Left</property>
            </object></child>
            <child><object class="GtkShortcutsShortcut">
              <property name="title">{next_point}</property>
              <property name="accelerator">Right</property>
            </object></child>
            <child><object class="GtkShortcutsShortcut">
              <property name="title">{back_to_present}</property>
              <property name="accelerator">Escape</property>
            </object></child>
            <child><object class="GtkShortcutsShortcut">
              <property name="title">{quit}</property>
              <property name="accelerator">&lt;Control&gt;q</property>
            </object></child>
          </object>
        </child>
      </object>
    </child>
  </object>
</interface>'''.format(general=_('General'),
                       snapshot=_('Tomar instantánea'),
                       restore=_('Restaurar'),
                       settings=_('Ajustes'),
                       previous=_('Punto anterior'),
                       next_point=_('Punto siguiente'),
                       back_to_present=_('Volver al presente'),
                       quit=_('Salir')))
        win = builder.get_object('win')
        win.set_transient_for(self.get_active_window())
        win.present()


USAGE = """Usage: backintime-gnome [OPTION]

Options:
  --first-run   Open the first-run wizard even if the profile is configured
  --help        Show this help and exit
"""


def main():
    argv = list(sys.argv)
    flags = argv[1:]
    if '--help' in flags or '-h' in flags:
        print(USAGE, end='')
        return 0

    force_wizard = '--first-run' in flags
    # Back In Time's own argument parser reads sys.argv while the config is
    # loaded, so GUI flags must be gone before the app is built. The flag is
    # still passed to GApplication so a running instance receives it.
    sys.argv = [argv[0]] + [flag for flag in flags if flag != '--first-run']

    app = BackInTimeApp()
    app.force_wizard = force_wizard
    return app.run([argv[0]] + flags)
