"""About says which engine is driving the app (#238).

``backend.bit_version()`` existed and was called from nowhere::

    $ grep -rn "bit_version" --include="*.py" bitgnome/
    bitgnome/backend.py:171:def bit_version():

Deleting it was one defensible answer. Using it is the better one,
because the app genuinely behaves differently on the two series - the
guided encrypted setup only exists on 2.0, and since #237 the wizard
hides the option on anything older - and the user had no way to see
which core was loaded, nor to put it in a bug report.

Whatever shows it has to cope with not knowing. Debian packages the
engine without its ``VERSION`` file, measured on 1.5.5::

    engine version: None
    config module : /usr/share/backintime/common/config.py

So "installed, version unknown" is a real state and a real string, not
a fallback nobody will reach.
"""
import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from bitgnome import app as _app                    # noqa: E402
from bitgnome import backend as _backend            # noqa: E402

from helpers import isolated_home                   # noqa: E402


class FakeAboutWindow:
    """Stands in for Adw.AboutWindow and keeps what it was told.

    The dialog is intercepted at construction rather than reading a
    helper of the app's: a suite that calls a function the previous code
    does not have fails with AttributeError, which proves the function is
    new and nothing else.
    """

    built = []

    def __init__(self, **kwargs):
        self.kwargs = dict(kwargs)
        self.debug_info = ''
        self.links = {}
        FakeAboutWindow.built.append(self)

    def set_debug_info(self, text):
        self.debug_info = text

    def add_link(self, title, url):
        self.links[title] = url

    def present(self, parent=None):
        # The parent is optional because Adw.AboutDialog takes it here
        # while Adw.AboutWindow took it in the constructor, and this
        # stands in for whichever of the two libadwaita offers (#316).
        self.parent = parent

    def text(self):
        parts = [str(value) for value in self.kwargs.values()
                 if isinstance(value, str)]
        return '\n'.join(parts + [self.debug_info])


class AboutEngineTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        # The real application class, because the About window is built by
        # one of its actions and this suite is about what that window says.
        self.app = _app.BackInTimeApp()
        self._version = _backend.bit_version
        self._path = _backend.common_path
        self._about_window = _app.Adw.AboutWindow
        # Both names, because which one the app reaches for depends on the
        # installed libadwaita: 1.5 and newer have AboutDialog, Debian 12
        # only has AboutWindow (#316). Still intercepted at construction,
        # so a tree that builds neither fails the count below rather than
        # raising from a helper this suite went looking for.
        self._about_dialog = getattr(_app.Adw, 'AboutDialog', None)
        _app.Adw.AboutWindow = FakeAboutWindow
        _app.Adw.AboutDialog = FakeAboutWindow
        FakeAboutWindow.built = []

    def tearDown(self):
        _app.Adw.AboutWindow = self._about_window
        if self._about_dialog is None:
            del _app.Adw.AboutDialog
        else:
            _app.Adw.AboutDialog = self._about_dialog
        _backend.bit_version = self._version
        _backend.common_path = self._path

    def line(self):
        """Everything the About window would show, as one string."""
        FakeAboutWindow.built = []
        self.app._about()
        self.assertEqual(
            len(FakeAboutWindow.built), 1,
            'the About window was not built once, so nothing was captured')
        return FakeAboutWindow.built[0].text()

    def test_the_version_is_named_when_the_engine_has_one(self):
        """The floor: on this machine there is a 2.0 core with a VERSION."""
        _backend.common_path = lambda: '/usr/share/backintime/common'
        _backend.bit_version = lambda: '2.0.0-rc2'
        self.assertIn(
            '2.0.0-rc2', self.line(),
            'the engine version is not shown even when the engine reports '
            'one, so nothing here is being measured')

    def test_an_engine_without_a_version_file_is_not_called_none(self):
        """Debian's 1.5.5 ships no VERSION file: that is the common case."""
        _backend.common_path = lambda: '/usr/share/backintime/common'
        _backend.bit_version = lambda: None
        line = self.line()
        self.assertNotIn(
            'None', line,
            f'the About window would read "None" to the user: {line!r}')
        self.assertNotEqual(
            line.strip(), '',
            'the engine is installed and the window says nothing about it')

    def test_a_missing_engine_reads_differently_from_an_unnamed_one(self):
        """The difference that decides whether a bug report is answerable."""
        _backend.common_path = lambda: '/usr/share/backintime/common'
        _backend.bit_version = lambda: None
        installed = self.line()

        _backend.common_path = lambda: ''
        missing = self.line()

        self.assertNotIn('None', missing, f'{missing!r}')
        self.assertNotEqual(
            missing, installed,
            'an engine that is missing and one whose version is unknown '
            'read exactly the same')

    def test_the_three_states_are_translated(self):
        from bitgnome import i18n
        english = i18n.load('en').gettext
        for spanish in ('Núcleo de Back In Time: no encontrado',
                        'Núcleo de Back In Time: instalado, versión '
                        'desconocida',
                        'Núcleo de Back In Time: {version}'):
            self.assertNotEqual(
                english(spanish), spanish,
                f'{spanish!r} is not translated, so the English About '
                f'window reads Spanish')

    def test_the_links_are_the_ones_of_this_project(self):
        """Reports went to upstream, who do not maintain this (#591)."""
        self.line()
        about = FakeAboutWindow.built[0]
        metadata = ElementTree.parse(
            ROOT / 'com.github.bitteam.BackInTimeGNOME.metainfo.xml')
        urls = {url.get('type'): url.text for url in metadata.findall('url')}
        self.assertEqual(metadata.findtext('developer/name'),
                         about.kwargs['developer_name'])
        self.assertEqual(urls['homepage'], about.kwargs['website'])
        self.assertEqual(urls['bugtracker'], about.kwargs['issue_url'])
        self.assertIn('https://github.com/bit-team/backintime',
                      about.links.values(), 'upstream lost its credit')

    def test_bit_version_is_no_longer_dead_code(self):
        """What the issue was about: a function called from nowhere.

        Checked in the sources rather than by mocking, because a mocked
        call proves the test calls it, not the app.
        """
        callers = []
        for path in sorted((ROOT / 'bitgnome').glob('*.py')):
            for number, text in enumerate(
                    path.read_text(encoding='utf-8').splitlines(), 1):
                if 'bit_version' not in text:
                    continue
                if text.strip().startswith(('def ', '#', '"""')):
                    continue
                callers.append(f'{path.name}:{number}')
        self.assertNotEqual(
            callers, [],
            'bit_version() is still called from nowhere: either use it or '
            'delete it, but do not keep it')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ABOUT_ENGINE_TESTS_PASSED')
    else:
        raise SystemExit(1)
