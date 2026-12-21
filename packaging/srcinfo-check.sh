#!/bin/sh
# Refuse a .SRCINFO that no longer matches the PKGBUILD beside it (#332).
#
# packaging/aur/.SRCINFO said 0.5.4-3 while the PKGBUILD said 0.5.9-1. The
# workflow that checks this had been failing on every run since v0.5.8 -
# eight in a row - and nobody looked, because it only runs on a pull
# request that touches the PKGBUILD or on a tag push, and because reading
# the first line of `gh pr checks` reports the other job.
#
# Nothing reached users: aurweb regenerates .SRCINFO on push and refuses
# an inconsistent one, so the AUR was right the whole time. The cost was a
# permanently red check, which reports nothing and hides the next failure
# of the same workflow.
#
# This is the shape #290 settled on for release notes: the condition lives
# where it cannot be skipped rather than in a rule somebody has to
# remember. "Remember to look at the workflows" was already the rule and
# it is the rule that failed.
#
# Usage: packaging/srcinfo-check.sh [directory]
set -eu

dir=${1:-$(cd "$(dirname "$0")/aur" && pwd)}
cd "$dir"

if [ ! -f PKGBUILD ]; then
    echo "no PKGBUILD in $dir" >&2
    exit 1
fi
if [ ! -f .SRCINFO ]; then
    echo "no .SRCINFO in $dir: run makepkg --printsrcinfo > .SRCINFO" >&2
    exit 1
fi

# makepkg refuses to run as root - exit 10, "Running makepkg as root is not
# allowed" - so being on Arch is not enough; the Arch workflow gets around
# it with `runuser -u builder`. Measured in a container rather than
# assumed, because under `set -eu` it would have aborted here with that
# message and nothing explaining which branch failed.
makepkg_usable=no
if command -v makepkg >/dev/null 2>&1 && [ "$(id -u)" -ne 0 ]; then
    makepkg_usable=yes
fi

# makepkg is the only thing that defines this file, so where it is usable
# the whole file is compared and there is nothing to argue about.
if [ "$makepkg_usable" = yes ]; then
    tmp=$(mktemp)
    trap 'rm -f "$tmp"' EXIT
    makepkg --printsrcinfo > "$tmp"
    if ! diff -u .SRCINFO "$tmp"; then
        echo >&2
        echo ".SRCINFO in $dir does not match its PKGBUILD" >&2
        echo "regenerate it: cd $dir && makepkg --printsrcinfo > .SRCINFO" >&2
        exit 1
    fi
    echo ".SRCINFO in $(basename "$dir"): matches the PKGBUILD"
    exit 0
fi

# Off Arch - the test suite runs on Ubuntu in CI - makepkg does not exist
# or cannot be used, and reimplementing it is not worth the divergence.
# The PKGBUILD is
# sourced instead and only the fields that can drift between a release and
# the file are compared. Every field that has ever gone stale here is in
# this list; it is a narrower claim than makepkg's and says so.
if ! command -v bash >/dev/null 2>&1; then
    echo "no usable makepkg and no bash: cannot read $dir/PKGBUILD" >&2
    exit 1
fi

scalars='pkgver pkgrel pkgdesc url'
arrays='source sha256sums depends makedepends optdepends'

bash -c '
    set -eu
    # shellcheck disable=SC1091
    . ./PKGBUILD
    for name in '"$scalars"'; do
        eval "value=\${$name-}"
        printf "scalar\t%s\t%s\n" "$name" "$value"
    done
    for name in '"$arrays"'; do
        eval "items=(\${$name[@]+\"\${$name[@]}\"})"
        for item in ${items[@]+"${items[@]}"}; do
            printf "array\t%s\t%s\n" "$name" "$item"
        done
    done
' > "$PWD/.srcinfo-check-fields"
# shellcheck disable=SC2064
trap "rm -f '$PWD/.srcinfo-check-fields'" EXIT

status=0
while IFS="$(printf '\t')" read -r kind key value; do
    [ -n "$key" ] || continue
    if [ "$kind" = scalar ]; then
        have=$(sed -n "s/^[[:space:]]*$key = //p" .SRCINFO)
        if [ "$have" != "$value" ]; then
            echo "$key: PKGBUILD says '$value', .SRCINFO says '$have'" >&2
            status=1
        fi
    elif ! grep -qxF "$(printf '\t%s = %s' "$key" "$value")" .SRCINFO; then
        echo "$key: '$value' is in the PKGBUILD and not in .SRCINFO" >&2
        status=1
    fi
done < .srcinfo-check-fields

# The other direction, for the arrays: a dependency dropped from the
# PKGBUILD has to leave the .SRCINFO too, and comparing the counts catches
# that without having to know which one went.
for key in $arrays; do
    mine=$(awk -F'\t' -v k="$key" '$2 == k' .srcinfo-check-fields | wc -l)
    theirs=$(grep -c "^[[:space:]]*$key = " .SRCINFO || true)
    if [ "$mine" -ne "$theirs" ]; then
        echo "$key: $mine in the PKGBUILD, $theirs in .SRCINFO" >&2
        status=1
    fi
done

if [ "$status" -ne 0 ]; then
    echo >&2
    echo ".SRCINFO in $dir does not match its PKGBUILD" >&2
    echo "regenerate it on an Arch machine:" >&2
    echo "  cd $dir && makepkg --printsrcinfo > .SRCINFO" >&2
    exit 1
fi

echo ".SRCINFO in $(basename "$dir"): matches the PKGBUILD on the fields" \
     "that can drift (no usable makepkg, so not a full comparison)"
