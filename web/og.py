#!/usr/bin/env python3
"""Render src/assets/og-<language>.jpg, the preview shown when a page is shared.

    python3 web/build.py && uv run --with playwright web/og.py

Needs a Playwright browser (`playwright install firefox`). Run it again only
when the headline or the hero change; the results are committed.
"""
import functools
import http.server
import threading

from playwright.sync_api import sync_playwright

from build import HERE, LANGUAGES, SRC

STYLE = '''
.hero{min-height:630px!important;height:630px}#pause,#lang,.say .btn{display:none}
nav a:not(:first-child){display:none}nav{padding-top:34px}nav svg{width:54px}
nav a:first-child{font-size:26px}nav small{font-size:17px}
.say{width:600px;padding-bottom:60px}.say h1{font-size:56px}.say p{display:none}
.clock{width:360px;height:360px;margin:-180px}
*{animation-play-state:paused!important}
'''


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def main():
    server = http.server.ThreadingHTTPServer(
        ('127.0.0.1', 0),
        functools.partial(Quiet, directory=str(HERE / 'dist')))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'
    with sync_playwright() as p:
        browser = p.firefox.launch()
        page = browser.new_page(viewport={'width': 1200, 'height': 630},
                                locale='en-US')
        page.route(lambda url: not url.startswith(base),
                   lambda route: route.abort())
        for name, _, path, _, _ in LANGUAGES:
            page.goto(base + path)
            page.add_style_tag(content=STYLE)
            page.evaluate('document.fonts.ready')
            page.screenshot(path=SRC / 'assets' / f'og-{name}.jpg',
                            type='jpeg', quality=82)
        browser.close()


if __name__ == '__main__':
    main()
