"""Backend adapter: thin async-friendly layer over Back In Time's ``common``.

The whole point of this frontend is that the backup engine is *not*
reimplemented: we import ``common/`` from an installed Back In Time (or a
checkout pointed by ``BACKINTIME_COMMON``) and drive ``config.Config``,
``snapshots.Snapshots`` and friends exactly like the Qt GUI does.

Works with the Back In Time 1.x and 2.x engines. Every difference is
detected at runtime by capability and never by version number: gocryptfs
appeared during 1.x (1.5.5 has none, 1.7.0 has it over local paths) and
2.0 dropped EncFS, so a version range describes none of it (#248).
"""
import collections
import configparser
import contextlib
import datetime
import inspect
import json
import os
import pathlib
import re
import shutil
import shlex
import subprocess
import sys
import threading

from bitgnome.i18n import _

_LOCATED = False
_IMPORT_ERROR = None

# Seconds for one fusermount call and for the whole release_mount(), which
# runs on the GTK thread while the window is closing.
UNMOUNT_TIMEOUT = 10
RELEASE_TIMEOUT = 20

# The characters that make Pango draw a label on two lines. Measured one by
# one on the label that draws a profile name, because the obvious shortcut
# is wrong in both directions: '\n' alone misses three of them, and
# str.splitlines() also reports '\v', '\f', FS, GS, RS and NEL, none of
# which split anything on screen (#525).
LINE_BREAKS = '\n\r\u2028\u2029'

# BiT modules, populated by _locate_common()
config = None
snapshots = None
snapshotlog = None
mount = None
# 2.0 only: 1.6.x has no setup validator, and the SSH guided setup checks
# for it instead of assuming it.
sshsetupvalidator = None
tools = None
logger = None
bitbase = None
bitbase_module = None   # raw module in both 1.x and 2.x (TimeUnit lives here)


def _prime_engine_translations():
    """Leave a translation function in ``builtins`` before the core loads.

    ``tools.py`` and ``config.py`` guard against being imported outside a
    normal Back In Time run with::

        try:
            _('Warning')
        except NameError:
            _ = lambda val: val

    A module that takes that branch keeps an identity function for the rest
    of the process, and no catalogue installed afterwards reaches it. Asking
    ``tools`` for ``initiate_translation()`` means importing it first, so
    _init_translations() below always arrived too late and every message the
    core wrote reached the window in English on a translated system - the
    read-only destination warning among them (#446).

    An empty catalogue is enough: it only has to exist, so the guard does
    not fire. The real one is installed right after, over the same name,
    and the core modules read it on every call from there on.
    """
    import builtins
    if getattr(builtins, '_', None) is not None:
        return
    import gettext
    gettext.NullTranslations().install(names=['ngettext'])


def _init_translations(tools_module):
    """Load the core's catalogue with the language of the session.

    Modules bind ``_`` when they are imported, so this has to run before
    ``config`` and ``snapshots``. Without it every message the core writes
    reaches the window in English, which is what the destination warning did.
    """
    if tools_module is None:
        return None
    code = ''
    try:
        from gi.repository import GLib
        for name in GLib.get_language_names() or []:
            base = name.split('.')[0].split('_')[0]
            if base and base not in ('C', 'POSIX'):
                code = base
                break
    except Exception:                     # noqa: BLE001
        code = ''
    if not code:
        import locale as _locale
        code = (_locale.getlocale()[0] or 'en').split('_')[0]
    try:
        return tools_module.initiate_translation(code)
    except Exception:                     # noqa: BLE001
        return None


def _locate_common():
    """Find and import Back In Time's ``common`` package."""
    global _LOCATED, _IMPORT_ERROR
    global config, snapshots, snapshotlog, mount, tools, logger, bitbase
    global bitbase_module, sshsetupvalidator

    if _LOCATED:
        return
    _LOCATED = True

    candidates = [
        os.environ.get('BACKINTIME_COMMON', ''),
        os.path.expanduser('~/.local/share/backintime-gnome/common'),
        '/usr/share/backintime/common',
        '/usr/local/share/backintime/common',
        # development convenience: a checkout next to this project
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     os.pardir, os.pardir, 'backintime', 'common'),
    ]
    for path in candidates:
        path = os.path.normpath(path) if path else ''
        if path and os.path.isfile(os.path.join(path, 'config.py')):
            if path not in sys.path:
                sys.path.insert(0, path)
            break
    else:
        _IMPORT_ERROR = _('No se encontró el núcleo de Back In Time (common/).')
        return

    _prime_engine_translations()

    try:
        import tools as _tools_first      # noqa: F401
    except ImportError:
        _tools_first = None
    _init_translations(_tools_first)

    try:
        import config as _config          # noqa: F401
        import snapshots as _snapshots    # noqa: F401
        import snapshotlog as _snapshotlog  # noqa: F401
        import mount as _mount            # noqa: F401
        import tools as _tools            # noqa: F401
        import logger as _logger          # noqa: F401
        config, snapshots, snapshotlog = _config, _snapshots, _snapshotlog
        mount, tools, logger = _mount, _tools, _logger
        try:
            import sshsetupvalidator as _sshvalidator
        except ImportError:
            sshsetupvalidator = None      # 1.6.x
        else:
            sshsetupvalidator = _sshvalidator
        try:
            import bitbase as _bitbase
        except ImportError:
            bitbase = None
        else:
            bitbase_module = _bitbase
            # 1.x has bitbase too, but without the CLI globals dict
            if getattr(_bitbase, 'context', None) is None or \
                    getattr(_bitbase, 'DEFAULT_CONFIG_FILE_PATH', None) is None:
                bitbase = None
            else:
                bitbase = _bitbase
                # 2.0 keeps CLI globals in bitbase.context, normally filled
                # by Bit's own argument parser. Fill what Config.save() needs.
                if bitbase.context.get('--config') is None:
                    bitbase.context['--config'] = \
                        bitbase.DEFAULT_CONFIG_FILE_PATH
                if bitbase.context.get('--quiet') is None:
                    bitbase.context['--quiet'] = True
                bitbase.context['--config'].parent.mkdir(parents=True,
                                                         exist_ok=True)
    except Exception as exc:              # noqa: BLE001
        _IMPORT_ERROR = _('Error importando el núcleo de Back In Time: {error}'
                          ).format(error=exc)

    # Every engine unmounts FUSE with the FUSE2 binary name, which Fedora
    # and Arch do not install. Done here because it is the one place every
    # engine goes through, and because the engine has to see it in PATH
    # before it unmounts anything (#275).
    try:
        from . import legacy_mount
        legacy_mount.ensure_fusermount_shim()
    except Exception as exc:              # noqa: BLE001
        logger_module = logger
        if logger_module is not None:
            logger_module.debug(f'No fusermount shim: {exc}')


_locate_common()


def available():
    return _IMPORT_ERROR is None


def import_error():
    return _IMPORT_ERROR


def common_path():
    for p in sys.path:
        if os.path.isfile(os.path.join(p, 'config.py')) and \
                os.path.isfile(os.path.join(p, 'snapshots.py')):
            return p
    return None


def bit_version():
    """Version string of the loaded core (``2.0.0-rc2``), or None."""
    path = common_path()
    if not path:
        return None
    for base in (path, os.path.dirname(path)):
        try:
            with open(os.path.join(base, 'VERSION'), encoding='utf-8') as fh:
                version = fh.read().strip()
            if version:
                return version
        except OSError:
            continue
    return None


def supports_encfs():
    """True on 1.x cores, where the EncFS modes still exist."""
    return config is not None and hasattr(config.Config, 'localEncfsPath')


def supports_gocryptfs():
    """True when the loaded core implements the gocryptfs modes.

    Asked positively, because this is not a version range. Measured in
    clean containers, three engines disagree three ways::

        1.5.5  : local, ssh, local_encfs, ssh_encfs
        1.7.0  : local, local_gocryptfs, ssh, local_encfs, ssh_encfs
        2.0rc2 : local, local_gocryptfs, ssh, ssh_gocryptfs

    So gocryptfs arrived during the 1.x series, not with 2.0, and 1.7.0
    offers it over local paths but not over SSH. Hard-coding "2.0 or
    newer" anywhere would have been wrong (#248).

    A core without it writes ``local_gocryptfs`` down without complaining even
    though it is not in that list, so asking the core to validate the
    mode is no protection at all. ``SNAPSHOT_MODES`` is an instance
    attribute and reading it means building a Config, hence the class
    marker, which mirrors ``supports_encfs`` above.
    """
    return config is not None and hasattr(config.Config,
                                          'localGocryptfsPath')


def can_set_up_gocryptfs():
    """True when the core offers gocryptfs *and* this app can drive it.

    #248 taught the right lesson - ask the core what it implements
    instead of naming versions - and this is where that lesson, applied
    on its own, produces the wrong answer. Asking the core is asking
    about the core. Fedora's 1.7.0 reports ``local_gocryptfs`` and
    encrypts perfectly well through its own interface; what it does not
    have is the mount API this app is written against. The core can. We
    cannot, yet (#275).

    So the question an offer has to be based on is not "does the core
    support encryption" but "can we set up encryption with this core".
    Answering the first one is how a user who picked the option was told
    the backup failed with ``module 'mount' has no attribute
    'MountManager'`` (#274).
    """
    if not supports_gocryptfs():
        return False
    if mount is not None and getattr(mount, 'MountManager', None) is not None:
        return True
    # And now it can also drive the older API, which is the one every
    # distribution ships (#275). Asked of the adapter rather than
    # repeated here, so there is one answer to maintain.
    from . import legacy_mount
    return legacy_mount.gocryptfs_backend_available(mount, config)


def gocryptfs_refusal_text():
    """Why encrypted backups are not on offer, attributed to whoever owns it.

    There are two different reasons and they send the reader to two
    different places, so one sentence cannot cover both.

    #274 replaced "this core does not implement gocryptfs" with "this app
    cannot do it yet", because the first was false on the core most people
    have: 1.7.0 implements gocryptfs and the app was what could not drive
    its mounts. Now that the app can (#275), the only engines left
    refusing are the ones that genuinely have no gocryptfs, and the
    replacement sentence became the inaccurate one - it tells a Debian
    user to wait for an app release that would not help, when what they
    need is a newer core.

    Same defect as #274, mirrored. So the reason is asked, not assumed.
    """
    if not supports_gocryptfs():
        return _('El núcleo de Back In Time que tienes instalado no incluye '
                 'cifrado gocryptfs. Las copias sin cifrar funcionan con '
                 'normalidad.')
    return _('Esta aplicación todavía no puede preparar copias cifradas con '
             'el núcleo de Back In Time que tienes instalado. Las copias sin '
             'cifrar funcionan con normalidad.')


def create_mount_manager(cfg, mode, password=None):
    """A mount manager for this engine and this mode, or None.

    Two engines, two mount APIs, and the call sites should not have to
    know which one is installed. Where the 2.0 manager exists it is used
    for every mode, as before. Where it does not, the adapter covers the
    one mode it can cover - a local encrypted store - and everything else
    gets None, which is what those engines got for every mode until now.

    None is not a failure here: on a plain local profile there is nothing
    to mount, and the callers treat it as "no mount needed".
    """
    manager_cls = getattr(mount, 'MountManager', None) if mount else None
    if manager_cls is not None:
        return manager_cls.create(cfg)
    if str(mode) != 'local_gocryptfs':
        return None
    from . import legacy_mount
    if not legacy_mount.gocryptfs_backend_available(mount, config):
        return None
    return legacy_mount.LegacyGocryptfsManager.create(
        mount, cfg, password=password)


def _mode_labels():
    """Every snapshot mode this app can name, in the order it shows them.

    Separate from what it *offers*: a profile already configured in a mode
    the app no longer offers still has to be named in the interface, and
    naming it ``local_encfs`` in a row that reads like a label is how the
    profile list ended up showing a raw config value.
    """
    return {
        'local': 'Local',
        'ssh': 'SSH',
        'local_gocryptfs': _('Local cifrado (gocryptfs)'),
        'ssh_gocryptfs': _('SSH cifrado (gocryptfs)'),
        'local_encfs': _('Local cifrado (EncFS, heredado)'),
        'ssh_encfs': _('SSH cifrado (EncFS, heredado)'),
    }


def snapshot_mode_label(mode):
    """The name for a mode id, offered or not, or the id itself."""
    return _mode_labels().get(str(mode), str(mode))


# Modes this app declines to offer for a new or changed profile, whatever
# the core says. EncFS is not a taste: upstream finished removing it
# (bit-team/backintime#1734, PR #2492) and the 2.0 core deletes those
# profiles at startup, so offering the format would mean handing someone a
# destination whose only future is being deleted by their next upgrade.
# Existing EncFS profiles are still read, named and restored from.
_NEVER_OFFERED = ('encfs',)


def core_modes(cfg=None):
    """Every snapshot mode the loaded core implements, by id.

    Asked of the core's own table, because that table is the only place
    where the answer is complete: 1.7.0 implements ``local_gocryptfs`` and
    not ``ssh_gocryptfs``, and no class marker says so.

    ``SNAPSHOT_MODES`` is built inside ``Config.__init__`` in all three
    engines (measured in 1.5.5, 1.7.0 and 2.0.0-rc2), so it needs an
    instance. Without one - the core failed to load, or a caller that has
    no config - the class markers answer as before, minus the SSH
    gocryptfs mode, which cannot be told apart that way.
    """
    table = getattr(cfg, 'SNAPSHOT_MODES', None)
    if isinstance(table, dict) and table:
        return list(table)
    ids = ['local', 'ssh']
    if supports_encfs():
        ids += ['local_encfs', 'ssh_encfs']
    if supports_gocryptfs():
        ids.append('local_gocryptfs')
    return ids


def _core_deprecates(cfg, mode):
    """True when the core's own table marks the mode as deprecated.

    1.7.0 labels its gocryptfs mode ``DEPRECATED - Local encrypted (via
    gocryptfs forward mount)`` and both EncFS modes the same way. That is
    the core telling the frontends not to offer it, and it is cheaper to
    read than to track upstream's plans: 1.5.5 marks nothing, 2.0.0-rc2
    marks nothing.
    """
    table = getattr(cfg, 'SNAPSHOT_MODES', None)
    if not isinstance(table, dict):
        return False
    entry = table.get(mode)
    if not isinstance(entry, (tuple, list)) or len(entry) < 2:
        return False
    return str(entry[1]).strip().upper().startswith('DEPRECATED')


def snapshot_modes(cfg=None):
    """(mode ids, labels) this app offers for a new or changed profile.

    The intersection of what the core implements and what this app can
    actually drive, minus the formats nobody should be given. Offering a
    mode the app cannot carry through is the bug of #274, and offering one
    the core marks deprecated is the same mistake pointed the other way.
    """
    labels = _mode_labels()
    available = core_modes(cfg)
    ids = []
    for mode in labels:
        if mode not in available:
            continue
        if any(marker in mode for marker in _NEVER_OFFERED):
            continue
        if _core_deprecates(cfg, mode):
            continue
        ids.append(mode)
    return (ids, [labels[mode] for mode in ids])


def _list_snapshots_needs_mount_path():
    try:
        params = inspect.signature(snapshots.listSnapshots).parameters
    except (TypeError, ValueError):
        return False
    return 'mounted_path' in params


# The retention units the core knows about, with the value it stores.
# config._remove_old_snapshots_date() only handles DAY, WEEK and YEAR: for
# MONTH and HOUR it logs critical and answers date(1, 1, 1), so nothing is
# ever removed. Kept here as the single source: settings_sheet shows the
# warning and prefs has to avoid rewriting the unit behind the user's back.
RETENTION_UNITS = (
    ('HOUR', 10, _('horas')),
    ('DAY', 20, _('días')),
    ('WEEK', 30, _('semanas')),
    ('MONTH', 40, _('meses')),
    ('YEAR', 80, _('años')),
)
RETENTION_SUPPORTED = ('DAY', 'WEEK', 'YEAR')

#: Every schedule mode, as (the name the app uses, the names a Config has
#: for it). The first is the member name in common/bitbase.py, which is what
#: MODE_LABELS, SCHEDULE_KEYS and SCHEDULE_NAMES are all keyed by; the rest
#: are what 1.5.5 calls the same mode. NONE is listed under DISABLED because
#: 1.5.5 has no DISABLED at all and DISABLED is the name the app compares
#: against.
#:
#: Deliberately without the numbers, unlike RETENTION_UNITS above:
#: Backend.schedule_mode_name() reads them off whatever Config the machine
#: loaded, so an engine that renumbers a mode still resolves and this table
#: cannot go stale the way #302's docstring did.
# How often each schedule mode is meant to run, in seconds.
#
# Only the modes whose interval is fixed and knowable are listed. The ones
# left out are left out on purpose, because no honest number exists for
# them: AT_EVERY_BOOT and UDEV depend on the user plugging something in,
# CUSTOM_HOUR and REPEATEDLY carry their period in separate settings, and
# DISABLED has no period at all. A profile on one of those is never
# reported as overdue, which is better than guessing at it (#360).
SCHEDULE_INTERVAL_SECONDS = {
    'MINUTES_5': 5 * 60,
    'MINUTES_10': 10 * 60,
    'MINUTES_30': 30 * 60,
    'HOUR': 60 * 60,
    'HOURS_2': 2 * 60 * 60,
    'HOURS_4': 4 * 60 * 60,
    'HOURS_6': 6 * 60 * 60,
    'HOURS_12': 12 * 60 * 60,
    'DAY': 24 * 60 * 60,
    'WEEK': 7 * 24 * 60 * 60,
    'MONTH': 30 * 24 * 60 * 60,
    'YEAR': 365 * 24 * 60 * 60,
}

SCHEDULE_MODE_NAMES = (
    ('DISABLED', ('DISABLED', 'NONE')),
    ('AT_EVERY_BOOT', ('AT_EVERY_BOOT',)),
    ('MINUTES_5', ('MINUTES_5', '_5_MIN')),
    ('MINUTES_10', ('MINUTES_10', '_10_MIN')),
    ('MINUTES_30', ('MINUTES_30', '_30_MIN')),
    ('HOUR', ('HOUR', '_1_HOUR')),
    ('HOURS_2', ('HOURS_2', '_2_HOURS')),
    ('HOURS_4', ('HOURS_4', '_4_HOURS')),
    ('HOURS_6', ('HOURS_6', '_6_HOURS')),
    ('HOURS_12', ('HOURS_12', '_12_HOURS')),
    ('CUSTOM_HOUR', ('CUSTOM_HOUR',)),
    ('DAY', ('DAY',)),
    ('REPEATEDLY', ('REPEATEDLY',)),
    ('UDEV', ('UDEV',)),
    ('WEEK', ('WEEK',)),
    ('MONTH', ('MONTH',)),
    ('YEAR', ('YEAR',)),
)


def ssh_host_is_safe(host):
    """Whether this can be handed to ssh as a host and mean a host.

    The '--' separator is in place at every call site, but it only works
    for tools that honour it. Refusing the shape here does not depend on
    any of them: a leading '-' is the injection, and whitespace cannot be
    part of a hostname anyway.
    """
    host = (host or '').strip()
    if not host or host.startswith('-'):
        return False
    return not any(ch.isspace() for ch in host)


def ssh_settings_problem(host, path):
    """What is wrong with an SSH destination without asking anybody.

    The four answers that need no network and cannot be stale: an empty
    server, a server whose shape is not a server, an empty remote path, and
    a machine with no sshfs to mount with. Separate from
    check_ssh_destination() because the probe behind it only runs when
    somebody presses the button, while a copy has to be able to ask the
    same questions on its own (#490).

    The order matters and is not alphabetical: the empty server comes
    before the missing sshfs, because the field is what the person in front
    of the screen can fix, and naming the dependency instead would be a
    different wrong answer rather than a smaller one.

    Returns the sentence, or None when nothing local is wrong. Nothing here
    says the destination *works*; that still takes the probe.
    """
    host = (host or '').strip()
    path = (path or '').strip()
    if not host:
        return _('Escribe el servidor SSH')
    if not ssh_host_is_safe(host):
        return _('«{host}» no es un nombre de servidor válido: '
                 'no puede empezar por «-» ni llevar espacios').format(
                     host=host)
    if not path:
        return _('Escribe la ruta remota de las copias')
    if shutil.which('sshfs') is None:
        return _('Falta sshfs en este equipo: instálalo para usar '
                 'destinos SSH')
    return None


def ssh_user_is_safe(user):
    """Whether this can be handed to ssh as a user name and mean a user.

    The host already refuses a leading '-' (see above) and the user name
    did not, even though both end up in the same positional argument,
    ``f'{user}@{host}'``. A name like ``-oProxyCommand=...`` turns that
    element into an option.

    Measured as not exploitable with the argument order used here: ssh
    ends up with no host at all, takes the remote command as the host
    name, refuses it in ssh_valid_hostname and dies before connecting, so
    the ProxyCommand never runs. What the user got instead was ssh's
    "hostname contains invalid characters", which explains nothing about
    the field they typed in.
    """
    user = (user or '').strip()
    if not user or user.startswith('-'):
        return False
    return not any(ch.isspace() for ch in user)


def remote_path_is_safe(path):
    """Whether this can be embedded in a remote shell command as a path.

    The probe below runs through ``sh -c`` on the far side, because there is
    no other way to ask a remote host whether a directory is empty. ssh
    joins its arguments into one string, so the path cannot be passed out
    of band: it is quoted, and anything that could end the quoting or start
    a substitution is refused here instead.
    """
    path = (path or '').strip()
    if not path or not path.startswith('/'):
        return False
    return not any(ch in path for ch in '\'"`$\\\n\r')


def ssh_port_is_valid(port):
    try:
        number = int(str(port).strip())
    except (TypeError, ValueError):
        return False
    return 1 <= number <= 65535


# What the far side of the probe can answer about the cipher directory.
CIPHER_MISSING = 'missing'
CIPHER_EMPTY = 'empty'
CIPHER_INITIALIZED = 'initialized'
CIPHER_OCCUPIED = 'occupied'


def cron_hour_field_is_valid(text):
    """Whether cron itself would accept this as the hour field.

    Deliberately NOT custom_hours_are_valid(), which is this app's writing
    policy and is stricter: it refuses '8,8', '8-12' and '*', all of which
    cron takes without complaint, and it agrees with the engine's own
    checkCronPattern() on those. Using the stricter one to warn about an
    already stored value made the app say «cron will not accept these
    hours» about hours cron accepts perfectly well, which is a different
    lie in the same place (#507).

    Checked against the installed cron rather than against the manual:
    57 patterns, 0 disagreements with `crontab -T`. The cases that first
    disagreed were all in the dangerous direction - this said yes where cron
    said no - and each is pinned by a test:

      '12-8'  a range that goes backwards
      '1-0'   the same, at the boundary
      '8/2'   a step on a bare number instead of a range or '*'

    A fourth, '8 ,12' (a space inside the field), needed no guard of its own.
    One was written and then removed: a gate that dropped it changed no
    result, and measuring said why - 60 patterns, 29 of them with spaces or
    tabs in every position, and not one where `part != part.strip()` decided
    the answer. The digit and range checks below already refuse a part with
    a space in it, since ' 8'.isdigit() is False.
    """
    text = (text or '').strip()
    if not text:
        return False
    for part in text.split(','):
        if not part:
            return False
        if '/' in part:
            base, _, step = part.partition('/')
            if not step.isdigit() or int(step) < 1:
                return False
            if base != '*' and '-' not in base:
                return False
            part = base
        if part == '*':
            continue
        if '-' in part:
            low, _, high = part.partition('-')
            if not (low.isdigit() and high.isdigit()):
                return False
            if not (0 <= int(low) <= 23 and 0 <= int(high) <= 23):
                return False
            if int(low) > int(high):
                return False
            continue
        if not part.isdigit() or not 0 <= int(part) <= 23:
            return False
    return True


def custom_hours_are_valid(text):
    """Whether this is something the hour field of a crontab accepts.

    schedule.create_cron_line() interpolates the string straight into the
    hour field with no checking at all, so anything typed here lands in the
    crontab verbatim and the copy just stops running.
    """
    text = (text or '').strip()
    if not text:
        return False
    if text.startswith('*/'):
        step = text[2:]
        return step.isdigit() and 1 <= int(step) <= 23
    parts = text.split(',')
    for part in parts:
        part = part.strip()
        if not part.isdigit() or not 0 <= int(part) <= 23:
            return False
    return len(parts) == len({p.strip().lstrip('0') or '0' for p in parts})


def retention_unit_number(unit):
    """The number this unit is stored as, whatever shape it arrives in.

    removeOldSnapshots() answers a bitbase.TimeUnit on 1.7.0 and 2.0 and a
    bare int on 1.5.5, and TimeUnit is a plain Enum rather than an IntEnum,
    so TimeUnit.WEEK == 30 is False and the two shapes have to be made one
    before anything compares them (#307).

    Returns None for something that is neither.
    """
    unit = getattr(unit, 'value', unit)
    if isinstance(unit, bool) or not isinstance(unit, int):
        try:
            unit = int(unit)
        except (TypeError, ValueError):
            return None
    return unit


def retention_unit_name(value):
    """The name of the unit the profile stores, or ''."""
    value = retention_unit_number(value)
    for name, unit_value, _label in RETENTION_UNITS:
        if unit_value == value:
            return name
    return ''


def retention_unit_label(value):
    """What to call that unit on screen, or the bare number."""
    number = retention_unit_number(value)
    for _name, unit_value, label in RETENTION_UNITS:
        if unit_value == number:
            return label
    return str(value if number is None else number)


class _WritableTimeUnit(int):
    """A retention unit in the one shape every engine accepts.

    The three engines disagree about what setRemoveOldSnapshots() wants,
    and no existing shape satisfies all of them (#320):

        1.5.5   setProfileIntValue(key, unit)        -> str(unit) is stored,
                                                        so a TimeUnit member
                                                        writes the word (#307)
        1.7.0   setProfileIntValue(key, unit.value)  -> a bare number raises
                                                        AttributeError
        2.0     TimeUnit(unit)                       -> either works

    A number breaks 1.7.0, an enum member corrupts 1.5.5, and the engine
    cannot be told apart by what it exports: bitbase.TimeUnit is present in
    all three, including 1.5.5, so the difference lives in the setter body.

    So this answers both questions at once rather than branching per engine
    at six call sites. It is an int, so str() of it is the number 1.5.5
    stores and TimeUnit() resolves it by value on 2.0; .value answers the
    same number, which is what 1.7.0 reads off it.

    Deliberately not an IntEnum: str() of one of those answers the member
    name on some Python versions and the number on others, which is the
    corruption of #307 reappearing depending on where it runs.

    And deliberately without a friendlier __repr__, which is not cosmetic
    here: int inherits __str__ from object, object.__str__ calls __repr__,
    and a __repr__ saying anything but the number puts that text in the
    config file on 1.5.5. Writing one made the test below fail with
    unit=retention unit 30, which is #307 all over again.
    """

    __slots__ = ()

    @property
    def value(self):
        """What 1.7.0 reads off a TimeUnit, answered as a plain int."""
        return int(self)


def retention_unit_to_store(unit):
    """The same unit in the shape to hand setRemoveOldSnapshots(), or None.

    Takes whatever shape the unit arrives in - the engine's enum member, a
    number read back out of the config, one of ours - and answers the one
    thing all three engines accept. None for something that is not a unit
    at all, which the caller has to refuse rather than write.
    """
    number = retention_unit_number(unit)
    if number is None:
        return None
    return _WritableTimeUnit(number)


def retention_unit_for(name):
    """The unit to store for a name used here, or None.

    The one to write with: see _WritableTimeUnit for why it is not the bare
    number it used to be (#320) and not the engine's enum member (#307).
    """
    for unit_name, unit_value, _label in RETENTION_UNITS:
        if unit_name == name:
            return _WritableTimeUnit(unit_value)
    return None


def _collect_engine_errors(collector):
    """Subscribe to the engine's error messages where it emits them.

    ``core_events`` exists only in the 2.0 engine: not in 1.7.0, not in
    1.5.5. It used to be imported at the top of both encrypted setups,
    which took the whole feature down on engines that support encryption
    perfectly well - Fedora's 1.7.0 reports ``local_gocryptfs`` and the
    app could not reach it (#274).

    What it buys is the engine's own wording when a mount fails. Where
    the module is absent the setup still works and the message falls
    back to ours, which is worth incomparably more than the feature
    being unavailable.

    Returns the function that unsubscribes, callable either way, so the
    caller's ``finally`` does not have to know which case it is in.
    """
    try:
        import core_events
    except ImportError:
        return lambda: None
    core_events.event_error.register(collector)
    return lambda: core_events.event_error.deregister(collector)


class _ErrorSink:
    """Collects engine error messages under either calling convention.

    The engine hands destination errors to a callable on 1.x and to an
    object with ``notify()`` on 2.0 (#270). Being both is cheaper, and
    far harder to get wrong, than deciding which one is installed.
    """

    def __init__(self):
        self.messages = []

    def __call__(self, message):
        self.messages.append(str(message))

    def notify(self, message):
        self(message)

    def last(self):
        """The final message, which is the one that explains the refusal."""
        return self.messages[-1] if self.messages else None


class ProbeResult(tuple):
    """``(ok, message)`` that can also say the host key is unknown.

    A plain tuple so every existing ``ok, message = result`` keeps working,
    with ``unknown_host`` carrying the server, the port and the fingerprints
    the user has to compare before anything is written to known_hosts.
    """

    # No __slots__: Python refuses a nonempty one on a tuple subtype.

    def __new__(cls, ok, message, unknown_host=None):
        self = super().__new__(cls, (ok, message))
        self.unknown_host = unknown_host
        return self


class Backend:
    """Holds the Config instance and serialises long operations.

    All BiT core objects are kept here so the GUI never touches ``common``
    directly. Long operations (take snapshot, restore, delete) run on a
    worker thread and report through callbacks posted with
    ``GLib.idle_add`` by the caller.
    """

    def __init__(self):
        self.cfg = None
        self.error = None
        self.busy_backup = False      # shared with the wizard
        self.busy_owner = None
        self._automation_lock = threading.Lock()
        self.last_automation_error = None
        # Whether the crontab refused the entry: True after a verified
        # failure, False after a verified write, None while nothing has
        # been tried. None is not False on purpose - before the first
        # attempt there is no entry either, and saying so would accuse the
        # system of a refusal that never happened (#444).
        self.automation_write_failed = None
        self._snapshots = None        # cached: Snapshots() costs ~260 ms
        self._mount_manager = None    # persistent mount for the app lifetime
        # Mounting and unmounting happen from workers, and the window can
        # ask for a profile twice (a password accepted while startup is
        # still mounting), so the attribute needs exclusion of its own.
        self._mount_lock = threading.RLock()
        self.last_unmount_error = None    # why the mount is still there
        self.destination_problem = None   # user facing text when unreachable
        # Whether `error` means "no engine" or "the engine is here and
        # something else failed". Without it both became the same screen,
        # and a config that cannot be read was answered with instructions
        # to install a package that is already installed (#442). Frozen at
        # construction on purpose: it describes this Backend, not whatever
        # the module globals say later.
        # The config file belongs to whoever writes it: see _guard_config().
        self._config_seen = None          # its contents, as we know them
        self.config_conflict = False      # a save was refused over that
        self.on_config_conflict = None    # called then, from any thread
        self.core_missing = not available()
        if self.core_missing:
            self.error = _IMPORT_ERROR
            return
        try:
            self.cfg = config.Config()
            self._load_config()
            self._guard_config()
        except SystemExit as exc:         # cli.get_config_and_select_profile
            self.error = _('Config no válida (exit {code})').format(
                code=exc.code)
        except Exception as exc:          # noqa: BLE001
            self.error = str(exc)

    def _state_path(self):
        base = os.environ.get('XDG_CONFIG_HOME') or os.path.join(
            os.path.expanduser('~'), '.config')
        return os.path.join(base, 'backintime-gnome', 'state.ini')

    def _saved_profile(self):
        try:
            parser = configparser.ConfigParser()
            parser.read(self._state_path())
            return parser.get('ui', 'profile', fallback=None)
        except Exception:                 # noqa: BLE001
            return None

    def _remember_profile(self, pid):
        try:
            path = self._state_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            parser = configparser.ConfigParser()
            if os.path.exists(path):
                parser.read(path)
            if not parser.has_section('ui'):
                parser.add_section('ui')
            parser.set('ui', 'profile', str(pid))
            with open(path, 'w', encoding='utf-8') as fh:
                parser.write(fh)
        except Exception:                 # noqa: BLE001
            pass

    def _restore_profile(self):
        saved = self._saved_profile()
        if not saved:
            return
        try:
            if saved in [str(pid) for pid in self.cfg.profiles()]:
                self.cfg.setCurrentProfile(saved)
        except Exception:                 # noqa: BLE001
            pass

    def _load_config(self):
        """Load the config the same way Bit's own CLI does.

        2.0 needs an explicit Konfig load (it also migrates old EncFS
        profiles and fixes enum values). 1.6.x loads itself in Config().
        """
        loader = None
        if bitbase is not None:
            try:
                import cli as _cli
                loader = getattr(_cli, 'get_config_and_select_profile', None)
            except Exception:             # noqa: BLE001
                loader = None
        if loader is not None:
            loader(config_path=bitbase.context['--config'], pid_or_name=None)
            self.cfg = config.Config()
            self._restore_profile()
            return
        if not self.cfg.profiles():
            pid = self.cfg.addProfile('Main profile')
            self.cfg.setCurrentProfile(pid)
            self.cfg.save()
        else:
            self._restore_profile()

    # -- profiles ------------------------------------------------------
    def profiles(self):
        """list of (profile_id, name)"""
        if not self.cfg:
            return []
        try:
            return [(pid, self.cfg.profileName(pid)) for pid in self.cfg.profiles()]
        except Exception:                 # noqa: BLE001
            return []

    def current_profile(self):
        try:
            return self.cfg.currentProfile()
        except Exception:                 # noqa: BLE001
            return None

    def set_current_profile(self, pid):
        """Switch profile, leaving nothing of the old one behind.

        setCurrentProfile() changes a process-wide singleton, but
        _mount_manager still pointed at the previous profile's mount, so
        ensure_mounted() returned early and mounted() answered the wrong
        path. SID freezes its path at construction from that path while
        _construct_path_workaround uses the new profile, so the SIDs would
        mix an old root with a new subpath. The only caller happened to
        release the mount itself right after; the invariant belongs here.
        """
        self.release_mount()
        self.cfg.setCurrentProfile(pid)
        self._snapshots = None
        self._remember_profile(pid)

    # -- profile CRUD --------------------------------------------------
    # The 2.0 core exposes addProfile() and nothing else: removeProfile()
    # and setProfileName() are gone with configfile.py, and the one
    # replacement it does ship, konfig.Profile.remove(), raises
    # AttributeError: 'Konfig' object has no attribute 'keys' (measured on
    # 2.0.0-rc2, konfig.py:206). So deleting and renaming are done through
    # the raw config mapping the core hands out on purpose,
    # Config.the_dict(), which is the ConfigParser section itself.
    #
    # Whatever is written that way, the name to id map Konfig caches does
    # not see: profile_ids keeps listing a deleted profile and
    # profile_names keeps reserving a name that was changed, so
    # addProfile() then refuses a name nobody uses. Hence _reload_config()
    # after every write.
    PROFILE_NAME_MAX = 64

    def config_path(self):
        """Where the core reads the config from, or None in 1.6.x.

        Public because the window names this file when it is the file that
        failed, rather than blaming the engine for it (#442).
        """
        if bitbase is None:
            return None
        try:
            return bitbase.context['--config']
        except Exception:                 # noqa: BLE001
            return None

    def _config_contents(self):
        """What the config file holds now, or None when that is unknown."""
        path = self.config_path()
        if path is None:
            return None
        try:
            return pathlib.Path(path).read_bytes()
        except OSError:
            return None

    def _guard_config(self):
        """Refuse to save over what somebody else wrote.

        The engine writes the whole file from memory, so any save reverted
        what the CLI, the Qt GUI or a scheduled copy had stored since it
        was read. Measured: two exclusions gone after touching a switch on
        another page (#522).

        Placed on the object, because every save in the app and in the
        engine code it runs goes through ``cfg.save()``. The contents are
        compared and not the date: a rewrite with the same text loses
        nothing. A file that is gone or cannot be read is not a conflict,
        and neither is anything on 1.6.x, which does not tell its path.
        """
        write = self.cfg.save

        def save(*args, **kwargs):
            now = self._config_contents()
            if now is not None and now != self._config_seen:
                self.config_conflict = True
                if self.on_config_conflict is not None:
                    self.on_config_conflict()
                return False
            self.config_conflict = False
            answer = write(*args, **kwargs)
            if answer is not False:
                self._config_seen = self._config_contents()
            return answer

        self.cfg.save = save
        self._config_seen = self._config_contents()

    def adopt_config(self):
        """Take the file as it is now, dropping what was not saved."""
        self.release_mount()              # the destination may be another
        pid = str(self.current_profile())
        seen = self._config_contents()
        if not self._reload_config():
            return False
        self._config_seen = seen
        self.config_conflict = False
        self._snapshots = None
        pids = [str(p) for p in self.cfg.profiles()]
        if pid not in pids:
            self.set_current_profile(pids[0])
        return True

    def _reload_config(self):
        """Re-read the config so the core's caches match the file."""
        path = self.config_path()
        if path is None:
            return False
        try:
            import konfig
            konfig.Konfig().load(pathlib.Path(path))
        except Exception:                 # noqa: BLE001
            return False
        return True

    def profile_name_problem(self, name, pid=None):
        """Why ``name`` cannot be a profile name, or None.

        Checked here and not in the dialog because the core answers a
        duplicate with ValueError('Profile name need to be unique, but
        "{name}" already exists.'), with the placeholder unformatted, which
        is not a sentence to show anybody.
        """
        name = (name or '').strip()
        if not name:
            return _('Escribe un nombre para el perfil')
        if len(name) > self.PROFILE_NAME_MAX:
            return _('El nombre no puede pasar de {count} caracteres').format(
                count=self.PROFILE_NAME_MAX)
        if any(ch in name for ch in LINE_BREAKS) \
                or '=' in name or '[' in name or ']' in name:
            # The config is an INI file written by ConfigParser: a '=' or a
            # newline in the value makes a file the core cannot read back.
            #
            # LINE_BREAKS and not just '\n': the sentence below promises to
            # reject line breaks, and a '\r' went through and came back from
            # the file as a '\n' - the very character this rejects - with
            # the name then drawn on two lines, so the row was twice as tall
            # as its neighbours. U+2028 and U+2029 split it the same way
            # (#525).
            return _('El nombre no puede llevar «=», «[», «]» ni saltos de '
                     'línea')
        for other, other_name in self.profiles():
            if str(other) != str(pid) and other_name == name:
                return _('Ya hay un perfil que se llama «{name}»').format(
                    name=name)
        return None

    def _save_config(self):
        """Write the configuration, raising when the engine refused.

        The engines distributions ship answer a failed write with a return
        value and no exception: ConfigFile.save() catches the OSError, logs
        it, calls notifyError() and returns False (1.7.0 and 1.5.5,
        common/configfile.py), and Config.save() forwards that. Callers
        here read "no exception" as success and then returned one, so a
        profile that was never written was announced as created, renamed or
        deleted - and _reload_config() reads the file back, so the change
        was not even left on screen (#455).

        Raising is what these callers already do with a problem they can
        name: the three of them raise ValueError for a bad profile name,
        and prefs.py turns that into a sentence.

        Asked as `is False` so an engine that returns None is not called a
        refusal, which would be the same lie pointing the other way.

        The config is re-read before raising, because the change is still
        sitting in the engine's own objects: measured, raising without this
        left «Fantasma» in profiles() right after the app had said it could
        not be created, which is the same disagreement between screen and
        disk read from the other side. On the 2.0 engine that re-read is
        what _reload_config() does. On the older engines it cannot: they
        have no konfig module, and their ConfigFileWithProfiles.load() also
        resets the current profile to 1, a side effect that is not worth
        trading for this and that cannot be measured without one of those
        engines installed. There the sentence is all the user gets.

        Two callers keep a bare save() on purpose, because raising would
        cost more than it tells:

        * `_load_config()`, which writes the first profile at startup.
          Raising there would refuse to open the app over a home it can
          still read, and the user meets the refusal the moment they change
          anything.
        * `set_profile_password()`. The password is already in the core's
          in-memory store by then, so the session works; what a refusal
          loses is the keyring or cache preference, and raising would skip
          _prepare_profile() and leave the profile locked for a session
          that could have been unlocked.
        """
        if self.cfg.save() is False:
            self._reload_config()
            if self.config_conflict:
                raise RuntimeError(
                    _('Otro programa ha cambiado la configuración'))
            raise RuntimeError(
                _('El motor no pudo escribir la configuración. Revisa los '
                  'permisos y el espacio libre en tu carpeta personal.'))

    def create_profile(self, name):
        """Create a profile and return its id. Does not switch to it."""
        problem = self.profile_name_problem(name)
        if problem:
            raise ValueError(problem)
        pid = self.cfg.addProfile(name.strip())
        if pid is None:
            raise ValueError(_('El núcleo no pudo crear el perfil'))
        self._save_config()
        self._reload_config()
        return str(pid)

    def rename_profile(self, pid, name):
        """Rename a profile, including the one in use."""
        problem = self.profile_name_problem(name, pid=pid)
        if problem:
            raise ValueError(problem)
        name = name.strip()
        setter = getattr(self.cfg, 'setProfileName', None)
        if setter is not None:            # 1.6.x
            setter(name, pid)
        else:
            # Profile.name is a read only property in 2.0; its __setitem__
            # writes profile<N>.name, which is the same field the property
            # reads.
            self.cfg.get_profile(pid)['name'] = name
        self._save_config()
        self._reload_config()
        return True

    def delete_profile_problem(self, pid):
        """Why ``pid`` cannot be deleted, or None.

        Profile 1 is not deletable: Konfig.load() puts profile1.name back
        with its default every time it reads the file (konfig.py:1426), so
        deleting it only wipes its destination, includes and schedule and
        hands back an empty profile with the same id. Measured.
        """
        pids = [str(p) for p, _name in self.profiles()]
        if str(pid) not in pids:
            return _('Ese perfil ya no existe')
        if str(pid) == '1':
            return _('El perfil principal no se puede borrar, el núcleo '
                     'siempre lo recrea. Puedes renombrarlo.')
        if len(pids) < 2:
            return _('Es el único perfil que queda')
        return None

    def delete_profile(self, pid):
        """Delete a profile. The snapshots it took stay on disk.

        Nothing here touches the destination folder, which is the only
        honest thing to do: the snapshots of other profiles can be hard
        linked into the same tree, and the user asked to stop using a
        profile, not to throw away their backups. The caller has to say so.
        """
        problem = self.delete_profile_problem(pid)
        if problem:
            raise ValueError(problem)
        pid = str(pid)
        if str(self.current_profile()) == pid:
            # currentProfile() raises ValueError('Profile not found') the
            # moment its profile is gone, so the switch has to happen
            # first. Measured on 2.0.0-rc2.
            fallback = next(str(p) for p, _name in self.profiles()
                            if str(p) != pid)
            self.set_current_profile(fallback)
        remover = getattr(self.cfg, 'removeProfile', None)
        if remover is not None:           # 1.6.x
            remover(pid)
        else:
            raw = self.cfg.the_dict()
            prefix = f'profile{pid}.'
            for key in [k for k in list(raw.keys()) if k.startswith(prefix)]:
                del raw[key]
        self._save_config()
        self._reload_config()
        return True

    def _snapshots_obj(self):
        if self._snapshots is None:
            self._snapshots = snapshots.Snapshots(self.cfg)
        return self._snapshots

    @staticmethod
    def encryption_side_problem(current_mode, wanted_mode):
        """Say why an encrypted profile cannot be moved to the other side.

        An initialised store cannot change sides: the snapshots it holds
        live inside it, so turning a local encrypted profile into a remote
        one, or the other way round, would leave them behind. The dialog
        already refuses to flip its switch for an existing store
        (``encryption.py``), but the mode list is a second way in, and
        going through it used to open a dialog that could not do what was
        asked and then report success.

        Returns the sentence to show, or None when the change is fine.
        """
        current, wanted = str(current_mode), str(wanted_mode)
        encrypted = 'gocryptfs' in current or 'encfs' in current
        if not encrypted:
            return None
        if ('ssh' in current) == ('ssh' in wanted):
            return None
        return _('Este perfil ya usa otro cifrado. Crea un perfil nuevo '
                 'para el destino remoto.') if 'ssh' in wanted else _(
            'Este perfil guarda las copias cifradas en un servidor. Crea un '
            'perfil nuevo para cifrarlas en este equipo.')

    def profile_mode(self):
        try:
            return str(self.cfg.snapshotsMode())
        except Exception:                 # noqa: BLE001
            return 'local'

    def set_destination_path(self, path):
        """Write the destination of the *current* mode.

        ``set_snapshots_path`` only covers local profiles; SSH and encrypted
        profiles keep their path in different settings.
        """
        mode = self.profile_mode()
        if 'ssh' in mode:
            self.cfg.setSshSnapshotsPath(path)
        elif 'gocryptfs' in mode:
            setter = getattr(self.cfg, 'setLocalGocryptfsPath', None)
            if setter is not None:
                setter(path, self.current_profile())
            else:
                self.cfg.set_snapshots_path(path)
        elif 'encfs' in mode:
            setter = getattr(self.cfg, 'setLocalEncfsPath', None)
            if setter is not None:
                setter(path)
            else:
                self.cfg.set_snapshots_path(path)
        else:
            self.cfg.set_snapshots_path(path)

    def gocryptfs_path(self):
        """The destination stored for the encrypted mode, whatever the mode.

        Read without switching profiles or modes, so the guided setup can
        put it back after a failure: set_destination_path() writes the
        setting of the *current* mode, which by then is the restored one.
        """
        getter = getattr(self.cfg, 'localGocryptfsPath', None)
        if getter is None:
            return None
        try:
            return getter(self.current_profile())
        except Exception:                 # noqa: BLE001
            return None

    def set_gocryptfs_path(self, path):
        setter = getattr(self.cfg, 'setLocalGocryptfsPath', None)
        if setter is None:
            return False
        try:
            setter(path, self.current_profile())
        except Exception:                 # noqa: BLE001
            return False
        return True

    @contextlib.contextmanager
    def _rsync_over_ssh(self):
        """Point bare rsync commands at the profile's own SSH settings.

        ``rsync`` reads ``RSYNC_RSH`` when the command carries no ``-e``,
        which is the case for the core's SSH check commands: they are built
        by hand and never get one, so without this they reach the remote
        host on rsync's default port whatever the profile says. Measured
        against a throwaway sshd on a high port: exit 255 and "connect to
        host 127.0.0.1 port 22: Connection refused" without the variable,
        exit 0 and the file delivered with it.

        Preferred over turning the checks off, which was the first way out
        of #192: they are the only thing that answers whether the remote
        filesystem supports hardlinks, and finding that out after the first
        snapshot is finding out too late.
        """
        previous = os.environ.get('RSYNC_RSH')
        command = self.cfg.sshCommand(cmd=None, user_host=False,
                                      ionice=False, nice=False, prefix=False)
        # The same file trust_ssh_host() writes to. ssh resolves ~ through
        # getpwuid() and ignores $HOME, so without this a host the app has
        # just been told to trust is still refused here (#190).
        command += ['-o', f'UserKnownHostsFile={self.known_hosts_path()}']
        os.environ['RSYNC_RSH'] = ' '.join(
            shlex.quote(part) for part in command)
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop('RSYNC_RSH', None)
            else:
                os.environ['RSYNC_RSH'] = previous

    @staticmethod
    def ssh_setup_problem(host, port, user, remote_path):
        """What is wrong with the SSH destination, in words, or None.

        Checked before anything is written, so a typo never leaves the
        profile declaring a destination that was never reachable.
        """
        if not ssh_host_is_safe(host):
            return _('Escribe un servidor válido: sin espacios y sin empezar '
                     'por «-»')
        if not ssh_port_is_valid(port):
            return _('El puerto tiene que ser un número entre 1 y 65535')
        if not (user or '').strip():
            return _('Escribe el usuario del servidor')
        if not ssh_user_is_safe(user):
            return _('Escribe un usuario válido: sin espacios y sin empezar '
                     'por «-»')
        if not remote_path_is_safe(remote_path):
            return _('La ruta remota tiene que ser absoluta (empezar por «/») '
                     'y no puede llevar comillas, «$», «\\» ni saltos de '
                     'línea')
        return None

    def remote_cipher_state(self, host, port, user, remote_path,
                            key_file=None, timeout=25):
        """Ask the remote host about the cipher directory, before touching it.

        Returns ``(state, error)``. The state is one of ``missing``,
        ``empty``, ``initialized`` or ``occupied``, and ``error`` is a
        sentence when the host could not be asked at all.

        The core already refuses to initialize a cipher directory that is
        not empty (``mount/_encryptors.py``,
        ``_ensure_cipher_dir_empty_for_init``), so this is not the safety
        net: it is what lets the app say so in plain words *before* writing
        the profile, instead of rolling a half written one back.
        """
        problem = self.ssh_setup_problem(host, port, user, remote_path)
        if problem:
            return None, problem
        binary = shutil.which('ssh')
        if binary is None:
            return None, _('Falta ssh en este equipo')
        # Double quotes for the path and single quotes for the wrapper, which
        # is why remote_path_is_safe() refuses both kinds plus $ and the
        # backslash: the path cannot end either quoting.
        script = (
            f'd="{remote_path.strip()}"; '
            'if [ ! -d "$d" ]; then echo __MISSING__; '
            'elif [ -f "$d/gocryptfs.conf" ]; then echo __INITIALIZED__; '
            'elif [ -z "$(ls -A "$d" 2>/dev/null)" ]; then echo __EMPTY__; '
            'else echo __OCCUPIED__; fi')
        # Explicitly /bin/sh: ssh runs the account's *login* shell, which is
        # not necessarily POSIX. Measured against a throwaway sshd whose
        # account uses fish, where the bare script answered with a syntax
        # error and a column of '^~~~~' instead of a state.
        script = "/bin/sh -c '" + script + "'"
        command = [binary, '-p', str(int(str(port).strip())),
                   '-o', 'BatchMode=yes',
                   '-o', 'ConnectTimeout=10',
                   # The same file trust_ssh_host() writes to: ssh would
                   # otherwise read the passwd home and refuse a host the
                   # app has just been told to trust (#190).
                   '-o', f'UserKnownHostsFile={self.known_hosts_path()}']
        if key_file:
            command += ['-o', 'IdentitiesOnly=yes', '-i', str(key_file)]
        command += [f'{user.strip()}@{host.strip()}', '--', script]
        try:
            done = subprocess.run(command, capture_output=True, text=True,
                                  timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            return None, _('No se pudo consultar el servidor: {error}').format(
                error=exc)
        out = (done.stdout or '')
        for token, state in (('__INITIALIZED__', CIPHER_INITIALIZED),
                             ('__OCCUPIED__', CIPHER_OCCUPIED),
                             ('__EMPTY__', CIPHER_EMPTY),
                             ('__MISSING__', CIPHER_MISSING)):
            if token in out:
                return state, None
        detail = (done.stderr or '').strip().splitlines()
        return None, self._explain_ssh_failure(
            detail[-1] if detail else '', host, user, port)

    def setup_ssh_gocryptfs(self, host, port, user, remote_path, password,
                            key_file=None, save_in_keyring=False,
                            use_ram_cache=True):
        """Set up an encrypted profile on a remote host, or change nothing.

        The same shape as setup_local_gocryptfs(), with the two differences
        the mode brings: the destination is reached over sshfs before
        Gocryptfs mounts on top of it (``mount/__init__.py``, the only mode
        with an intermediate mount), and there are two passwords. For
        ``ssh_gocryptfs`` the core numbers them the other way round from the
        local mode: pw_id 1 is the SSH key passphrase and pw_id 2 is the
        encryption password (``config.py`` SNAPSHOT_MODES, and
        ``get_encryption_password`` which reads pw_id 2 for this mode).

        ``key_file`` tells the two cases apart: None leaves the profile's
        key alone, an empty string removes it. The dialog prefills the
        saved key, so without that difference emptying the field left the
        old key in place while the user believed it was taken out.
        """
        # The guard goes first (#274). It used to sit under an import of
        # core_events, a module only the 2.0 engine has, so on every 1.x
        # engine the check written to decline politely never ran and the
        # user got ModuleNotFoundError instead of the explanation.
        if self.cfg is None:
            raise RuntimeError(self.error or _('Núcleo no disponible'))
        if 'ssh_gocryptfs' not in core_modes(self.cfg):
            raise RuntimeError(
                _('Este núcleo de Back In Time no admite SSH cifrado con '
                  'Gocryptfs'))

        from .encryption import (destination_is_empty_or_initialized,
                                 device_problem_text)
        problem = self.ssh_setup_problem(host, port, user, remote_path)
        if problem:
            raise RuntimeError(problem)
        for tool in ('gocryptfs', 'sshfs', 'ssh'):
            if shutil.which(tool) is None:
                raise RuntimeError(
                    _('Falta {tool} en este equipo').format(tool=tool))

        host = host.strip()
        user = user.strip()
        remote_path = remote_path.strip()
        port = str(int(str(port).strip()))
        previous_mode = self.profile_mode()
        if previous_mode not in ('local', 'ssh', 'ssh_gocryptfs'):
            raise RuntimeError(
                _('Este perfil ya usa otro cifrado. Crea un perfil nuevo '
                  'para el destino remoto.'))
        if previous_mode != 'ssh_gocryptfs':
            # Same reason as the local flow: with the destination
            # unreachable list_snapshots() answers [] and the guard never
            # fires, so the profile would quietly stop pointing at the
            # snapshots it already has.
            try:
                existing = self.list_snapshots_strict()
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(
                    _('No se puede leer el destino actual del perfil: '
                      '{error}. Comprueba el destino antes de activar el '
                      'cifrado.').format(error=exc)) from exc
            if existing:
                raise RuntimeError(
                    _('El perfil actual ya tiene copias. Crea un perfil nuevo '
                      'para no ocultar las instantáneas sin cifrar.'))

        # Ask the far side *before* writing anything. The core would refuse
        # to initialize an occupied directory anyway, but only after the
        # profile has been rewritten and mounted, which then has to be
        # rolled back.
        state, probe_error = self.remote_cipher_state(
            host, port, user, remote_path, key_file)
        if probe_error:
            raise RuntimeError(probe_error)
        if state == CIPHER_OCCUPIED:
            raise RuntimeError(
                _('La carpeta remota «{path}» tiene ficheros y no es un '
                  'destino Gocryptfs: no lleva «gocryptfs.conf». Elige una '
                  'carpeta vacía o la de un destino cifrado que ya '
                  'exista.').format(path=remote_path))
        if state == CIPHER_INITIALIZED and previous_mode != 'ssh_gocryptfs':
            logger.debug('Reusing an existing remote gocryptfs store')

        previous_save = self.cfg.passwordSave()
        previous_cache = self.cfg.passwordUseCache()
        previous_path = self.destination_path()
        previous_host = self.cfg.sshHost()
        previous_port = self.cfg.sshPort()
        previous_user = self.cfg.sshUser()
        # Restored by hand, not through set_destination_path(): that one
        # writes the path of whatever mode is current, so coming back to a
        # local profile would leave the remote path pointing at a server
        # the profile no longer uses.
        previous_remote = self.cfg.sshSnapshotsPath()
        previous_key = self.cfg.sshPrivateKeyFile()
        previous_password = None
        if previous_mode == 'ssh_gocryptfs' and not password:
            previous_password = self.encryption_password(previous_mode)
            password = previous_password
        if not password:
            raise RuntimeError(_('Escribe una contraseña para el cifrado'))

        mode = 'ssh_gocryptfs'
        manager = None
        initialized_here = False
        try:
            self.release_mount()
            self._snapshots = None
            self.cfg.setSnapshotsMode(mode)
            self.cfg.setSshHost(host)
            self.cfg.setSshPort(port)
            self.cfg.setSshUser(user)
            self.cfg.setSshSnapshotsPath(remote_path)
            if key_file is not None:
                # Empty means "take it out", not "say nothing". See #202.
                self.cfg.setSshPrivateKeyFile(str(key_file))
            self.cfg.setPasswordSave(False, mode=mode)
            self.cfg.setPasswordUseCache(False, mode=mode)
            # pw_id 2, not 1: for this mode the first password is the key
            # passphrase, which ssh-agent handles, and the second is the one
            # Gocryptfs needs.
            self.cfg.setPassword(password, mode=mode, pw_id=2)

            self.ensure_mount_root()
            manager = mount.MountManager.create(self.cfg)
            validator = getattr(sshsetupvalidator, 'SSHSetupValidator', None)
            if validator is not None:
                # Connectivity, sshfs, known_hosts, the agent, the remote
                # directory and the rsync/hardlink checks, all with their
                # own gui_msg. Running it first means the failures the user
                # can actually fix are reported before any mount is tried.
                #
                # The last group needs RSYNC_RSH: the core builds those
                # rsync commands without --rsh, so they go to whatever port
                # rsync defaults to and the setup dies with "Could not
                # write files to the remote host using rsync" plus
                # "connect to host ... port 22: Connection refused", after
                # everything else has already passed on the right port. The
                # real backup is fine, it gets --rsh from cfg.sshCommand()
                # (tools.py). See #192.
                with self._rsync_over_ssh():
                    validator(manager).run()
            errors = []

            def collect_error(message):
                errors.append(str(message))

            stop_collecting = _collect_engine_errors(collect_error)
            try:
                manager.mount()
                if state == CIPHER_EMPTY:
                    # MountManager.mount() runs
                    # `if not is_initialized(): initialize()`
                    # (core mount/__init__.py), which writes gocryptfs.conf
                    # on the server. The rollback restores this machine,
                    # but nothing on the far side, so a user who retries
                    # finds a store that was not there before and has to
                    # be told why.
                    initialized_here = True
                # The cipher directory is reachable now, so the same check
                # the local flow does on the destination applies here, on
                # the sshfs mount the store lives in.
                cipher = getattr(manager.encryptor, 'cipher_path', None)
                if cipher is not None and not \
                        destination_is_empty_or_initialized(str(cipher)):
                    raise RuntimeError(
                        _('La carpeta remota tiene ficheros y no es un '
                          'destino Gocryptfs válido'))
                valid, detail = self.prepare_destination_tree(
                    manager.path, mode)
                if detail:
                    errors.append(detail)
            finally:
                stop_collecting()
            if not valid:
                detail = errors[-1] if errors else _('Destino no válido')
                raise RuntimeError(detail)

            self.cfg.setPasswordSave(save_in_keyring, mode=mode)
            self.cfg.setPasswordUseCache(use_ram_cache, mode=mode)
            self.cfg.setPassword(password, mode=mode, pw_id=2)
            # Through _save_config(), so a refusal reaches the rollback
            # below instead of walking past it: with a bare save() the try
            # completed and an encryption profile that was never written
            # was reported as set up (#455).
            self._save_config()
        except Exception as exc:
            try:
                # Every slot this mode declares, not just the first. The
                # default pw_id=1 is the SSH key passphrase here, so
                # forgetting it cleared something that was never written
                # and left the encryption password, which is slot 2, in
                # the store for the rest of the session.
                for pw_id in self.required_password_ids(mode):
                    self.forget_password(mode=mode, pw_id=pw_id)
                self.cfg.setSnapshotsMode(previous_mode)
                self.cfg.setSshHost(previous_host or '')
                self.cfg.setSshPort(str(previous_port or 22))
                self.cfg.setSshUser(previous_user or '')
                self.cfg.setSshSnapshotsPath(previous_remote or '')
                # Same as the dialog: a PosixPath, or None when the
                # profile had no key. The old isinstance(..., str) never
                # held, so a failed attempt kept the key it had written
                # while everything else went back (#210).
                if previous_key is not None:
                    self.cfg.setSshPrivateKeyFile(str(previous_key))
                self.set_destination_path(previous_path or '')
                self.cfg.setPasswordSave(previous_save, mode=previous_mode)
                self.cfg.setPasswordUseCache(
                    previous_cache, mode=previous_mode)
                if previous_password:
                    self.cfg.setPassword(
                        previous_password, mode=previous_mode, pw_id=2)
            except Exception as restore_error:  # noqa: BLE001
                logger.debug(f'Could not restore profile: {restore_error}')
            self._snapshots = None
            self.release_mount()
            message = getattr(exc, 'gui_msg', None) or str(exc)
            if initialized_here:
                message = _(
                    '{error} El almacén cifrado quedó creado en «{path}» '
                    'del servidor: este equipo se ha dejado como estaba, '
                    'pero la carpeta remota ya no está vacía.').format(
                        error=message, path=remote_path)
            raise RuntimeError(device_problem_text(message)) from exc
        finally:
            if manager is not None:
                self.unmount_after_setup(manager)

    def setup_local_gocryptfs(self, destination, password,
                              save_in_keyring=False, use_ram_cache=True):
        """Initialize and validate a local Gocryptfs profile safely.

        The password is kept in the core's in-memory store while mounting.
        Keyring or RAM-cache persistence is only enabled after validation.
        """
        from pathlib import Path
        from .encryption import (destination_is_empty_or_initialized,
                                 device_problem_text, write_probe)

        if self.cfg is None:
            raise RuntimeError(self.error or _('Núcleo no disponible'))
        if not can_set_up_gocryptfs():
            # Checked here too, and not only where the option is offered:
            # a core without gocryptfs accepts the mode string anyway, so
            # nothing below would have stopped this.
            #
            # And asked about us, not about the core (#274): the message
            # used to say the core does not implement gocryptfs, which is
            # false on the core most people have. It implements it; this
            # app cannot drive its mounts. Saying otherwise sends someone
            # looking for a core that is not the problem.
            raise RuntimeError(gocryptfs_refusal_text())
        previous_mode = self.profile_mode()
        if previous_mode not in ('local', 'local_gocryptfs'):
            raise RuntimeError(
                _('El alta guiada solo está disponible para perfiles locales'))
        previous_path = self.destination_path()
        same_path = (os.path.realpath(destination) ==
                     os.path.realpath(previous_path or ''))
        if previous_mode == 'local_gocryptfs' and not same_path:
            raise RuntimeError(
                _('No cambies el destino de un perfil cifrado desde aquí. '
                  'Crea un perfil nuevo para conservar las copias anteriores.'))
        if previous_mode != 'local_gocryptfs':
            # Read the current destination strictly: with the disk unplugged
            # list_snapshots() answers [], this guard never fires and the
            # store ends up written on the root filesystem, under the path
            # where the disk mounts, hiding the snapshots it already holds.
            try:
                existing = self.list_snapshots_strict()
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(
                    _('No se puede leer el destino actual del perfil: {error}. '
                      'Conecta y monta el disco de destino antes de activar '
                      'el cifrado.').format(error=exc)) from exc
            if existing:
                raise RuntimeError(
                    _('El perfil actual ya tiene copias. Crea un perfil nuevo '
                      'para no ocultar las instantáneas sin cifrar.'))
        if not destination_is_empty_or_initialized(destination):
            raise RuntimeError(
                _('Elige una carpeta nueva o vacía, o un destino Gocryptfs '
                  'ya inicializado'))
        if not os.path.exists(os.path.join(destination, 'gocryptfs.conf')):
            # Only for a new store: one that is already there may hold
            # copies, and refusing it would leave them out of reach.
            problem = destination_filesystem_problem(destination)
            if problem:
                raise RuntimeError(problem)
        if tools.which('gocryptfs') is None:
            raise RuntimeError(_('Gocryptfs no está instalado'))

        previous_save = self.cfg.passwordSave()
        previous_cache = self.cfg.passwordUseCache()
        previous_gocryptfs_path = self.gocryptfs_path()
        previous_password = None
        if previous_mode == 'local_gocryptfs' and not password:
            previous_password = self.encryption_password(previous_mode)
            password = previous_password
        if not password:
            raise RuntimeError(_('Escribe una contraseña para el cifrado'))

        mode = 'local_gocryptfs'
        manager = None
        try:
            self.release_mount()
            self._snapshots = None
            # Create the destination folder, never the tree above it:
            # mkdir(parents=True) on /run/media/user/DISK/backups with the
            # disk unplugged builds the whole mount point on the root
            # filesystem and initialises the store there.
            parent = Path(destination).parent
            if not parent.is_dir():
                raise RuntimeError(
                    _('La carpeta que contiene el destino no existe: {path}. '
                      'Si está en un disco externo, conéctalo y comprueba que '
                      'está montado antes de continuar.').format(path=parent))
            Path(destination).mkdir(exist_ok=True)
            writable, probe_error = write_probe(destination)
            if not writable:
                raise RuntimeError(probe_error)
            self.cfg.setSnapshotsMode(mode)
            self.cfg.setLocalGocryptfsPath(
                str(destination), self.current_profile())
            self.cfg.setPasswordSave(False, mode=mode)
            self.cfg.setPasswordUseCache(False, mode=mode)
            self.cfg.setPassword(password, mode=mode, pw_id=1)

            self.ensure_mount_root()
            # The password goes in here, not only into the engine's store:
            # on the older API GocryptfsMount falls back to
            # config.password(), which prompts, and nothing in this call
            # stack can answer a prompt (#275).
            manager = create_mount_manager(self.cfg, mode, password=password)
            if manager is None:
                raise RuntimeError(gocryptfs_refusal_text())
            manager.mount()
            errors = []

            def collect_error(message):
                errors.append(str(message))

            stop_collecting = _collect_engine_errors(collect_error)
            try:
                valid, detail = self.prepare_destination_tree(
                    manager.path, mode)
                if detail:
                    errors.append(detail)
            finally:
                stop_collecting()
            if not valid:
                detail = errors[-1] if errors else _('Destino no válido')
                raise RuntimeError(detail)

            self.cfg.setPasswordSave(save_in_keyring, mode=mode)
            self.cfg.setPasswordUseCache(use_ram_cache, mode=mode)
            self.cfg.setPassword(password, mode=mode, pw_id=1)
            # Through _save_config(), so a refusal reaches the rollback
            # below instead of walking past it: with a bare save() the try
            # completed and an encryption profile that was never written
            # was reported as set up (#455).
            self._save_config()
        except Exception as exc:
            try:
                # Before anything is restored: the password typed for the
                # destination that failed has no reason to stay in memory
                # for the rest of the session.
                self.forget_password(mode=mode)
                self.cfg.setSnapshotsMode(previous_mode)
                self.set_destination_path(previous_path or '')
                # set_destination_path() writes the setting of the mode
                # just restored, so with a 'local' profile the gocryptfs
                # path kept the destination the setup failed on: the
                # profile declared an encrypted store that was never
                # initialised, and any later save() froze it on disk.
                if previous_gocryptfs_path is not None:
                    self.set_gocryptfs_path(previous_gocryptfs_path)
                self.cfg.setPasswordSave(previous_save, mode=previous_mode)
                self.cfg.setPasswordUseCache(
                    previous_cache, mode=previous_mode)
                if previous_password:
                    self.cfg.setPassword(
                        previous_password, mode=previous_mode, pw_id=1)
            except Exception as restore_error:  # noqa: BLE001
                logger.debug(f'Could not restore profile: {restore_error}')
            self._snapshots = None
            self.release_mount()
            message = getattr(exc, 'gui_msg', None) or str(exc)
            raise RuntimeError(device_problem_text(message)) from exc
        finally:
            if manager is not None:
                self.unmount_after_setup(manager)

    def _automation_installer(self):
        """The engine's \"write the crontab\" method, under either name.

        1.5.5 calls it setupCron(); 1.7.0 and 2.0 renamed it to
        setup_automation(). Same operation, same bool return. Asking for
        the new name only meant that on Debian the schedule was stored,
        reported as supported, and never installed - with
        "'Config' object has no attribute 'setup_automation'" as the
        explanation the user got (#301).
        """
        for name in ('setup_automation', 'setupCron'):
            method = getattr(self.cfg, name, None)
            if method is not None:
                return method
        return None

    def schedule_hour_minute(self):
        """The scheduled time as (hour, minute), on any engine.

        scheduleHourMinute() does not exist on 1.5.5, and on 1.7.0 it is
        sugar over a method all three have::

            def scheduleHourMinute(self, profile_id=None):
                the_time = self.scheduleTime(profile_id)
                return (the_time // 100, the_time % 100)

        So the arithmetic is done here, over scheduleTime(), rather than
        depending on which engine wrapped it. Returns None when even that
        is unavailable, which the callers already handle.
        """
        if self.cfg is None:
            return None
        wrapper = getattr(self.cfg, 'scheduleHourMinute', None)
        if wrapper is not None:
            try:
                hour, minute = wrapper()
                return int(hour), int(minute)
            except Exception as problem:  # noqa: BLE001
                logger.debug(f'scheduleHourMinute failed: {problem}')
        reader = getattr(self.cfg, 'scheduleTime', None)
        if reader is None:
            return None
        try:
            stamp = int(reader())
        except Exception as problem:      # noqa: BLE001
            logger.debug(f'scheduleTime failed: {problem}')
            return None
        return stamp // 100, stamp % 100

    def exclude_by_size(self, profile_id=None):
        """The size limit in MiB, on an engine that answers the switch.

        2.0 moved this onto the konfig profile object and returned the
        attribute next to the one it documents::

            def excludeBySize(self, profile_id = None):
                #?Exclude files bigger than value in MiB.
                p = self.get_profile(profile_id)
                return p.exclude_by_size_enabled

        1.5.5 and 1.7.0 answer ``profileIntValue(...)``, so this is a
        regression and not how the engine always was - which is why the
        reader is still consulted rather than bypassed (#425).

        Returns the stored size, or None when it could not be read.
        """
        if self.cfg is None:
            return None
        try:
            return int(self.cfg.get_profile(profile_id).exclude_by_size)
        except AttributeError as problem:
            # No konfig profiles: an older engine, where the reader below
            # is the correct source.
            logger.debug(f'exclude_by_size missing: {problem}')
        except Exception as problem:      # noqa: BLE001
            # Present and unreadable, which is a different answer from
            # absent: there is nothing better to fall back to.
            logger.debug(f'exclude_by_size failed: {problem}')
            return None
        reader = getattr(self.cfg, 'excludeBySize', None)
        if reader is None:
            return None
        try:
            value = reader(profile_id)
        except Exception as problem:      # noqa: BLE001
            logger.debug(f'excludeBySize failed: {problem}')
            return None
        if isinstance(value, bool):
            # bool is an int in Python, so this comes before any int().
            return None
        try:
            return int(value)
        except Exception as problem:      # noqa: BLE001
            logger.debug(f'excludeBySize gave {value!r}: {problem}')
            return None

    def exclude_by_size_enabled(self, profile_id=None):
        """Whether the size limit is on, or None when it could not be read.

        The flag's own reader is correct on every engine; it is the one
        that raises on a value the core cannot parse.
        """
        if self.cfg is None:
            return None
        try:
            return bool(self.cfg.excludeBySizeEnabled(profile_id))
        except Exception as problem:      # noqa: BLE001
            logger.debug(f'excludeBySizeEnabled failed: {problem}')
            return None

    def engine_mangles_size_limit(self, profile_id=None):
        """True when this engine cannot apply a size limit at all.

        Asked positively, the way supports_gocryptfs() is, because this
        is not a version range: the engine formats its own reader into the
        rsync command::

            if self.config.excludeBySizeEnabled():
                rsync_prefix.append(
                    '--max-size=%sM' % self.config.excludeBySize())

        and with the bool that 2.0 returns, that is::

            $ rsync -a --max-size=TrueM src/ dst/
            rsync: --max-size=TrueM is invalid
            rsync error: syntax or usage error (code 1)

        So on an affected engine the switch does not exclude large files,
        it stops the backup from running at all. Reading and writing the
        size correctly does not change that, which is why the screen says
        it (#425).
        """
        if self.cfg is None:
            return False
        reader = getattr(self.cfg, 'excludeBySize', None)
        if reader is None:
            return False
        try:
            return isinstance(reader(profile_id), bool)
        except Exception as problem:      # noqa: BLE001
            # Unreadable is not the same claim as mangled, and the row
            # has a separate thing to say about it.
            logger.debug(f'excludeBySize failed: {problem}')
            return False

    @staticmethod
    def missing_includes(entries):
        """The stored sources that are not on disk at all.

        ``entries`` is what ``Config.include()`` returns, ``(path, ftype)``.
        Returns the paths in the same order, so the caller can name them.

        ``lexists`` and not ``exists``: the latter follows the link, and a
        dangling symlink is **copied** - measured with rsync 3.5.2, exit 0,
        and the link lands in the destination::

            ruta           exists   lexists   islink
            enlace-roto    False    True      True
               -> rc=0 lexists_en_destino=True

        Calling that entry missing would be a false claim about something
        that is in fact being backed up, which is the kind of claim #527 is
        about in the first place.

        One stat per entry, so this is meant to be called off the UI
        thread: see _schedule_missing_includes() and the measurement in
        #381 about what a stat costs over sshfs.
        """
        missing = []
        for entry in entries or ():
            try:
                path = entry[0]
            except (TypeError, IndexError):
                # An unparseable list is not the same claim as a missing
                # folder, and the screens have their own warning for it
                # (#415, #417). Saying nothing here leaves that one alone.
                continue
            # No try around this: measured, lexists() does not raise for
            # the paths that look like they would. A null byte and a name
            # of 5000 characters both come back False rather than
            # ValueError or OSError, and both answers are true - neither
            # path can be on disk. Guarding against an exception that
            # cannot happen would be a comment claiming something false.
            if not os.path.lexists(path):
                missing.append(path)
        return missing

    def copy_links_setting(self):
        """Whether the engine follows links, or ``None`` when unreadable.

        The one place that reads this engine boolean. ``Konfig.to_bool``
        is a dictionary lookup, so an unreadable value raises (#430), and
        the two callers want different things from that failure: the
        backup refuses to run with a sentence for the user, while the
        warning in #530 says nothing at all rather than guess. Both need
        the same question asked the same way, and the inventory in
        ``test_copy_links_unreadable.py`` keeps it to one reader.
        """
        try:
            return bool(self.cfg.copyLinks())
        except Exception as problem:          # noqa: BLE001
            logger.debug(f'Could not read the symlink setting: {problem}')
            return None

    def linked_includes(self, entries):
        """The stored sources that are links whose contents are not copied.

        ``entries`` is ``Config.include()``, ``(path, ftype)``. Returns the
        paths, in the stored order. ``None`` means the question could not
        be answered, which is not the same as "none of them".

        Measured with the engine's own recipe - it copies from ``/`` with
        ``--include``/``--exclude`` and passes ``--links`` unless
        ``copyLinks()`` is on, which defaults to false::

            == como ftype 0 (carpeta), con --links
               Documentos  rc=0  >>> NADA, ni el enlace, 0 bytes
            == como ftype 1 (archivo), con --links
               real.txt     rc=0  FICHERO de 10 bytes
               factura.pdf  rc=0  ENLACE -> ~/datos/factura.pdf
               colgante     rc=0  ENLACE -> ~/datos/no-existe
            == y con --copy-links
               factura.pdf  rc=0  FICHERO de 20 bytes

        A folder declared as a folder leaves nothing at all behind: the
        include is ``/path/`` plus ``/path/**`` and a symlink matches
        neither, so it falls through to ``--exclude=*``. Declared as a
        file it matches ``--include=/path`` and the link is copied, which
        still leaves the user's bytes out of the backup.

        So the question is only worth asking while ``copyLinks()`` is off:
        with it on the contents are copied and there is nothing to say.
        """
        follows = self.copy_links_setting()
        if follows is None:
            # The same unreadable setting that #430 refuses the backup
            # over. Saying "no links here" from a question that failed is
            # the claim this file keeps getting wrong (#415, #417, #527).
            return None
        if follows:
            return []
        linked = []
        for entry in entries or ():
            try:
                path = entry[0]
            except (TypeError, IndexError):
                continue
            if os.path.islink(path):
                linked.append(path)
        return linked

    def engine_merges_cron_priorities(self, profile_id=None):
        """True when this engine's two cron priority flags are one flag.

        2.0 answers and writes the neighbouring attribute in the nice
        reader and in its setter, with the correct line commented out just
        above::

            def niceOnCron(self, profile_id = None):
                # return self.profileBoolValue('snapshots.cron.nice', ...)
                p = self.get_profile(profile_id)
                return p.ionice_on_cron

        The same shape as #425, and with the same consequence: measured,
        ``snapshots.cron.nice`` is never read and never written by the
        engine, and ``_cron_cmd()`` prefixes both ``nice`` and ``ionice``
        from that single remaining flag (config.py:2063 and 2067). Two
        switches, one setting - so turning either on turns both on, and
        the other row went on saying it was off.

        Asked by probing instead of by version: the konfig attributes are
        set to differ in memory, the engine's own reader is asked which one
        it answers, and both are put back. Nothing reaches the disk, since
        the konfig setter assigns into a dict (konfig.py:163), and the
        probe is skipped on engines without konfig profiles - 1.5.5 and
        1.7.0 keep the two flags apart.
        """
        if self.cfg is None:
            return False
        reader = getattr(self.cfg, 'niceOnCron', None)
        if not callable(reader):
            return False
        try:
            profile = self.cfg.get_profile(profile_id)
            before = (profile.nice_on_cron, profile.ionice_on_cron)
        except Exception as problem:      # noqa: BLE001
            logger.debug(f'cron priority probe skipped: {problem}')
            return False
        try:
            profile.nice_on_cron = True
            profile.ionice_on_cron = False
            return not bool(reader(profile_id))
        except Exception as problem:      # noqa: BLE001
            logger.debug(f'cron priority probe failed: {problem}')
            return False
        finally:
            try:
                profile.nice_on_cron, profile.ionice_on_cron = before
            except Exception as problem:  # noqa: BLE001
                # Leaving the probe's values behind would be worse than
                # the question being unanswered.
                logger.error(f'cron priority probe left state: {problem}')

    def schedule_mode_name(self, mode=None):
        """The name of a schedule mode, on an engine that has no names.

        scheduleMode() does not answer the same kind of thing everywhere::

            1.5.5   20
            1.7.0   <ScheduleMode.DAY: 20>
            2.0     <ScheduleMode.DAY: 20>

        and bitbase.ScheduleMode is a plain Enum rather than an IntEnum, so
        the member and the number are not comparable either. Eight places
        asked with getattr(mode, 'name', '') and on Debian all eight got '',
        which left a daily copy, no copy at all and a copy on drive
        connection indistinguishable: an unscheduled profile asked for cron
        and was then reported as a schedule that had failed to install
        (#303).

        The number is named by asking this same Config which of its own mode
        constants carries it. Scanning its uppercase integers instead would
        be shorter and wrong, because on 1.5.5 the values collide with
        unrelated constants: DISK_UNIT_MB is 10 like HOUR, DISK_UNIT_GB is
        20 like DAY, and DEFAULT_OFFSET is 0 like NONE. So only the mode
        constants are consulted, under every spelling they have.

        Returns '' for a mode no engine here names, which is what the old
        expression returned, so every caller's fallback still holds.
        """
        if self.cfg is None:
            return ''
        if mode is None:
            try:
                mode = self.cfg.scheduleMode()
            except Exception as problem:  # noqa: BLE001
                logger.debug(f'scheduleMode failed: {problem}')
                return ''
        name = getattr(mode, 'name', None)
        if isinstance(name, str) and name:
            return name
        try:
            wanted = int(mode)
        except (TypeError, ValueError):
            return ''
        for canonical, spellings in SCHEDULE_MODE_NAMES:
            for spelling in spellings:
                value = getattr(self.cfg, spelling, None)
                value = getattr(value, 'value', value)
                if type(value) is int and value == wanted:
                    return canonical
        return ''

    def schedule_unreadable(self):
        """Whether the stored schedule mode could not be turned into one.

        `ScheduleMode(int(self['schedule.mode']))` fails two ways - `int()`
        on anything that is not a number, and the enum on a number it does
        not know - and `schedule_mode_name()` answers '' for both. It also
        answers '' for a mode no engine here names, which is #303, and those
        are different states: the first is «this profile has a schedule we
        could not read», the second «this profile has a schedule we have no
        word for». Only the first is a reason to warn, and conflating them
        would report every old engine as broken.

        Measured, one process per value, because the engine's config module
        is imported once and a second Backend() in the same process carries
        the previous case's state::

            'x'  -> ValueError: invalid literal for int() with base 10: 'x'
            '99' -> ValueError: 99 is not a valid ScheduleMode
            ''   -> ValueError: invalid literal for int() with base 10: ''

        The write survives all three, so what the user sees is the only
        thing that is wrong, which is what makes it worth saying.
        """
        if self.cfg is None:
            return False
        try:
            self.cfg.scheduleMode()
        except Exception as problem:  # noqa: BLE001
            logger.debug(f'scheduleMode unreadable: {problem}')
            return True
        return False

    def automation_supported(self):
        """Whether the loaded core can install the schedule for this mode."""
        mode = self.schedule_mode_name()
        if mode in ('DISABLED', 'UDEV'):
            return True
        # The question in the name, both halves of it. A crontab binary
        # with an engine that cannot write to it is not support, and
        # answering True there is how Debian spent three releases
        # accepting schedules it never installed (#301).
        if self._automation_installer() is None:
            return False
        return bool(shutil.which('crontab') or shutil.which('fcrontab'))

    # How many intervals may go by before a schedule is called overdue.
    # Three, so that a machine switched off over a long weekend does not
    # accuse its own schedule, while a cron entry that was never installed
    # is caught within days instead of never. A warning that fires on a
    # laptop's ordinary week would be turned off, and then it would not be
    # there on the day it mattered.
    OVERDUE_FACTOR = 3

    def schedule_overdue(self, last, now=None):
        """How late a scheduled copy is, in seconds, or None.

        None means *nothing can be said*, which is not the same as "on
        time" and is the answer in every case where a number would be
        invented: no schedule, a schedule with no knowable period, or no
        dated snapshot to count from. The caller must keep saying what it
        said before in that case - a warning that appears always stops
        meaning anything.

        Counted from the last snapshot rather than from cron's own records
        because that is the thing the user cares about. A cron entry that
        runs nightly and fails nightly is just as overdue as one that was
        never installed, and the interface should say so either way (#360).
        """
        interval = SCHEDULE_INTERVAL_SECONDS.get(self.schedule_mode_name())
        if not interval or not isinstance(last, datetime.datetime):
            return None
        now = now if isinstance(now, datetime.datetime) \
            else datetime.datetime.now()
        late = (now - last).total_seconds()
        # A snapshot dated in the future is a clock that moved, not a
        # schedule that stopped: the subtraction goes negative and this
        # says nothing, which is the honest answer.
        return late if late >= interval * self.OVERDUE_FACTOR else None

    def apply_automation(self):
        """Install or refresh the cron/udev entry for the schedule.

        The Qt client does this on startup; without it a schedule chosen in
        the GUI is never executed. ``setup_automation`` swallows write
        failures, so the cron binary is checked first.
        """
        if self.cfg is None:
            return False
        with self._automation_lock:
            if not self.automation_supported():
                self.last_automation_error = 'no crontab installed'
                # Not a refused write: there is nothing here to write with,
                # which cron_status() already reports as 'binary'.
                return False
            try:
                installer = self._automation_installer()
                if installer is None:
                    self.last_automation_error = (
                        'this engine has no way to install a schedule')
                    return False
                installer()
            except Exception as exc:      # noqa: BLE001
                self.last_automation_error = str(exc)
                self.automation_write_failed = True
                return False
            if not self._cron_installed():
                self.last_automation_error = 'crontab not updated'
                self.automation_write_failed = True
                return False
            if self._cron_service_state() == 'inactive':
                # The entry is written, so enabling the daemon later is
                # enough. Reported as a warning, not as a write failure.
                self.last_automation_error = 'cron service not running'
                self.automation_write_failed = False
                return True
            self.last_automation_error = None
            self.automation_write_failed = False
            return True

    def _cron_service_state(self, binary=None):
        """State of the cron daemon: active, inactive or unknown.

        A package installed is not a daemon running. On Arch nothing enables
        ``cronie.service`` on install, so a crontab entry can be written and
        never executed. Units of the usual implementations are checked and
        an absent unit is reported as inactive only when no implementation
        is installed at all, which is the caller's business.
        """
        if self.cfg is None or not self._needs_cron():
            return 'unknown'
        systemctl = shutil.which('systemctl')
        if systemctl is None:
            return 'unknown'
        binary = binary or self._cron_binary()
        if binary and os.path.basename(binary) == 'fcrontab':
            units = ('fcron.service',)
        else:
            units = ('cronie.service', 'cron.service', 'crond.service',
                     'fcron.service')
        for unit in units:
            try:
                out = subprocess.run(
                    [systemctl, 'show', '--property=LoadState',
                     '--property=ActiveState', unit],
                    capture_output=True, text=True, timeout=5)
            except Exception:                 # noqa: BLE001
                continue
            values = {}
            for line in out.stdout.splitlines():
                key, _sep, value = line.partition('=')
                values[key.strip()] = value.strip()
            if values.get('LoadState') != 'loaded':
                continue
            return 'active' if values.get('ActiveState') == 'active' \
                else 'inactive'
        # No unit loaded, or systemctl hung: nothing can be claimed. Saying
        # "stopped" here would show a banner over a working cron.
        return 'unknown'

    def _udev_ready(self):
        """Whether the core can install udev rules right now.

        The rules are written by a D-Bus serviceHelper that ships with the Qt
        package. With only the CLI installed the mode is dead, and the UI used
        to present it as if it worked.
        """
        setup = getattr(self.cfg, 'setupUdev', None)
        return getattr(setup, 'isReady', None)

    def _needs_cron(self):
        """Whether the current schedule mode relies on cron, or None.

        None when the mode could not be read at all. The question is about
        a value nobody has, and answering it anyway is how the front page
        came to say «sin programación» for a profile this same backend was
        reporting as needing cron - and, with no crontab binary around,
        raising «No hay cron instalado: las copias automáticas no se
        ejecutarán» about a schedule the card said did not exist.
        """
        if self.schedule_unreadable():
            return None
        mode = self.schedule_mode_name()
        # AT_EVERY_BOOT is a crontab @reboot line (common/schedule.py), so
        # it needs cron as much as the time based modes do. Only DISABLED and
        # UDEV are outside cron.
        return mode not in ('DISABLED', 'UDEV')

    @staticmethod
    def _cron_binary():
        return shutil.which('crontab') or shutil.which('fcrontab')

    def cron_status(self):
        """Report whether the configured schedule can actually run.

        Returns a dict with the schedule mode, the crontab binary, the state
        of the cron service and a ``problem`` key: ``None`` when nothing is
        wrong, ``'binary'`` when no implementation is installed and
        ``'service'`` when one is installed but its daemon is not running.
        """
        status = {'mode': '', 'needs_cron': False, 'binary': None,
                  'service': 'unknown', 'problem': None}
        if self.cfg is None:
            return status
        status['mode'] = self.schedule_mode_name()
        status['needs_cron'] = self._needs_cron()
        if status['needs_cron'] is None:
            # Not 'binary': there is nothing wrong with cron here, and
            # accusing it would be a second invented answer on top of the
            # first one.
            status['problem'] = 'mode'
            return status
        if not status['needs_cron']:
            if status['mode'] == 'UDEV' and self._udev_ready() is False:
                status['problem'] = 'udev'
            return status
        status['binary'] = self._cron_binary()
        if status['binary'] is None:
            status['problem'] = 'binary'
            return status
        status['service'] = self._cron_service_state(status['binary'])
        # A write the system refused outranks a stopped daemon: with no
        # entry at all, starting cron changes nothing. Taken from what
        # apply_automation() verified rather than probed again here,
        # because the banner is built before that attempt is made and a
        # cold probe would accuse the system of refusing an entry nobody
        # had tried to write yet (#444).
        if self.automation_write_failed:
            status['problem'] = 'write'
            return status
        if status['service'] == 'inactive':
            status['problem'] = 'service'
        return status

    def _cron_installed(self):
        """The core swallows crontab write errors; check the result."""
        mode = self.schedule_mode_name()
        if mode in ('DISABLED', 'UDEV'):
            return True
        binary = shutil.which('crontab') or shutil.which('fcrontab')
        if binary is None:
            return False
        try:
            out = subprocess.run([binary, '-l'], capture_output=True,
                                 text=True, timeout=10)
        except Exception:                 # noqa: BLE001
            return False
        if out.returncode not in (0, 1):
            return False
        return any(cron_line_runs_profile(line, self.current_profile())
                   for line in out.stdout.splitlines())

    @staticmethod
    def _clean_path(path):
        """Empty or relative '.' destinations mean 'not configured yet'."""
        if path is None:
            return None
        path = str(path).strip()
        return None if path in ('', '.') else path

    def destination_path(self, pid=None):
        """Backup destination of a profile, whatever the core version.

        For SSH profiles the answer is the remote path; ``snapshotsFullPath``
        would return the internal mountpoint instead.
        """
        mode = ''
        try:
            mode = str(self.cfg.snapshotsMode(pid))
        except Exception:                 # noqa: BLE001
            pass
        if 'ssh' in mode:
            try:
                return self._clean_path(self.cfg.sshSnapshotsPath(pid))
            except Exception:             # noqa: BLE001
                return None
        try:
            getter = getattr(self.cfg, 'get_backup_destination_path', None)
            if getter is not None:
                return self._clean_path(getter(pid))
        except Exception:                 # noqa: BLE001
            pass
        try:
            return self._clean_path(self.cfg.snapshotsFullPath(pid))
        except Exception:                 # noqa: BLE001
            return None

    def profile_summary(self, pid=None):
        try:
            mode = self.cfg.snapshotsMode(pid)
            if str(mode).startswith('local'):
                path = self.destination_path(pid)
            else:
                path = self._clean_path(self.cfg.sshSnapshotsPath(pid))
            # Marked, like the same words in settings_sheet.py and
            # wizard.py: Spanish is the source language, so a bare literal
            # stays Spanish in the English interface, and every profile
            # without a destination shows this one.
            return mode, path or _('sin configurar')
        except Exception:                 # noqa: BLE001
            return '?', '?'

    @staticmethod
    def _explain_ssh_failure(detail, host, target, port):
        """Turn what ssh said into something the user can act on.

        Shared with the known_hosts step: a server that cannot be reached
        has to be reported as unreachable, not as "it is not in
        known_hosts", which is true but not the problem.
        """
        lowered = str(detail or '').lower()
        if 'permission denied' in lowered or 'publickey' in lowered:
            return _('La llave SSH no ha sido aceptada por {target}. '
                     'Añádela al usuario remoto.').format(target=target)
        if ('host key verification failed' in lowered
                or 'remote host identification has changed' in lowered):
            # Deliberately no offer to trust it from here: either the stored
            # key no longer matches, which is what a man in the middle looks
            # like after the first connection, or ssh and this check
            # disagree about known_hosts.
            return _('La clave de {host} no coincide con la guardada en '
                     'known_hosts. Compruébalo antes de seguir: así se ve '
                     'un servidor suplantado.').format(host=host)
        if 'could not resolve' in lowered or 'name or service not known' in lowered:
            return _('No se puede resolver el nombre {host}').format(host=host)
        if ('connection refused' in lowered or 'timed out' in lowered
                or 'no route to host' in lowered
                or 'connection timed out' in lowered):
            return _('No se puede conectar a {target} en el puerto {port}'
                     ).format(target=target, port=port or 22)
        return _('La comprobación falló: {detail}').format(detail=detail)

    @staticmethod
    def known_hosts_path():
        """The one known_hosts file the app means, everywhere.

        ``os.path.expanduser`` honours ``$HOME``; ``ssh`` and ``ssh-keygen``
        do not, they expand ``~`` through ``getpwuid()`` and use the home in
        the passwd database whatever the environment says. Measured with
        openssh 10.6: with ``$HOME`` pointing elsewhere and the key already
        written there, ``ssh -v`` still reports
        ``load_hostkeys: fopen /home/<user>/.ssh/known_hosts2`` and fails
        verification, while the same command with
        ``-o UserKnownHostsFile=<that file>`` connects.

        So the path is decided here once and handed to every tool
        explicitly. In a normal session ``$HOME`` is the passwd home and
        nothing changes; in one where it is not, the file the app says it
        wrote to is the file that gets read.
        """
        return os.path.expanduser('~/.ssh/known_hosts')

    @staticmethod
    def ssh_host_is_known(host, port=22):
        """Whether known_hosts already holds a key for this server.

        None when it cannot be told apart (no ssh-keygen, or it failed),
        so the caller can fall back instead of refusing a destination for
        a reason that is not the user's fault.

        Both spellings are asked for, because ssh writes ``host`` for port
        22 and ``[host]:port`` for anything else; the core looks for the
        same two (sshsetupvalidator._check_known_hosts).
        """
        host = (host or '').strip()
        if not host:
            return False
        binary = shutil.which('ssh-keygen')
        if binary is None:
            return None
        for name in (host, f'[{host}]:{port or 22}'):
            try:
                out = subprocess.run([binary, '-f',
                                      Backend.known_hosts_path(),
                                      '-F', name],
                                     capture_output=True, text=True,
                                     timeout=10)
            except Exception:             # noqa: BLE001
                return None
            if out.returncode == 0 and out.stdout.strip():
                return True
        return False

    @staticmethod
    def ssh_host_keys(host, port=22):
        """The keys the server is offering right now, as known_hosts lines.

        Returns (lines, error). The lines are what trust_ssh_host() would
        write, and what ssh_key_fingerprints() turns into something a
        person can compare against the server.
        """
        host = (host or '').strip()
        binary = shutil.which('ssh-keyscan')
        if binary is None:
            return [], _('Falta ssh-keyscan en este equipo')
        try:
            out = subprocess.run(
                # Same separator as the ssh probe: without it ssh-keyscan
                # answers "unknown option -- r" for a host like '-raro'.
                [binary, '-T', '8', '-p', str(port or 22), '--', host],
                capture_output=True, text=True, timeout=20)
        except subprocess.TimeoutExpired:
            return [], _('El servidor {host} no responde').format(host=host)
        except OSError as exc:
            return [], _('No se pudo lanzar ssh-keyscan: {error}').format(
                error=exc)
        lines = [line for line in (out.stdout or '').splitlines()
                 if line.strip() and not line.startswith('#')]
        if not lines:
            detail = (out.stderr or '').strip().splitlines()
            return [], (detail[-1] if detail
                        else _('El servidor no ofreció ninguna clave'))
        return lines, None

    @staticmethod
    def ssh_key_fingerprints(lines):
        """Human-comparable fingerprints for known_hosts ``lines``."""
        binary = shutil.which('ssh-keygen')
        if binary is None or not lines:
            return []
        try:
            out = subprocess.run([binary, '-l', '-f', '-'],
                                 input='\n'.join(lines) + '\n',
                                 capture_output=True, text=True, timeout=10)
        except Exception:                 # noqa: BLE001
            return []
        return [line.strip() for line in (out.stdout or '').splitlines()
                if line.strip()]

    def trust_ssh_host(self, host, port=22, lines=None):
        """Write the server's keys into known_hosts, on purpose.

        Only ever called after the user has seen the fingerprint and said
        yes: that is the whole difference with the StrictHostKeyChecking=
        accept-new this used to pass, which pinned the key of whoever
        answered the first connection without showing anything.
        """
        if lines is None:
            lines, error = self.ssh_host_keys(host, port)
            if error:
                return False, error
        if not lines:
            return False, _('No hay ninguna clave que guardar')
        path = self.known_hosts_path()
        try:
            os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
            existing = ''
            if os.path.exists(path):
                with open(path, encoding='utf-8', errors='replace') as handle:
                    existing = handle.read()
            missing = [line for line in lines if line not in existing]
            if missing:
                prefix = '' if (not existing or existing.endswith('\n')) else '\n'
                with open(path, 'a', encoding='utf-8') as handle:
                    handle.write(prefix + '\n'.join(missing) + '\n')
            os.chmod(path, 0o600)
        except OSError as exc:
            return False, _('No se pudo escribir en known_hosts: {error}'
                            ).format(error=exc)
        return True, _('Clave de {host} guardada en known_hosts').format(
            host=host)

    # POSIX sh, and handed to `sh -c` rather than to whatever the remote
    # user's login shell happens to be: `ssh host 'command'` runs it in the
    # login shell, which is under no obligation to be sh. Measured against a
    # real sshd whose user has fish:
    #
    #   sin sh -c:  returncode 127, stdout vacio, y el stderr era
    #     | fish: Uso no soportado de ‘=’. En fish, utiliza ‘set rsync "MISSING"’.
    #     | rsync="MISSING"; command -v rsync >/dev/null 2>&1 && rsync=$(...
    #     | ^~~~~~~~~~~~~~^
    #   con sh -c:  returncode 0, state=dir-writable, free=28171236
    #
    # The destination was fine throughout: `ssh host 'rsync --version'`, the
    # shape of command Back In Time actually copies with, answered 0 on the
    # same connection. So the probe was refusing servers that back up
    # correctly, and showing a caret underline as the reason (#499).
    SSH_REMOTE_CHECK = (
        'rsync="MISSING"; command -v rsync >/dev/null 2>&1 && '
        'rsync=$(rsync --version 2>/dev/null | head -1); '
        'echo "rsync=$rsync"; '
        'if [ -d {path} ]; then '
        'if [ -w {path} ]; then echo "state=dir-writable"; '
        'else echo "state=dir-readonly"; fi; '
        'else parent=$(dirname {path}); '
        'if [ -d "$parent" ] && [ -w "$parent" ]; then '
        'echo "state=parent-writable"; '
        'else echo "state=parent-missing"; fi; fi; '
        'target={path}; [ -d {path} ] || target=$(dirname {path}); '
        'echo "free=$(df -Pk "$target" 2>/dev/null | awk \'NR==2{{print $4}}\')"'
    )

    def check_ssh_destination(self, host, port, user, path):
        """Probe an SSH destination before saving it.

        Back In Time copies over SSH with rsync on the *remote* side, so a
        reachable host is not enough: rsync has to be installed and the path
        writable. Checking this here avoids saving a profile whose first
        snapshot fails.
        """
        host = (host or '').strip()
        user = (user or '').strip()
        path = (path or '').strip()
        problem = ssh_settings_problem(host, path)
        if problem:
            return False, problem
        target = f'{user}@{host}' if user else host
        # This used to pass StrictHostKeyChecking=accept-new, which pinned
        # the key of whoever answered the first connection into known_hosts
        # with nothing shown, and sshfs then trusted it for every copy. The
        # core deliberately refuses an unknown host and asks the user
        # (sshsetupvalidator._check_known_hosts); pre-trusting it here
        # defeated that guard. Now the probe refuses too, shows the
        # fingerprint, and only trust_ssh_host() writes, on a click.
        if self.ssh_host_is_known(host, port) is False:
            lines, error = self.ssh_host_keys(host, port)
            if error:
                return ProbeResult(
                    False, self._explain_ssh_failure(error, host, target,
                                                     port))
            prints = self.ssh_key_fingerprints(lines) or lines
            return ProbeResult(
                False,
                _('{host} no está en known_hosts todavía. Comprueba que esta '
                  'huella es la del servidor y confía en él para seguir: '
                  '{prints}').format(host=host, prints=' · '.join(prints)),
                {'host': host, 'port': port or 22, 'lines': lines,
                 'fingerprints': prints})
        command = 'sh -c ' + shlex.quote(
            self.SSH_REMOTE_CHECK.format(path=shlex.quote(path)))
        argv = ['ssh', '-p', str(port or 22), '-o', 'BatchMode=yes',
                '-o', 'ConnectTimeout=8',
                '-o', 'StrictHostKeyChecking=yes',
                # Without the separator a host starting with '-' is parsed
                # as an option: measured, `ssh ... '-oProxyCommand=...' true`
                # runs the proxy command, while with '--' ssh answers
                # "hostname contains invalid characters".
                '--', target, command]
        try:
            out = subprocess.run(argv, capture_output=True, text=True,
                                 timeout=25)
        except subprocess.TimeoutExpired:
            return False, _('El servidor {target} no responde en 25 segundos'
                            ).format(target=target)
        except OSError as exc:
            return False, _('No se pudo lanzar ssh: {error}').format(error=exc)
        stderr = (out.stderr or '').strip().splitlines()
        # The first line, not the last. Measured across six real remote
        # failures: in three of them the two are the same line, in two the
        # last one is an echo of the command or a caret underline carrying
        # no information, and in the remaining one (three missing paths from
        # ls) they are equivalent. So the first is never worse and is
        # sometimes the only line that explains anything (#499).
        detail = stderr[0] if stderr else ''
        values = {}
        for line in (out.stdout or '').splitlines():
            key, _sep, value = line.partition('=')
            values[key.strip()] = value.strip()
        if out.returncode != 0 or 'state' not in values:
            return False, self._explain_ssh_failure(
                detail or out.returncode, host, target, port)
        state = values.get('state', '')
        if state == 'dir-readonly':
            return False, _('La ruta {path} existe pero no se puede escribir'
                            ).format(path=path)
        if state == 'parent-missing':
            return False, (_('La carpeta padre de {path} no existe o no se '
                             'puede escribir').format(path=path))
        if values.get('rsync', 'MISSING') == 'MISSING':
            return False, _('El servidor no tiene rsync instalado y Back In '
                            'Time lo necesita allí para copiar por SSH')
        space = ''
        try:
            space = _(' · {size} libres').format(
                size=format_size(int(values.get("free") or 0) * 1024))
        except (TypeError, ValueError):
            space = ''
        where = (path if state == 'dir-writable'
                 else _('{path} (se creará)').format(path=path))
        return True, _('Conexión correcta con {target} · {rsync}{space} en '
                       '{where}').format(target=target,
                                         rsync=values.get('rsync', 'rsync'),
                                         space=space, where=where)

    def required_password_ids(self, mode=None):
        """The pw_ids this mode declares, read from the core's own table.

        SNAPSHOT_MODES is ``(mounttools, label, need_pw|lbl_pw_1,
        need_2_pw|lbl_pw_2)``, so ``ssh_gocryptfs`` declares **two**: pw_id 1
        is the SSH private key and pw_id 2 is the encryption password.
        """
        mode = str(self.profile_mode() if mode is None else mode)
        table = getattr(self.cfg, 'SNAPSHOT_MODES', None) or {}
        entry = table.get(mode)
        if not entry:
            return [2] if mode.startswith('ssh') else [1]
        ids = [pw_id for index, pw_id in ((2, 1), (3, 2))
               if len(entry) > index and entry[index]]
        return ids

    def encryption_password(self, mode=None):
        """The password an encrypted profile already has, on any engine.

        The dialog lets someone re-save an encrypted profile with the
        password field blank, which is how they say "keep the current
        one" - the field is even relabelled for it. That branch read the
        stored password with ``cfg.get_encryption_password()``, a name
        2.0 added and 1.7.0 does not have, so on Fedora changing
        anything about an encrypted profile without retyping the
        password reported ``'Config' object has no attribute
        'get_encryption_password'`` as the reason encryption could not
        be prepared - the same shape of message as #274 (#310).

        Measured on fedora:45 with the release rpm::

            has get_encryption_password: False
            has password(): True

        So where the wrapper is missing the same question is asked of
        ``Config.password()``, which all three engines have with the
        same signature. Which pw_id carries the encryption password is
        not hard-coded: ``ssh_gocryptfs`` numbers them the other way
        round from the local mode, and ``required_password_ids()``
        already reads that off the core's own ``SNAPSHOT_MODES`` table -
        ``[1]`` for a local store, ``[1, 2]`` for a remote one, where 1
        is the SSH key and 2 the encryption password. The last of them
        is the one this asks for, so a core that renumbers them again
        does not need this code changed.
        """
        if self.cfg is None:
            return None
        native = getattr(self.cfg, 'get_encryption_password', None)
        if callable(native):
            return native()
        asker = getattr(self.cfg, 'password', None)
        if not callable(asker):
            return None
        mode = str(self.profile_mode() if mode is None else mode)
        ids = self.required_password_ids(mode) or [1]
        return asker(parent=None, profile_id=self.cfg.currentProfile(),
                     mode=mode, pw_id=ids[-1], only_from_keyring=False)

    def ensure_mount_root(self):
        """Create the directory the core locks its mounts in.

        The core stopped creating it: ``tools.makeDirs(_LOCAL_MOUNT_ROOT)``
        is commented out in ``config.py``, while ``_process_lock()`` writes
        ``<mount_root>/<pid>.lock`` without creating the parent. It usually
        works by accident, because the password cache does ``mkdir`` on a
        folder inside it, and ``_ensure_password_cache()`` returns at once
        when ``passwordUseCache()`` is false.

        So on a home that never completed a backup, every mount made with
        the cache off died with ``[Errno 2]`` and a path nobody
        recognises. The guided encrypted setup turns the cache off itself
        while it works, which is exactly where that error is least
        welcome. Measured: fresh home, cache on -> mounts; cache off ->
        FileNotFoundError. See #207.

        Returns the path, or None when the core is not loaded.
        """
        from pathlib import Path

        root = getattr(self.cfg, '_LOCAL_MOUNT_ROOT', None) if self.cfg \
            else None
        if not root:
            return None
        path = Path(str(root))
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            # Not fatal here: the mount is about to fail with a better
            # message than anything this could raise.
            logger.debug(f'Could not create the mount root: {exc}')
            return None
        return path

    def forget_password(self, mode=None, pw_id=1):
        """Drop a password from the core's in-memory store.

        After a failed setup the profile is rolled back, but the password
        just typed stayed in Password.db for the rest of the session even
        though nothing uses it any more.
        """
        pw = getattr(self.cfg, 'pw', None)
        if pw is None or not isinstance(getattr(pw, 'db', None), dict):
            return False
        try:
            pid = self.cfg.currentProfile()
            service = self.cfg.keyringServiceName(pid, mode, pw_id)
            user = self.cfg.keyringUserName(pid)
        except Exception:                 # noqa: BLE001
            return False
        return pw.db.pop(f'{service}/{user}', None) is not None

    def _password_at_hand(self, mode, pw_id):
        """True when the core can find this pw_id without asking."""
        from password import Password
        pid = self.cfg.currentProfile()
        # Reuse the core's own container: the password set during this
        # session lives in its in-memory db, not in a new instance.
        pw = getattr(self.cfg, 'pw', None) or Password(self.cfg)
        service = self.cfg.keyringServiceName(pid, mode, pw_id)
        user = self.cfg.keyringUserName(pid)
        if pw.db.get(f'{service}/{user}'):
            return True
        if self.cfg.passwordUseCache(pid) \
                and pw.passwordFromCache(service, user):
            return True
        if self.cfg.passwordSave(pid) \
                and pw.passwordFromKeyring(service, user):
            return True
        return False

    def password_settings_unreadable(self, mode=None):
        """Whether the settings `_password_at_hand` needs can be read.

        `passwordSave` and `passwordUseCache` reach `Konfig.to_bool()`,
        which is `{'true': True, 'false': False}[value.lower()]` - a dict
        lookup, so any other stored value is a KeyError, the same shape as
        `copyLinks()` in #430. Asked separately because the answer decides
        whether asking for the password is any use: the core reads these
        two before it stores one (password.py:356), so with either of them
        unreadable the password cannot be written either.
        """
        if self.cfg is None:
            return False
        mode = str(self.profile_mode() if mode is None else mode)
        if 'gocryptfs' not in mode and 'encfs' not in mode:
            return False
        pid = self.cfg.currentProfile()
        for reader in ('passwordUseCache', 'passwordSave'):
            try:
                getattr(self.cfg, reader)(pid)
            except Exception as problem:  # noqa: BLE001
                logger.debug(f'{reader} failed: {problem}')
                return True
        return False

    def missing_password_ids(self):
        """The pw_ids of this profile the core would have to ask for.

        None when it could not be told, which is a third answer and not a
        shorter way of saying "none are missing": `[]` meant the caller
        mounted without asking, and past that gate the core falls back to
        `getpass` on stdin - the freeze `password_available()` exists to
        prevent (#436). "Never block the mount on a guess" was the right
        instinct about blocking and the wrong answer to give, because `[]`
        is not a refusal to guess, it is the most optimistic guess there
        is.
        """
        mode = str(self.profile_mode())
        if 'gocryptfs' not in mode and 'encfs' not in mode:
            return []
        try:
            return [pw_id for pw_id in self.required_password_ids(mode)
                    if not self._password_at_hand(mode, pw_id)]
        except Exception as problem:      # noqa: BLE001
            logger.debug(f'missing_password_ids failed: {problem}')
            return None

    def password_available(self):
        """Whether an encrypted profile has its passwords at hand.

        The core falls back to ``getpass`` (stdin) when nothing is in the
        cache or the keyring, which in a GTK app means a hung or failed
        mount: ``tools.Alarm`` uses SIGALRM, so from a worker thread it
        raises and from the main thread it freezes for up to 300 s. This
        only looks, it never asks, and it looks at *every* password the
        mode needs, not just the encryption one.

        A profile whose password settings could not be read answers False
        and not True: `not None` is True in Python, which is how one
        unreadable boolean used to turn "nobody could tell" into "yes, go
        ahead and mount" (#436).
        """
        missing = self.missing_password_ids()
        if missing is None:
            return False
        return not missing

    def set_profile_password(self, password, pw_id=None):
        """Store a password where the core will find it.

        Without an explicit pw_id it fills the first one the profile is
        missing, so an ssh_gocryptfs profile asking for its key passphrase
        does not get it written over the encryption slot.
        """
        mode = self.profile_mode()
        if pw_id is None:
            missing = self.missing_password_ids()
            if missing:
                pw_id = missing[0]
            else:
                pw_id = 2 if str(mode).startswith('ssh') else 1
        self.cfg.setPassword(password, mode=mode, pw_id=pw_id)
        self.cfg.save()

    def ensure_mounted(self):
        """Mount the destination once and keep it for the app lifetime.

        Returns ``(ok, error)`` with the error ready to show: the core's
        MountError carries a ``gui_msg`` written for the user. A local
        profile needs no mount, but the destination still has to exist,
        otherwise the window claims "no copies yet" over a disk that is
        simply unplugged.

        Serialised with release_mount(): two overlapping preparations used
        to mount twice and leave _mount_manager pointing at an already
        unmounted manager ("transport endpoint is not connected").
        """
        with self._mount_lock:
            return self._ensure_mounted_locked()

    def _ensure_mounted_locked(self):
        if self.cfg is None:
            return True, None
        mode = str(self.profile_mode())
        manager = create_mount_manager(self.cfg, mode)
        if manager is None:
            return True, None
        if self._mount_manager is not None:
            return True, None
        if not self.password_available():
            # Two different reasons not to mount, and «desbloquéalo» is
            # advice that cannot be followed in the second one: the core
            # reads these settings before storing a password, so there is
            # nothing to unlock with until the setting is repaired (#436).
            self.destination_problem = _(
                'No se pudo leer la configuración de contraseñas de este '
                'perfil. Revisa «Guardar contraseña en el llavero» y «Usar '
                'caché de contraseña» en Preferencias.') \
                if self.password_settings_unreadable() else _(
                'El perfil cifrado necesita su contraseña: desbloquéalo para '
                'poder leer las copias.')
            return False, self.destination_problem
        try:
            if mode == 'local':
                self.ensure_mount_root()
                manager.validate()
                self.destination_problem = None
                return True, None
            self.ensure_mount_root()
            manager.mount()
        except Exception as exc:          # noqa: BLE001
            self.destination_problem = self._mount_error_text(exc)
            return False, self.destination_problem
        self.destination_problem = None
        self._mount_manager = manager
        return True, None

    @staticmethod
    def _in_mountinfo(path):
        """True when the kernel lists this exact path as a mount point.

        Field 5 of each row is the mount point. Read rather than
        stat'ed on purpose: a wedged FUSE mount blocks anything that
        touches it, and a wedged mount is the main reason to ask.
        """
        try:
            rows = pathlib.Path('/proc/self/mountinfo').read_text(
                'utf-8').splitlines()
        except OSError:
            return None
        for row in reversed(rows):
            parts = row.split()
            if len(parts) > 4 and parts[4] == str(path):
                return True
        return False

    @classmethod
    def _still_mounted(cls, path):
        """True when the path is a live mount point, False when unsure.

        This used to ask the engine::

            tools.is_mounted(Path(path))

        and that function exists **only on the 2.0 engine**. On 1.5.5
        and 1.7.0 the call raised ``AttributeError``, the bare except
        answered False, and every caller read that as "nothing is
        mounted": the unmount fallbacks found no layers to clear and an
        encrypted store was left mounted with its cleartext view
        readable, while the logs said the destination had been released
        (#288). Measured, not reasoned about - ``mount(8)`` listed the
        gocryptfs mount in the same breath as this returned False.

        There is no equivalent function to call on those engines. They
        ask ``os.path.ismount`` inline, so the question is answered here
        for every engine instead of being delegated to one of them.

        ``is_mount()`` alone is a false positive on btrfs subvolumes
        (upstream #2487), hence the agreement with the kernel's own
        list.
        """
        try:
            candidate = pathlib.Path(path)
        except TypeError:
            return False
        listed = cls._in_mountinfo(candidate)
        if listed is None:
            # Without the kernel's list there is only the stat, which is
            # what the older engines use anyway.
            try:
                return bool(candidate.is_mount())
            except OSError:
                # "Transport endpoint is not connected": the daemon is
                # gone but the mount is still in the way, which is
                # precisely something to unmount.
                return True
            except Exception:             # noqa: BLE001
                return False
        if listed:
            return True
        # The resolved name is what the kernel records, so a symlinked
        # path needs a second look before being called unmounted.
        try:
            resolved = candidate.resolve()
        except OSError:
            return True
        except Exception:                 # noqa: BLE001
            return False
        if resolved != candidate:
            return bool(cls._in_mountinfo(resolved))
        return False

    @classmethod
    def _fusermount(cls, path, lazy=False):
        """Unmount with fusermount, bounded in time. True when it worked.

        ``fusermount3 -u`` blocks for as long as the FUSE daemon takes to
        answer, which on a wedged mount (sshfs with the server gone,
        gocryptfs over a yanked disk) is forever, so it gets a timeout and
        then a lazy detach.
        """
        binary = shutil.which('fusermount3') or shutil.which('fusermount')
        if binary is None:
            return False
        args = [binary, '-uz' if lazy else '-u', str(path)]
        try:
            result = subprocess.run(
                args, capture_output=True, text=True, check=False,
                timeout=UNMOUNT_TIMEOUT)
        except (subprocess.TimeoutExpired, OSError) as exc:
            logger.warning(f'Could not unmount {path} with {binary}: {exc}')
            return False
        if result.returncode != 0:
            logger.warning(
                f'{binary} returned {result.returncode} for {path}: '
                f'{(result.stderr or "").strip()}')
            return False
        logger.debug(f'Unmounted with fallback binary: {binary}')
        return True

    @staticmethod
    def manager_layers(manager):
        """Every mount a manager owns, outermost first.

        ``ssh_gocryptfs`` is the only mode with two: Gocryptfs on top of an
        sshfs mount (``mount/__init__.py``). ``manager.path`` is just the
        decrypted view, so checking only that one left the sshfs layer
        mounted after every setup, measured against a throwaway server:
        the core unmounts Gocryptfs and then calls fusermount on the sshfs
        directory before the Gocryptfs process has let go of it, gets
        "Device or resource busy", and ignores the return code.
        """
        layers = []
        for owner in (manager, getattr(manager, 'backend', None)):
            path = getattr(owner, 'path', None)
            # A mount layer is an absolute path or it is not a layer
            # (#276). ``is not None`` let '' through, and everything
            # downstream turns it into a path: Path('') is already
            # PosixPath('.'), the current directory, which is on a mount
            # point on every machine there is. So a manager that had not
            # been given a path yet read as a live mount of the
            # destination and the encrypted setup refused with "the
            # destination is still mounted at .", blaming a disk that was
            # never involved.
            #
            # Absolute rather than non-empty, because filtering '' leaves
            # Path('') standing: it is not empty, it is '.'. Every real
            # layer is /mnt/..., /run/... or similar, so the question that
            # separates nowhere from somewhere is not emptiness.
            from pathlib import Path as _Path
            if path is None or not str(path).strip():
                continue
            if not _Path(str(path)).is_absolute():
                continue
            if str(path) not in [str(p) for p in layers]:
                layers.append(path)
        return layers

    def take_unmount_error(self):
        """The reason a destination was left mounted, once.

        ``last_unmount_error`` was written in three places and read
        nowhere outside the tests, so a destination that stayed mounted
        was recorded and then kept to itself. For the user that is an
        encrypted folder still mounted with nothing on screen saying so,
        and on a removable disk an eject that will not go through.

        Handed out once and cleared, because the screens that show it
        are reached more than once and the same mount must not be
        announced again after it has been dealt with (#213).
        """
        error = self.last_unmount_error
        self.last_unmount_error = None
        return error

    def unmount_after_setup(self, manager):
        """Let go of a setup's destination, and say so if it will not.

        Never raises: the setup is already done either way, and its own
        result is the answer the caller is waiting for. A destination
        that stayed mounted does not undo an encryption that worked.

        What it must not do is keep quiet. This was a bare
        ``logger.debug`` in both setups, so a destination left mounted
        was invisible to everything but the log. It is now recorded in
        ``last_unmount_error``, the same place ``_release_mount_locked()``
        writes it (#204).
        """
        try:
            self.unmount_manager(manager)
        except Exception as exc:           # noqa: BLE001
            self.last_unmount_error = str(exc)
            logger.warning(f'Could not unmount setup destination: {exc}')
            return False
        return True

    @staticmethod
    def _mountpoint_held_by_others(manager):
        """Whether another live process holds this mount point.

        The core keeps one lock file per PID next to the mount point and
        skips the unmount while a foreign one is alive
        (``mount/__init__.py`` ``_mountpoint_locks_active``), which is how
        a running backup says "not yet". It has to be asked *before*
        ``umount()``: that call releases our own lock in its ``finally``
        and leaves ``_lock_mountpoint`` at None, after which the core's
        own check answers False no matter who else is in there.
        """
        check = getattr(manager, '_mountpoint_locks_active', None)
        if check is None:
            return False
        try:
            return bool(check())
        except Exception as exc:           # noqa: BLE001
            # A core that changed this is not a reason to refuse to
            # unmount: fall back to the old behaviour.
            logger.debug(f'Could not read the mountpoint locks: {exc}')
            return False

    @classmethod
    def unmount_manager(cls, manager):
        """Unmount a core manager, including the FUSE3-only Arch layout."""
        layers = cls.manager_layers(manager)
        held = cls._mountpoint_held_by_others(manager)
        try:
            manager.umount()
        except Exception:                  # noqa: BLE001
            stuck = [layer for layer in layers if cls._still_mounted(layer)]
            if stuck and held:
                logger.info(
                    f'Left {stuck[0]} mounted: another process is using it')
                return
            # Nothing is mounted, so the failure was not about a mount that
            # refused to go: it is the caller's to see.
            if not stuck or not cls._clear_layers(stuck):
                raise
            return
        # SSHBackend.umount() ignores the return code of its helper, so a
        # failed unmount never surfaces as an exception: check the mount
        # points instead of trusting the call.
        stuck = [layer for layer in layers if cls._still_mounted(layer)]
        if stuck and held:
            # The core skipped the unmount on purpose and said so only to
            # the log, so what is left behind looks exactly like a mount
            # that refused to go. Forcing fusermount here pulled the mount
            # out from under whoever held it: measured, see #204.
            logger.info(
                f'Left {stuck[0]} mounted: another process is using it')
            return
        if stuck and not cls._clear_layers(stuck):
            raise RuntimeError(
                _('El destino sigue montado en {path}').format(
                    path=stuck[0]))

    @classmethod
    def _clear_layers(cls, layers):
        """Unmount what is still mounted, outermost first. True when clean."""
        remaining = []
        for layer in layers:
            if not cls._still_mounted(layer):
                continue
            if cls._fusermount(layer) or cls._fusermount(layer, lazy=True):
                continue
            remaining.append(layer)
        return not remaining

    def release_mount(self, timeout=None):
        """Drop the persistent mount. True when it is really gone.

        The unmount runs in a helper thread because the core's own umount
        has no timeout either, and this is called from the GTK thread while
        the window is closing. The manager is kept when the unmount failed:
        claiming there is no mount while the decrypted view of the backups
        is still readable is worse than reporting the failure.
        """
        with self._mount_lock:
            return self._release_mount_locked(timeout)

    def _release_mount_locked(self, timeout):
        manager = self._mount_manager
        if manager is None:
            return True
        if timeout is None:
            timeout = RELEASE_TIMEOUT
        outcome = []

        def work():
            try:
                self.unmount_manager(manager)
                outcome.append(None)
            except BaseException as exc:  # noqa: BLE001
                outcome.append(exc)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(timeout)
        if thread.is_alive():
            self.last_unmount_error = _(
                'El destino no respondió al desmontarlo y sigue montado.')
            logger.warning(f'Timed out unmounting {manager.path}')
            return False
        error = outcome[0] if outcome else None
        if error is not None:
            self.last_unmount_error = str(error)
            logger.warning(f'Could not unmount the destination: {error}')
            return False
        self.last_unmount_error = None
        self._mount_manager = None
        return True

    def release_engine_mount(self):
        """Unmount what the engine left behind, without the engine's help.

        Written because the previous version of this asked the engine for
        its manager::

            manager = getattr(sn, 'mount_manager', None)

        ``Snapshots.mount_manager`` exists only on the 2.0 engine, so on
        every engine a distribution ships that answered None and nothing
        was unmounted - while looking like a careful guard. The store
        stayed mounted and its cleartext view stayed readable after the
        app believed it had let go of the destination (#288).

        A manager is built here instead. The mountpoint is derived from
        the destination, not from the state of a mount, so this works
        precisely when the mount state is the thing that is broken, which
        is the only reason to be here at all.

        Returns True when there is nothing left mounted.
        """
        if self.cfg is None:
            return True
        manager = create_mount_manager(self.cfg, self.profile_mode())
        if manager is None:
            return True
        try:
            self.unmount_manager(manager)
        except Exception as exc:              # noqa: BLE001
            logger.debug(f'Could not let go of the destination: {exc}')
        self._mount_manager = None
        self._snapshots = None
        stuck = [layer for layer in self.manager_layers(manager)
                 if self._still_mounted(layer)]
        if stuck:
            logger.warning(f'The destination is still mounted at {stuck[0]}')
            return False
        return True

    @contextlib.contextmanager
    def mounted(self):
        """Yield the path where the destination is mounted, or None.

        When the app holds a persistent mount, reuse it instead of
        mounting and unmounting around every call.
        """
        # Read the manager once, under the lock: a preparation running in
        # another worker swaps this attribute while readers walk the tree.
        with self._mount_lock:
            held = self._mount_manager
        if held is not None:
            yield held.path
            return
        manager = create_mount_manager(self.cfg, self.profile_mode())
        if manager is None:
            yield None
            return
        # Somebody else's mount is not ours to take down. The engine
        # itself holds one during a backup, and tearing it out from under
        # the backup is both rude and, on an engine whose unmount cannot
        # run, impossible (#288).
        already = self._still_mounted(manager.path)
        if already:
            yield manager.path
            return
        with self._mount_lock:
            self.ensure_mount_root()
            manager.mount()
        try:
            yield manager.path
        finally:
            # A failure here must not destroy a reading that already
            # succeeded. The engine unmounts by calling a binary that
            # does not exist on FUSE3-only systems, so the exception
            # arrived from the cleanup and took the snapshot list with
            # it: the app reported "no snapshots" with the backup on
            # disk. The problem is recorded where the app can show it
            # rather than thrown over a result (#288).
            try:
                self.unmount_manager(manager)
            except Exception as exc:          # noqa: BLE001
                self.last_unmount_error = str(exc)
                logger.warning(
                    f'Read the destination but could not unmount it: {exc}')

    # -- snapshots ------------------------------------------------------
    def list_snapshots_strict(self):
        """Like list_snapshots(), but an unreadable destination raises.

        list_snapshots() answers [] for every failure, so "the disk is not
        plugged in" looks exactly like "this profile has no snapshots". Any
        guard that protects existing data has to tell them apart.
        """
        if not self.cfg:
            raise RuntimeError(self.error or _('Núcleo no disponible'))
        kwargs = {'includeNewSnapshot': False, 'reverse': True}
        # Asked of the signature, not of whether a path turned up. The
        # parameter exists only on the newer engine, where it is required;
        # on the engines the distributions ship, passing it raises
        # TypeError. That used to be unreachable, because without a mount
        # manager there was never a path to pass, so the detector below
        # sat unused until encrypted local profiles started mounting on
        # those engines (#275).
        wants_path = _list_snapshots_needs_mount_path()
        with self.mounted() as mounted_path:
            if wants_path and mounted_path is not None:
                kwargs['mounted_path'] = mounted_path
            unreadable = self._unreadable_destination(
                mounted_path or self.destination_path())
            if unreadable is not None:
                raise OSError(
                    _('No se puede abrir la carpeta de destino: {error}')
                    .format(error=unreadable.strerror or unreadable))
            listed = list(snapshots.listSnapshots(self.cfg, **kwargs))
        # We just read the destination, so whatever was wrong with it is
        # not wrong now. Without this the warning sticks: the first
        # measurement of the fix showed the snapshots coming back and the
        # window still saying «No se puede leer el destino», which is the
        # same lie pointing the other way.
        self.destination_problem = None
        return listed

    @staticmethod
    def _unreadable_destination(path):
        """The error from opening ``path``, or None if it opened.

        Asked by opening it, not by asking os.access(), which answers
        from the permission bits and gets ACLs and root wrong.

        A path that does not exist is deliberately *not* reported here:
        that is a new profile whose destination has yet to be created,
        and the mount validation above already refuses the cases where
        a missing directory is the actual fault (#358).
        """
        if not path:
            return None
        try:
            with os.scandir(path) as listing:
                next(iter(listing), None)
        except FileNotFoundError:
            return None
        except OSError as exc:
            return exc
        return None

    def list_snapshots(self):
        """List of SID objects, newest first. Empty list on error.

        The empty list is also recorded as a destination problem when
        nothing else has explained it, because the window cannot tell
        the two apart and used to show "Sin copias todavía - crea la
        primera copia" over a disk with snapshots on it (#358).
        """
        if not self.cfg:
            return []
        try:
            return self.list_snapshots_strict()
        except Exception as exc:          # noqa: BLE001
            logger.debug(f'listSnapshots failed: {exc}')
            if not self.destination_problem:
                # Only when the mount layer has not already said
                # something more specific: that text is better.
                self.destination_problem = self._mount_error_text(exc)
            return []

    def snapshot_label(self, sid):
        """Human-readable 'lun 2 nov, 09:00' style label."""
        try:
            import datetime
            d = sid.date
            if isinstance(d, str):
                d = datetime.datetime.strptime(d[:15], '%Y%m%d-%H%M%S')
            return d
        except Exception:                 # noqa: BLE001
            return None

    def snapshot_name(self, sid):
        """The name given to a snapshot, or ''.

        A named snapshot is the only thing the engine honours as "do not
        remove this one" (dontRemoveNamedSnapshots), which retention.py
        already reads.
        """
        try:
            with self.mounted():
                return str(getattr(sid, 'name', '') or '')
        except Exception:                 # noqa: BLE001
            return ''

    def set_snapshot_name(self, sid, name):
        """Name a snapshot, raising when the name did not stick.

        The core's SID.name setter swallows every failure into a
        logger.debug and returns nothing, so a read-only destination or a
        snapshot the engine could not make writable looked like success.
        """
        name = (name or '').strip()
        with self.mounted():
            try:
                sid.name = name
            except Exception as exc:      # noqa: BLE001
                raise RuntimeError(
                    _('No se pudo guardar el nombre: {error}').format(
                        error=exc)) from exc
            written = str(getattr(sid, 'name', '') or '')
        if written != name:
            raise RuntimeError(
                _('El motor no guardó el nombre. Suele ser un destino de '
                  'solo lectura o sin permisos de escritura.'))
        return True

    def delete_snapshot(self, sid):
        """Remove a snapshot, raising when the engine did not remove it.

        ``Snapshots.remove()`` returns ``False`` when its rsync fails (and
        only logs the return code), and a bare ``None`` for a RootSnapshot
        or a sid that is not there. Every caller read "no exception" as
        success, so a refused delete was announced as done: the window said
        "point in time removed" and the discarded partial snapshot stayed in
        the destination.
        """
        sn = snapshots.Snapshots(self.cfg)
        with self.mounted():
            removed = sn.remove(sid)
            if removed:
                return True
            # None means it refused before trying. Already gone is the one
            # harmless case: the caller wanted it absent and it is.
            try:
                still_there = bool(sid.exists())
            except Exception:                 # noqa: BLE001
                still_there = True
            if removed is None and not still_there:
                return True
            raise RuntimeError(
                _('El motor no pudo eliminar la instantánea. Revisa el '
                  'registro: suele ser falta de permisos en el destino o '
                  'un destino de solo lectura.'))

    # -- long operations (call from worker thread) ----------------------
    def local_destination_root(self):
        """The folder the user picked, not the tree the engine builds in it.

        ``snapshotsFullPath`` answers with ``<root>/backintime/<host>/
        <user>/<profile>``, which is the thing that has to be created, so
        it cannot also be the thing it is created inside.
        """
        for name in ('snapshotsPath', 'get_snapshots_path'):
            getter = getattr(self.cfg, name, None)
            if getter is None:
                continue
            try:
                value = getter(self.current_profile()) \
                    if name == 'get_snapshots_path' else getter()
            except Exception:                 # noqa: BLE001
                continue
            if value:
                return str(value)
        return None

    def prepare_destination_tree(self, path, mode=None):
        """Create what the engine refuses to back up without (#268).

        ``Config.set_snapshots_path()`` is a bare setter on every engine:
        it records the path and creates nothing. ``canBackup()`` then
        demands that ``<path>/backintime/<host>/<user>/<profile>`` exists
        and fails with "Can't find backup directory." when it does not.
        On 1.x nothing in ``common/`` builds it - the Qt frontend does,
        and the Qt frontend is not what runs here. The 2.0 engine builds
        it during the backup, which is why this was invisible on the one
        engine I run.

        Arguments go positionally and the error sink answers to both
        protocols on purpose: the engine names that last parameter
        ``error_handler`` on 1.x and calls it, and ``error_event`` on 2.0
        and calls ``.notify()`` on it (#270). Passing it by keyword, as
        this module used to, is a ``TypeError`` on two engines out of
        three.

        The engine checks ``path.is_dir()`` before creating anything,
        which is the behaviour this needs: an unplugged external disk
        must not get a backup tree written onto the root filesystem where
        its mount point should be.

        Returns ``(ok, error_message)``.
        """
        sink = _ErrorSink()
        copy_links = self.copy_links_setting()
        if copy_links is None:
            # Read before the engine call and not inside its `try`, which
            # used to cover two different failures: the destination could
            # not be prepared, and the arguments to ask for it could not
            # be assembled. `Konfig.to_bool` is a dictionary lookup, so an
            # unreadable value raises KeyError and `str()` of it is the
            # repr of the key - the backup refused to run and the reason
            # the user was given was «'x'» (#430).
            return False, _('No se pudo leer la opción «Copiar enlaces '
                            'simbólicos como archivos»: corrígela en '
                            'Preferencias antes de copiar')
        try:
            ok = tools.validate_and_prepare_snapshots_path(
                path,
                self.cfg.hostUserProfile(),
                mode or self.profile_mode(),
                copy_links,
                sink,
            )
        except Exception as exc:              # noqa: BLE001
            logger.debug(f'Could not prepare the destination: {exc}')
            return False, str(exc)
        if ok:
            return True, None
        return False, sink.last() or _('Destino no válido')

    def take_snapshot(self):
        """Run a backup. Returns error string or None.

        What the engine cannot do after its disk goes away is done here
        (#587): name the disk instead of a raw error, let go of the mount
        over it, and drop the engine's lock.
        """
        before = self._destination_device()
        try:
            problem = self._take_snapshot()
        finally:
            self._drop_own_backup_lock()
        if problem and before is not None \
                and self._destination_device() != before:
            if 'local' != self.profile_mode():
                self.release_engine_mount()
            self._snapshots = None
            return _('El disco de destino se desconectó a mitad de la copia. '
                     'Revisa el cable y el puerto, conéctalo e inténtalo '
                     'otra vez.')
        return problem

    def _destination_device(self):
        """Which disk a local destination is on. None when it is not there.

        The device and not only whether the folder exists: with a fixed
        mount point the empty folder stays behind when the disk goes.
        """
        mode = self.profile_mode()
        if mode not in ('local', 'local_gocryptfs'):
            return None
        try:
            path = (self.destination_path() if mode == 'local'
                    else self.gocryptfs_path())
            if not path:
                return None
            # A disk that dropped off can still answer stat() from the cache.
            os.listdir(path)
            return os.stat(path).st_dev
        except OSError:
            return None

    def _drop_own_backup_lock(self):
        """Remove the engine's backup lock when this process left it.

        The engine only removes it on its way out. When it raises, the lock
        stays with our PID in it, and since we are alive every later backup
        was refused as already running until the app was restarted. Another
        process's lock is never touched.
        """
        try:
            lock = self.cfg.takeSnapshotInstanceFile()
            with open(lock, encoding='utf-8') as content:
                if content.readline().strip() == str(os.getpid()):
                    os.remove(lock)
        except FileNotFoundError:
            pass
        except Exception as exc:              # noqa: BLE001
            logger.debug(f'Could not drop the backup lock: {exc}')

    def _take_snapshot(self):
        """The backup itself. Returns error string or None.

        ``Snapshots.backup()`` owns its mount lifecycle. Keeping an outer
        persistent mount double-mounts encrypted destinations. The core also
        calls the legacy ``fusermount`` binary, absent on FUSE3-only systems.
        """
        before = [sid.path() for sid in self.list_snapshots()]
        if self.profile_mode() == 'local':
            # Here rather than when the destination is chosen, because a
            # profile saved before this existed would still fail on every
            # backup, and because this is the one place every copy goes
            # through. Idempotent: the engine uses exist_ok.
            root = self.local_destination_root()
            if root:
                ready, problem = self.prepare_destination_tree(root)
                if not ready:
                    return problem
        else:
            if 'ssh' in str(self.profile_mode()):
                # Before the mount and before the engine, for the same
                # reason the local branch above is here: this is the one
                # place every copy goes through. Measured on a profile
                # whose server field was empty - the engine reports failure
                # and writes no message at all (takeSnapshotMessage() is
                # None), so «La copia falló» had nothing to put in
                # {detail}, while check_ssh_destination() already held the
                # sentence and nobody asked it (#490).
                try:
                    problem = ssh_settings_problem(
                        self.cfg.sshHost(), self.cfg.sshSnapshotsPath())
                except Exception:          # noqa: BLE001
                    # An unreadable setting is a different problem (#422)
                    # and not a reason to refuse the copy: the engine reads
                    # the file itself and may well manage.
                    problem = None
                if problem:
                    return problem
            self.release_mount()
        sn = snapshots.Snapshots(self.cfg)
        try:
            ret_error = sn.backup(force=True)
            msg = sn.takeSnapshotMessage()
        except FileNotFoundError as exc:
            if 'fusermount' not in str(exc):
                self._snapshots = None
                return self._mount_error_text(exc)
            # Read the result first, while the engine's mount is still
            # alive, then let go of the destination. The other order was
            # measured and gets both halves wrong: the listing is taken
            # through a mount that is in the middle of being torn down, so
            # a backup that had just been written came back as a failure
            # with the snapshot sitting on disk (#288).
            self._snapshots = None
            after = [sid.path() for sid in self.list_snapshots()]
            created = bool(after) and (not before or after[0] != before[0])
            self.release_engine_mount()
            if created:
                return None
            return self._mount_error_text(exc)
        except Exception as exc:          # noqa: BLE001
            self._snapshots = None
            return self._mount_error_text(exc)
        finally:
            # The core owns the mount during a backup and unmounts at the
            # end, so the persistent mount has to be restored or every
            # snapshot path the window holds points at a dead mountpoint.
            if self.profile_mode() != 'local':
                ok, error = self.ensure_mounted()
                if not ok:
                    logger.debug(f'Could not remount after the copy: {error}')
        if not ret_error:
            return None
        reason = self.engine_message(msg)
        after = [sid.path() for sid in self.list_snapshots()]
        created = bool(after) and (not before or after[0] != before[0])
        if created:
            # rsync can finish fine and the core still fail afterwards
            # (retention, free space). Saying "the snapshot failed" there is
            # wrong: the copy exists.
            detail = ': ' + reason if reason else ''
            return _('La copia se creó, pero el motor falló al terminar'
                     '{detail}').format(detail=detail)
        if not reason and self._nothing_to_copy():
            # The engine refuses an empty list with «Not configured» in its
            # log and no message at all, so the user read «La copia falló»
            # with no reason (#535). Asked last, so that anything the engine
            # did say wins. The sentence is the front page's (#533).
            return _('Añade al menos una carpeta o un archivo en '
                     'Preferencias: hasta entonces no se harán copias '
                     'nuevas.')
        return _('La copia falló{detail}').format(
            detail=': ' + reason if reason else '')

    def _nothing_to_copy(self):
        """True only for a list that was read and is empty (#417)."""
        try:
            return not self.cfg.include()
        except Exception:                  # noqa: BLE001
            return False

    @staticmethod
    def engine_message(msg):
        """The useful part of ``takeSnapshotMessage()``, without filler.

        The core returns tuples and lists whose last element is often an
        informative "please be patient, finishing" line, which used to reach
        the window as the error text.
        """
        if (isinstance(msg, tuple) and len(msg) == 2
                and isinstance(msg[0], int)):
            # (type, text), where the type is 0 for information and 1 for an
            # error. Zero used to vanish below for being falsy, so only the
            # errors read «La copia falló: 1 No queda sitio» (#537).
            msg = msg[1]

        def flatten(value):
            if isinstance(value, (list, tuple)):
                for item in value:
                    yield from flatten(item)
            elif value:
                yield str(value)

        text = ' '.join(part.strip() for part in flatten(msg)).strip()
        while text.startswith('[]'):
            text = text[2:].strip()
        lowered = text.lower()
        if not text or lowered.startswith(('por favor', 'finalizando')):
            return ''
        return text

    @staticmethod
    def descendant_pids(root=None):
        """PIDs below ``root`` (default: this process), deepest last."""
        root = root or os.getpid()
        children = {}
        for entry in os.listdir('/proc'):
            if not entry.isdigit():
                continue
            try:
                with open(f'/proc/{entry}/stat', encoding='utf-8') as fh:
                    fields = fh.read().rsplit(')', 1)[1].split()
                ppid = int(fields[1])
            except (OSError, IndexError, ValueError):
                continue
            children.setdefault(ppid, []).append(int(entry))
        out, stack = [], [root]
        while stack:
            parent = stack.pop()
            for child in children.get(parent, []):
                out.append(child)
                stack.append(child)
        return out

    @staticmethod
    def _argv0(pid):
        try:
            with open(f'/proc/{pid}/cmdline', 'rb') as fh:
                argv0 = fh.read().split(b'\0', 1)[0].decode(errors='replace')
        except OSError:
            return ''
        return os.path.basename(argv0)

    def stop_snapshot(self, sig=None):
        """Kill the rsync (and its ssh helper) spawned by a backup.

        The core reacts to a non-zero rsync exit by removing the incomplete
        snapshot, so this is a clean cancel. Only rsync/ssh are signalled:
        killing every descendant would also kill the gocryptfs mount and the
        password cache, leaving the profile unusable. Returns the PIDs.
        """
        import signal
        sig = sig or signal.SIGTERM
        signalled = []
        for pid in self.descendant_pids():
            if self._argv0(pid) not in ('rsync', 'ssh'):
                continue
            try:
                os.kill(pid, sig)
                signalled.append(pid)
            except (ProcessLookupError, PermissionError):
                continue
        return signalled

    def take_snapshot_message(self):
        try:
            return self._snapshots_obj().takeSnapshotMessage()
        except Exception:                 # noqa: BLE001
            return None

    def restore(self, sid, paths, restore_to='', delete=False,
                backup=True, only_new=False, callback=None):
        """Restore ``paths`` from ``sid``, reporting progress if asked to.

        ``callback`` is the core's own progress channel and was never
        passed, so a restore said nothing at all while it ran. The core
        calls it from two places with different arities: ``restoreCallback``
        with one argument and ``tools.Execute`` with ``(line, user_data)``,
        so whatever is handed in has to take the second one as optional.

        Returns ``(missing, checked)``: the paths that are not at their
        destination once the engine says it has finished, and how many of
        them could be checked at all. The core does not report failure -
        it calls ``tools.Execute.run()``, which *returns* rsync's exit
        code, as a bare statement and drops it - so a restore that wrote
        nothing raised nothing, and the window said «Restaurado» over a
        file that never came back (#361). Measured: rsync answers 23 and
        prints the reason, and none of it reaches here.

        Asked of the destination rather than of the engine's log, because
        the log format is not ours and the question is simple enough to
        ask directly.
        """
        sn = snapshots.Snapshots(self.cfg)
        # Kept here rather than in the window, which is where these lines
        # were being shown and dropped: the engine writes restores to
        # logger.info(), never to the snapshot log, so without this the
        # «Ver registro» offered after a failed restore opened the log of
        # the last backup and said nothing about it (#448).
        self._restore_log = collections.deque(maxlen=self.RESTORE_LOG_LINES)

        def record(message, user_data=None):
            text = str(message or '').rstrip()
            if text:
                self._restore_log.append(text)
            if callback is None:
                return None
            # The core calls the callback from two places with different
            # arities, so pass on only what was given.
            return (callback(message) if user_data is None
                    else callback(message, user_data))

        with self.mounted():
            sn.restore(sid, paths, callback=record, restore_to=restore_to,
                       delete=delete, backup=backup, only_new=only_new)
            return self._restore_misses(sid, paths, restore_to)

    #: How many lines of a restore are kept for the viewer.
    #:
    #: rsync writes about one line per file, so a restore of a home
    #: directory is as long as a backup of one. The last ones are the ones
    #: kept because that is where rsync writes its verdict - measured, the
    #: «rsync error: ... (code 23)» line arrives six lines from the end -
    #: and 5 000 of them is about half a megabyte in the worst case, held
    #: only while the application runs.
    RESTORE_LOG_LINES = 5000

    def restore_log(self):
        """The lines of the last restore of this session, oldest first.

        Empty before any restore has run, which is not an error: it means
        there is nothing to tell about, and the caller must not offer a log
        that would open blank.
        """
        return list(getattr(self, '_restore_log', ()) or ())

    @staticmethod
    def _restore_misses(sid, paths, restore_to=''):
        """Which of ``paths`` are not at their destination, and how many
        of them were checkable.

        Compared against the snapshot, not merely tested for existence:
        the case that produced #361 is a file whose original location now
        holds a *directory* of the same name, which does exist, is not
        the file, and which rsync refuses to replace.

        A path that is not in the snapshot is skipped rather than
        reported, since nothing was promised about it.

        With ``restore_to`` the layout belongs to the engine, so both
        conventions are accepted. Measured on 2.0.0-rc2: the file lands
        directly in the given root, with the folders above it dropped.
        Asking "did anything by this name arrive" instead of testing one
        computed path keeps this from inventing failures on an engine
        that lays the tree out the other way.

        It does not detect a partially written file, and does not claim
        to. Saying something true about the detectable case is worth more
        than a guarantee that cannot be kept, which is where #354 landed
        as well.
        """
        wanted = ([paths] if isinstance(paths, str)
                  else [p for p in (paths or ()) if p])
        try:
            backup_root = sid.pathBackup()
        except Exception:                 # noqa: BLE001
            return [], 0
        missing = []
        checked = 0
        for path in wanted:
            text = str(path)
            inside = os.path.join(backup_root, text.lstrip('/'))
            if os.path.islink(inside):
                # A link comes back as a link, and what it points to may
                # well not be there: restored alone to another folder, its
                # target was not restored with it (#588).
                arrived = os.path.islink
            elif os.path.isdir(inside):
                arrived = os.path.isdir
            elif os.path.exists(inside):
                arrived = os.path.isfile
            else:
                continue
            checked += 1
            if restore_to:
                candidates = [
                    os.path.join(restore_to,
                                 os.path.basename(text.rstrip('/'))),
                    os.path.join(restore_to, text.lstrip('/')),
                ]
            else:
                candidates = [text]
            if not any(arrived(candidate) for candidate in candidates):
                missing.append(text)
        return missing, checked

    def rsync_progress(self):
        """What rsync reports while it runs: percent, speed and eta.

        Not restore_progress(): every rsync the core starts writes the same
        file, so the backup reads it through here too. One profile runs one
        rsync at a time, which is what makes a single shared file work.

        ``rsyncPrefix()`` adds ``--info=progress2`` when rsync supports it
        and ``filterRsyncProgress()`` parses those lines into
        ``worker<N>.progress``. That file is the only place a percentage
        exists; ``takeSnapshotMessage()`` carries a stage, never a number.

        Returns None when there is nothing to show yet, which includes the
        1.6.x core: it stores the same information in another format, and a
        wrong number is worse than a spinner with no number.
        """
        if self.cfg is None:
            return None
        try:
            path = self.cfg.takeSnapshotProgressFile()
            with open(path, encoding='utf-8') as fh:
                raw = fh.read()
        except Exception:                 # noqa: BLE001
            return None
        if not raw.strip():
            # The core truncates it rather than removing it: see #2260 of
            # Back In Time, which is why its own load() checks for empty.
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        percent = data.get('percent')
        if not isinstance(percent, int) or not 0 <= percent <= 100:
            return None
        return {'percent': percent,
                'speed': str(data.get('speed') or ''),
                'eta': str(data.get('eta') or ''),
                'sent': str(data.get('sent') or '')}

    def clear_rsync_progress(self):
        """Empty the progress file before an operation starts.

        Otherwise the first poll shows the percentage left over from the
        previous rsync, which looks like an operation that began at 87%.
        The file is shared, so a backup can inherit a restore's leftovers
        and the other way round.
        """
        if self.cfg is None:
            return False
        try:
            with open(self.cfg.takeSnapshotProgressFile(), 'w',
                      encoding='utf-8') as fh:
                fh.write('')
        except Exception:                 # noqa: BLE001
            return False
        return True

    def stop_restore(self, sig=None):
        """Stop the rsync of a restore. Not as clean as stopping a backup.

        Same mechanism as stop_snapshot(), and deliberately a different
        name: a stopped backup is tidied up by the core, which removes the
        incomplete snapshot, while a stopped restore leaves whatever rsync
        had already written in place, including the ``.backup.YYYYMMDD``
        copies it made of the files it had reached. Callers have to say so.
        """
        return self.stop_snapshot(sig)

    def snapshot_log(self):
        """Yield log lines for the current profile.

        The log lives under the local data directory, so it needs no mount.
        Wrapping it in ``mounted()`` left it empty exactly when it mattered:
        the copy failed because the destination was unreachable.
        """
        try:
            log = snapshotlog.SnapshotLog(self.cfg)
            yield from log.get()
        except Exception as exc:          # noqa: BLE001
            logger.debug(f'Could not read the snapshot log: {exc}')
            return

    def snapshot_log_problem(self):
        """Why the log cannot be shown, as ``(kind, detail)``, or ``None``.

        ``snapshot_log()`` cannot answer this, and neither can the engine:
        ``SnapshotLog.get()`` catches its own failure and *yields the
        message as log content* (2.0.0-rc2, ``snapshotlog.py:227``), so a
        read that failed arrives as ordinary lines with no error attached.
        Those lines do not start with ``[E]``, so the viewer's level filter
        files them as Info and the "Errores" chip drops them - an
        unreadable log then looks exactly like a log with no errors in it,
        which is the one thing it must not look like (#404).

        The file is cheap to ask about directly, so this asks. ``missing``
        is not a failure at all: it is what every profile looks like before
        its first backup, and it was being reported as ``[Errno 2]``.
        """
        try:
            path = self.cfg.takeSnapshotLogFile(self.cfg.currentProfile())
        except Exception as exc:          # noqa: BLE001
            return ('unreadable', str(exc))
        if not path:
            return ('unreadable', _('el motor no dice dónde está'))
        if not os.path.exists(path):
            return ('missing', None)
        try:
            with open(path, 'rb') as handle:
                handle.read(1)
        except Exception as exc:          # noqa: BLE001
            return ('unreadable', str(exc))
        return None

    @staticmethod
    def _mount_error_text(exc):
        """The core writes user facing messages in MountError.gui_msg."""
        text = getattr(exc, 'gui_msg', None) or str(exc)
        return text.strip() or exc.__class__.__name__

    def free_space(self):
        """Free and total bytes of the destination, or (None, None).

        This used to import diskusage.get_free_space and never call it, so
        the only thing the import did was turn an ImportError (a core
        without that module) into a silent (None, None) through the
        except below, even though statvfs needs nothing from the core.
        """
        return room_at(self.destination_path())


def room_at(path):
    """Free and total bytes of the disk holding ``path``, or (None, None).

    Off the main thread, please: statvfs hangs on a dead sshfs mount.
    """
    try:
        if path and os.path.isdir(path):
            usage = os.statvfs(path)
            return (usage.f_bavail * usage.f_frsize,
                    usage.f_blocks * usage.f_frsize)
    except OSError as exc:
        # An unreachable mount point is the normal case here, not a bug.
        logger.debug(f'Could not read the free space: {exc}')
    return None, None


class Worker:
    """Run ``fn`` on a thread; call ``done(result, error)`` on the GTK loop."""

    def __init__(self, fn, done):
        from gi.repository import GLib

        def run():
            try:
                result, error = fn(), None
            except Exception as exc:      # noqa: BLE001
                result, error = None, exc
            GLib.idle_add(done, result, error)

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()


def cron_line_runs_profile(line, profile_id):
    """Whether a crontab line is the scheduled copy of ``profile_id``.

    The check used to be `'backintime' in crontab`, which is true as soon as
    *any* profile is scheduled. With two profiles, switching the second one
    to a schedule and failing to write the crontab (the core swallows that
    error) was reported as scheduled because the first profile's line was
    still there, and no copy of the second ever ran.

    The core writes the argument only for profiles other than the first
    (config.py:_cron_cmd), so for profile 1 the line is the one *without*
    it. Matching an argument that says `1` instead, as the obvious fix
    would, never matches anything.

    The spelling of that argument is not the same on every engine::

        1.5.5   cmd += '--profile-id %s ' % profile_id
        1.7.0   cmd += '--profile %s ' % profile_id
        2.0     cmd += '--profile %s ' % profile_id

    This used to look for `--profile` followed by `=` or a space, which
    `-id` is neither. Correct on the engine this is developed against and
    blind on the one Debian ships, where half the answers were wrong: a
    scheduled second profile reported as unscheduled, and an unscheduled
    first profile reported as scheduled the moment any other profile had
    a line, since a line whose profile argument cannot be read looks
    exactly like a line that names none (#302). Both spellings are
    accepted, rather than the one belonging to a detected version, for
    the reason #248 exists.
    """
    low = (line or '').strip().lower()
    if not low or low.startswith('#'):
        return False
    if 'backintime' not in low or 'backup' not in low:
        return False
    found = re.search(r'--profile(?:-id)?[=\s]+[\'"]?(\S+?)[\'"]?(?:\s|$)',
                      low)
    wanted = str(profile_id or '1')
    if wanted != '1':
        return found is not None and found.group(1) == wanted
    # The first profile is the line that names no profile at all.
    return found is None


def destination_inside_include(path, includes):
    """The include the destination sits inside, or ``None``.

    No destination chooser checked this, so the backups could be put inside
    the very tree being backed up. It does not recurse for ever, because the
    core passes ``--exclude`` for its own snapshot path, but every snapshot
    then lives inside the folder it protects: losing the disk loses both
    copies at once, and the first restore puts the store back inside itself.

    Compared on real paths so a symlinked home or a trailing slash does not
    hide the overlap. Includes of type 1 are files, which nothing can sit
    inside, so they are skipped.
    """
    if not path:
        return None
    try:
        target = os.path.realpath(path)
    except OSError:
        return None
    for entry in includes or ():
        if isinstance(entry, (tuple, list)):
            source = entry[0] if entry else None
            ftype = entry[1] if len(entry) > 1 else 0
        else:
            source, ftype = entry, 0
        if not source or ftype == 1:
            continue
        try:
            folder = os.path.realpath(source)
        except OSError:
            continue
        if target == folder or target.startswith(folder.rstrip('/') + os.sep):
            return source
    return None


def restore_overlaps_destination(restore_to, destination):
    """How a restore folder overlaps the snapshot store, or ``None``.

    ``'above'`` when the folder contains the destination, ``'same'`` when it
    is the destination, ``'inside'`` when it sits within it.

    ``'above'`` is the one that destroys everything: with «Eliminar archivos
    que no están en la instantánea» the restore becomes ``rsync --delete``
    over the store, which removes every snapshot including the one being
    restored from. Measured on a destination holding two of them: rsync
    exits 24 - files vanished while it was reading them, because it deleted
    its own source - and the folder is left empty.

    Compared on real paths, like ``destination_inside_include()``, so a
    symlinked home or a trailing slash does not hide the overlap. Both
    answers are needed by the caller: writing *into* the store does not wipe
    it, so it is worth different words.
    """
    if not restore_to or not destination:
        return None
    try:
        folder = os.path.realpath(restore_to).rstrip('/') or '/'
        store = os.path.realpath(destination).rstrip('/') or '/'
    except OSError:
        return None
    if folder == store:
        return 'same'
    if store.startswith(folder.rstrip('/') + os.sep if folder != '/' else '/'):
        return 'above'
    if folder.startswith(store + os.sep):
        return 'inside'
    return None


# What the kernel calls them, and what the label on the disk says.
FAT_FILESYSTEMS = {'vfat': 'FAT', 'msdos': 'FAT', 'exfat': 'exFAT',
                   'fuse.exfat': 'exFAT'}


def filesystem_type(path, mounts='/proc/self/mounts'):
    """The filesystem holding ``path``, or '' when it cannot be told.

    A folder that is not there yet is answered for the nearest one above it
    that is, because that is where it would be created.
    """
    where = os.path.realpath(str(path))
    while not os.path.exists(where) and os.path.dirname(where) != where:
        where = os.path.dirname(where)
    best, found = '', ''
    try:
        with open(mounts, encoding='utf-8', errors='surrogateescape') as table:
            for line in table:
                fields = line.split(' ')
                if len(fields) < 3:
                    continue
                # Blanks in a mount point are written as octal escapes.
                point = re.sub(r'\\([0-7]{3})',
                               lambda m: chr(int(m.group(1), 8)), fields[1])
                inside = where == point or where.startswith(
                    point.rstrip('/') + '/')
                # ">=": of two mounts on one point, the last is on top.
                if inside and len(point) >= len(best):
                    best, found = point, fields[2]
    except OSError as exc:
        logger.debug(f'Could not read the mount table: {exc}')
    return found


def destination_filesystem_problem(path):
    """``''``, or why the disk holding ``path`` cannot keep copies (#584).

    The engine refuses FAT because it has no hard links, but only when it
    looks at the destination itself. For an encrypted profile it looks at
    the gocryptfs mount, so the copy starts and every symbolic link fails.
    """
    name = FAT_FILESYSTEMS.get(filesystem_type(path))
    if not name:
        return ''
    return _('Este disco está formateado en {filesystem} y no sirve para '
             'las copias: Back In Time necesita un formato de Linux, como '
             'ext4. Elige otro disco. Formatear este borra todo lo que '
             'contiene.').format(filesystem=name)


def destination_write_problem(path):
    """``''`` when the destination can be written to, the reason when not.

    Only the encrypted path ran a write probe, so a read-only or absent
    destination was accepted in silence and surfaced as a failed backup
    hours later. The folder is not created here: a typo must be reported,
    not turned into a new empty directory.
    """
    if not path:
        return _('Elige una carpeta de destino')
    if not os.path.isabs(str(path)):
        # The engine documents this setting as an absolute path and stores it
        # verbatim, so a relative one is resolved by each process against its
        # own working directory: the window and a copy started by cron do not
        # share one. Measured: 'copias' and './copias' were accepted whenever
        # a folder of that name happened to sit under the current directory.
        # Same class as #276, on the destination rather than a mount point
        # (#476).
        #
        # The tilde is NOT expanded on the way in. This function only reports,
        # it cannot rewrite what the entry shows, so expanding here would let
        # '~/copias' pass the check and still be stored with the tilde in it,
        # which nothing downstream expands. Refusing it with the full-path
        # wording says what to type; the previous answer - «la carpeta de
        # destino no existe: ~/copias» - sends someone looking for a folder
        # they can see is there.
        #
        # Before isdir() for the same reason: a relative path that exists is
        # the dangerous one, and «does not exist» would be a lie about it.
        return _('Escribe la ruta completa, empezando por «/»')
    if not os.path.isdir(path):
        return _('La carpeta de destino no existe: {folder}').format(
            folder=path)
    problem = destination_filesystem_problem(path)
    if problem:
        return problem
    from .encryption import write_probe
    ok, message = write_probe(path)
    if ok:
        return ''
    return message or _('No se puede escribir en la carpeta de destino')


def with_include(entries, path, ftype=0):
    """``entries`` plus ``(path, ftype)``, and whether it was added.

    The four places that grew the include list just appended, so adding the
    same folder twice wrote it twice. The core then passes each entry to
    rsync as its own --include, which walks it twice, and the retention
    report counted it twice. Worse, _remove_include() filters by equality,
    so removing one copy removed every copy at once and the user could not
    tell what the list really held. The wizard already deduplicated; this is
    the same rule for everyone.
    """
    entries = [tuple(e) for e in entries or ()]
    item = (path, ftype)
    if item in entries:
        return entries, False
    return entries + [item], True


def expanded_pattern(pattern):
    """An exclude pattern with a leading ``~`` turned into a real path.

    The engine hands these to rsync as ``--exclude=<pattern>`` and rsync is
    not a shell, so nothing expands a tilde. The transfer root is ``/`` for
    a local profile, which is why an absolute pattern anchors and works,
    while ``~/Descargas`` anchors nowhere and matches nothing. Measured
    against a rebuild of the engine's own invocation: with the tilde the
    folder was copied, rsync exited 0 and nothing was ever said (#477).

    A *relative* pattern is left alone, unlike the destination (#476):
    ``*.tmp``, ``node_modules`` and ``privado`` are all meaningful rsync
    patterns that match at any depth.

    A bare ``~`` is left alone too. Expanding it would quietly exclude the
    whole home - everything the profile backs up - which is a far bigger
    thing to do than the typist meant by it.
    """
    text = str(pattern)
    if not text.startswith('~') or '/' not in text:
        return text
    expanded = os.path.expanduser(text)
    # expanduser() answers the string unchanged when it cannot resolve the
    # home: nothing better is available, so it is stored as typed rather
    # than mangled.
    return expanded


def with_pattern(patterns, pattern):
    """``patterns`` plus ``pattern``, and whether it was added.

    The tilde is expanded before the duplicate check, so adding
    ``~/Descargas`` on top of the path it names is recognised as the same
    exclusion rather than stored twice.
    """
    patterns = list(patterns or ())
    pattern = expanded_pattern(pattern)
    if pattern in patterns:
        return patterns, False
    return patterns + [pattern], True


def inert_exclude_text():
    """What both screens say next to one of inert_excludes()."""
    return _('No tiene efecto: esta ruta, o algo que hay dentro, está en la '
             'lista de lo que se copia')


def inert_excludes(patterns, includes):
    """The patterns that exclude nothing because an include wins over them.

    rsync applies the first rule that matches, and the engine writes every
    included folder and all the folders above it before the exclusions.
    Measured with the arguments the engine builds (#531)::

        incluida D, excluida D, D/ o un ancestro   se copia todo
        incluida D, excluida D/P, D/* o D/**       funciona
        incluido el ARCHIVO D/a, excluido D/a      funciona
        incluido el ARCHIVO D/a, excluida D        se copia D/a

    A pattern with wildcards, or without a leading slash, matches at other
    depths too, so nothing is claimed about those.
    """
    first = set()
    for path, ftype in includes or ():
        folder = path.rstrip('/')
        if ftype == 1:
            folder = os.path.dirname(folder)
        while len(folder) > 1:
            first.add(folder)
            folder = os.path.dirname(folder)
    return [p for p in patterns or ()
            if p.startswith('/') and not set(p) & set('*?[\\')
            and p.rstrip('/') in first]


def newest_snapshot_path(sids):
    """The path of the newest snapshot in ``sids``, or None when empty.

    ``sids`` is newest first, the order ``list_snapshots()`` returns.
    """
    for sid in sids or ():
        try:
            return sid.path()
        except Exception:                     # noqa: BLE001
            return None
    return None


def snapshot_was_created(before, after):
    """Whether ``after`` starts with a snapshot that ``before`` was not.

    Deciding this by counting (``len(after) > count_before``) is wrong in
    both directions: a copy that succeeds while retention removes an old
    point leaves the count unchanged, so a real snapshot is reported as
    "nothing was saved" and, worse, a *failed* partial snapshot then escapes
    the discard that was supposed to remove it.
    """
    newest = newest_snapshot_path(after)
    if newest is None:
        return False
    return before is None or newest != before


def format_size(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return '-'
    for unit in ('B', 'KiB', 'MiB', 'GiB'):
        if n < 1024:
            return f'{int(n)} {unit}' if n == int(n) else f'{n:.1f} {unit}'
        n /= 1024
    return f'{n:.1f} TiB'
