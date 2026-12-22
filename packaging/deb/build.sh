#!/bin/sh
# Build the .deb inside a Debian container.
#
# Not built by hand with ar and tar: a package the distribution's own
# tools never touched is a package nobody has checked. Everything that
# decides the layout lives here, so the deb and the rpm can be compared
# side by side.
#
# Usage: packaging/deb/build.sh [output-directory]
set -eu

# 2: a re-package of the same code, not a new one. 0.7.0-1's PKGBUILD
# fetched a commit the v0.7.0 tag does not point at, so the package
# could not be checked against the release (#382); naming the right
# commit changes the AUR package's definition and costs a revision.
# Nothing in this format's own definition changed, and the number
# moves anyway because it is one number for all three: a user
# comparing what they have with what is published cannot do it when
# the revision means a different thing per distribution.
REVISION=2
IMAGE=${IMAGE:-docker.io/library/debian:stable-slim}
ENGINE=${ENGINE:-podman}

root=$(cd "$(dirname "$0")/../.." && pwd)
out=${1:-$root/packaging/deb/out}
version=$(sed -n "s/^__version__ = '\(.*\)'/\1/p" "$root/bitgnome/__init__.py")

if [ -z "$version" ]; then
    echo "cannot read the version out of bitgnome/__init__.py" >&2
    exit 1
fi

# Before anything is built, not after: a package that exists is a package
# that can be published by hand (#290).
sh "$root/packaging/release-notes-check.sh" "$version"

mkdir -p "$out"
echo "building backintime-gnome ${version}-${REVISION} in $IMAGE"

# The source tree goes in read-only: the build writes to /out and
# nowhere else, so a failed run cannot leave anything behind in the
# checkout.
"$ENGINE" run --rm \
    -v "$root:/src:ro" \
    -v "$out:/out" \
    -e "VERSION=$version" \
    -e "REVISION=$REVISION" \
    "$IMAGE" /bin/sh -eu -c '
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends dpkg-dev gettext >/dev/null

pkg=backintime-gnome
stage=/tmp/stage
share=$stage/usr/share/$pkg

mkdir -p "$share" "$stage/usr/bin" "$stage/DEBIAN" \
         "$stage/usr/share/applications" "$stage/usr/share/metainfo" \
         "$stage/usr/share/icons/hicolor/scalable/apps" \
         "$stage/usr/share/icons/hicolor/128x128/apps" \
         "$stage/usr/share/doc/$pkg"

cp -a /src/bitgnome "$share/"
find "$share" -name __pycache__ -prune -exec rm -rf {} +

install -Dm755 /src/backintime-gnome "$stage/usr/bin/$pkg"
install -Dm644 /src/com.github.bitteam.BackInTimeGNOME.desktop \
    "$stage/usr/share/applications/com.github.bitteam.BackInTimeGNOME.desktop"
install -Dm644 /src/com.github.bitteam.BackInTimeGNOME.metainfo.xml \
    "$stage/usr/share/metainfo/com.github.bitteam.BackInTimeGNOME.metainfo.xml"
install -Dm644 /src/icons/rewind.svg \
    "$stage/usr/share/icons/hicolor/scalable/apps/rewind.svg"
install -Dm644 /src/icons/rewind-128.png \
    "$stage/usr/share/icons/hicolor/128x128/apps/rewind.png"
install -Dm644 /src/LICENSE "$stage/usr/share/doc/$pkg/copyright"

for catalogue in /src/po/*.po; do
    lang=$(basename "$catalogue" .po)
    mkdir -p "$stage/usr/share/locale/$lang/LC_MESSAGES"
    msgfmt --output-file="$stage/usr/share/locale/$lang/LC_MESSAGES/$pkg.mo" \
        "$catalogue"
done

printf "%s (%s-%s) unstable; urgency=low\n\n  * Release %s. See the GitHub release notes.\n\n -- gnacho <hnacho@proton.me>  %s\n" \
    "$pkg" "$VERSION" "$REVISION" "$VERSION" "$(date -R)" \
    > "$stage/usr/share/doc/$pkg/changelog"
gzip -9n "$stage/usr/share/doc/$pkg/changelog"

# Deliberately not declaring "which" here, unlike the Arch and Fedora
# definitions. The engine runs that binary while being imported, which
# breaks the app completely where it is absent (#260), but Debian has no
# package by that name: /usr/bin/which is an alternative provided by
# debianutils, which is Essential and therefore never declared. Measured
# on trixie: dpkg -S finds no owner, debianutils 5.23.2 is installed,
# and the engine imports. Listing a package that does not exist would
# make the .deb uninstallable, which is the opposite of a fix.
# A control file cannot carry comments, so this note lives here.
sed -e "s/@VERSION@/$VERSION/" -e "s/@REVISION@/$REVISION/" \
    /src/packaging/deb/control.in > "$stage/DEBIAN/control"

# Byte-compiled on install rather than shipped: the .pyc records the
# build path and the Python version, and neither is ours to guess.
cat > "$stage/DEBIAN/postinst" <<POSTINST
#!/bin/sh
set -e
if [ "\$1" = configure ]; then
    py3compile -p backintime-gnome /usr/share/backintime-gnome 2>/dev/null || true
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database -q /usr/share/applications || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -qtf /usr/share/icons/hicolor || true
    fi
fi
POSTINST

cat > "$stage/DEBIAN/prerm" <<PRERM
#!/bin/sh
set -e
if [ "\$1" = remove ] || [ "\$1" = upgrade ]; then
    py3clean -p backintime-gnome /usr/share/backintime-gnome 2>/dev/null || true
fi
PRERM

chmod 755 "$stage/DEBIAN/postinst" "$stage/DEBIAN/prerm"
find "$stage/usr" -type d -exec chmod 755 {} +
chown -R root:root "$stage"

dpkg-deb --build --root-owner-group "$stage" \
    "/out/${pkg}_${VERSION}-${REVISION}_all.deb" >/dev/null
'

echo "wrote $out/backintime-gnome_${version}-${REVISION}_all.deb"
