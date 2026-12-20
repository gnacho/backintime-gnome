"""The engine sources the premise tests read, and where they come from.

Several tests here check a claim about an engine against that engine's
own code rather than against prose, which is the lesson of #302: that
bug was written from a stale comment instead of from the line below it.
The 2.0 engine is installed, so reading it is easy. The older two are
not installed anywhere, and the first version of this read 1.5.5 from

    /home/nacho/.opencode/workspace/temp/opencode-work/bit-155/common/config.py

skipping when it was absent. Two measured problems with that (#306).

**It is absent on CI**, so the one test that checks a premise against
the engine Debian ships never ran there, and a wrong premise would have
been reported as a pass.

**It expires.** That path is under a workspace whose contents are
deleted after seven days by a timer, so the test was going to start
skipping on the only machine where it ran, silently, about a week after
it was written.

So the sources are fetched from the upstream tags into a cache instead,
pinned by tag *and* by content hash. A tag that moves, a proxy that
rewrites, or a truncated download is then a loud failure rather than a
premise quietly read from the wrong file. The hashes were taken from
clones of the tags and verified against raw.githubusercontent.com:

    v1.5.5  common/config.py   fb85d688...
    v1.7.0  common/config.py   244ea3a1...
    v1.7.0  common/bitbase.py  44798f4e...

Nothing here downloads anything on import. ``fetch_engine_sources.py``
populates the cache and ``run_checks.py`` calls it once before the
suite.
"""
import hashlib
import os
from pathlib import Path

UPSTREAM = 'https://raw.githubusercontent.com/bit-team/backintime'

# version -> upstream tag. Only the engines that are not installable
# alongside the one under test are listed here.
TAGS = {
    '1.5.5': 'v1.5.5',
    '1.7.0': 'v1.7.0',
}

# (version, path in the engine tree) -> sha256 of that file at that tag.
HASHES = {
    ('1.5.5', 'common/config.py'):
        'fb85d688ac0dcad8d83e054fcfd340f7d79991ece375fa162cdc788977a82c0e',
    ('1.7.0', 'common/config.py'):
        '244ea3a1c0328cc177524a237e1c29282ebea8f5f023bfa947f36c699f41e213',
    ('1.7.0', 'common/bitbase.py'):
        '44798f4e4520e75d5a286a3ce0bcb7dffbcbc3a09628dd94133bd38bdd63a0e2',
}

# The engine under test is the installed one, read where it is rather
# than fetched: its version is whatever the machine has.
INSTALLED = Path('/usr/share/backintime')


def cache_root():
    """Where the fetched sources live.

    Inside the checkout by default, so a clone carries its own cache and
    nothing outside the repository is written to. Overridable for a
    builder that keeps its caches elsewhere.
    """
    override = os.getenv('BITGNOME_ENGINE_CACHE')
    if override:
        return Path(override)
    return Path(__file__).resolve().parent / '.engine-sources'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def cached_path(version, relative):
    return cache_root() / version / relative


def url_for(version, relative):
    return f'{UPSTREAM}/{TAGS[version]}/{relative}'


def problem(version, relative):
    """Why this source cannot be read, or None when it can.

    Answers a sentence rather than a boolean, because every caller shows
    it: a test that cannot read the engine has to say what is missing
    and how to get it, or it becomes the skip that #306 is about.
    """
    if version not in TAGS:
        return f'{version} is not a fetched engine'
    path = cached_path(version, relative)
    if not path.exists():
        return (f'{relative} of the {version} engine is not in the cache '
                f'({path}). Run tests/fetch_engine_sources.py, which '
                f'run_checks.py does on its own.')
    found = digest(path)
    wanted = HASHES.get((version, relative))
    if wanted and found != wanted:
        return (f'{path} does not match the {TAGS[version]} tag: expected '
                f'{wanted[:16]}, found {found[:16]}. Delete it and fetch '
                f'again; a premise read from the wrong file is worse than '
                f'one not read at all.')
    return None


def read(version, relative):
    """The text of an engine source, or a reason it cannot be read.

    Returns ``(text, problem)``: exactly one of the two is None, so the
    caller cannot accidentally treat a failure as empty source.
    """
    if version == '2.0':
        path = INSTALLED / relative
        if not path.exists():
            return None, (f'the installed engine has no {relative} at '
                          f'{path}, so there is nothing to check the '
                          f'premise against')
        return path.read_text(), None
    reason = problem(version, relative)
    if reason:
        return None, reason
    return cached_path(version, relative).read_text(), None


def read_or_fail(test, version, relative):
    """The source, or a failed assertion saying why it is missing.

    Deliberately not ``skipTest``. A premise test that skips reports a
    pass for a claim nobody checked, which is how #302 reached three
    releases.
    """
    text, reason = read(version, relative)
    test.assertIsNone(reason, reason)
    return text
