# The engine behind this app is not one thing

This is a frontend. The backups are taken by Back In Time's `common/`
layer, which this app imports and drives, and which the distributions
ship in at least three incompatible shapes at the same time.

Five releases of defects came out of that one fact, so it is written
down here instead of being rediscovered. Every row below was measured in
a clean container, not read from a changelog.

## What was measured, and with what

| | 1.5.5 | 1.7.0 | 2.0.0-rc2 |
|---|---|---|---|
| where it comes from | Debian stable | Fedora 45, and the AUR `backintime-cli` | built in `packaging/backintime-cli-2.0` |
| who installs it | `apt install backintime-common` | `dnf install backintime-common`, `makepkg` from the AUR | nobody: it is not packaged anywhere yet |
| `SNAPSHOT_MODES` | local, ssh, local_encfs, ssh_encfs | local, local_gocryptfs, ssh, local_encfs, ssh_encfs | local, local_gocryptfs, ssh, ssh_gocryptfs |
| gocryptfs | absent | local destinations only | local and ssh |
| EncFS | present | present | dropped |
| `core_events` | absent | absent | present |
| mount API | `mount.Mount`, `mount.MountControl` | the same, plus `gocryptfstools.GocryptfsMount` | `mount` is a package, with `MountManager` |
| 5th argument of `tools.validate_and_prepare_snapshots_path` | `error_handler`, a callable | `error_handler`, a callable | `error_event`, an object with `.notify()` |
| `<destination>/backintime/<host>/<user>/<profile>` | nothing in the library path creates it | the same | the same, and the check for it is commented out |

To re-measure any of it, run the verifier, which prints the mode list on
every distribution:

    packaging/verify.sh deb        1.5.5
    packaging/verify.sh rpm        1.7.0
    packaging/verify.sh arch       2.0.0-rc2
    packaging/verify.sh arch-aur   1.7.0, built from the AUR

A table nobody can re-check goes wrong silently, which is the same
failure mode as a gate that skips.

## What each row cost

- **modes**: the app once required "2.0 or newer" for encryption.
  Gocryptfs arrived during 1.x, so the advice sent people to an rc they
  did not need (#248). Nothing user-facing names a version any more.
- **`core_events`**: imported at the top of both encrypted setups, so on
  every 1.x engine the feature died with `ModuleNotFoundError` before
  doing anything, on engines that encrypt perfectly well (#274).
- **mount API**: the encrypted setup is written entirely against
  `MountManager`, which 1.x does not have, so Fedora and AUR users are
  declined politely and encryption is in practice available only on an
  engine nobody packages (#275).
- **5th argument**: passing it by keyword raises `TypeError` on one half
  of the engines and silently does nothing useful on the other. It is
  passed positionally, into a sink that is both callable and has
  `notify()` (#270).
- **destination tree**: `canBackup()` requires that path and no engine
  creates it from the library path, so the first backup of a fresh
  profile failed everywhere. This app creates it (#268). Upstream's 2.0
  stopped checking rather than started creating:
  `# IMHO the mount manager handles this part well enough`.

## Why this is a document and not more defensive code

The obvious reaction to the table is to wrap every engine call in
`getattr`. That was proposed and declined, for a reason that can be
checked: `backend.py` already has sixteen such guards, and not one of
them would have caught #268 or #270. Both were about behaviour, not
presence - a method that exists and does something different. Guards
cannot be written against surprises that have not happened.

What does catch them is executing the surface against more than one
engine. That is what the four verify modes are for, and the gates inside
them:

1. the package installs, with dependencies resolved by the real package
   manager from the real repositories
2. the engine imports
3. a file is copied into a backup and read back out (#267)
4. the window opens under Xvfb
5. the encrypted setup runs: the whole round trip where this app can
   drive the engine's mounts, and a readable refusal where it cannot
   (#273)

Gate five found two of the defects above on its first execution, which
is the entire argument for it.

## The rule that follows from all this

Ask what the engine implements, never which version it is - and then ask
the second question, which is whether this app can drive what it found.
Those are different, and conflating them is how someone was offered
encryption on Fedora and then told `module 'mount' has no attribute
'MountManager'`.

    supports_gocryptfs()      can this engine encrypt?           1.7.0: yes
    can_set_up_gocryptfs()    can we set it up with this one?    1.7.0: no

An offer has to be based on the second.
