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
pinned by tag *and* by content hash in ``engine-sources.lock``. A tag
that moves, a proxy that rewrites, or a truncated download is then a
loud failure rather than a premise quietly read from the wrong file.
The first three hashes were taken from clones of the tags and verified
against raw.githubusercontent.com, which agreed byte for byte; the rest
were recorded from the same tags with ``--refresh`` and reviewed as a
diff.

Every engine module the surface inventory reads is pinned, not just the
three the schedule premise needed, because the inventory in
``test_engine_surface.py`` answers "is this name in all three engines"
and has to read all three engines to do it (#312).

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

# The list grew from three files to every engine module the surface
# inventory reads, so it lives in a lock file next to this one rather
# than inline: a tag that moved then shows up as a reviewable diff of
# hashes instead of as an edit buried in a Python literal.
LOCK = Path(__file__).resolve().parent / 'engine-sources.lock'


def _read_lock():
    """(version, path) -> sha256, out of engine-sources.lock."""
    pinned = {}
    for number, line in enumerate(
            LOCK.read_text().splitlines(), start=1):
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        fields = line.split()
        if len(fields) != 3:
            raise ValueError(
                f'{LOCK}:{number}: expected "version path sha256", '
                f'found {len(fields)} fields')
        version, relative, sha = fields
        pinned[(version, relative)] = sha
    return pinned


# (version, path in the engine tree) -> sha256 of that file at that tag.
HASHES = _read_lock()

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
