"""Retention audit: what the engine would remove, and what that would cost.

The cutoff and the deletion rules are taken from the core, not re-invented:
``Config.removeOldSnapshotsDate()`` decides the date, the newest snapshot is
never removed, and named snapshots are kept when the profile says so. The
oldest is the first to go: the core lists oldest first and deletes from the
front under its own ``# Keep min one backup`` guard, so the one left
standing is the newest (1.7.0, ``snapshots.py:1978-2017``). This paragraph
said "oldest" and had it backwards, which is why it has a check of its own.

Two different things are reported separately: a unit the core does not
support (months and hours, which fall through to ``date(1, 1, 1)``) and an
engine that never applies retention at all (2.0.0-rc2 before the backport).
Blaming the version for an unsupported unit was wrong, and so was promising
deletions of named snapshots whose names could not be read.
"""
import datetime
import os

from bitgnome import backend
from bitgnome.i18n import _, ngettext

MAX_PATHS = 200000
NEVER = datetime.date(1, 1, 1)

# Returned where None used to be when the policy could not be read at all,
# because None already meant "read it, there is nothing to report" and the
# one caller could not tell the two apart. It told the user "the engine
# will not delete any snapshot" - a statement about their data, made on
# the strength of having established nothing (#342). Three engine
# generations are supported here and the config API has moved between
# them, so "cannot read the policy" is a real state and not a theoretical
# one.
UNREADABLE = object()


def unit_label(unit_name, value):
    """'2 años' for the unit the profile uses, singular or plural."""
    if unit_name == 'WEEK':
        return ngettext('{n} semana', '{n} semanas', value).format(n=value)
    if unit_name == 'YEAR':
        return ngettext('{n} año', '{n} años', value).format(n=value)
    if unit_name == 'MONTH':
        return ngettext('{n} mes', '{n} meses', value).format(n=value)
    if unit_name == 'HOUR':
        return ngettext('{n} hora', '{n} horas', value).format(n=value)
    return ngettext('{n} día', '{n} días', value).format(n=value)


# The ages offered on screen, in the settings and in the first run.
CHOICES = [('2w', _('2 semanas')), ('1y', _('1 año')),
           ('2y', _('2 años')), ('forever', _('Siempre'))]


def choice_for(policy):
    """Which of ``CHOICES`` a stored policy is.

    'custom' for any other age and None for one that could not be read.
    """
    if policy is UNREADABLE:
        return None
    enabled, value, unit = policy
    if not enabled:
        return 'forever'
    # Named rather than read off the unit: 1.5.5 answers a bare int (#307).
    return {('WEEK', 2): '2w', ('YEAR', 1): '1y', ('YEAR', 2): '2y'}.get(
        (backend.retention_unit_name(unit), value), 'custom')


def store_choice(cfg, key):
    """Write one of ``CHOICES`` into the profile. It does not save."""
    # The number, not a TimeUnit member. 2.0 calls TimeUnit(unit) and
    # takes either, while 1.5.5 hands the same argument to an int setter
    # that stores str(value): the config file ended up with
    # unit=TimeUnit.WEEK, which reads back as the default of a year, so
    # copies asked to go after two weeks were kept for two (#307).
    week = backend.retention_unit_for('WEEK')
    year = backend.retention_unit_for('YEAR')
    if key == 'forever':
        cfg.setRemoveOldSnapshots(False, 0, year)
    elif key == '2w':
        cfg.setRemoveOldSnapshots(True, 2, week)
    elif key == '1y':
        cfg.setRemoveOldSnapshots(True, 1, year)
    else:
        cfg.setRemoveOldSnapshots(True, 2, year)


def _sid_date(sid):
    value = getattr(sid, 'date', None)
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    for fmt in ('%Y%m%d-%H%M%S', '%Y-%m-%d %H:%M:%S'):
        if isinstance(value, str):
            try:
                return datetime.datetime.strptime(value[:19], fmt).date()
            except ValueError:
                continue
        for attr in ('displayID', 'displayName'):
            text = getattr(sid, attr, None)
            if not isinstance(text, str):
                continue
            try:
                return datetime.datetime.strptime(text[:19], fmt).date()
            except ValueError:
                continue
    return None


def _sid_name(sid):
    try:
        return getattr(sid, 'name', None) or None
    except Exception:  # noqa: BLE001
        return None


def state(cfg):
    """Retention as the core will apply it.

    ``None`` when the profile has the age rule switched off, and
    ``UNREADABLE`` when the engine would not answer - deliberately not the
    same value, because the only caller turned both into a promise that
    nothing would be deleted (#342).
    """
    try:
        enabled, value, unit = cfg.removeOldSnapshots()
    except Exception as exc:  # noqa: BLE001
        # The engine's logger, when the core imported. Guarded the way
        # backend.py guards it: it is None until _locate_common() runs,
        # and a retention audit must not be what crashes on that.
        if backend.logger is not None:
            backend.logger.debug(f'Retention policy unreadable: {exc}')
        return UNREADABLE
    if not enabled:
        return None
    unit_name = backend.retention_unit_name(unit)
    try:
        cutoff = cfg.removeOldSnapshotsDate()
    except Exception:  # noqa: BLE001
        cutoff = NEVER
    if not isinstance(cutoff, datetime.date):
        cutoff = NEVER
    supported = unit_name in ('DAY', 'WEEK', 'YEAR')
    return {'value': value, 'unit': unit_name,
            'label': unit_label(unit_name, value),
            'cutoff': cutoff, 'engine_inert': cutoff <= NEVER,
            'unsupported_unit': not supported,
            'supported_units': sorted((_('días'), _('semanas'), _('años')))}


SIZE_UNITS = {10: 'MiB', 20: 'GiB'}


def _switched_on(cfg, name):
    """Whether a rule is armed, asked apart from its numbers.

    The getters that return a threshold convert it - ``int(self[...])`` in
    the core's konfig.py - so a stored value they cannot parse used to take
    the whole rule down with it, including the fact that the rule is armed.
    These only read a boolean and survive that. ``None`` when not even this
    can be answered, which is still not the same as "off".
    """
    try:
        return bool(getattr(cfg, name)())
    except Exception:  # noqa: BLE001
        return None


def _unreadable_rule(kind, text):
    """A rule we know is there and could not read.

    Deliberately a rule in the list rather than an absent one, the same way
    state() keeps UNREADABLE apart from None: the caller reads this list as
    a yes/no and an absent rule is how it says "nothing will be deleted"
    (#412).
    """
    return {'kind': kind, 'unreadable': True, 'text': text}


def space_rules(cfg):
    """The removal rules the engine applies besides the age one.

    ``Snapshots.freeSpace()`` runs four rules: older than X, smart remove,
    remove until enough free space and remove until enough free inodes. The
    core ships with ``min_free_space.enabled`` (1 GiB) and
    ``min_free_inodes.enabled`` (2 %) **on**, verified on a clean config:
    ``minFreeSpace() -> (True, 1, 20)``, ``minFreeInodesEnabled() -> True``.
    This frontend never read them, so it told the user there was no
    retention while the engine deleted the oldest snapshots as soon as the
    destination ran low.
    """
    rules = []
    # Each rule is asked in two steps on purpose: whether it is armed, which
    # reads a boolean, and then its numbers, which the core converts and so
    # can raise on a stored value it cannot parse. Reading them together
    # meant one unparseable threshold removed the rule from this list, and
    # the caller reads an absent rule as "this does not delete anything":
    # measured, «Retención · solo por espacio libre» became «sin límite»
    # while the engine still answered minFreeSpaceEnabled() -> True (#412).
    space_on = _switched_on(cfg, 'minFreeSpaceEnabled')
    if space_on is None:
        rules.append(_unreadable_rule(
            'free_space',
            _('No se pudo leer si este perfil borra instantáneas al '
              'quedarse sin espacio')))
    elif space_on:
        try:
            enabled, value, unit = cfg.minFreeSpace()
        except Exception:  # noqa: BLE001
            rules.append(_unreadable_rule(
                'free_space',
                _('Borra las instantáneas más antiguas cuando el destino se '
                  'queda sin espacio, pero no se pudo leer a partir de '
                  'cuánto')))
        else:
            if enabled:
                rules.append({
                    'kind': 'free_space',
                    'text': _('Borra las instantáneas más antiguas cuando el '
                              'destino baja de {value} {unit} libres').format(
                                  value=value,
                                  unit=SIZE_UNITS.get(unit, str(unit))),
                })
    inodes_on = _switched_on(cfg, 'minFreeInodesEnabled')
    if inodes_on is None:
        rules.append(_unreadable_rule(
            'free_inodes',
            _('No se pudo leer si este perfil borra instantáneas al '
              'quedarse sin inodos')))
    elif inodes_on:
        try:
            inodes_value = cfg.minFreeInodes()
        except Exception:  # noqa: BLE001
            rules.append(_unreadable_rule(
                'free_inodes',
                _('Borra las instantáneas más antiguas cuando quedan pocos '
                  'inodos libres, pero no se pudo leer a partir de '
                  'cuántos')))
        else:
            rules.append({
                'kind': 'free_inodes',
                'text': _('Borra las instantáneas más antiguas cuando quedan '
                          'menos del {value} % de inodos libres').format(
                              value=inodes_value),
            })
    # Smart removal has no boolean getter of its own in the core, so a
    # failure here leaves even "is it on" unanswered. That is reported as
    # unreadable rather than as off, because off is a claim too.
    try:
        enabled, keep_all, per_day, per_week, per_month = cfg.smartRemove()
    except Exception:  # noqa: BLE001
        rules.append(_unreadable_rule(
            'smart_remove',
            _('No se pudo leer la política de borrado inteligente de este '
              'perfil')))
    else:
        if enabled:
            # The yearly copy belongs in the list because the engine applies
            # it whatever the four numbers say: the four tiers each sit
            # inside «if keep_one_per_X > 0:» and the yearly loop does not
            # (snapshots.py 1861). Leaving it out described a policy of
            # zeros as keeping nothing, while the engine kept the newest
            # snapshot plus one per year, for every year that has any, so a
            # destination taken down to reclaim space still held 2023, 2024
            # and 2025 (#483).
            rules.append({
                'kind': 'smart_remove',
                'text': _('Borrado inteligente: conserva todas {keep_all} '
                          'días, una al día {per_day} días, una por semana '
                          '{per_week} semanas, una al mes {per_month} '
                          'meses y una al año, siempre').format(
                              keep_all=keep_all, per_day=per_day,
                              per_week=per_week, per_month=per_month),
            })
    return rules


def plan(sids, cutoff, keep_named):
    """Snapshots the engine would remove, mirroring ``removeOldSnapshots``."""
    remaining = list(reversed(sids))
    doomed, kept = [], []
    while len(remaining) > 1:
        sid = remaining[0]
        date = _sid_date(sid)
        if date is None:
            # An unreadable date used to end the plan, because it shared a
            # branch with "recent enough". The list is oldest first, so one
            # odd snapshot truncated everything behind it and the report
            # understated the removals. It is not claimed as doomed either:
            # with no date there is nothing to compare with the cutoff.
            kept.append(remaining.pop(0))
            continue
        if date >= cutoff:
            break
        if keep_named and _sid_name(sid):
            kept.append(remaining.pop(0))
            continue
        doomed.append(remaining.pop(0))
    return doomed, remaining + kept


def smart_removed(cfg, engine, sids):
    """What smart removal would take out of ``sids``, by the engine itself.

    ``[]`` when the rule is off and ``None`` when that cannot be known.
    ``smartRemoveList()`` only lists, it deletes nothing. The engine calls
    it after the age rule, and asking before gives the same answer for
    every snapshot the age rule leaves: each tier keeps the newest one of
    its period, and the ones already gone are older.
    """
    try:
        enabled, *tiers = cfg.smartRemove()
        if not enabled:
            return []
        going = {str(sid) for sid in engine().smartRemoveList(None, *tiers)}
    except Exception as exc:  # noqa: BLE001
        if backend.logger is not None:
            backend.logger.debug(f'Smart removal could not be asked: {exc}')
        return None
    return [sid for sid in sids if str(sid) in going]


def _collect(sids, budget):
    """Union of file paths under the given snapshots, with a hard budget."""
    paths = set()
    unreadable = False
    limited = False

    def onerror(_exc):
        nonlocal unreadable
        unreadable = True

    for sid in sids:
        root = _backup_root(sid)
        if not root or not os.path.isdir(root):
            unreadable = True
            continue
        for dirpath, dirnames, filenames in os.walk(root, onerror=onerror,
                                                    followlinks=False):
            for name in filenames:
                paths.add(os.path.relpath(os.path.join(dirpath, name), root))
            for name in dirnames:
                full = os.path.join(dirpath, name)
                if os.path.islink(full):
                    paths.add(os.path.relpath(full, root))
            if len(paths) >= budget:
                limited = True
                break
        if limited:
            break
    reason = 'unreadable' if unreadable else ('limit' if limited else None)
    return paths, reason


def _backup_root(sid):
    try:
        return sid.pathBackup() if hasattr(sid, 'pathBackup') else None
    except Exception:  # noqa: BLE001
        return None


def audit(cfg, sids, budget=MAX_PATHS, engine=None):
    """_audit(), plus how many more snapshots smart removal takes.

    ``engine`` is a callable returning the core's ``Snapshots``. ``smart``
    in the result is None when the number is not known.
    """
    smart = smart_removed(cfg, engine, sids) if engine and sids else None
    result = _audit(cfg, sids, budget, smart if engine else [])
    if isinstance(result, dict):
        gone = result.pop('doomed_sids', [])
        result['smart'] = None if smart is None else len(
            [sid for sid in smart if sid not in gone])
    return result


def _audit(cfg, sids, budget, smart):
    """What the retention policy would remove and what would be lost.

    ``sids`` newest first. Returns None when there is nothing at all to
    report: with the age rule off the engine still prunes by free space and
    free inodes, so those rules are reported instead of claiming that
    nothing is ever removed. The scan itself only models the age rule, and
    the result says so.

    Returns ``UNREADABLE`` when the engine would not answer at all, which
    is a different thing from having nothing to report and has to stay
    different: the caller used to turn both into "the engine will not
    delete any snapshot" (#342).
    """
    rules = space_rules(cfg)
    info = state(cfg)
    if not sids:
        return None
    if info is UNREADABLE:
        # Before anything else that would read the same configuration. The
        # caller gets to say "could not check" rather than inventing an
        # answer out of the one thing that is known: nothing.
        return UNREADABLE
    if info is None:
        if not rules:
            return None
        return {'age_disabled': True, 'engine_inert': False, 'label': '',
                'cutoff': None, 'doomed': [], 'lost': [], 'superseded': 0,
                'scanned': 0, 'complete': True, 'reason': None,
                'space_rules': rules}
    if info['engine_inert']:
        return {'engine_inert': True, 'label': info['label'],
                'unsupported_unit': info.get('unsupported_unit', False),
                'cutoff': None, 'doomed': [], 'lost': [], 'superseded': 0,
                'scanned': 0, 'complete': True, 'reason': None,
                'space_rules': rules}

    try:
        keep_named = bool(cfg.dontRemoveNamedSnapshots())
    except Exception:  # noqa: BLE001
        keep_named = True
    # A snapshot whose directory cannot be read may well carry a name, and
    # named snapshots are never removed. Saying "these will be deleted" from
    # that state was a promise the engine would not keep.
    readable = all(_backup_root(sid) and os.path.isdir(_backup_root(sid))
                   for sid in sids)
    doomed_sids, survivors = plan(sids, info['cutoff'],
                                  keep_named or not readable)
    if not readable:
        return {'engine_inert': False,
                'unsupported_unit': info.get('unsupported_unit', False),
                'label': info['label'], 'cutoff': info['cutoff'],
                'doomed': [], 'lost': [], 'superseded': 0, 'scanned': 0,
                'complete': False, 'reason': 'unreadable',
                'space_rules': rules}
    if not doomed_sids:
        if not rules:
            return None
        return {'engine_inert': False, 'label': info['label'],
                'cutoff': info['cutoff'], 'doomed': [], 'lost': [],
                'superseded': 0, 'scanned': 0, 'complete': True,
                'reason': None, 'space_rules': rules}

    # Smart removal runs in the same pass, so what it deletes keeps nothing
    # safe. Measured: a file was reported as kept and the engine deleted
    # its last two copies (#486).
    survivors = [sid for sid in survivors if sid not in (smart or ())]
    survivor_paths, survivor_reason = _collect(survivors, budget)
    doomed_paths, doomed_reason = _collect(doomed_sids, budget)
    reason = survivor_reason or doomed_reason
    if smart is None:
        # Nobody knows which survivors stay, so nothing is called safe.
        reason = 'unreadable'
    complete = reason is None

    # With an incomplete picture, a path missing from the survivor set is not
    # proof of loss, so nothing is claimed as lost.
    lost = sorted(doomed_paths - survivor_paths) if complete else []
    superseded = len(doomed_paths & survivor_paths)

    return {
        'engine_inert': False,
        'label': info['label'],
        'cutoff': info['cutoff'],
        'doomed_sids': doomed_sids,
        'doomed': [(str(getattr(sid, 'displayName', sid)), _sid_date(sid))
                   for sid in doomed_sids],
        'reference': str(getattr(survivors[-1], 'displayName', ''))
        if survivors else None,
        'lost': lost,
        'superseded': superseded,
        'scanned': len(doomed_paths),
        'complete': complete,
        'reason': reason,
        # The scan models the age rule only: the engine may remove many more
        # in the same pass to free space or inodes.
        'space_rules': rules,
    }
