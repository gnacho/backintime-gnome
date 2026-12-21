"""What version of GTK and libadwaita the application really needs.

``gi.require_version('Gtk', '4.0')`` pins the ABI, not the minor version,
so using a widget that arrived in 4.10 fails on 4.8 at the moment it is
reached - in ``_build_ui``, before a window appears - rather than at
import. Nothing on the three distributions this gets tested against is
old enough to notice, which is how the packages spent nine releases
declaring GTK >= 4.6 while needing 4.10 (#324).

The floor is computable rather than a matter of opinion: every class,
enum and method in the GIR carries the version it arrived in. This walks
the application, resolves each widget to the class it was constructed
from, and answers the highest version anything it touches needs.

The answer is kept in ``ui-floor.lock`` so the suite has it on a machine
with no GIRs installed. Regenerate with::

    python3 tests/ui_floor.py --refresh

by hand and never from the suite: a floor that recomputes itself adopts
whatever the local libraries happen to offer, which is the thing it
exists to catch.
"""
import ast
import pathlib
import sys
import xml.etree.ElementTree as ET

NS = {'c': 'http://www.gtk.org/introspection/core/1.0'}
ROOT = pathlib.Path(__file__).resolve().parents[1]
LOCK = pathlib.Path(__file__).resolve().parent / 'ui-floor.lock'
PACKAGE = ROOT / 'bitgnome'

#: namespace -> where its GIR lives when the development files are
#: installed. Absent on a machine that only has the typelibs, which is
#: why the lock exists.
GIRS = {
    'Gtk': pathlib.Path('/usr/share/gir-1.0/Gtk-4.0.gir'),
    'Adw': pathlib.Path('/usr/share/gir-1.0/Adw-1.gir'),
}

#: Where each namespace's floor is declared, as (file, what to look for).
#: Arch is deliberately absent: its dependencies carry no version numbers
#: at all, because they are read while pacman installs on a rolling
#: distribution where the question cannot arise (#253).
DECLARATIONS = {
    'Gtk': (
        ('packaging/deb/control.in', r'gir1\.2-gtk-4\.0 \(>= ([\d.]+)\)'),
        ('packaging/rpm/backintime-gnome.spec.in',
         r'Requires:\s+gtk4 >= ([\d.]+)'),
    ),
    'Adw': (
        ('packaging/deb/control.in', r'gir1\.2-adw-1 \(>= ([\d.]+)\)'),
        ('packaging/rpm/backintime-gnome.spec.in',
         r'Requires:\s+libadwaita >= ([\d.]+)'),
    ),
}


def as_tuple(text):
    """'4.10' -> (4, 10), so 4.10 sorts above 4.6 rather than below it."""
    return tuple(int(part) for part in str(text).split('.'))


def read_gir(namespace):
    """class -> (version, {member: version}) for one namespace, or None.

    None when the GIR is not installed, which is a fact about the machine
    rather than a failure: the caller falls back to the lock.
    """
    path = GIRS[namespace]
    if not path.is_file():
        return None
    found = {}
    root = ET.parse(path).getroot()
    inside = root.find('c:namespace', NS)
    for tag in ('class', 'interface', 'enumeration', 'record'):
        for element in inside.findall(f'c:{tag}', NS):
            members = {}
            for kind in ('method', 'property', 'function', 'constructor',
                         'virtual-method', 'member'):
                for member in element.findall(f'c:{kind}', NS):
                    name = (member.get('name') or '').replace('-', '_')
                    if name:
                        members.setdefault(name, member.get('version'))
            found[element.get('name')] = (element.get('version'), members)
    return found


def guarded_names(tree):
    """Names the code already checks for before using them.

    ``hasattr(Gtk, 'FileDialog')`` with a branch for each answer is not a
    floor: it is the author having handled both. Counting it as one
    reported GTK 4.10 as required when the 4.8 path was right there, and
    that mistake has a history in this repository - #312 made the same
    one by not seeing that ``getattr(cfg, name, None)`` is a guard.

    Only the name is collected, not which branch it was used in. Using a
    guarded symbol unguarded somewhere else is therefore not reported,
    which is the cheap trade: the alternative is tracking the condition
    through every branch, and a guard existing at all means the author
    knew it was optional.
    """
    guarded = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or \
                not isinstance(node.func, ast.Name) or \
                node.func.id not in ('hasattr', 'getattr') or \
                len(node.args) < 2:
            continue
        owner, name = node.args[0], node.args[1]
        if isinstance(owner, ast.Name) and owner.id in GIRS and \
                isinstance(name, ast.Constant) and \
                isinstance(name.value, str):
            guarded.add(f'{owner.id}.{name.value}')
    return guarded


def used_symbols(package=None):
    """Every GTK and libadwaita name the application touches.

    Answers {namespace: {symbol: [files]}}, where a symbol is either
    ``Adw.EntryRow`` or ``EntryRow.add_suffix()``. The second kind is
    what matters and what regex over the source cannot see: the crash in
    #324 was ``SearchEntry.set_placeholder_text()``, a method on a
    widget, with nothing in the line naming GTK at all.

    Names the file guards with ``hasattr`` are left out: see
    guarded_names.

    Only widgets assigned from a constructor are resolved, so a method
    called on something passed in as an argument is not seen. That is a
    known hole rather than an oversight: resolving it needs real type
    inference, and the cheap half already catches the shape of #324.
    """
    package = pathlib.Path(package or PACKAGE)
    found = {name: {} for name in GIRS}
    for path in sorted(package.glob('*.py')):
        tree = ast.parse(path.read_text())
        guarded = guarded_names(tree)
        # widget expression -> (namespace, class), from `x = Adw.Thing(...)`
        built = {}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign) or \
                    not isinstance(node.value, ast.Call):
                continue
            func = node.value.func
            if isinstance(func, ast.Attribute) and \
                    isinstance(func.value, ast.Name) and \
                    func.value.id in found and \
                    f'{func.value.id}.{func.attr}' not in guarded:
                for target in node.targets:
                    built[ast.unparse(target)] = (func.value.id, func.attr)
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and \
                    isinstance(node.value, ast.Name) and \
                    node.value.id in found and \
                    f'{node.value.id}.{node.attr}' not in guarded:
                found[node.value.id].setdefault(
                    f'{node.value.id}.{node.attr}', []).append(path.name)
            if isinstance(node, ast.Call) and \
                    isinstance(node.func, ast.Attribute):
                owner = ast.unparse(node.func.value)
                if owner in built:
                    namespace, classname = built[owner]
                    found[namespace].setdefault(
                        f'{classname}.{node.func.attr}()', []).append(
                            path.name)
    return found


def version_of(gir, symbol):
    """The version a symbol arrived in, '' when the GIR does not say.

    An empty answer means "has always been there": the GIR omits the
    attribute for anything present in the first release of the ABI.
    """
    name = symbol.split('.', 1)[1] if symbol.split('.', 1)[0] in GIRS \
        else symbol
    if name.endswith('()'):
        classname, _, method = name[:-2].partition('.')
        entry = gir.get(classname)
        if not entry:
            return None
        return entry[1].get(method) or ''
    entry = gir.get(name)
    if entry is None:
        return None
    return entry[0] or ''


def measure(package=None):
    """{namespace: {symbol: version}} for everything with a version.

    Needs the GIRs. Returns None for a namespace whose GIR is absent.
    """
    out = {}
    for namespace, symbols in used_symbols(package).items():
        gir = read_gir(namespace)
        if gir is None:
            out[namespace] = None
            continue
        versions = {}
        for symbol in symbols:
            since = version_of(gir, symbol)
            if since:
                versions[symbol] = since
        out[namespace] = versions
    return out


def read_lock():
    """{namespace: {symbol: version}} out of ui-floor.lock."""
    pinned = {}
    for number, line in enumerate(LOCK.read_text().splitlines(), start=1):
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 3:
            raise SystemExit(f'{LOCK}:{number}: expected '
                             f'"namespace symbol version"')
        namespace, symbol, version = parts
        pinned.setdefault(namespace, {})[symbol] = version
    return pinned


def floor(pinned):
    """{namespace: highest version anything needs}."""
    return {namespace: max(versions.values(), key=as_tuple, default='')
            for namespace, versions in pinned.items() if versions}


def declared():
    """{namespace: {file: version}}, what the packages promise."""
    import re
    out = {}
    for namespace, places in DECLARATIONS.items():
        for relative, pattern in places:
            text = (ROOT / relative).read_text()
            match = re.search(pattern, text)
            out.setdefault(namespace, {})[relative] = \
                match.group(1) if match else None
    return out


def refresh():
    lines = ['# What GTK and libadwaita the application needs, measured from',
             '# the GIRs by tests/ui_floor.py. Regenerate with:',
             '#     python3 tests/ui_floor.py --refresh',
             '# never from the suite: see the module docstring.',
             '#',
             '# namespace  symbol  version-it-arrived-in']
    measured = measure()
    for namespace in sorted(measured):
        versions = measured[namespace]
        if versions is None:
            raise SystemExit(
                f'{GIRS[namespace]} is not installed, so the floor for '
                f'{namespace} cannot be measured. Install the development '
                f'files for it and run this again.')
        for symbol in sorted(versions, key=lambda s: (as_tuple(versions[s]),
                                                      s), reverse=True):
            lines.append(f'{namespace} {symbol} {versions[symbol]}')
    LOCK.write_text('\n'.join(lines) + '\n')
    for namespace, version in sorted(floor(measured).items()):
        print(f'{namespace} floor: {version}')
    print(f'wrote {LOCK}')


if __name__ == '__main__':
    if '--refresh' in sys.argv:
        refresh()
    else:
        for name, version in sorted(floor(read_lock()).items()):
            print(f'{name} floor: {version}')
