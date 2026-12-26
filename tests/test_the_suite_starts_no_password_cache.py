"""An isolated HOME must not start the engine's password cache daemon.

It outlives the suite and nobody stops it: 314 were found running.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.helpers import isolated_home  # noqa: E402

import mount  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402


@unittest.skipUnless(
    hasattr(getattr(mount, 'MountManager', None), '_ensure_password_cache'),
    'this engine starts its cache elsewhere')
class NoDaemonTests(unittest.TestCase):
    def test_looking_for_the_cache_starts_nothing(self):
        isolated_home(self)
        manager = object.__new__(mount.MountManager)
        manager.cfg = Backend().cfg
        self.assertTrue(manager.cfg.passwordUseCache(),
                        'with the cache off the engine would not start it')
        with mock.patch.object(mount.subprocess, 'Popen') as popen:
            manager._ensure_password_cache()
        popen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
