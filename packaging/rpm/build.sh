#!/bin/sh
# Build the .rpm inside a Fedora container.
#
# Built with rpmbuild in the distribution it targets, so the spec is
# checked by the same tooling Fedora itself would use, including the
# %check section that validates the desktop file and the metainfo.
#
# Usage: packaging/rpm/build.sh [output-directory]
set -eu

# 2: a re-package of the same code, not a new one. 0.7.0-1's PKGBUILD
# fetched a commit the v0.7.0 tag does not point at, so the package
# could not be checked against the release (#382); naming the right
# commit changes the AUR package's definition and costs a revision.
# Nothing in this format's own definition changed, and the number
# moves anyway because it is one number for all three: a user
# comparing what they have with what is published cannot do it when
# the revision means a different thing per distribution.
RELEASE=2
IMAGE=${IMAGE:-docker.io/library/fedora:latest}
ENGINE=${ENGINE:-podman}

root=$(cd "$(dirname "$0")/../.." && pwd)
out=${1:-$root/packaging/rpm/out}
version=$(sed -n "s/^__version__ = '\(.*\)'/\1/p" "$root/bitgnome/__init__.py")

if [ -z "$version" ]; then
    echo "cannot read the version out of bitgnome/__init__.py" >&2
    exit 1
fi

# Before anything is built, not after: a package that exists is a package
# that can be published by hand (#290).
sh "$root/packaging/release-notes-check.sh" "$version"

mkdir -p "$out"
echo "building backintime-gnome ${version}-${RELEASE} in $IMAGE"

# Read-only source tree: the build writes to /out and nowhere else.
"$ENGINE" run --rm \
    -v "$root:/src:ro" \
    -v "$out:/out" \
    -e "VERSION=$version" \
    -e "RELEASE=$RELEASE" \
    "$IMAGE" /bin/sh -eu -c '
dnf install -y -q rpm-build gettext libappstream-glib desktop-file-utils \
    >/dev/null

pkg=backintime-gnome
top=/tmp/rpmbuild
mkdir -p "$top/SPECS" "$top/BUILD" "$top/RPMS" "$top/SOURCES"

# A real tarball for %autosetup to unpack. Letting rpmbuild lay out its
# own build directory is the only thing that survives rpm versions: 4.20
# builds in %{name}-%{version}-build, so sources copied into
# %{_builddir} by hand end up beside the directory the build runs in.
stage=/tmp/src/$pkg-$VERSION
mkdir -p "$stage"
tar -C /src --exclude=.git --exclude=__pycache__ \
    --exclude=packaging/deb/out --exclude=packaging/rpm/out -cf - . \
    | tar -C "$stage" -xf -
tar -C /tmp/src -czf "$top/SOURCES/$pkg-$VERSION.tar.gz" "$pkg-$VERSION"

sed -e "s/@VERSION@/$VERSION/" -e "s/@RELEASE@/$RELEASE/" \
    -e "s/@DATE@/$(LC_ALL=C date +"%a %b %d %Y")/" \
    /src/packaging/rpm/$pkg.spec.in > "$top/SPECS/$pkg.spec"

rpmbuild --define "_topdir $top" -bb "$top/SPECS/$pkg.spec"

cp "$top"/RPMS/noarch/*.rpm /out/
'

echo "wrote $out/backintime-gnome-${version}-${RELEASE}.noarch.rpm"
