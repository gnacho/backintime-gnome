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
| what the mount's `path` means | the ciphertext directory, `localGocryptfsPath()` | the same | the cleartext mountpoint, `encryptor.path` |
| the cleartext side is called | `currentMountpoint` | the same | `path` |
| `snapshots.listSnapshots` | `(cfg, includeNewSnapshot, reverse)` | the same | plus `mounted_path`, required |
| unmounts FUSE by calling | `fusermount`, the FUSE2 binary | the same | the same |
| `fusermount` exists on | Debian | neither Fedora nor Arch, which install `fusermount3` | the same |
| `tools.is_mounted` | absent | absent | present, and it agrees with `/proc/self/mountinfo` |
| how the engine itself asks | `os.path.ismount`, inline in `MountControl.mounted()` | the same | `tools.is_mounted` |
| `Snapshots.mount_manager` | absent | absent | present, set in `__init__` |
| `_mountpoint_locks_active` on the manager | absent | absent | present |
| who refuses to unmount a mount still in use | `MountControl.umount()`, via `mountLockCheck()` | the same | this app, by asking the manager first |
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
- **mount API**: the encrypted setup was written entirely against
  `MountManager`, which 1.x does not have, so encryption was in practice
  available only on an engine nobody packages. `bitgnome/legacy_mount.py`
  now drives the older API as well (#275).
- **what `path` means**: the worst row, because it does not raise. The
  backup tree is created under the manager's `path`; on the older API
  that attribute is the ciphertext directory, so a naive port writes
  cleartext directory names inside the encrypted store. A leak, not a
  crash, and exactly what encryption is for. The adapter exposes
  `currentMountpoint` as `path` and the ciphertext side under a name
  that says what it is (#275).
- **`listSnapshots`**: `mounted_path` exists only on 2.0, where it is
  required, and raises `TypeError` on the others. A detector for this had
  been written and never called: harmless while nothing mounted on those
  engines, a backup reported as "no snapshots" the moment one did (#275).
- **`fusermount`**: every engine unmounts FUSE with the FUSE2 binary
  name. Fedora and Arch install `fusermount3` only, so the unmount at the
  end of every encrypted backup raised `FileNotFoundError` and left the
  store mounted. The app used to catch that and check whether a snapshot
  had appeared anyway, which is a plaster over an unmount that did not
  happen; it now puts the name the engine asks for on its own `PATH`
  (#275).
- **`tools.is_mounted`**: the worst shape in this table, because the
  defensive wrapper around it turned an absent function into a confident
  wrong answer. `_still_mounted()` called it inside
  `except Exception: return False`, so on 1.5.5 and 1.7.0 every caller
  was told nothing was mounted while `mount(8)` listed the mount. The
  unmount fallbacks found no layers to clear, an encrypted store was
  left mounted with its cleartext view readable, and the log said the
  destination had been released. The question is now answered in this
  app, for every engine, by agreeing with `/proc/self/mountinfo` - the
  stat alone is a false positive on btrfs subvolumes, which is why the
  2.0 engine checks the kernel list too (#288).
- **`Snapshots.mount_manager`**: the rescue path in `take_snapshot()`
  reached for it with `getattr(sn, 'mount_manager', None)`, which
  answers None on every engine a distribution ships, so the rescue
  unmounted nothing while reading as a careful guard. A manager built
  from the destination works precisely when the mount state is what is
  broken, which is the only reason to be in a rescue at all (#288).
- **`_mountpoint_locks_active`**: the one row here where the missing
  function does no harm, and the reason is not in this app.
  `_mountpoint_held_by_others()` asks the manager whether a backup is
  still using the mount, and on 1.5.5 and 1.7.0 the answer is False
  every time - same shape as `tools.is_mounted` above, sitting inside
  the fix for it. Nothing breaks because the adapter unmounts through
  `controller.umount()`, and `MountControl.umount()` checks
  `mountLockCheck()` itself and logs `still in use. Keep mounted.`
  instead. So the protection exists on those engines; it lives in the
  engine rather than in the answer this app gets. Two ways that rots:
  someone deletes the guard as dead weight on three engines out of four
  and takes the 2.0 protection with it, or someone trusts the False and
  unmounts without going through the controller, which is the only
  thing holding it together on 1.x. There is a test for the second
  (#299).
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
