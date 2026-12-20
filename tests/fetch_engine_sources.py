#!/usr/bin/env python3
"""Fill the cache the premise tests read the older engines from.

Downloads the handful of files listed in ``engine_sources.py`` from the
upstream tags and verifies each against its recorded hash. Already
cached files are left alone, so this is cheap to call before every run
and needs the network only once per checkout.

Exits non-zero when something could not be fetched or did not verify,
and says which. CI runs it as its own step for that reason: a failure to
get the sources is reported as a failure to get the sources, rather than
as a test that quietly stopped checking anything (#306).
"""
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import engine_sources as src  # noqa: E402


def fetch(version, relative):
    target = src.cached_path(version, relative)
    if src.problem(version, relative) is None:
        print(f'  {version}/{relative}: already cached')
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    url = src.url_for(version, relative)
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            payload = response.read()
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f'  {version}/{relative}: {url} could not be read: {exc}')
        return False
    # Written before verifying so that a mismatch can be looked at rather
    # than guessed about, then removed: a file that does not verify must
    # not be left where a test would read it as the engine.
    target.write_bytes(payload)
    reason = src.problem(version, relative)
    if reason:
        target.unlink(missing_ok=True)
        print(f'  {version}/{relative}: {reason}')
        return False
    print(f'  {version}/{relative}: fetched from {src.TAGS[version]}')
    return True


def main():
    print('engine sources for the premise tests:')
    ok = True
    for version, relative in sorted(src.HASHES):
        ok = fetch(version, relative) and ok
    if not ok:
        print('ENGINE_SOURCES_INCOMPLETE')
        return 1
    print('ENGINE_SOURCES_READY')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
