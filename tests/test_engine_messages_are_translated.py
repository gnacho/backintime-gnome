"""Messages written by the engine reach the window translated (#446).

On a Spanish system, with the engine's own Spanish catalogue installed, a
read-only destination answered

    Creation failed:
    /home/user/destino/backintime/host/user/1
    Write access may be restricted.

while the translated string exists and reads «El permiso de escritura puede
estar restringido.». Measured, engine 2.0.0-rc2, LANG=es_ES.UTF-8:
``builtins._`` translated the phrase and ``tools._`` did not.

``tools.py`` and ``config.py`` carry a workaround for being imported outside
a normal Back In Time run::

    try:
        _('Warning')
    except NameError:
        _ = lambda val: val

If ``builtins._`` is missing *at import time* the module keeps an identity
function for the rest of the process, and installing the real catalogue
afterwards never reaches it. ``_locate_common()`` imported ``tools`` first -
it needs ``initiate_translation`` from it - and only then called
``_init_translations()``, so the frontend always arrived late, which is
precisely what that function was written to prevent.

Pinned against a fake ``common/`` carrying the same workaround and its own
catalogue rather than against the installed engine, so the measurement does
not move with the engine version, the system locale or whether the distro
ships Spanish for Back In Time. The phrase is not the point: a module of the
engine ending up with an identity function is.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# The engine's own words, copied verbatim from
# /usr/share/backintime/common/tools.py:87-90 and config.py:35-38.
WORKAROUND = """
try:
    _('Warning')
except NameError:
    _ = lambda val: val
"""

# A language nobody has, so the catalogue under test is the only one that
# can answer and the host's locale cannot make the test pass by accident.
LANG_CODE = 'qt'

PHRASE = 'Write access may be restricted.'
TRANSLATED = 'LA ESCRITURA ESTA RESTRINGIDA'
OURS = 'Punto en el tiempo creado'
OURS_IN_ENGLISH = 'Point in time created'
HIJACKED = 'CATALOGO DEL MOTOR'

FAKE_TOOLS = '''"""Stand-in for the engine's tools.py."""
import gettext
from pathlib import Path
''' + WORKAROUND + '''
_GETTEXT_DOMAIN = 'faketime'
_GETTEXT_LOCALE_DIR = Path(__file__).parent / 'locale'


def initiate_translation(language_code):
    translation = gettext.translation(
        domain=_GETTEXT_DOMAIN,
        localedir=_GETTEXT_LOCALE_DIR,
        languages=[language_code, ] if language_code else None,
        fallback=True)
    translation.install(names=['ngettext'])
    return language_code


def destination_message():
    """What the engine says when the destination cannot be written to."""
    return _({phrase!r})


def our_string():
    """A string of the frontend, to see whose catalogue answers."""
    return _({ours!r})
'''.format(phrase=PHRASE, ours=OURS)

FAKE_CONFIG = '''"""Stand-in for the engine's config.py."""
import tools  # noqa: F401  - the engine imports it too
''' + WORKAROUND + '''

class Config:
    def __init__(self, *args, **kwargs):
        self.current_profile_id = '1'


def message():
    return _({phrase!r})
'''.format(phrase=PHRASE)

FAKE_MODULES = {
    'tools.py': FAKE_TOOLS,
    'config.py': FAKE_CONFIG,
    'snapshots.py': 'class Snapshots:\n    def __init__(self, *a, **k):\n'
                    '        pass\n',
    'snapshotlog.py': 'class SnapshotLog:\n    pass\n',
    'mount.py': 'class Mount:\n    pass\n',
    'logger.py': 'def debug(*args, **kwargs):\n    pass\n\n\n'
                 'def info(*args, **kwargs):\n    pass\n\n\n'
                 'def warning(*args, **kwargs):\n    pass\n\n\n'
                 'def error(*args, **kwargs):\n    pass\n',
}

CATALOGUE = '''msgid ""
msgstr "Content-Type: text/plain; charset=UTF-8\\n"

msgid "{phrase}"
msgstr "{translated}"

msgid "Warning"
msgstr "AVISO"

msgid "{ours}"
msgstr "{hijacked}"
'''.format(phrase=PHRASE, translated=TRANSLATED, ours=OURS, hijacked=HIJACKED)

# Run in a child process: _locate_common() keeps module state in _LOCATED
# and BACKINTIME_COMMON has to be set before bitgnome.backend is imported.
CHILD = r'''
import json
import sys

sys.path.insert(0, %r)

from bitgnome import backend
from bitgnome.i18n import _ as ours

tools = backend.tools
answer = {
    'import_error': backend._IMPORT_ERROR,
    'located': tools is not None,
    'module_underscore': hasattr(tools, '_') if tools else None,
    'message': tools.destination_message() if tools else None,
    'from_config': backend.config.message() if backend.config else None,
    'engine_sees_ours': tools.our_string() if tools else None,
    'ours': ours(%r),
}
print('ANSWER:' + json.dumps(answer))
''' % (str(REPO), OURS)


class EngineLanguageTestCase(unittest.TestCase):
    """A fake ``common/`` with the engine's workaround and a catalogue."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='bitgnome-lang-'))
        self.addCleanup(self.cleanup)
        self.common = self.root / 'common'
        self.common.mkdir()
        for name, body in FAKE_MODULES.items():
            (self.common / name).write_text(body)

    def cleanup(self):
        subprocess.run(['chmod', '-R', 'u+rwX', str(self.root)],
                       capture_output=True, check=False)
        shutil.rmtree(self.root, ignore_errors=True)

    def install_catalogue(self):
        """Compile the fake engine's catalogue for ``LANG_CODE``."""
        messages = self.common / 'locale' / LANG_CODE / 'LC_MESSAGES'
        messages.mkdir(parents=True)
        source = self.root / 'faketime.po'
        source.write_text(CATALOGUE)
        built = subprocess.run(
            ['msgfmt', '-o', str(messages / 'faketime.mo'), str(source)],
            capture_output=True, text=True, check=False)
        self.assertEqual(0, built.returncode,
                         'premise: msgfmt built the catalogue: %s'
                         % built.stderr)

    def ask(self):
        """What the frontend ends up showing, in a process of its own."""
        home = self.root / 'home'
        home.mkdir(exist_ok=True)
        script = self.root / 'child.py'
        script.write_text(CHILD)
        environment = dict(os.environ)
        environment.update({
            'HOME': str(home),
            'XDG_CONFIG_HOME': str(home / '.config'),
            'BACKINTIME_COMMON': str(self.common),
            'LANGUAGE': LANG_CODE,
            'LC_ALL': 'C',
            'LANG': 'C',
        })
        environment.pop('BACKINTIME_GNOME_LANG', None)
        run = subprocess.run([sys.executable, str(script)],
                             capture_output=True, text=True,
                             cwd=str(self.root), env=environment, timeout=180)
        for line in run.stdout.splitlines():
            if line.startswith('ANSWER:'):
                return json.loads(line[len('ANSWER:'):])
        self.fail('the child said nothing: %s' % (run.stderr[-600:],))


class ThePremiseTests(EngineLanguageTestCase):
    """What has to be true for the rest of this file to mean anything."""

    def test_the_fake_engine_carries_the_workaround(self):
        body = (self.common / 'tools.py').read_text()
        self.assertIn('except NameError', body)
        self.assertIn('lambda val: val', body)

    def test_the_catalogue_translates_on_its_own(self):
        self.install_catalogue()
        import gettext
        catalogue = gettext.translation(
            'faketime', localedir=str(self.common / 'locale'),
            languages=[LANG_CODE], fallback=False)
        self.assertEqual(TRANSLATED, catalogue.gettext(PHRASE),
                         'premise: the catalogue answers when asked directly')

    def test_the_fake_engine_is_the_one_that_gets_loaded(self):
        self.install_catalogue()
        answer = self.ask()
        self.assertIsNone(answer['import_error'],
                          'premise: the fake engine imports cleanly')
        self.assertTrue(answer['located'], 'premise: tools was bound')


class TheMessageTests(EngineLanguageTestCase):
    """The engine's own words, as the window receives them."""

    def test_it_is_not_left_in_english(self):
        self.install_catalogue()
        answer = self.ask()
        self.assertNotEqual(
            PHRASE, answer['message'],
            'the window showed the engine message untranslated')

    def test_it_comes_from_the_catalogue(self):
        self.install_catalogue()
        self.assertEqual(TRANSLATED, self.ask()['message'])

    def test_config_is_translated_too(self):
        # config.py carries the same workaround, and it is where the
        # destination and mount problems are worded.
        self.install_catalogue()
        self.assertEqual(TRANSLATED, self.ask()['from_config'])

    def test_no_engine_module_keeps_an_identity_function(self):
        self.install_catalogue()
        self.assertFalse(
            self.ask()['module_underscore'],
            'tools bound its own _ at import time, so nothing installed '
            'later can reach it')

    def test_a_missing_catalogue_is_not_a_crash(self):
        # Control: no locale/ directory at all, which is every language the
        # engine was not translated into.
        answer = self.ask()
        self.assertIsNone(answer['import_error'])
        self.assertEqual(PHRASE, answer['message'],
                         'with no catalogue the original is the right answer')


class TheOwnCatalogueTests(EngineLanguageTestCase):
    """Installing the engine's catalogue must not answer for the frontend."""

    def test_our_strings_are_not_taken_from_the_engine(self):
        self.install_catalogue()
        answer = self.ask()
        self.assertEqual(
            HIJACKED, answer['engine_sees_ours'],
            'premise: the engine catalogue does carry this string')
        self.assertNotEqual(
            HIJACKED, answer['ours'],
            'the frontend answered out of the engine catalogue')
        # No catalogue of ours for this language, so English (#557).
        self.assertEqual(OURS_IN_ENGLISH, answer['ours'])


class TheImportDisciplineTests(unittest.TestCase):
    """A module that forgets its import must still fail loudly.

    With ``_`` installed in builtins, a module of ours that uses ``_()``
    without importing it no longer raises NameError: it silently answers out
    of the engine's catalogue instead. The protection is that every module
    imports it, so this keeps that true.
    """

    def test_every_module_that_translates_imports_it(self):
        forgotten = []
        for source in sorted((REPO / 'bitgnome').glob('*.py')):
            body = source.read_text()
            lines = [line for line in body.splitlines()
                     if '_(' in line and not line.lstrip().startswith('#')]
            uses = any('_(' in line.replace('__(', '')
                       and 'i18n import' not in line for line in lines)
            if not uses:
                continue
            if 'from bitgnome.i18n import' in body \
                    or 'from .i18n import' in body \
                    or 'from bitgnome import i18n' in body:
                continue
            # Modules that only call ngettext() through ui/i18n are fine.
            if "_('" not in body and '_("' not in body:
                continue
            forgotten.append(source.name)
        self.assertEqual([], forgotten,
                         'these modules would read from the engine catalogue')


if __name__ == '__main__':
    unittest.main(verbosity=2)
