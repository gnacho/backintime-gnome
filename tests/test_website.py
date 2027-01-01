"""The website ships in the same languages as the application, all complete.

Its pages are generated, so what can go wrong is a text added to the template
and not to the translations, a placeholder lost on the way, or a language the
application gained and the website did not.
"""
import re
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'web'))

import build  # noqa: E402

VOID = {'meta', 'link', 'input', 'br', 'img', 'hr'}


class Balance(HTMLParser):
    """Collects ids, local links and any tag closed out of order."""

    def __init__(self):
        super().__init__()
        self.stack, self.ids, self.links, self.wrong = [], set(), [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.ids.add(attrs['id'])
        for name in ('href', 'src'):
            if attrs.get(name, '').startswith(('/', '#')):
                self.links.append(attrs[name])
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.stack.pop()

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            self.wrong.append(tag)


class WebsiteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / 'dist'
        build.build(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_it_speaks_the_languages_of_the_application(self):
        app = {path.stem for path in (ROOT / 'po').glob('*.po')} | {'es'}
        self.assertEqual({name for name, *_ in build.LANGUAGES}, app)

    def test_every_page_is_whole(self):
        for name, code, path, _, _ in build.LANGUAGES:
            with self.subTest(language=name):
                text = (self.out / path.strip('/') / 'index.html').read_text(
                    encoding='utf-8')
                self.assertNotIn('{{', text)
                self.assertIn(f'<html lang="{code}">', text)
                self.assertIn(
                    f'<link rel="canonical" href="{build.SITE}{path}">', text)
                page = Balance()
                page.feed(text)
                self.assertEqual(page.wrong, [])
                self.assertEqual(page.stack, [])
                for link in page.links:
                    if link.startswith('#'):
                        self.assertIn(link[1:], page.ids)
                        continue
                    target = self.out / link.split('?')[0].lstrip('/')
                    if link.endswith('/'):
                        target /= 'index.html'
                    self.assertTrue(target.is_file(), link)
                preview = re.search(r'og:image" content="[^"]+(/assets/.+?)"',
                                    text)
                self.assertTrue(
                    (self.out / preview[1].lstrip('/')).is_file())

    def test_a_missing_text_and_a_lost_placeholder_are_reported(self):
        texts = {'en': {'Hola': 'Hi', 'Recuperar {f}': 'Restore',
                        build.MACHINE_NOTE: '<a>x</a>'},
                 'de': {'Recuperar {f}': '{f}',
                        build.MACHINE_NOTE: '<a>x</a>'}}
        wrong = '\n'.join(build.problems(texts, '{{Hola}}',
                                         "'Recuperar {f}'"))
        self.assertIn("de: missing 'Hola'", wrong)
        self.assertIn('en: tags or placeholders differ', wrong)
        self.assertEqual(len(wrong.splitlines()), 2)


if __name__ == '__main__':
    unittest.main()
