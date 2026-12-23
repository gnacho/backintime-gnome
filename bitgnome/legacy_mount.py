"""Drive the mount API of the engines distributions actually ship.

The app was written against the 2.0 engine's ``mount.MountManager``. No
distribution packages that engine. What Debian, Fedora and the AUR ship
is ``mount.Mount`` with ``MountControl`` subclasses, and gocryptfs in
``gocryptfstools.GocryptfsMount``, which means encrypted backups were
available only to people running an engine nobody packages (#275).

This adapter presents the surface ``backend.py`` already speaks - a thing
with ``path``, ``mount()``, ``umount()`` and an initialisation check - on
top of the older API, so the call sites do not have to ask which engine
is installed.

The trap, measured before a line of this was written: ``path`` means the
opposite thing in each engine.

    2.0     MountManager.path     the cleartext mountpoint
    1.7.0   MountControl.path     config.localGocryptfsPath(), which is
                                  the ciphertext directory itself

Reading ``path`` from the old API where the new one is meant would write
the backup tree in cleartext next to the encrypted data, inside the
destination - a plaintext leak, not a crash, and the one failure mode
encryption exists to prevent. The cleartext side is ``currentMountpoint``
and that is what this exposes as ``path``.

Orchestration is the other difference. ``MountControl.mount()`` does not
initialise the cipher directory: the Qt interface does that itself, in
``tab_general.py``, by asking ``isConfigured()`` and calling
``init_backend()``. A caller that only mounts gets a mount of nothing.
"""
import os
from pathlib import Path


def gocryptfs_backend_available(mount, config):
    """True when the loaded engine has the older gocryptfs mount API.

    Asked about the pieces rather than a version, because that is what
    decides whether this adapter can work (#248).

    Not asked of ``Config.SNAPSHOT_MODES``, which was the first attempt
    and answered False on the engine this exists for: that is an
    *instance* attribute, so reading it off the class gives None. The
    same trap is already documented above ``supports_gocryptfs()``, which
    is why that function reads a method marker instead, and it still cost
    a container run to notice.

    So the two pieces are asked for directly: the high-level entry point
    and the gocryptfs backend it dispatches to.
    """
    if mount is None or config is None:
        return False
    if not hasattr(mount, 'Mount'):
        return False
    try:
        import gocryptfstools
    except ImportError:
        return False
    return hasattr(gocryptfstools, 'GocryptfsMount')


_SHIM_READY = False


def _private_shim_directory():
    """A directory only this user can write, to be put in front of PATH.

    This used to be ``gettempdir() / f'bitgnome-fuse-{os.getuid()}'`` with
    ``mkdir(exist_ok=True)``: a name nobody has to guess, inside a
    world-writable directory, adopted as it was if something already sat
    there. Measured with the path pre-created as a symlink elsewhere, the
    directory that ended up leading PATH resolved to one this app did not
    create - and after that every binary the engine shells out to (rsync,
    gocryptfs, ssh, mount) is looked up there first (#468).

    No exploit was observed: it needs a second local account that plants
    the path before the first run, and the obvious version already failed,
    because a plain file at ``fusermount`` makes ``symlink_to()`` raise
    ``FileExistsError`` and the caller bails out before touching PATH. The
    shape is what is being removed, not a reported break.

    ``XDG_RUNTIME_DIR`` is what this is for: mode 700, owned by the user,
    and as stable across runs as the temporary directory was - which the
    repair of a stale link in the caller relies on. It is checked with
    ``lstat()`` rather than ``is_dir()`` so a symlink standing in for it
    is refused instead of followed, and the same check is repeated on the
    directory itself after ``mkdir(exist_ok=True)``, which happily accepts
    a symlink that points at a directory.

    Where there is no usable runtime directory, ``mkdtemp()`` gives a
    private directory with an unguessable name, at the cost of one empty
    directory per run.
    """
    import stat
    import tempfile

    def ours(path):
        try:
            info = path.lstat()
        except OSError:
            return None
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            return None
        return info

    runtime = os.environ.get('XDG_RUNTIME_DIR')
    if runtime and ours(Path(runtime)) is not None:
        # The uid is no longer in the name: the runtime directory is already
        # per-user, and two users cannot reach each other's.
        shim_dir = Path(runtime) / 'bitgnome-fuse'
        try:
            shim_dir.mkdir(mode=0o700, exist_ok=True)
            info = ours(shim_dir)
            if info is not None:
                if stat.S_IMODE(info.st_mode) != 0o700:
                    # An earlier run of the version this replaces, or a
                    # umask that let more through.
                    shim_dir.chmod(0o700)
                return shim_dir
        except OSError:
            pass
    return Path(tempfile.mkdtemp(prefix='bitgnome-fuse-'))


def ensure_fusermount_shim():
    """Give the engine the ``fusermount`` it asks for, when only FUSE3 exists.

    Every engine unmounts FUSE backends like this:

        subprocess.check_call(['fusermount', '-u', self.currentMountpoint])

    That binary belongs to FUSE2. Fedora and Arch install FUSE3, where it
    is ``fusermount3`` and the other name does not exist, so the unmount
    at the end of every encrypted backup raised ``FileNotFoundError`` and
    left the store mounted. The app had a rescue path for that - catch the
    error, check whether a snapshot appeared anyway - which is a plaster
    over an unmount that genuinely did not happen.

    So instead the name is provided: a symlink in a directory of ours,
    prepended to this process's PATH. Nothing is installed, nothing
    outside this process sees it, and the engine's own unmount works
    rather than being caught after the fact.

    Idempotent, and a no-op where ``fusermount`` already exists or
    ``fusermount3`` does not.
    """
    global _SHIM_READY
    if _SHIM_READY:
        return None
    import shutil
    # Two different states used to share this flag, which was set here,
    # before the attempt. "Does not apply" is a property of the system
    # and caching it forever is right; "could not" is a property of a
    # moment and caching it means a tmpfs that was briefly full disables
    # the shim for the life of a process that stays open for days. Every
    # encrypted backup after that goes down the fallback path with
    # nothing saying so (#295).
    if shutil.which('fusermount'):
        _SHIM_READY = True
        return None
    fuse3 = shutil.which('fusermount3')
    if not fuse3:
        _SHIM_READY = True
        return None
    try:
        # Inside the try: creating it can fail, and that failure is already
        # answered here by leaving PATH alone and not caching anything.
        shim_dir = _private_shim_directory()
        link = shim_dir / 'fusermount'
        # Repaired rather than trusted. The directory outlives the
        # process, so a link left pointing at a path that no longer
        # exists is a real state, and ``exists()`` answers False for a
        # broken symlink - which made ``symlink_to`` raise FileExistsError
        # and disabled the shim permanently. Measured, on the second run
        # of its own test.
        if link.is_symlink() and link.resolve(strict=False) != Path(fuse3):
            link.unlink()
        elif link.is_symlink() and not link.exists():
            link.unlink()
        if not link.is_symlink():
            link.symlink_to(fuse3)
    except OSError:
        # A read-only or hostile temp directory is not worth failing a
        # backup over: without the shim the caller's rescue path still
        # catches the unmount error, and that path is measured to work
        # end to end on the 1.x engines (#287).
        #
        # Deliberately not cached. The usual version of this is a tmpfs
        # that filled up, which clears by itself, and the cost of asking
        # again is one mkdir and one symlink per backup on a machine
        # where it keeps failing.
        return None
    os.environ['PATH'] = f'{shim_dir}{os.pathsep}' + os.environ.get('PATH', '')
    _SHIM_READY = True
    return str(link)


class LegacyGocryptfsManager:
    """A 2.0-shaped manager over the engine the distributions ship.

    Only the local gocryptfs mode. SSH encrypted profiles on these
    engines are a separate problem - 1.7.0 has no ``ssh_gocryptfs`` at
    all - and pretending otherwise here would mean offering a mode the
    engine does not list.
    """

    MODE = 'local_gocryptfs'

    def __init__(self, mount_module, cfg, profile_id, password=None):
        self._mount_module = mount_module
        self.cfg = cfg
        self.profile_id = profile_id
        # The password travels as a keyword argument because 1.7.0's own
        # Qt interface never passes one for this mode:
        #
        #     if mode in ('ssh', 'local_encfs'):
        #         mount_kwargs = {'password': password_1}
        #
        # local_gocryptfs is absent from that list, so GocryptfsMount
        # falls back to config.password(parent, profile_id, mode), which
        # prompts. Nothing here can answer a prompt, so when the password
        # is known it is handed over, and when it is not the engine is
        # left to find it in its own store, exactly as the 2.0 manager
        # does.
        self._kwargs = {} if password is None else {'password': password}
        self._controller = mount_module.Mount(
            cfg=cfg, profile_id=profile_id, parent=None)
        self._backend = self._controller.get_backend(
            self.MODE, **self._kwargs)
        self._hash_id = None

    @classmethod
    def create(cls, mount_module, cfg, password=None):
        """Mirror of ``MountManager.create``, which takes only the config."""
        return cls(mount_module, cfg, cfg.currentProfile(), password=password)

    @property
    def path(self):
        """The cleartext side, which is where a backup is written.

        Not ``self._backend.path``: that is the ciphertext directory.
        See the module docstring, because getting this wrong does not
        raise, it leaks.
        """
        return Path(self._backend.currentMountpoint)

    @property
    def cipher_path(self):
        """The ciphertext directory, named for what it is."""
        return Path(self._backend.path or '')

    @property
    def backend(self):
        """No second layer in this mode.

        ``manager_layers()`` walks ``manager.backend`` to collect the
        layers of an SSH mount. A local encrypted store is one layer, and
        saying so here is what keeps that function from inventing a
        second one out of an attribute that happens to exist.
        """
        return None

    def is_initialized(self):
        """True when gocryptfs.conf is already in the destination."""
        return bool(self._backend.isConfigured())

    def initialize(self):
        """Run ``gocryptfs -init`` on the destination."""
        self._controller.init_backend(mode=self.MODE, **self._kwargs)

    def validate(self):
        """The engine's own pre-mount checks, including "is gocryptfs here"."""
        return self._controller.preMountCheck(
            mode=self.MODE, first_run=True, **self._kwargs)

    def mount(self):
        """Initialise if needed, then mount, like the 2.0 manager does.

        The order matters and it is not the engine's: mounting a
        destination that was never initialised succeeds at mounting
        nothing useful, and the failure surfaces much later as a backup
        that cannot find its own tree.
        """
        if not self.is_initialized():
            self.initialize()
        os.makedirs(str(self.path), exist_ok=True)
        self._hash_id = self._backend.mount(check=True)
        return self._hash_id

    def umount(self):
        """Unmount through the controller, which reads the umount info.

        The hash is taken from the backend when this manager did not do
        the mounting itself, because that is the interesting case: a
        manager built afterwards, to let go of a destination the engine
        left mounted (#288). ``Mount.umount(None)`` falls back to
        ``config.current_hash_id``, which is whatever the last operation
        happened to leave there, so it is not a safe default here.

        ``setDefaultArgs()`` computes the hash from the destination when
        the backend is constructed, so it is already correct and does not
        depend on anything having been mounted.
        """
        hash_id = self._hash_id or getattr(self._backend, 'hash_id', None)
        self._controller.umount(hash_id)
