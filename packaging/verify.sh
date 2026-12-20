#!/bin/sh
# Install a built package in a clean container of its own distribution
# and start the app.
#
# This is the part that makes the packages more than files with the right
# extension: the dependencies are resolved by the distribution's own
# package manager, from its own repositories, and then the window is
# actually opened under Xvfb. A package that installs but cannot start
# has not been verified.
#
# Usage: packaging/verify.sh deb|rpm|arch|arch-aur
#
# arch-aur is the slow one: it builds backintime-cli from the AUR inside
# the container, which is the engine an Arch user actually installs, and
# not the 2.0 package built here. Run it before a release and before an
# AUR push. It found #248 the first time it was ever run.
set -eu

ENGINE=${ENGINE:-podman}
root=$(cd "$(dirname "$0")/.." && pwd)
kind=${1:-}
mounts=''

case "$kind" in
    deb)
        image=${IMAGE:-docker.io/library/debian:stable-slim}
        out=$root/packaging/deb/out
        libdir=/usr/share/backintime-gnome
        install_cmd='apt-get update -qq
            apt-get install -y -qq --no-install-recommends \
                /pkg/$(cd /pkg && ls *.deb) xvfb xauth x11-utils dbus-x11 \
                adwaita-icon-theme >/dev/null'
        ;;
    rpm)
        image=${IMAGE:-docker.io/library/fedora:latest}
        out=$root/packaging/rpm/out
        libdir=/usr/share/backintime-gnome
        # xwininfo by path, not by package name: the package that used to
        # carry it (xorg-x11-utils) is gone from Fedora 45.
        install_cmd='dnf install -y -q /pkg/$(cd /pkg && ls *.rpm) \
            xorg-x11-server-Xvfb xorg-x11-xauth /usr/bin/xwininfo dbus-x11 \
            adwaita-icon-theme >/dev/null'
        ;;
    arch)
        # The package that has actually been published, and the one #236
        # was fixed in by inference because this script did not cover it.
        # python-cairo is an optdepend of python-gobject here, so a
        # developer machine nearly always has it for some unrelated
        # reason and an incomplete depends() array looks fine locally.
        image=${IMAGE:-docker.io/library/archlinux:latest}
        out=$root/packaging/aur
        libdir=/usr/lib/backintime-gnome
        # The engine is not in the official repositories, so the locally
        # built backintime-cli-2.0 goes in with it. It is given to pacman
        # as a package, not copied into place, so pacman still has to
        # satisfy every declared dependency of both from the repos.
        engine_out=$root/packaging/backintime-cli-2.0
        engines=$(ls "$engine_out"/*.pkg.tar.zst 2>/dev/null || true)
        if [ -z "$engines" ]; then
            echo "no engine package in $engine_out: run makepkg there first" >&2
            exit 1
        fi
        if [ "$(echo "$engines" | wc -l)" -ne 1 ]; then
            echo "more than one engine package in $engine_out, so the app" >&2
            echo "would be tested against whichever one sorts last:" >&2
            echo "$engines" >&2
            exit 1
        fi
        mounts="-v $engine_out:/engine:ro"
        install_cmd='echo "--- installing"; ls -1 /engine/*.pkg.tar.zst /pkg/*.pkg.tar.zst
            pacman -Sy --noconfirm >/dev/null
            pacman -U --noconfirm /engine/*.pkg.tar.zst /pkg/*.pkg.tar.zst \
                >/dev/null
            pacman -S --noconfirm --needed xorg-server-xvfb \
                xorg-xauth xorg-xwininfo dbus adwaita-icon-theme >/dev/null'
        ;;
    arch-aur)
        # Same package, the other engine. Everything verified so far on
        # Arch was verified against backintime-cli-2.0, built here, while
        # every user installs 1.7.0 from the AUR. That difference is not
        # cosmetic: the two offer different snapshot modes, and the claim
        # that encryption needs 2.0 survived four releases because this
        # configuration was never tested (#248).
        image=${IMAGE:-docker.io/library/archlinux:latest}
        out=$root/packaging/aur
        libdir=/usr/lib/backintime-gnome
        # backintime-cli is a split package there and its own AUR
        # repository is empty: the PKGBUILD lives in the backintime
        # pkgbase, which is a dead end worth not rediscovering.
        install_cmd='pacman -Sy --noconfirm >/dev/null
            pacman -S --noconfirm --needed base-devel git sudo >/dev/null
            useradd -m builder
            echo "builder ALL=(ALL) NOPASSWD: ALL" >/etc/sudoers.d/builder
            echo "--- building backintime-cli from the AUR"
            su - builder -c "git clone -q https://aur.archlinux.org/backintime.git \
                && cd backintime && grep -E \"^pkgver\" PKGBUILD \
                && makepkg -si --noconfirm" >/tmp/engine.log 2>&1 \
                || { tail -25 /tmp/engine.log; exit 1; }
            grep -E "^pkgver" /tmp/engine.log
            pacman -Q backintime-cli
            echo "--- installing"; ls -1 /pkg/*.pkg.tar.zst
            pacman -U --noconfirm /pkg/*.pkg.tar.zst >/dev/null
            pacman -S --noconfirm --needed xorg-server-xvfb \
                xorg-xauth xorg-xwininfo dbus adwaita-icon-theme >/dev/null'
        ;;
    *)
        echo "usage: $0 deb|rpm|arch|arch-aur" >&2
        exit 2
        ;;
esac

case "$kind" in
    arch|arch-aur)
          built=$(ls "$out"/*.pkg.tar.zst 2>/dev/null || true)
          hint="run makepkg in packaging/aur first" ;;
    *)    built=$(ls "$out" 2>/dev/null || true)
          hint="run packaging/$kind/build.sh first" ;;
esac
if [ -z "$built" ]; then
    echo "nothing built in $out: $hint" >&2
    exit 1
fi
# Exactly one, or the wrong package gets verified while the report names
# the build you had in mind. Found the hard way: two builds were sitting
# in packaging/aur and the older one was the one under test.
count=$(echo "$built" | wc -l)
if [ "$count" -ne 1 ]; then
    echo "$count packages in $out, so it is not clear which one is under" >&2
    echo "test. Remove the ones you are not verifying:" >&2
    echo "$built" >&2
    exit 1
fi

echo "verifying the $kind in $image"

# shellcheck disable=SC2086  # mounts is a deliberate word-split list
"$ENGINE" run --rm -v "$out:/pkg:ro" $mounts "$image" /bin/sh -eu -c "
$install_cmd

echo \"--- what the engine resolved to\"
test -f /usr/share/backintime/common/config.py \\
    && echo 'engine: /usr/share/backintime/common/config.py' \\
    || { echo 'engine: MISSING'; exit 1; }

echo \"--- the launcher finds the code\"
head -c 0 /usr/bin/backintime-gnome
python3 - <<'PROBE'
import subprocess
out = subprocess.run(['python3', '-c', '''
import sys
sys.argv = [\"backintime-gnome\"]
sys.path.insert(0, \"$libdir\")
import bitgnome
print(\"version:\", bitgnome.__version__)
from bitgnome import backend
backend._locate_common()
print(\"engine import error:\", backend._IMPORT_ERROR)
print(\"config module:\", getattr(backend.config, \"__file__\", None))
# And then act on it. Every run printed those two lines and passed
# regardless, so three releases were signed off on Arch and Fedora
# packages whose engine had never loaded: the app starts, maps a
# window, and cannot read a profile or list a snapshot (#259).
# No escape sequences in here, not even in a comment: this source is
# nested inside a Python string inside a double-quoted shell string, so
# a backslash-n becomes a real newline and breaks the literal it is in.
if backend._IMPORT_ERROR is not None or backend.config is None:
    raise SystemExit(
        \"the engine did not import, so there is nothing behind the \"
        \"window: it cannot read a profile, list a snapshot or run a \"
        \"backup\")
# Which modes this engine offers, because that is what the app changes
# its behaviour on, and the numbers do not predict it: 1.5.5 has no
# gocryptfs, 1.7.0 has it over local paths only, 2.0 dropped EncFS.
# Defensive: building a Config must not be what fails a verification.
try:
    print(\"modes:\", list(backend.config.Config().SNAPSHOT_MODES))
except Exception as problem:
    print(\"modes: unavailable:\", problem)
'''], capture_output=True, text=True)
print(out.stdout.strip())
if out.returncode:
    print(out.stderr.strip()[-600:])
    raise SystemExit(1)
PROBE

echo \"--- the app can actually copy a file\"
# The fourth gate, and the pattern that produced the other three: it
# installs, so it has to start; it starts, so it has to draw; it draws,
# so the engine has to load; the engine loads, so it has to copy
# something (#267). Driven through the frontend's own Backend, with a
# local profile, one folder, one file, and the file read back out of the
# snapshot: a snapshot directory that exists is worth as little as a
# window that exists.
# Same rule as the probe above: no escape sequences in this source.
cat > /tmp/smoke.py <<'SMOKE'
import pathlib
import sys

sys.argv = ['backintime-gnome']
sys.path.insert(0, '$libdir')

from bitgnome import backend

CANARY = 'the file that has to come back'

backend._locate_common()
source = pathlib.Path('/tmp/smoke-source')
source.mkdir(parents=True, exist_ok=True)
(source / 'canary.txt').write_text(CANARY)
destination = pathlib.Path('/tmp/smoke-dest')
destination.mkdir(parents=True, exist_ok=True)

store = backend.Backend()
profile = store.create_profile('smoke')
store.set_current_profile(profile)
store.set_destination_path(str(destination))
store.cfg.setInclude([(str(source), 0)])
store.cfg.save()
print('profile:', profile, 'mode:', store.profile_mode())

error = store.take_snapshot()
print('backup error:', error)
if error is not None:
    raise SystemExit(error)

# Assert the snapshot, not the return value: finishing without an error
# and producing nothing is a state the backend already has to handle.
snapshots = [sid.path() for sid in store.list_snapshots()]
print('snapshots:', snapshots)
if not snapshots:
    raise SystemExit('the backup reported success and produced no snapshot')

copies = list(pathlib.Path(snapshots[0]).rglob('canary.txt'))
print('the file inside the snapshot:', [str(path) for path in copies])
if not copies:
    raise SystemExit('the snapshot exists and the file is not in it')
restored = copies[0].read_text()
print('read back:', repr(restored))
if restored != CANARY:
    raise SystemExit('the file came back different')
SMOKE
python3 /tmp/smoke.py

echo \"--- the app starts and opens a window\"
cat > /tmp/start.py <<'START'
import os
import signal
import subprocess
import sys
import time

# Start it the way a user would, through the installed launcher, and
# give it long enough to build a window before asking X what exists.
app = subprocess.Popen(['/usr/bin/backintime-gnome'],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, env=dict(os.environ, GSK_RENDERER='cairo'))
time.sleep(14)
alive = app.poll() is None
windows = subprocess.run(['xwininfo', '-root', '-children'],
                         capture_output=True, text=True).stdout
named = [line.strip() for line in windows.splitlines()
         if '\"' in line and 'root window' not in line]
if alive:
    app.send_signal(signal.SIGTERM)
    try:
        app.wait(timeout=10)
    except subprocess.TimeoutExpired:
        app.kill()
output = (app.stdout.read() or '').strip()
print('still running after 14s:', alive)
print('X windows:', named or 'none')
if output:
    print('--- app output ---')
    print(output[-1200:])
if not alive:
    raise SystemExit('the app exited on its own')
if not named:
    raise SystemExit('the app never mapped a window')
# The timeline and the progress ring are drawn with Cairo. Without the
# pycairo bridge the app still starts and still maps a window, and both
# of them silently stay blank, so starting is not enough to check: the
# first run of the deb reported this four times and passed everything
# else.
if 'foreign struct converter' in output:
    raise SystemExit('the Cairo bridge is missing, so nothing custom-drawn '
                     'is painted: the timeline would be blank')
START
HOME=/root dbus-run-session -- xvfb-run -a python3 /tmp/start.py
echo \"VERIFIED_${kind}\"
"
