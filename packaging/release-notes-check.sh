#!/bin/sh
# Refuse to build a package for a version with no release notes (#290).
#
# v0.5.7 was tagged, packaged and published with no <release> entry for
# it in the AppStream metainfo, so GNOME Software showed a version
# history that stopped at 0.5.6. tests/test_metainfo.py checks exactly
# that and had been checking it correctly the whole time: after the
# version bump I ran three test files instead of the suite, so nothing
# ran it until the next day's work.
#
# "Remember to run the suite before tagging" was already the rule, and
# the rule is what failed. The packages are built on every release
# without exception - a release cannot happen without them - so the
# condition is attached to the build, where it holds by itself.
#
# Usage: packaging/release-notes-check.sh <version> [metainfo-path]
set -eu

version=${1:?no version given}
root=$(cd "$(dirname "$0")/.." && pwd)
metainfo=${2:-$root/com.github.bitteam.BackInTimeGNOME.metainfo.xml}

if [ ! -f "$metainfo" ]; then
    echo "no metainfo at $metainfo" >&2
    exit 1
fi

# The quotes are the point: 0.5.7 must not be satisfied by 0.5.7.1 or by
# a version named inside a paragraph of prose.
if ! grep -q "<release version=\"$version\"" "$metainfo"; then
    echo "no release notes for $version in $(basename "$metainfo")" >&2
    echo "add a <release version=\"$version\" date=\"...\"> entry with what" >&2
    echo "changed, or users who install it see a history that stops at the" >&2
    echo "previous version" >&2
    exit 1
fi

echo "release notes for $version: present"
