"""Take over backups that are already on a disk.

Back In Time keeps them in ``<folder>/backintime/<host>/<user>/<profile>``
and looks only in the branch its configuration names, so a new computer, a
new user name or a lost configuration make them invisible. Connecting is
pointing the profile at that branch and bringing back the settings each
snapshot carries in its own ``config`` file.
"""
import os
import re

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gtk  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome.i18n import _, ngettext  # noqa: E402

SNAPSHOT = re.compile(r'^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)\d\d(-\d{3})?$')
ENCRYPTED = ('gocryptfs.conf', '.encfs6.xml')

#: Where and how the backup is reached belongs to this computer, not to the
#: one that wrote the configuration.
NOT_ADOPTED = ('snapshots.mode', 'snapshots.path', 'snapshots.ssh',
               'snapshots.local', 'snapshots.password')


class EncryptedBackup(Exception):
    """The folder holds an encrypted backup, which cannot be listed."""


def _root_of(folder):
    """The folder above ``backintime``, from wherever in it was picked."""
    folder = os.path.abspath(folder)
    current = folder
    for _level in range(6):
        parent, name = os.path.split(current)
        if name == 'backintime' and parent != current:
            return parent
        if parent == current:
            break
        current = parent
    return folder


def _folders(path):
    try:
        with os.scandir(path) as entries:
            return sorted(e.name for e in entries
                          if e.is_dir(follow_symlinks=False))
    except OSError:
        return []


def find_backups(folder):
    """Every backup under ``folder``, the most recent first. Reads the disk."""
    for root in dict.fromkeys((os.path.abspath(folder), _root_of(folder))):
        found = _scan(root)
        if found:
            return found
        if any(os.path.exists(os.path.join(root, name))
               for name in ENCRYPTED):
            raise EncryptedBackup(root)
    # An unreadable folder must not be answered with «there is nothing».
    os.listdir(folder)
    return []


def _scan(root):
    found = []
    base = os.path.join(root, 'backintime')
    for host in _folders(base):
        for user in _folders(os.path.join(base, host)):
            for profile in _folders(os.path.join(base, host, user)):
                path = os.path.join(base, host, user, profile)
                # The engine lists only those with their files inside.
                sids = [n for n in _folders(path) if SNAPSHOT.match(n)
                        and os.path.isdir(os.path.join(path, n, 'backup'))]
                if sids:
                    found.append({
                        'root': root, 'host': host, 'user': user,
                        'profile': profile, 'count': len(sids),
                        'latest': sids[-1],
                        'settings': _settings(path, sids, profile)})
    return sorted(found, key=lambda b: b['latest'], reverse=True)


def _settings(path, sids, profile):
    """The profile settings stored in the newest snapshot that has them."""
    for sid in reversed(sids):
        try:
            with open(os.path.join(path, sid, 'config'),
                      encoding='utf-8') as handle:
                lines = handle.read().splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        values = dict(line.split('=', 1) for line in lines if '=' in line)
        # The folder is named after the profile unless the user changed it.
        number = next((m[1] for key, value in values.items()
                       if value == profile and (m := re.match(
                           r'profile(\d+)\.snapshots\.path\.profile$', key))),
                      profile)
        prefix = f'profile{number}.'
        return {key[len(prefix):]: value for key, value in values.items()
                if key.startswith(prefix + 'snapshots.')
                and not key[len(prefix):].startswith(NOT_ADOPTED)}
    return {}


def adopt(backend, backup):
    """Point the current profile at ``backup`` and bring its settings back.

    The schedule stays off: the computer that made the backup may still be
    running it, and two of them must not write to the same place unasked.
    """
    cfg = backend.cfg
    pid = backend.current_profile()
    try:
        cfg.setSnapshotsMode('local', pid)
        cfg.set_snapshots_path(backup['root'], pid)
        cfg.setHostUserProfile(backup['host'], backup['user'],
                               backup['profile'], pid)
        if backup['settings']:
            cfg.setInclude([], pid)
            cfg.setExclude([], pid)
            write = getattr(cfg, 'setProfileStrValue', None)
            for key, value in backup['settings'].items():
                if write is not None:
                    write(key, value, pid)
                else:
                    cfg.get_profile(pid)[key] = value
        backend._save_config()
    except Exception:
        backend._reload_config()
        raise


def _when(sid):
    year, month, day, hour, minute = SNAPSHOT.match(sid).groups()[:5]
    return f'{year}-{month}-{day} {hour}:{minute}'


class ConnectDialog(Adw.Window):
    """Which of the backups found is the one to connect to."""

    def __init__(self, parent, backups, on_connect):
        super().__init__(transient_for=parent, modal=True,
                         title=_('Conectar con un respaldo'),
                         default_width=460)
        ui.apply_theme(self)
        self.backups = backups
        self.on_connect = on_connect

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.append(Adw.HeaderBar())
        self.set_content(root)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        for side in ('top', 'bottom', 'start', 'end'):
            getattr(box, f'set_margin_{side}')(18)
        root.append(box)

        self.choices = []
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        rows.add_css_class('boxed-list')
        for backup in backups:
            count = ngettext('{count} copia', '{count} copias',
                             backup['count']).format(count=backup['count'])
            row = Adw.ActionRow(
                title=f"{backup['user']} · {backup['host']}",
                subtitle=_('{count}, la última del {date}').format(
                    count=count, date=_when(backup['latest'])),
                use_markup=False)
            if len(backups) > 1:
                choice = Gtk.CheckButton(valign=Gtk.Align.CENTER)
                if self.choices:
                    choice.set_group(self.choices[0])
                else:
                    choice.set_active(True)
                self.choices.append(choice)
                row.add_prefix(choice)
                row.set_activatable_widget(choice)
            rows.append(row)
        # A disk shared by many computers must not push the button off screen.
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    propagate_natural_height=True,
                                    max_content_height=360)
        scroll.set_child(rows)
        box.append(scroll)

        note = Gtk.Label(wrap=True, xalign=0, label=_(
            'Las copias nuevas se añadirán a estas. Las automáticas quedan '
            'desactivadas hasta que las actives en Ajustes.'))
        note.add_css_class('dim-label')
        box.append(note)

        self.connect_btn = Gtk.Button(label=_('Conectar'),
                                      halign=Gtk.Align.CENTER)
        self.connect_btn.add_css_class('suggested-action')
        self.connect_btn.add_css_class('pill')
        self.connect_btn.connect('clicked', self._accept)
        box.append(self.connect_btn)

    def _accept(self, _button):
        index = next((i for i, choice in enumerate(self.choices)
                      if choice.get_active()), 0)
        self.close()
        self.on_connect(self.backups[index])
