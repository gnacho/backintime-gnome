"""The fusermount shim lives in a directory only this user can write (#468).

``ensure_fusermount_shim()`` built its directory from a predictable name
inside the shared temporary directory, adopted one that already existed,
and then put it at the *front* of this process's PATH::

    shim_dir = Path(tempfile.gettempdir()) / f'bitgnome-fuse-{os.getuid()}'
    shim_dir.mkdir(parents=True, exist_ok=True)
    ...
    os.environ['PATH'] = f'{shim_dir}{os.pathsep}' + os.environ.get('PATH', '')

Measured, with the path pre-created as a symlink to another directory:

    cabeza del PATH     '…/bitgnome-fuse-1000'
    que es en realidad  '…/de-otro'
    es la carpeta ajena True

after which everything the engine shells out to - rsync, gocryptfs, ssh,
mount, cp - is looked up there first.

Not an observed exploit: it needs a second local account that creates the
path before the app's first run, and the straightforward version already
failed (a plain file at `fusermount` makes symlink_to() raise
FileExistsError, an OSError, so the function bailed out before touching
PATH). What was left is the directory itself not being ours.

XDG_RUNTIME_DIR is what this is for - mode 700, owned by the user - and it
is as stable across runs as /tmp, which the repair of a stale symlink
relies on. Where it is unset, mkdtemp() gives a private directory with an
unguessable name.
"""
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bitgnome.legacy_mount as legacy  # noqa: E402


class ShimDirectoryTests(unittest.TestCase):

    def setUp(self):
        self.fake_tmp = tempfile.mkdtemp(prefix='shim-tests-')
        self.addCleanup(shutil.rmtree, self.fake_tmp, ignore_errors=True)
        # Outside the shared temporary directory on purpose: a runtime
        # directory nested inside it would satisfy "not in the world
        # writable one" by accident, and created before gettempdir() is
        # replaced below so mkdtemp() still uses the real one.
        self.runtime = tempfile.mkdtemp(prefix='shim-runtime-')
        os.chmod(self.runtime, 0o700)
        self.addCleanup(shutil.rmtree, self.runtime, ignore_errors=True)

        self.real_which = shutil.which
        self.real_gettempdir = tempfile.gettempdir
        self.addCleanup(self._restore)
        shutil.which = self._which
        tempfile.gettempdir = lambda: self.fake_tmp

        self.previous_path = os.environ.get('PATH', '')
        self.addCleanup(self._restore_env, 'PATH', self.previous_path)
        self.addCleanup(self._restore_env, 'XDG_RUNTIME_DIR',
                        os.environ.get('XDG_RUNTIME_DIR'))
        os.environ['PATH'] = '/usr/bin:/bin'
        os.environ['XDG_RUNTIME_DIR'] = self.runtime

        # The flag is a module global: left set, the next test gets a no-op.
        legacy._SHIM_READY = False
        self.addCleanup(setattr, legacy, '_SHIM_READY', False)
        self.have = {'fusermount': None, 'fusermount3': '/usr/bin/fusermount3'}

    def _restore(self):
        shutil.which = self.real_which
        tempfile.gettempdir = self.real_gettempdir

    @staticmethod
    def _restore_env(name, value):
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value

    def _which(self, name, *args, **kwargs):
        # This machine has fusermount, so without this the function leaves
        # by its first door and the file measures nothing.
        if name in self.have:
            return self.have[name]
        return self.real_which(name, *args, **kwargs)

    # ------------------------------------------------------------ helpers

    def head_of_path(self):
        return os.environ.get('PATH', '').split(os.pathsep)[0]

    def run_shim(self):
        legacy._SHIM_READY = False
        return legacy.ensure_fusermount_shim()

    # ------------------------------------------------------------ premise

    def test_the_shim_is_really_installed_here(self):
        # Without this every assertion below would pass over a function
        # that did nothing at all on this machine.
        answer = self.run_shim()
        self.assertIsNotNone(
            answer, 'the shim was not installed, so nothing here is being '
                    'measured')
        self.assertEqual(
            str(Path(answer).parent), self.head_of_path(),
            'the shim directory is not the one leading PATH: %r vs %r'
            % (answer, self.head_of_path()))

    def test_it_is_a_no_op_where_fusermount_exists(self):
        self.have['fusermount'] = '/usr/bin/fusermount'
        self.assertIsNone(self.run_shim(),
                          'a shim was installed on a system that does not '
                          'need one')
        self.assertEqual('/usr/bin', self.head_of_path(),
                         'PATH was changed for nothing')

    def test_it_is_a_no_op_without_fusermount3(self):
        self.have['fusermount3'] = None
        self.assertIsNone(self.run_shim(),
                          'a shim was installed pointing at a binary that '
                          'is not there')
        self.assertEqual('/usr/bin', self.head_of_path(),
                         'PATH was changed for nothing')

    # -------------------------------------------------------- the private dir

    def test_it_does_not_live_in_the_shared_temporary_directory(self):
        answer = self.run_shim()
        self.assertIsNotNone(answer, 'nothing was installed')
        self.assertFalse(
            str(Path(answer)).startswith(self.fake_tmp + os.sep),
            'the directory that now leads PATH is in the world-writable '
            'temporary directory, under a name anyone can guess: %r'
            % (answer,))

    def test_only_this_user_can_write_to_it(self):
        answer = self.run_shim()
        self.assertIsNotNone(answer, 'nothing was installed')
        directory = Path(answer).parent
        mode = stat.S_IMODE(directory.stat().st_mode)
        self.assertEqual(
            0o700, mode,
            'the directory leading PATH is readable or writable by others: '
            '%s on %r' % (oct(mode), str(directory)))
        self.assertEqual(
            os.getuid(), directory.stat().st_uid,
            'the directory leading PATH belongs to somebody else')

    def test_a_directory_that_is_not_ours_is_not_adopted(self):
        # The measurement in #468: the path pre-created as a symlink to
        # somewhere else was used as it was.
        elsewhere = Path(self.fake_tmp) / 'de-otro'
        elsewhere.mkdir()
        # Planted under both names: the predictable one this used to build
        # in the shared temporary directory, and the one inside the runtime
        # directory. With only the second, this file passed before the fix
        # was written and measured nothing.
        for planted in (Path(self.runtime) / 'bitgnome-fuse',
                        Path(self.fake_tmp) / ('bitgnome-fuse-%d'
                                               % os.getuid())):
            planted.symlink_to(elsewhere)
        answer = self.run_shim()
        head = self.head_of_path()
        if answer is not None:
            self.assertNotEqual(
                str(elsewhere.resolve()), str(Path(head).resolve()),
                'the directory now leading PATH resolves to one this app '
                'did not create, and everything the engine shells out to '
                'is looked up there first')
        else:
            self.assertEqual(
                '/usr/bin', head,
                'the shim refused to install and changed PATH anyway')

    def test_a_directory_left_open_by_an_earlier_run_is_closed(self):
        # The version this replaces created it with the umask, so an
        # upgrade finds one that is already there and already open.
        inherited = Path(self.runtime) / 'bitgnome-fuse'
        inherited.mkdir(mode=0o755)
        answer = self.run_shim()
        self.assertIsNotNone(answer, 'nothing was installed')
        mode = stat.S_IMODE(Path(answer).parent.stat().st_mode)
        self.assertEqual(
            0o700, mode,
            'a directory left open by an earlier version was reused as it '
            'was: %s' % oct(mode))

    def test_a_runtime_directory_owned_by_somebody_else_is_refused(self):
        # Without a second account to borrow, the uid this process sees is
        # moved instead: the question is whether ownership is checked at
        # all, not which number it is.
        real_getuid = os.getuid
        os.getuid = lambda: real_getuid() + 1000
        try:
            answer = self.run_shim()
        finally:
            os.getuid = real_getuid
        self.assertIsNotNone(answer, 'nothing was installed')
        directory = Path(answer).parent
        self.assertNotEqual(
            str(Path(self.runtime).resolve()), str(directory.parent.resolve()),
            'a runtime directory belonging to another user was used anyway')

    def test_without_a_runtime_directory_the_name_cannot_be_guessed(self):
        os.environ.pop('XDG_RUNTIME_DIR', None)
        answer = self.run_shim()
        self.assertIsNotNone(answer, 'nothing was installed')
        directory = Path(answer).parent
        self.assertNotEqual(
            'bitgnome-fuse-%d' % os.getuid(), directory.name,
            'the fallback kept the predictable name, so the only thing '
            'that changed is where it is')
        self.assertEqual(
            0o700, stat.S_IMODE(directory.stat().st_mode),
            'the fallback directory is open to others')

    # --------------------------------------------------------- the repair

    def test_a_stale_symlink_is_repaired(self):
        # Measured on the second run of its own test: exists() answers False
        # for a broken symlink, which made symlink_to() raise
        # FileExistsError and disabled the shim permanently.
        first = self.run_shim()
        self.assertIsNotNone(first, 'nothing was installed')
        link = Path(first)
        link.unlink()
        link.symlink_to(Path(self.fake_tmp) / 'no-existe')
        second = self.run_shim()
        self.assertEqual(
            first, second,
            'a stale link left behind by an earlier run disabled the shim')
        self.assertEqual(
            '/usr/bin/fusermount3', str(Path(second).resolve()),
            'the link was left pointing at something that is not there: %r'
            % (str(Path(second).resolve()),))

    def test_a_link_pointing_somewhere_else_is_repaired(self):
        first = self.run_shim()
        self.assertIsNotNone(first, 'nothing was installed')
        link = Path(first)
        link.unlink()
        link.symlink_to('/usr/bin/true')
        second = self.run_shim()
        self.assertEqual(
            '/usr/bin/fusermount3', str(Path(second or '/dev/null').resolve()),
            'a link to another binary was trusted instead of repaired')

    def test_asking_twice_adds_one_entry(self):
        legacy._SHIM_READY = False
        legacy.ensure_fusermount_shim()
        after_one = os.environ.get('PATH', '')
        legacy.ensure_fusermount_shim()
        self.assertEqual(
            after_one, os.environ.get('PATH', ''),
            'PATH grows by one entry every time this is asked')

    def test_a_directory_it_cannot_create_changes_nothing(self):
        # A read-only or hostile location is not worth failing a backup
        # over, and it must not be cached either: the usual version is a
        # tmpfs that filled up and clears by itself (#295).
        os.environ['XDG_RUNTIME_DIR'] = os.path.join(self.fake_tmp, 'no-hay')
        os.environ.pop('PATH', None)
        os.environ['PATH'] = '/usr/bin:/bin'
        Path(self.fake_tmp, 'no-hay').touch()
        answer = self.run_shim()
        if answer is None:
            self.assertEqual(
                '/usr/bin', self.head_of_path(),
                'the shim could not be installed and PATH was changed '
                'anyway')
            self.assertFalse(
                legacy._SHIM_READY,
                'a failure that clears by itself was cached for the life '
                'of the process (#295)')
        else:
            self.assertEqual(
                0o700, stat.S_IMODE(Path(answer).parent.stat().st_mode),
                'the fallback used for an unusable runtime directory is '
                'open to others')


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=2)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
