# Back In Time for GNOME (GTK4 + libadwaita)

[![Some things only happen once: Back In Time for GNOME](web/src/assets/og-en.jpg)](https://backintime.cloudless.club/)

**New here? Start at [backintime.cloudless.club](https://backintime.cloudless.club/).**
It explains what the application is for, without jargon, and lets you move
through a folder's history in the browser before installing anything. It is in
the same 14 languages as the application.

Native GNOME frontend for [Back In Time](https://github.com/bit-team/backintime).
It does not reimplement the engine: it imports `common/` from Back In Time and
drives `config.Config`, `snapshots.Snapshots` and `snapshotlog.SnapshotLog`
exactly like the Qt client does.

[Versión en castellano](README.es.md)

## Compatibility

Both core series work. What a core can do does not follow from its version
number, so these are the engines actually measured, each in a clean container:

| Core | Where it comes from | Snapshot modes it offers |
|---|---|---|
| 1.5.5 | Debian 13 | local, ssh, local_encfs, ssh_encfs |
| 1.7.0 | AUR, Fedora 45 | local, local_gocryptfs, ssh, local_encfs, ssh_encfs |
| 2.0.0-rc2 | upstream tag, `packaging/backintime-cli-2.0` | local, local_gocryptfs, ssh, ssh_gocryptfs |

Gocryptfs arrived during the 1.x series rather than with 2.0, and 1.7.0 offers it
over local paths but not over SSH, so the frontend asks the core what it
implements and never compares versions.

What the frontend offers for a **new** profile is narrower than that table, on
purpose: the modes the core implements, minus the ones it cannot drive, minus
EncFS, minus anything the core labels `DEPRECATED` in its own table. Upstream
finished removing EncFS ([#1734](https://github.com/bit-team/backintime/issues/1734))
and the 2.0 core deletes those profiles at startup, and 1.7.0 marks its own
gocryptfs mode as a deprecated forward mount, so on a 1.x core a new profile is
local or SSH. Existing EncFS profiles are still listed, named and restored from:
removing a format from the offer is not the same as dropping the people already
using it.

The core is detected at startup: the frontend mounts the destination through the
2.0 mount manager when it exists, and
loads the config with the core's own CLI helper so that 2.0 can migrate profiles
from older versions. Gocryptfs profiles need the `gocryptfs` binary installed.

## Requirements

- Python 3.11+ with PyGObject (`python3-gi`). Back In Time 2.0 needs Python 3.13+
- GTK 4.8+ and libadwaita 1.2+ (`gir1.2-gtk-4.0`, `libadwaita-1-0`, `gir1.2-adw-1`)
- `backintime-common` installed (recommended), or a checkout of the repo

## Install

Each release carries one package per distribution, built and installed in a
clean container of that distribution before being published: the dependencies
are resolved by its own package manager and the app is started under Xvfb, so
what is attached to a release has been installed at least once by something
other than the author's machine.

### Debian and Ubuntu

```bash
sudo apt install ./backintime-gnome_*_all.deb
```

`apt` pulls in the engine (`backintime-common`) and the GTK stack. Debian 13
ships Back In Time 1.5.5, whose engine has no gocryptfs support, so the welcome
assistant does not offer the guided encrypted setup there and says why.
Everything else works. About names the engine it found, which is the quickest
way to tell which of the two series you are on.

### Fedora

```bash
sudo dnf install ./backintime-gnome-*.noarch.rpm
```

Fedora ships Back In Time 1.7.0 as `backintime-common`, which `dnf` installs
along with it.

### Arch Linux

```bash
paru -S backintime-gnome
```

That pulls in [the AUR package](https://aur.archlinux.org/packages/backintime-gnome)
and the engine it depends on, `backintime-cli`, which provides `common/` without
the Qt6 interface. Arch ships 1.7.0 there, so encrypted profiles work over local
paths but not over SSH.

Building it by hand is still worth documenting, because it is the way to run
against the 2.0 engine, which the AUR does not carry. Three ways to get the
engine.

**1. This repository, 2.0 series** (the AUR ships 1.7.0 today):

```bash
git clone https://github.com/gnacho/backintime-gnome
cd backintime-gnome/packaging/backintime-cli-2.0
makepkg -si
cd ../aur
makepkg -si
```

The core package is `backintime-cli-2.0` (2.0.0-rc2, built from the upstream
tag). It declares `provides`, `conflicts` and `replaces` for `backintime-cli`, so
it satisfies the frontend dependency and swaps out the stable package.

**2. AUR, 1.7.0 stable**:

```bash
paru -S --asdeps backintime-cli
makepkg -si        # from packaging/aur
```

`backintime-cli` is a split package there: its own AUR repository is empty and
the `PKGBUILD` lives in the `backintime` package base, so without a helper it is
`git clone https://aur.archlinux.org/backintime.git`. This engine offers
encrypted profiles over local paths but not over SSH.

**3. AUR git branch**: `paru -S --asdeps backintime-cli-git` follows `dev` and
also provides and conflicts with `backintime-cli`.

Without installing anything, point the frontend at a checkout of the core:

```bash
BACKINTIME_COMMON=/path/to/backintime-2.0.0-rc2/common backintime-gnome
```

It installs `/usr/bin/backintime-gnome` and the *Back In Time for GNOME* menu entry.

Optional packages enable the automatic scheduling modes:

- `cronie` provides `crontab` for cron-based schedules. After installing it,
  enable its service with `sudo systemctl enable --now cronie.service`.
- `backintime` provides the D-Bus service helper for udev-based schedules with
  the stable 1.x core. It also installs the Qt6 interface, so it is not needed
  unless that scheduling mode is used.

## Run

```bash
./backintime-gnome
```

`--first-run` opens the wizard even when the profile already has folders and a
destination, including when an instance is already running. `--help` prints the
launcher options. Without a configured backup the first window offers the two
ways to start: set one up, or connect to one that already exists.

If the engine is not installed in the standard path:

```bash
BACKINTIME_COMMON=/path/to/backintime/common ./backintime-gnome
```

Search order for `common/`: `$BACKINTIME_COMMON`,
`~/.local/share/backintime-gnome/common`, `/usr/share/backintime/common`,
`/usr/local/share/backintime/common`, and `../backintime/common` (development).

## Languages

Spanish is the source language: the strings live in the code, so a Spanish
session needs no catalogue at all. Every other language has a
catalogue in `po/`, and the package installs them in `/usr/share/locale`.

The interface is available in 14 languages: Spanish, English, German, French, Italian, Brazilian
Portuguese, Dutch, Polish, Russian, Ukrainian, Swedish, Turkish, Japanese and
Simplified Chinese. A text that is not translated yet is shown in English.

Every translation except Spanish and English was made by a machine and has not
been reviewed by a native speaker. If a text reads wrong, please open an issue
or send a pull request with the corrected `.po` file.

`BACKINTIME_GNOME_LANG` pins the language regardless of the session locale, for
example `BACKINTIME_GNOME_LANG=en ./backintime-gnome`.

The screenshots below are taken with the English interface. The Spanish ones
live in `capturas/es/`.

To add a language:

```bash
cp po/en.po po/cs.po          # translate the msgstr entries
./po/update-po.sh             # regenerate the template and merge
./po/update-po.sh --build     # compile po/locale/, which a checkout reads
```

## Features

The interface is built around two questions: *is everything protected right
now?* and *what did my files look like three days ago?*.

- **Present mode**: status card with the last and next snapshot, number of
  watched folders, points in time, free space on the destination and the
  retention setting. A ring turns amber when the last snapshot failed.
- **Time mode**: the window switches to a dark theme, shows the date of the
  point you are visiting and marks the entries that changed or disappeared in
  the next snapshot. The timeline at the bottom moves between points, has a
  play button to walk the history and "Back to the present".
- **Browser**: grid (default) or list, breadcrumbs, change badges and a floating
  action bar with restore, compare and stop copying. Badges are cached per point
  and folder and computed off the main thread for big directories.
- **Search**: from two characters the search box walks the whole point in time
  in a worker and lists matches with their folder, instead of filtering only the
  folder in view. Paths are shown relative to the copied folder
  (`Documentos/informe.odt`), never the full `/home/...` path.
- **Take snapshot**: runs `Snapshots.backup(force=True)` in a thread with a
  progress dialog that reads `takeSnapshotMessage()` for the stage and, when
  rsync reports it, a percentage with the estimated time: the backup is a single
  rsync over every included folder, so the bar never restarts. **Parar la copia** kills
  the rsync child; the core marks the partial snapshot as failed, so the window
  discards it (nothing is kept). **Seguir en segundo plano** closes the dialog
  and keeps working, with a toast when it finishes. Closing the window or
  pressing Ctrl+Q during a backup asks first: wait until it finishes, stop it
  and quit, or cancel the close. Ctrl+S.
- **Restore**: dialog with original location or another folder, `.backup.YYYYMMDD`
  copy, `--update` and removal of new files; calls the real
  `Snapshots.restore()`. While it runs it shows the file rsync is on and, when
  rsync reports it, a percentage with the estimated time; it can be stopped or
  left running in the background. Stopping keeps whatever was already written,
  and the app says so before and after. Ctrl+R.
- **Delete snapshot**: destructive confirmation + `Snapshots.remove()`.
- **Log**: viewer for `takesnapshot_N.log` with Info/Warning/Error filter.
- **Compare**: built-in unified diff between the file in the snapshot and the
  previous one (double click on a file while browsing a point in time).
- **Retention warning**: when snapshots fall outside the configured age, the app
  says how many there are and, for the files that only exist there, whether they
  would be lost or already have a newer version. Menu: *Revisar retención*.
  The cutoff and the deletion rules come from the core (keep the oldest
  snapshot, keep named ones), and the analysis says so when it cannot read
  everything. When the core answers 1/1/1 as the cutoff the policy never runs,
  and the app detects it and says so: that happens with retention disabled and
  with any unit the core does not compute a date for (2.0.0-rc2 only handles
  days, weeks and years, `config.py:_remove_old_snapshots_date`). Those three
  are the only units offered, for the same reason.
- **Mounts and profiles**: SSH and encrypted destinations stay mounted while the
  app is open, so browsing a point in time works; the selected profile is
  remembered across restarts in `~/.config/backintime-gnome/state.ini`.
- **Guided encryption, local or over SSH**: the wizard and the settings sheet
  can create a Gocryptfs profile on the 2.0 core, either in a folder on this
  machine or on a remote host. The app validates the password, initializes the
  destination through Back In Time's mount manager, checks the decrypted
  snapshot path and only then persists the profile. Passwords never go to the
  application's configuration or logs. Existing Gocryptfs destinations are accepted; a
  non-empty directory without `gocryptfs.conf` is rejected. For a remote
  destination the folder is inspected over SSH *before* anything is written, so
  an occupied one is refused in words instead of half writing the profile and
  rolling it back; an unknown server stops the flow and shows its fingerprint to
  compare, and nothing is accepted on the user's behalf. A failed setup leaves
  the mode, the destination, the server fields and the stored password exactly
  as they were.
- **Settings sheet**: watched folders, frequency, failure notifications,
  destination, encryption and retention on top; excludes, SSH, smart removal,
  checksums, ACLs, extended attributes, log level and profiles folded into
  expanders (`rsyncOptions` and `bwlimit` are not exposed). The *Manage
  profiles* window (schedule with its own time, weekday or custom hours, udev,
  SSH checks, autoremove and the expert switches) stays one click away, and it
  can create, rename and delete profiles as well as switch between them. The
  main profile can only be renamed: the core puts it back with a default name
  every time it reads the config. Deleting a profile removes its settings and
  leaves its snapshots on disk, which the confirmation says before and after.
  Selecting an encrypted mode there, local or SSH, opens the same guided flow
  instead of saving the mode without credentials.
- **Connect to an existing backup**: pick the folder or disk, and the app finds
  what Back In Time stored there, also from another computer or user, and brings
  back the folders, exclusions and retention saved with it. Automatic backups
  stay off until you turn them on, because the other computer may still be
  writing there.
- **First-run wizard**: folders, frequency, destination, summary and the first
  backup with live progress.
- The accent colour and the light/dark theme follow the desktop in present mode; time mode is always
  dark. Shortcuts: Ctrl+, Ctrl+S Ctrl+R Ctrl+Q, Left/Right to move between
  points and Escape to go back to the present.

## Screenshots

English interface, generated from a throwaway profile:

![Main window](capturas/en/main-window.png)

![Time travel](capturas/en/time-travel.png)

![Search](capturas/en/search.png)

![Settings](capturas/en/settings.png)

Setting up an encrypted profile on a remote host. The server, the folder and
the key are filled in here, the passphrase never leaves this machine, and the
backups are encrypted before they travel:

![Encrypted backup over SSH](capturas/en/encryption.png)

Spanish interface: `capturas/es/`, used by [README.es.md](README.es.md).

## Roadmap

- Diff view with a configurable external tool (`meld`).
- Meson/Flatpak packaging.

## Notes

- **GTK 4.8 / libadwaita 1.2** baseline (Debian 12): it does not use
  `AdwDialog`, `AdwToolbarView`, `AdwAlertDialog` or `AdwSpinRow` (those need
  GTK 4.10 / Adw 1.5+). The baseline is checked rather than remembered:
  `tests/ui_floor.py` reads the version every GTK and libadwaita symbol the
  code uses out of the GIRs, and the suite fails if the packages declare a
  floor lower than what is really needed. It went unchecked for nine
  releases, during which the packages installed on Debian 12 and crashed
  before showing a window.
- License: GPL-2.0+ (same as Back In Time).
