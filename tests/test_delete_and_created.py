"""A refused delete is not a delete, and "created" is not a bigger count.

Snapshots.remove() returns False when its rsync fails (it only logs the
return code) and a bare None for a RootSnapshot or a sid that is not there.
delete_snapshot() discarded that answer, so every caller read "no exception"
as success: the window said "point in time removed" over a snapshot still on
disk, and the discard of a partial snapshot reported itself done.

The companion half is counting: `created = len(fresh) > count_before` is
wrong whenever the count does not move, and it does not move when the engine
removes an old point in the same pass (retention, free space) or the user
forgets a point while the copy runs. A failed partial snapshot then escapes
the discard that exists precisely to remove it.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bitgnome.backend import Backend  # noqa: E402

from helpers import isolated_home  # noqa: E402


class FakeSid:
    def __init__(self, name, exists=True):
        self.name = name
        self._exists = exists

    def path(self, *_args, **_kwargs):
        return f'/destino/{self.name}'

    def exists(self):
        return self._exists


class FakeSnapshots:
    """The core's Snapshots, with remove() answering like the real one."""

    answer = True
    seen = []

    def __init__(self, _cfg):
        pass

    def remove(self, sid):
        FakeSnapshots.seen.append(sid.name)
        return FakeSnapshots.answer


class FakeSnapshotsModule:
    """Stands in for the core's ``snapshots`` module."""

    Snapshots = FakeSnapshots


class DeleteTruthTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        import bitgnome.backend as backend_module
        self.module = backend_module
        self.original = backend_module.snapshots
        backend_module.snapshots = FakeSnapshotsModule
        self.addCleanup(self._restore)
        FakeSnapshots.seen = []
        FakeSnapshots.answer = True

    def _restore(self):
        self.module.snapshots = self.original

    def test_a_successful_delete_answers_true(self):
        self.assertTrue(self.backend.delete_snapshot(FakeSid('uno')))
        self.assertEqual(FakeSnapshots.seen, ['uno'])

    def test_a_failed_rsync_is_not_reported_as_removed(self):
        FakeSnapshots.answer = False
        with self.assertRaises(RuntimeError) as caught:
            self.backend.delete_snapshot(FakeSid('uno'))
        self.assertIn('no pudo eliminar', str(caught.exception))

    def test_a_refusal_over_a_snapshot_still_there_raises(self):
        FakeSnapshots.answer = None      # RootSnapshot, or it refused
        with self.assertRaises(RuntimeError):
            self.backend.delete_snapshot(FakeSid('uno', exists=True))

    def test_a_snapshot_already_gone_is_not_an_error(self):
        FakeSnapshots.answer = None
        self.assertTrue(
            self.backend.delete_snapshot(FakeSid('uno', exists=False)))


class CreatedTruthTests(unittest.TestCase):
    # Imported inside the tests on purpose: a module level import of an API
    # that does not exist yet would abort the whole file, and then the
    # behaviour tests above could not show the old code failing.

    def setUp(self):
        from bitgnome.backend import (newest_snapshot_path,
                                      snapshot_was_created)
        self.newest = newest_snapshot_path
        self.created = snapshot_was_created

    def test_the_newest_path_is_the_first_one(self):
        self.assertEqual(
            self.newest([FakeSid('nueva'), FakeSid('vieja')]),
            '/destino/nueva')
        self.assertIsNone(self.newest([]))

    def test_a_new_snapshot_is_detected_when_the_count_does_not_move(self):
        # The copy succeeded and retention removed an old point in the same
        # pass: two before, two after, and the newest one is different.
        before = self.newest([FakeSid('b'), FakeSid('a')])
        after = [FakeSid('c'), FakeSid('b')]
        self.assertTrue(self.created(before, after),
                        'counting called a real snapshot "nothing saved"')

    def test_no_new_snapshot_is_not_invented(self):
        before = self.newest([FakeSid('b'), FakeSid('a')])
        self.assertFalse(self.created(before, [FakeSid('b'), FakeSid('a')]))
        self.assertFalse(self.created(before, []))

    def test_the_first_snapshot_ever_counts(self):
        self.assertTrue(self.created(None, [FakeSid('primera')]))


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('DELETE_AND_CREATED_TESTS_PASSED')
    else:
        raise SystemExit(1)
