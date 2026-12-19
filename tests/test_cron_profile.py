"""The schedule check has to be about this profile, not about any profile.

_cron_installed() ended in `'backintime' in out.stdout.lower()`, which is
true as soon as *any* profile is scheduled. The core writes crontab lines
for every profile (config.py: profiles_cron_lines) and swallows write
errors, so with two profiles, scheduling the second one and failing to
write was reported as scheduled because the first profile's line was still
there. No copy of the second profile ever ran.

The obvious fix is wrong: the core adds `--profile <id>` only for profiles
other than the first (config.py:_cron_cmd), so looking for `--profile 1`
matches nothing at all. The first profile is the line that names no
profile.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BIT = '/usr/bin/backintime'


class CronLineTests(unittest.TestCase):
    def setUp(self):
        from bitgnome.backend import cron_line_runs_profile
        self.matches = cron_line_runs_profile

    def test_the_core_really_omits_the_profile_for_the_first_one(self):
        # The premise, read from the installed core rather than assumed.
        source = Path('/usr/share/backintime/common/config.py')
        if not source.exists():
            self.skipTest('the Back In Time core is not installed')
        text = source.read_text()
        self.assertIn("if profile_id != '1':", text,
                      'the core changed how it names profiles in cron')

    def test_the_first_profile_is_the_line_with_no_profile_argument(self):
        line = f'*/30 * * * * {BIT} backup --background'
        self.assertTrue(self.matches(line, '1'))
        self.assertFalse(self.matches(line, '2'),
                         'the first profile line was read as the second')

    def test_another_profile_needs_its_own_id(self):
        line = f'*/30 * * * * {BIT} --profile 2 backup --background'
        self.assertTrue(self.matches(line, '2'))
        self.assertFalse(
            self.matches(line, '1'),
            'another profile\'s line was read as the first profile\'s')
        self.assertFalse(self.matches(line, '3'))

    def test_a_commented_line_is_not_a_schedule(self):
        marker = ('#Back In Time system entry, this will be edited by '
                  'the gui:')
        self.assertFalse(self.matches(marker, '1'))
        self.assertFalse(
            self.matches(f'# */30 * * * * {BIT} backup --background', '1'),
            'a disabled line was read as an active schedule')

    def test_an_unrelated_cron_line_is_not_a_schedule(self):
        self.assertFalse(self.matches('0 3 * * * /usr/bin/pacman -Syu', '1'))
        self.assertFalse(self.matches('', '1'))
        self.assertFalse(self.matches(None, '1'))

    def test_a_backintime_line_that_is_not_a_backup_does_not_count(self):
        line = f'0 4 * * * {BIT} --profile 2 snapshots-list'
        self.assertFalse(self.matches(line, '2'))

    def test_the_config_argument_does_not_confuse_the_match(self):
        line = (f'*/30 * * * * {BIT} --profile 2 '
                '--config /home/nacho/.config/backintime/config '
                'backup --background')
        self.assertTrue(self.matches(line, '2'))
        self.assertFalse(self.matches(line, '1'))


class FakeRun:
    """What `crontab -l` answered."""

    def __init__(self, stdout):
        self.stdout = stdout
        self.stderr = ''
        self.returncode = 0


class CronInstalledTests(unittest.TestCase):
    """The gate itself, as apply_automation() uses it."""

    def setUp(self):
        from helpers import isolated_home
        import bitgnome.backend as backend_module
        from bitgnome.backend import Backend
        self.home = isolated_home(self)
        self.module = backend_module
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        # A schedule that is neither DISABLED nor UDEV, so the check runs.
        self.backend.cfg.setScheduleMode(self.backend.cfg.HOUR)

        self.original_which = backend_module.shutil.which
        self.original_run = backend_module.subprocess.run
        backend_module.shutil.which = lambda name: (
            '/usr/bin/crontab' if name == 'crontab' else None)
        self.addCleanup(self._restore)

    def _restore(self):
        self.module.shutil.which = self.original_which
        self.module.subprocess.run = self.original_run

    def _crontab_says(self, text):
        self.module.subprocess.run = (
            lambda *_args, **_kwargs: FakeRun(text))

    def test_the_first_profile_sees_its_own_line(self):
        self._crontab_says(f'*/30 * * * * {BIT} backup --background\n')
        self.assertTrue(self.backend._cron_installed())

    def test_another_profile_is_not_covered_by_the_first_one(self):
        # Profile 2 was switched to a schedule and the crontab write failed,
        # which the core swallows. Only profile 1's line is there.
        # setCurrentProfile() does nothing for a profile that is not
        # there, and the check would still run as profile 1.
        new_id = self.backend.cfg.addProfile('Segundo')
        self.assertTrue(new_id, 'could not create a second profile')
        self.backend.cfg.setCurrentProfile(new_id)
        self.assertEqual(self.backend.current_profile(), new_id)
        # A fresh profile is DISABLED, and the check returns early for that.
        self.backend.cfg.setScheduleMode(self.backend.cfg.HOUR)
        self._crontab_says(f'*/30 * * * * {BIT} backup --background\n')
        self.assertFalse(
            self.backend._cron_installed(),
            'the window reported profile 2 as scheduled because profile 1 '
            'is')

    def test_a_crontab_without_backintime_is_not_a_schedule(self):
        self._crontab_says('0 3 * * * /usr/bin/pacman -Syu\n')
        self.assertFalse(self.backend._cron_installed())


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('CRON_PROFILE_TESTS_PASSED')
    else:
        raise SystemExit(1)
