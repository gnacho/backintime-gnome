#!/usr/bin/env python3
"""Build the website: one static page per language, from one template.

    python3 web/build.py [--out web/dist]

The Spanish original lives in src/template.html and doubles as the key; each
src/i18n/<language>.json maps it to its translation. A missing or stale key
stops the build, so a page can never ship half translated.
"""
import argparse
import hashlib
import html
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / 'src'
SITE = 'https://backintime.cloudless.club'
REPO = 'https://github.com/gnacho/backintime-gnome'
LINKS = {
    'releases': REPO + '/releases/latest',
    'engine': 'https://github.com/bit-team/backintime',
    'issues': REPO + '/issues',
}
GOAT = 'https://stats.backintime.cloudless.club'
UMAMI_ID = 'f96db361-9a56-4991-a044-afe78937d875'
UMAMI_HASH = ('sha384-FeSgFWhRpNmUWqmtRLZpDSRTuxgovbVqlyM0OaJpq2IanhF2u3xjYziXsy'
              'XR9Kg/')

# file name, html lang, path, og:locale, own name
LANGUAGES = [
    ('en', 'en', '/', 'en_US', 'English'),
    ('es', 'es', '/es/', 'es_ES', 'Español'),
    ('de', 'de', '/de/', 'de_DE', 'Deutsch'),
    ('fr', 'fr', '/fr/', 'fr_FR', 'Français'),
    ('it', 'it', '/it/', 'it_IT', 'Italiano'),
    ('nl', 'nl', '/nl/', 'nl_NL', 'Nederlands'),
    ('pl', 'pl', '/pl/', 'pl_PL', 'Polski'),
    ('pt_BR', 'pt-BR', '/pt-br/', 'pt_BR', 'Português (BR)'),
    ('sv', 'sv', '/sv/', 'sv_SE', 'Svenska'),
    ('tr', 'tr', '/tr/', 'tr_TR', 'Türkçe'),
    ('ru', 'ru', '/ru/', 'ru_RU', 'Русский'),
    ('uk', 'uk', '/uk/', 'uk_UA', 'Українська'),
    ('ja', 'ja', '/ja/', 'ja_JP', '日本語'),
    ('zh_CN', 'zh-CN', '/zh-cn/', 'zh_CN', '简体中文'),
]
REVIEWED = ('es', 'en')
MACHINE_NOTE = ('Esta página es una traducción automática. Si algo suena mal, '
                '<a>avísanos</a>.')
DESCRIPTION = ('Protege tus fotos, documentos y archivos personales, y '
               'recupéralos si algo falla. Copias de seguridad para GNOME.')
# Filled in by the build; everything else between braces is a text.
BUILT = {'code', 'url', 'alternates', 'og_locale', 'site', 'slug', 'version',
         'jsonld', 'lang_name', 'lang_links', 'machine_note', 'js_texts',
         'analytics'}


def template_keys(template):
    """Texts the template asks for, without their link suffix."""
    found = re.findall(r'\{\{(.+?)\}\}', template)
    return {k.split('|a=')[0] for k in found if k not in BUILT}


def script_keys(script, known):
    """Texts site.js asks for: every known text it holds between quotes."""
    return {key for key in known if f"'{key}'" in script}


def load_texts():
    texts = {'es': None}
    for name, *_ in LANGUAGES:
        if name != 'es':
            path = SRC / 'i18n' / (name + '.json')
            texts[name] = json.loads(path.read_text(encoding='utf-8'))
    texts['es'] = {key: key for key in texts['en']}
    return texts


def problems(texts, template, script):
    """Everything that would make a page wrong, as readable lines."""
    wanted = template_keys(template) | {MACHINE_NOTE}
    wanted |= script_keys(script, texts['en'])
    out = []
    for name, table in texts.items():
        for key in sorted(wanted - set(table)):
            out.append(f'{name}: missing {key[:60]!r}')
        for key in sorted(set(table) - wanted):
            out.append(f'{name}: unused {key[:60]!r}')
        for key, value in table.items():
            marks = r'</?a>|\{\w+\}'
            if sorted(re.findall(marks, key)) != sorted(
                    re.findall(marks, value)):
                out.append(f'{name}: tags or placeholders differ in '
                           f'{key[:60]!r}')
            if not value.strip():
                out.append(f'{name}: empty {key[:60]!r}')
            if re.search('[\u2013\u2014\u2015]', value):
                out.append(f'{name}: dash in {key[:60]!r}')
    return out


def page(template, language, table, version, script):
    name, code, path, og_locale, own_name = language

    def text(key):
        key, _, link = key.partition('|a=')
        value = html.escape(table[key], quote=True)
        if link:
            value = value.replace('&lt;a&gt;', f'<a href="{LINKS[link]}">')
            value = value.replace('&lt;/a&gt;', '</a>')
        return value

    url = SITE + path
    alternates = [f'<link rel="alternate" hreflang="{c}" href="{SITE}{p}">'
                  for _, c, p, _, _ in LANGUAGES]
    alternates.append(
        f'<link rel="alternate" hreflang="x-default" href="{SITE}/">')
    links = ''.join(
        f'<a href="{p}" hreflang="{c}" lang="{c}"'
        + (' aria-current="page"' if c == code else '') + f'>{n}</a>'
        for _, c, p, _, n in LANGUAGES)
    note = ''
    if name not in REVIEWED:
        note = f'<span class="mt">{text(MACHINE_NOTE + "|a=issues")}</span>'
    jsonld = {
        '@context': 'https://schema.org',
        '@type': 'SoftwareApplication',
        'name': 'Back In Time for GNOME',
        'description': table[DESCRIPTION],
        'url': url,
        'inLanguage': code,
        'image': f'{SITE}/assets/og-{name}.jpg',
        'applicationCategory': 'UtilitiesApplication',
        'operatingSystem': 'Linux',
        'license': 'https://www.gnu.org/licenses/old-licenses/gpl-2.0.html',
        'downloadUrl': LINKS['releases'],
        'sameAs': REPO,
        'isBasedOn': LINKS['engine'],
        'offers': {'@type': 'Offer', 'price': '0', 'priceCurrency': 'EUR'},
        'author': {'@type': 'Person', 'name': 'gnacho',
                   'url': 'https://github.com/gnacho'},
    }
    js_texts = {k: table[k] for k in sorted(script_keys(script, table))}
    analytics = (f'<script data-goatcounter="{GOAT}/count" async '
                 f'src="{GOAT}/count.js"></script>\n'
                 '<script defer src="https://stat.domatix.com/script.js" '
                 f'data-website-id="{UMAMI_ID}" integrity="{UMAMI_HASH}" '
                 'crossorigin="anonymous"></script>')
    built = {
        'code': code, 'url': url, 'alternates': '\n'.join(alternates),
        'og_locale': og_locale, 'site': SITE, 'slug': name,
        'version': version, 'lang_name': own_name, 'lang_links': links,
        'machine_note': note, 'analytics': analytics,
        'jsonld': json.dumps(jsonld, ensure_ascii=False).replace('<', '\\u003c'),
        'js_texts': json.dumps(js_texts, ensure_ascii=False).replace(
            '<', '\\u003c'),
    }
    return re.sub(r'\{\{(.+?)\}\}',
                  lambda m: built[m[1]] if m[1] in BUILT else text(m[1]),
                  template)


def sitemap():
    alternates = ''.join(
        f'<xhtml:link rel="alternate" hreflang="{c}" href="{SITE}{p}"/>'
        for _, c, p, _, _ in LANGUAGES)
    alternates += (f'<xhtml:link rel="alternate" hreflang="x-default" '
                   f'href="{SITE}/"/>')
    urls = '\n'.join(f'<url><loc>{SITE}{p}</loc>{alternates}</url>'
                     for _, _, p, _, _ in LANGUAGES)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
            f'{urls}\n</urlset>\n')


def build(out):
    template = (SRC / 'template.html').read_text(encoding='utf-8')
    script = (SRC / 'site.js').read_text(encoding='utf-8')
    boot = (SRC / 'boot.js').read_text(encoding='utf-8')
    css = (SRC / 'site.css').read_text(encoding='utf-8')
    texts = load_texts()
    wrong = problems(texts, template, script)
    if wrong:
        raise SystemExit('\n'.join(wrong))
    pages = {c.lower(): p for _, c, p, _, _ in LANGUAGES}
    pages.update({'pt': '/pt-br/', 'zh': '/zh-cn/'})
    boot = boot.replace('/*pages*/{}', json.dumps(pages))
    icon = (SRC / 'favicon.svg').read_text(encoding='utf-8')
    version = hashlib.sha256(
        (script + boot + css + icon).encode()).hexdigest()[:8]

    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(SRC / 'assets', out / 'assets')
    shutil.copytree(SRC / 'fonts', out / 'fonts')
    for icon in ('favicon.svg', 'favicon.ico', 'apple-touch-icon.png'):
        shutil.copy(SRC / icon, out / icon)
    (out / 'site.js').write_text(script, encoding='utf-8')
    (out / 'boot.js').write_text(boot, encoding='utf-8')
    (out / 'site.css').write_text(css, encoding='utf-8')
    for language in LANGUAGES:
        target = out / language[2].strip('/') / 'index.html'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(page(template, language, texts[language[0]],
                               version, script), encoding='utf-8')
    (out / 'sitemap.xml').write_text(sitemap(), encoding='utf-8')
    (out / 'robots.txt').write_text(
        f'User-agent: *\nAllow: /\n\nSitemap: {SITE}/sitemap.xml\n',
        encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--out', type=Path, default=HERE / 'dist')
    args = parser.parse_args()
    build(args.out)
    print(f'{len(LANGUAGES)} pages in {args.out}', file=sys.stderr)
