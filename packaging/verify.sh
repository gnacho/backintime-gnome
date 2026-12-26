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
                adwaita-icon-theme gocryptfs fuse3 cron >/dev/null'
        ;;
    rpm)
        image=${IMAGE:-docker.io/library/fedora:latest}
        out=$root/packaging/rpm/out
        libdir=/usr/share/backintime-gnome
        # xwininfo by path, not by package name: the package that used to
        # carry it (xorg-x11-utils) is gone from Fedora 45.
        install_cmd='dnf install -y -q /pkg/$(cd /pkg && ls *.rpm) \
            xorg-x11-server-Xvfb xorg-x11-xauth /usr/bin/xwininfo dbus-x11 \
            adwaita-icon-theme gocryptfs fuse3 cronie >/dev/null'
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
                xorg-xauth xorg-xwininfo dbus adwaita-icon-theme gocryptfs \
                fuse3 cronie >/dev/null'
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
                xorg-xauth xorg-xwininfo dbus adwaita-icon-theme gocryptfs \
                fuse3 cronie >/dev/null'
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

# The AUR is the only channel where this file is read, and it is read by
# aurweb rather than by anything here: it regenerates .SRCINFO on push and
# refuses an inconsistent one, so a stale copy in this repository is
# invisible until someone reads it. It was stale for five releases (#332).
# Attached to verification rather than to a rule, which is what #290
# settled on for the release notes and for the same reason.
case "$kind" in
    arch|arch-aur)
        sh "$root/packaging/srcinfo-check.sh" "$root/packaging/aur"
        ;;
esac

echo "verifying the $kind in $image"

# /dev/fuse and SYS_ADMIN are for the encrypted gate below. Measured,
# because the obstacle I assumed existed does not: with the device alone
# gocryptfs gets "fusermount3: mount failed: Operation not permitted",
# and with the capability it mounts in rootless podman.
# shellcheck disable=SC2086  # mounts is a deliberate word-split list
"$ENGINE" run --rm -v "$out:/pkg:ro" $mounts \
    --device /dev/fuse --cap-add SYS_ADMIN "$image" /bin/sh -eu -c "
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

echo \"--- the installed package carries notes for the version it installs\"
# v0.5.7 shipped with an AppStream history that stopped at 0.5.6, so
# GNOME Software had nothing to show for the version the user just got
# (#290). The builds refuse on this now, but the AUR builds from a tag
# without going through them, and a metainfo can be edited in the tree
# and still not be in the package. So the question is put to the
# installed file, about the installed version.
installed_version=\$(python3 -c \"
import sys
sys.argv = ['backintime-gnome']
sys.path.insert(0, '$libdir')
import bitgnome
print(bitgnome.__version__)\")
metainfo=/usr/share/metainfo/com.github.bitteam.BackInTimeGNOME.metainfo.xml
test -f \"\$metainfo\" || { echo \"no metainfo installed at \$metainfo\"; exit 1; }
if ! grep -q \"<release version=\\\"\$installed_version\\\"\" \"\$metainfo\"; then
    echo \"the package installs \$installed_version and its metainfo has no\"
    echo \"release entry for it, so the version history users see stops at\"
    echo \"whatever came before\"
    grep -o '<release version=\"[^\"]*\"' \"\$metainfo\" | head -3
    exit 1
fi
echo \"release notes for \$installed_version: present in the installed metainfo\"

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

# Can this app tell a mounted path from an unmounted one on this engine?
# It used to ask the engine tools.is_mounted(), which exists only on the
# 2.0 one. On the engines these packages install against, the call raised
# AttributeError, a bare except answered False, and every caller read
# that as nothing being mounted: encrypted stores were left mounted with
# their cleartext view readable while the log said the destination had
# been released (#288).
#
# Asked here rather than in the encrypted gate because it has nothing to
# do with encryption: it is one question put to whichever engine this
# package found. / is a mount point wherever this runs.
mounted = backend.Backend._still_mounted('/')
ordinary = backend.Backend._still_mounted('/tmp/smoke-source')
print('sees / as mounted:', mounted)
print('sees an ordinary directory as mounted:', ordinary)
if not mounted:
    raise SystemExit(
        'the app cannot see a mount that the kernel lists, so every '
        'unmount fallback will decide there is nothing to clear')
if ordinary:
    raise SystemExit(
        'the app calls an ordinary directory a mount point, so it will '
        'try to unmount things that were never mounted')
SMOKE
python3 /tmp/smoke.py

echo \"--- the encrypted setup, on whatever engine is installed\"
# The fifth gate (#273). Nothing had ever run the encrypted setup against
# a real engine: the unit tests mock the engine, which cannot catch an
# engine that renamed a parameter or moved a module. On its first run it
# found #274 on 1.7.0 and #276 on 2.0.
#
# Two outcomes, both asserted, neither of them a skip. Where the app can
# drive this engine's mounts it has to complete the whole round trip and
# leave no plaintext behind. Where it cannot, it has to decline in a
# sentence a person can read - that path is the one that used to raise
# ModuleNotFoundError. A gate that quietly stops running looks exactly
# like a gate that passes, which is how VERIFIED meant nothing for three
# releases (#259).
# Same rule as every block above: no escape sequences in this source.
cat > /tmp/crypt.py <<'CRYPT'
import pathlib
import sys

sys.argv = ['backintime-gnome']
sys.path.insert(0, '$libdir')

from bitgnome import backend

CANARY = 'the encrypted file that has to come back'
PASSWORD = 'a password nobody has to remember'

backend._locate_common()
print('the engine offers gocryptfs:', backend.supports_gocryptfs())
print('and we can drive it:', backend.can_set_up_gocryptfs())

source = pathlib.Path('/tmp/crypt-source')
source.mkdir(parents=True, exist_ok=True)
(source / 'secret.txt').write_text(CANARY)
destination = pathlib.Path('/tmp/crypt-dest')
destination.mkdir(parents=True, exist_ok=True)

store = backend.Backend()
profile = store.create_profile('crypt')
store.set_current_profile(profile)
store.cfg.setInclude([(str(source), 0)])
store.cfg.save()

if not backend.can_set_up_gocryptfs():
    try:
        store.setup_local_gocryptfs(str(destination), PASSWORD)
    except RuntimeError as refusal:
        print('declined:', refusal)
        # The refusal is the product here, so it gets read like one.
        for leak in ('MountManager', 'core_events', 'attribute', 'module'):
            if leak in str(refusal):
                raise SystemExit(
                    'the refusal leaks an implementation detail instead of '
                    'explaining anything: ' + str(refusal))
        # Two reasons, two owners, and naming the wrong one sends the
        # reader somewhere that cannot help them.
        #
        # Both languages are listed because the app answers in English
        # here: the source strings are Spanish msgids, en.po translates
        # them, and the container resolves to English. The previous
        # version of this check only looked for the Spanish wording, so
        # it could never fire on any engine - a gate that cannot fail.
        said = str(refusal).lower()
        blames_engine = ('implementa' in said or 'incluye' in said
                         or 'does not include' in said
                         or 'does not implement' in said)
        blames_app = ('aplicaci' in said or 'this app' in said)
        if backend.supports_gocryptfs():
            if blames_engine:
                raise SystemExit(
                    'the refusal blames the engine for something this engine '
                    'does, which sends the reader after a different engine')
        elif blames_app:
            raise SystemExit(
                'the refusal blames this app for an engine that has no '
                'gocryptfs at all, which leaves the reader waiting for a '
                'release that cannot help them')
        print('CRYPT_DECLINED_CLEANLY')
        raise SystemExit(0)
    raise SystemExit(
        'the setup reported success on an engine whose mounts this app '
        'cannot drive, which is worse than refusing')

store.setup_local_gocryptfs(str(destination), PASSWORD)
print('mode:', store.profile_mode())

# Leaving the password field blank on an already encrypted profile means
# keep the current one, and that depends on reading the stored password
# back. The app read it with a name only 2.0 has, so on Fedora changing
# anything about an encrypted profile without retyping the password
# reported an AttributeError as the reason encryption could not be
# prepared (#310). Which slot holds it differs between the local and the
# remote mode, so the answer is compared, not just its presence.
print('password slots this mode declares:', store.required_password_ids())
kept = store.encryption_password()
print('the stored password reads back:', kept == PASSWORD)
if kept != PASSWORD:
    raise SystemExit('the stored encryption password could not be read '
                     'back, so re-saving this profile with the password '
                     'field left blank would lose it')

error = store.take_snapshot()
print('backup error:', error)
if error is not None:
    raise SystemExit(error)

snapshots = [sid.path() for sid in store.list_snapshots()]
if not snapshots:
    raise SystemExit('the encrypted backup produced no snapshot')
copies = list(pathlib.Path(snapshots[0]).rglob('secret.txt'))
if not copies:
    raise SystemExit('the snapshot exists and the file is not in it')
restored = copies[0].read_text()
print('read back:', repr(restored))
if restored != CANARY:
    raise SystemExit('the encrypted file came back different')

# An encrypted backup that can be read with cat is not one. Unmount
# first, or this reads the plaintext view of the mount and passes.
store.release_mount()

# And releasing has to mean it. The app believed it had let go of the
# destination while the store was still mounted, because it asked an
# engine function that only one engine has whether anything was mounted
# (#288). The kernel is asked here instead of the app, so that the gate
# cannot agree with the app's own mistake.
kernel = pathlib.Path('/proc/self/mountinfo').read_text('utf-8')
left = [row.split()[4] for row in kernel.splitlines()
        if len(row.split()) > 4 and 'gocryptfs' in row]
print('mounts the kernel still lists:', left)
if left:
    raise SystemExit(
        'the app reported the destination released and the kernel still '
        'lists it as mounted at ' + left[0] + ', so its cleartext view '
        'outlives the app')
plain = []
for path in destination.rglob('*'):
    if not path.is_file():
        continue
    try:
        if CANARY in path.read_text(errors='ignore'):
            plain.append(str(path))
    except OSError:
        continue
print('plaintext copies in the destination:', plain)
if plain:
    raise SystemExit('the destination holds the file in plaintext')

# And the same round trip again with the shim gone, because nothing here
# had ever taken that path (#297). With the FUSE2 name provided the
# engine unmounts itself and the rescue in take_snapshot never runs,
# which is how that rescue stayed broken through three releases: it was
# found by hand, in a probe written for it, rather than by any gate. A
# machine whose temp directory cannot be written is in exactly this
# state, which is a real state and not a theoretical one (#287).
import os
import shutil
from bitgnome import legacy_mount

shim_dir = pathlib.Path('/tmp') / ('bitgnome-fuse-' + str(os.getuid()))
shim_link = shim_dir / 'fusermount'
if shim_link.is_symlink() or shim_link.exists():
    shim_link.unlink()
os.environ['PATH'] = os.pathsep.join(
    part for part in os.getenv('PATH', '').split(os.pathsep)
    if part != str(shim_dir))
# True means answered, so nothing rebuilds it underneath this check.
legacy_mount._SHIM_READY = True
# Printed rather than asserted: where FUSE2 is genuinely installed the
# engine's unmount works and this run proves less. The log says which
# kind of run it was instead of implying they are the same.
print('the engine can still find fusermount:',
      bool(shutil.which('fusermount')))

fallback_source = pathlib.Path('/tmp/fallback-source')
fallback_source.mkdir(parents=True, exist_ok=True)
(fallback_source / 'secret.txt').write_text(CANARY)
fallback_destination = pathlib.Path('/tmp/fallback-dest')
fallback_destination.mkdir(parents=True, exist_ok=True)

second = backend.Backend()
fallback_profile = second.create_profile('fallback')
second.set_current_profile(fallback_profile)
second.cfg.setInclude([(str(fallback_source), 0)])
second.cfg.save()
second.setup_local_gocryptfs(str(fallback_destination), PASSWORD)
fallback_error = second.take_snapshot()
print('backup error without the shim:', fallback_error)
if fallback_error is not None:
    raise SystemExit(
        'the engine unmount is unavailable and a backup that was written '
        'is reported as a failure: ' + str(fallback_error))

fallback_snapshots = [sid.path() for sid in second.list_snapshots()]
if not fallback_snapshots:
    raise SystemExit(
        'the backup reported success without the shim and is not listed, '
        'which is the pair of symptoms #288 was about')
fallback_copies = list(
    pathlib.Path(fallback_snapshots[0]).rglob('secret.txt'))
if not fallback_copies:
    raise SystemExit('the snapshot exists and the file is not in it')
if fallback_copies[0].read_text() != CANARY:
    raise SystemExit('the file came back different without the shim')

second.release_mount()
kernel = pathlib.Path('/proc/self/mountinfo').read_text('utf-8')
left = [row.split()[4] for row in kernel.splitlines()
        if len(row.split()) > 4 and 'gocryptfs' in row]
print('mounts the kernel still lists without the shim:', left)
if left:
    raise SystemExit(
        'with the engine unmount unavailable the rescue left the store '
        'mounted at ' + left[0] + ', so its cleartext view outlives the app')
plain = []
for path in fallback_destination.rglob('*'):
    if not path.is_file():
        continue
    try:
        if CANARY in path.read_text(errors='ignore'):
            plain.append(str(path))
    except OSError:
        continue
print('plaintext copies without the shim:', plain)
if plain:
    raise SystemExit('the destination holds the file in plaintext')
print('CRYPT_FALLBACK_OK')
print('CRYPT_OK')
CRYPT
python3 /tmp/crypt.py

echo \"--- a schedule, asked of crontab rather than of the app\"
# The sixth gate (#301). The five above install the package, start it,
# load the engine, copy a file and encrypt one - everything except the
# thing that makes this a backup application rather than a file copier.
# A backup you have to remember to ask for is not a backup.
#
# Debian went three releases accepting schedules it never installed: the
# app wrote the crontab through setup_automation(), a name 1.5.5 does not
# have, caught the AttributeError and filed it in last_automation_error.
# Nothing failed loudly and no copy ever ran on its own.
#
# So the question is put to crontab, with a check written here rather
# than with the app's own parser - the app reporting on itself is what
# said True on Debian for three releases, and the parser had its own bug
# underneath (#302).
# Same rule as every block above: no escape sequences in this source.
cat > /tmp/sched.py <<'SCHED'
import pathlib
import re
import shutil
import subprocess
import sys

sys.argv = ['backintime-gnome']
sys.path.insert(0, '$libdir')

from bitgnome import backend

backend._locate_common()
cfg_names = ('setup_automation', 'setupCron', 'scheduleHourMinute',
             'scheduleTime')

crontab = shutil.which('crontab') or shutil.which('fcrontab')
print('a crontab binary exists:', crontab)

store = backend.Backend()
if store.cfg is None:
    raise SystemExit('the engine did not load, so nothing below is a test')
for name in cfg_names:
    print('the engine has', name + ':', hasattr(store.cfg, name))

if store._automation_installer() is None:
    # An engine with no way to write a crontab at all. The app has to say
    # so instead of offering the setting, which is the other half of the
    # same bug.
    print('this engine cannot install a schedule')
    if store.automation_supported():
        raise SystemExit('the app offers a schedule it cannot install')
    print('SCHED_DECLINED_CLEANLY')
    print('SCHED_OK')
    raise SystemExit(0)

source = pathlib.Path('/tmp/sched-source')
source.mkdir(parents=True, exist_ok=True)
(source / 'a-file.txt').write_text('something worth copying')
destination = pathlib.Path('/tmp/sched-dest')
destination.mkdir(parents=True, exist_ok=True)

profile = store.create_profile('scheduled')
store.set_current_profile(profile)
store.set_destination_path(str(destination))
store.cfg.setInclude([(str(source), 0)])
store.cfg.save()
print('profile under test:', store.current_profile())

# Every day at 13:45: the most ordinary schedule a person sets.
store.cfg.setScheduleMode(20)
store.cfg.setScheduleTime(1345)
store.cfg.save()
print('the app can schedule:', store.automation_supported())
print('the time it reads back:', store.schedule_hour_minute())
if store.schedule_hour_minute() != (13, 45):
    raise SystemExit('the scheduled time does not survive being read, so '
                     'opening the settings would overwrite it')

# And the mode has a name. On 1.5.5 scheduleMode() answers a bare int and
# ScheduleMode is a plain Enum, so every mode read as '' and this daily
# schedule was displayed as "never" with the entry in the crontab (#303).
print('the mode it reads back:', repr(store.schedule_mode_name()))
if store.schedule_mode_name() != 'DAY':
    raise SystemExit('a daily schedule has no name on this engine, so the '
                     'windows show it as no schedule at all')

installed = store.apply_automation()
print('apply_automation returned:', installed)
print('and reported:', repr(store.last_automation_error))

listing = subprocess.run([crontab, '-l'], capture_output=True, text=True)
lines = [line for line in listing.stdout.splitlines()
         if 'backintime' in line and not line.strip().startswith('#')]
print('backintime lines in the real crontab:', len(lines))
for line in lines:
    print('  ', line)
if not lines:
    raise SystemExit('no scheduled backup was installed, so the app takes '
                     'copies only when a person remembers to ask')

# Independent of the app: this profile is not the first one, so the
# engine names it on the line, under whichever of the two spellings that
# engine uses.
wanted = str(store.current_profile())
named = [line for line in lines
         if re.search('--profile(-id)?[= ]+' + re.escape(wanted) + '($| )',
                      line)]
print('lines naming profile', wanted + ':', len(named))
if not named:
    raise SystemExit('the crontab holds a backintime line that is not this '
                     'profile, so this profile still never runs')
if not installed:
    raise SystemExit('the schedule was installed and the app denies it, '
                     'which is what the user is shown')
if store.last_automation_error:
    raise SystemExit('the app reported a problem for a schedule that is '
                     'correctly installed')
print('SCHED_INSTALLED_OK')

# The other half of #303: no schedule has to stay distinguishable from a
# schedule. Reading as '' meant an unscheduled profile asked for cron and
# was then reported as a schedule that had failed to install, so somebody
# who never wanted automatic copies was told their automatic copies were
# broken. Restored to the daily schedule afterwards, since the gates below
# run on the same config.
store.cfg.setScheduleMode(store.cfg.NONE)
store.cfg.save()
print('with no schedule the mode reads:', repr(store.schedule_mode_name()))
if store.schedule_mode_name() != 'DISABLED':
    raise SystemExit('no schedule is indistinguishable from a schedule on '
                     'this engine, so an unscheduled profile is reported '
                     'as a broken one')
off = store.cron_status()
print('and its status:', off['needs_cron'], repr(off['problem']))
if off['needs_cron'] or off['problem']:
    raise SystemExit('a profile with no schedule is asking for cron and '
                     'reporting a problem')
store.cfg.setScheduleMode(20)
store.cfg.save()
print('SCHED_DISABLED_OK')
print('SCHED_OK')
SCHED
python3 /tmp/sched.py

echo \"--- the retention, asked of the config file rather than of the app\"
# The seventh gate (#307), and the same lesson as the sixth: the question
# is put to what is on disk, because the app reading its own setting back
# is exactly what was wrong.
#
# A retention unit is a bitbase.TimeUnit on 1.7.0 and 2.0 and a bare int
# on 1.5.5. Handing the member to setRemoveOldSnapshots() works on 2.0,
# which calls TimeUnit() on it, and on 1.5.5 reaches an int setter that
# stores str(value): the file held unit=TimeUnit.WEEK, which reads back
# as the default of a year. Copies asked to go after two weeks were kept
# for two years, with the save reporting success, and the engine acts on
# that key rather than on anything the window says.
#
# Deleting old copies is the other half of what a backup tool is for, and
# six gates passed for three releases without ever setting one.
cat > /tmp/retain.py <<'RETAIN'
import pathlib
import sys

sys.argv = ['backintime-gnome']
sys.path.insert(0, '$libdir')

from bitgnome import backend

backend._locate_common()

store = backend.Backend()
if store.cfg is None:
    raise SystemExit('the engine did not load, so nothing below is a test')

week = backend.retention_unit_for('WEEK')
print('the number this app writes for weeks:', repr(week))
if not isinstance(week, int):
    raise SystemExit('the app does not have a number to write for weeks')

store.cfg.setRemoveOldSnapshots(True, 2, week)
store.cfg.save()

# What is on disk, not what the app says is on disk.
path = pathlib.Path.home() / '.config' / 'backintime' / 'config'
if not path.exists():
    raise SystemExit('the engine saved no config file to read back')
lines = [line for line in path.read_text().splitlines()
         if 'remove_old_snapshots' in line]
for line in sorted(lines):
    print('  file says:', line)
stored = [line.split('=', 1)[1] for line in lines
          if line.split('=', 1)[0].endswith('.unit')]
if not stored:
    raise SystemExit('no retention unit reached the config file')
if not stored[0].strip().isdigit():
    raise SystemExit('the retention unit was stored as ' + repr(stored[0])
                     + ' where a number goes, so the engine reads the '
                     'default and keeps copies for longer than asked')

# And the whole file, for the same mistake anywhere else: a Python repr
# of an enum member in a file of numbers and paths.
whole = path.read_text()
for word in ('TimeUnit.', 'ScheduleMode.', 'StorageSizeUnit.'):
    if word in whole:
        raise SystemExit('the config file contains ' + word
                         + ' so an enum member reached a setter that '
                         'stringifies whatever it is given')

fresh = backend.Backend()
enabled, value, unit = fresh.cfg.removeOldSnapshots()
name = backend.retention_unit_name(unit)
print('read back by a fresh engine:', enabled, value, name)
if (enabled, value, name) != (True, 2, 'WEEK'):
    raise SystemExit('the retention that was set is not the retention that '
                     'was stored')

# The engine has to act on it: date(1, 1, 1) is its way of saying it will
# remove nothing, which is what an unreadable unit falls through to.
cutoff = fresh.cfg.removeOldSnapshotsDate()
print('the engine would remove copies older than:', cutoff)
if str(cutoff) == '0001-01-01':
    raise SystemExit('the engine would remove nothing for a retention of '
                     'two weeks')
print('RETAIN_OK')
RETAIN
python3 /tmp/retain.py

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
# Not xvfb-run: on Arch it returns 1 whatever the command returns, so a
# good package failed here (#550). The container takes the server with it.
Xvfb :77 -screen 0 1280x1024x24 >/tmp/xvfb.log 2>&1 &
for _ in 1 2 3 4 5 6 7 8 9 10; do
    test -S /tmp/.X11-unix/X77 && break
    sleep 1
done
test -S /tmp/.X11-unix/X77 || { cat /tmp/xvfb.log; exit 1; }
DISPLAY=:77 HOME=/root dbus-run-session -- python3 /tmp/start.py
echo \"VERIFIED_${kind}\"
"
