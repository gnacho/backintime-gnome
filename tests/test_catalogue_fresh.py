"""The catalogue has to match the sources, not just itself.

test_i18n.py checks that the committed .mo matches the .po, that no entry
is empty and that none is fuzzy. All three pass on a catalogue nobody
regenerated: measured on master before this suite, ./po/update-po.sh turned
`531 translated messages` into `528 translated, 32 fuzzy, 43 untranslated`,
so 75 strings added over time read Spanish in an English session.

Spanish is the source language, which is why nothing broke loudly: a
missing entry is not an error, gettext just falls back to the string in the
code.

So what is checked here is the one thing the other three cannot see: that
po/backintime-gnome.pot is reproducible from bitgnome/, and that every
string in it has English text.
"""
import ast
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

POT = ROOT / 'po' / 'backintime-gnome.pot'
PO = ROOT / 'po' / 'en.po'
# Same invocation as po/update-po.sh, which is the whole point: a different
# one here would compare the catalogue against a template nobody builds.
SCRIPT = ROOT / 'po' / 'update-po.sh'


def version():
    text = (ROOT / 'bitgnome' / '__init__.py').read_text(encoding='utf-8')
    found = re.search(r"^__version__ = '(.*)'", text, re.M)
    return found.group(1) if found else '0'


def msgids(path):
    """Every msgid in a po/pot file, as one string each."""
    found, current, inside = set(), [], False
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        if line.startswith('msgid '):
            inside = True
            current = [line[len('msgid '):].strip()]
            continue
        if inside and line.startswith('"'):
            current.append(line.strip())
            continue
        if inside:
            found.add(''.join(part[1:-1] for part in current))
            inside, current = False, []
    if inside:
        found.add(''.join(part[1:-1] for part in current))
    found.discard('')
    return found


class TemplateTests(unittest.TestCase):
    def setUp(self):
        if shutil.which('xgettext') is None:
            self.skipTest('xgettext is not installed')
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.fresh = Path(self.folder.name) / 'fresh.pot'
        subprocess.run(
            ['xgettext', '--language=Python', '--keyword=_',
             '--keyword=ngettext:1,2', '--from-code=UTF-8',
             '--add-location=file', '--package-name=backintime-gnome',
             f'--package-version={version()}',
             f'--output={self.fresh}',
             *sorted(str(p) for p in (ROOT / 'bitgnome').glob('*.py'))],
            cwd=ROOT, check=True, capture_output=True, text=True)

    def test_the_template_covers_every_string_in_the_code(self):
        missing = sorted(msgids(self.fresh) - msgids(POT))
        self.assertEqual(
            missing[:8], [],
            f'{len(missing)} strings are in bitgnome/ but not in the '
            'template: run ./po/update-po.sh --build')

    def test_the_template_has_nothing_the_code_dropped(self):
        extra = sorted(msgids(POT) - msgids(self.fresh))
        self.assertEqual(
            extra[:8], [],
            f'{len(extra)} strings are in the template but no longer in '
            'bitgnome/: run ./po/update-po.sh --build')


class CoverageTests(unittest.TestCase):
    """Every template string must have English text, fuzzy included."""

    def test_the_english_catalogue_covers_the_template(self):
        if shutil.which('msgcmp') is None:
            self.skipTest('msgcmp is not installed')
        # msgcmp is the tool for exactly this: it reports every msgid of the
        # template that the catalogue leaves untranslated or marks fuzzy.
        result = subprocess.run(['msgcmp', str(PO), str(POT)],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0,
                         result.stderr.strip()[:2000])

    def test_nothing_in_the_catalogue_is_untranslated(self):
        if shutil.which('msgfmt') is None:
            self.skipTest('msgfmt is not installed')
        result = subprocess.run(
            ['msgfmt', '--statistics', '--output-file=/dev/null', str(PO)],
            capture_output=True, text=True, check=False,
            env={'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'})
        text = (result.stderr + result.stdout).strip()
        self.assertNotIn('untranslated', text, text)
        self.assertNotIn('fuzzy', text, text)


class BareLiteralTests(unittest.TestCase):
    """A string marked for translation somewhere must not be bare elsewhere.

    Nothing the other checks do can see this one: the string *is* in the
    template and *is* translated, because another file wraps it in _().
    The copy that is not wrapped reads Spanish in an English session, and
    nothing complains, because Spanish is the source language.

    backend.profile_summary() returned 'sin configurar' as a bare literal
    while settings_sheet.py and wizard.py marked the same three words
    three times, and that fallback is what every profile with no
    destination shows.

    The comparison is on the parsed tree and not on the text: a grep counts
    docstrings, comments and the continuation lines of a multi-line _()
    call, which is seven false positives for one real hit, measured.
    """

    MARKERS = {'_', 'ngettext', 'N_', 'gettext'}

    def bare_strings(self, path):
        """Translatable-looking literals that nothing marks, with lines."""
        tree = ast.parse(path.read_text(encoding='utf-8'))
        skip = set()
        for node in ast.walk(tree):
            # Docstrings are not interface text.
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
                body = getattr(node, 'body', None)
                if body and isinstance(body[0], ast.Expr) \
                        and isinstance(body[0].value, ast.Constant) \
                        and isinstance(body[0].value.value, str):
                    skip.add(id(body[0].value))
            # Everything inside a _() call is marked, including the pieces
            # of an implicitly concatenated one.
            if isinstance(node, ast.Call) \
                    and isinstance(node.func, ast.Name) \
                    and node.func.id in self.MARKERS:
                for child in ast.walk(node):
                    if isinstance(child, ast.Constant) \
                            and isinstance(child.value, str):
                        skip.add(id(child))
        found = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) \
                    or not isinstance(node.value, str):
                continue
            if id(node) in skip:
                continue
            found.append((node.lineno, node.value))
        return found

    def test_no_translated_string_is_also_a_bare_literal(self):
        catalogue = msgids(POT)
        # The template escapes what Python does not.
        catalogue = {text.replace('\\n', '\n').replace('\\"', '"')
                     for text in catalogue}
        offenders = []
        for path in sorted((ROOT / 'bitgnome').glob('*.py')):
            for lineno, text in self.bare_strings(path):
                if text in catalogue:
                    offenders.append(f'{path.name}:{lineno}: {text!r}')
        self.assertEqual(
            offenders, [],
            'these strings are translated elsewhere and left bare here, so '
            'they stay Spanish in an English session: '
            + ', '.join(offenders))


class ScriptTests(unittest.TestCase):
    def test_the_refresh_script_is_executable(self):
        if not SCRIPT.is_file():
            self.skipTest('no update-po.sh in the tree')
        self.assertTrue(SCRIPT.stat().st_mode & 0o111,
                        'po/update-po.sh cannot be run')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('CATALOGUE_FRESH_TESTS_PASSED')
    else:
        raise SystemExit(1)
