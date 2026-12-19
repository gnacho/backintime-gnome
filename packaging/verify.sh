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
# Usage: packaging/verify.sh deb|rpm
set -eu

ENGINE=${ENGINE:-podman}
root=$(cd "$(dirname "$0")/.." && pwd)
kind=${1:-}

case "$kind" in
    deb)
        image=${IMAGE:-docker.io/library/debian:stable-slim}
        out=$root/packaging/deb/out
        install_cmd='apt-get update -qq
            apt-get install -y -qq --no-install-recommends \
                /pkg/$(cd /pkg && ls *.deb) xvfb xauth x11-utils dbus-x11 \
                adwaita-icon-theme >/dev/null'
        ;;
    rpm)
        image=${IMAGE:-docker.io/library/fedora:latest}
        out=$root/packaging/rpm/out
        # xwininfo by path, not by package name: the package that used to
        # carry it (xorg-x11-utils) is gone from Fedora 45.
        install_cmd='dnf install -y -q /pkg/$(cd /pkg && ls *.rpm) \
            xorg-x11-server-Xvfb xorg-x11-xauth /usr/bin/xwininfo dbus-x11 \
            adwaita-icon-theme >/dev/null'
        ;;
    *)
        echo "usage: $0 deb|rpm" >&2
        exit 2
        ;;
esac

if [ -z "$(ls "$out" 2>/dev/null)" ]; then
    echo "nothing built in $out: run packaging/$kind/build.sh first" >&2
    exit 1
fi

echo "verifying the $kind in $image"

"$ENGINE" run --rm -v "$out:/pkg:ro" "$image" /bin/sh -eu -c "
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
sys.path.insert(0, \"/usr/share/backintime-gnome\")
import bitgnome
print(\"version:\", bitgnome.__version__)
from bitgnome import backend
backend._locate_common()
print(\"engine import error:\", backend._IMPORT_ERROR)
print(\"config module:\", getattr(backend.config, \"__file__\", None))
'''], capture_output=True, text=True)
print(out.stdout.strip())
if out.returncode:
    print(out.stderr.strip()[-600:])
    raise SystemExit(1)
PROBE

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
