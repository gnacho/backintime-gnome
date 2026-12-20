"""What the README promises has to be in the code, and the other way round.

Three claims had drifted away from the source: a "complete Manage profiles
window" that cannot create, rename or delete a profile, an "rsync options"
expander that actually holds checksums, ACLs and the log level, and "the
core returns 1/1/1 for every unit", which is only true for the units it does
not compute a date for.

Prose cannot be tested in general, so each check ties one sentence to one
measurable fact: a method the code calls or does not call, or what the
installed core really does. Both READMEs are checked, because a correction
applied to one of them only is the next drift.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ENGLISH = ROOT / 'README.md'
SPANISH = ROOT / 'README.es.md'
CORE_CONFIG = Path('/usr/share/backintime/common/config.py')


def source(*names):
    return '\n'.join((ROOT / 'bitgnome' / name).read_text(errors='replace')
                     for name in names)


def flat(path):
    return ' '.join(path.read_text(errors='replace').split())


def uses(symbol, *names):
    """Whether the frontend calls ``symbol``, ignoring comments.

    The docstrings of prefs.py name these setters while explaining them, so
    counting raw occurrences would answer yes to everything.
    """
    body = source(*names)
    lines = [line for line in body.splitlines()
             if not line.lstrip().startswith('#')]
    return any(f'{symbol}(' in line for line in lines)


class ReadmeTests(unittest.TestCase):
    def setUp(self):
        # Collapsed to one line each: the sentences below are wrapped at 80
        # columns in the file, so a raw search would depend on where the
        # wrap happens to fall.
        self.english = flat(ENGLISH)
        self.spanish = flat(SPANISH)

    def both(self):
        return (('README.md', self.english), ('README.es.md', self.spanish))

    # ------------------------------------------------- managing profiles
    def _manages_profiles(self):
        """Whether the preferences window really manages profiles.

        Measured on the calls, not on the window's title, which has claimed
        to manage them since the first version.
        """
        return (uses('create_profile', 'prefs.py')
                and uses('rename_profile', 'prefs.py')
                and uses('delete_profile', 'prefs.py'))

    def test_profile_management_is_not_promised(self):
        if self._manages_profiles():
            self.skipTest('profiles can be managed now')
        for name, body in self.both():
            self.assertNotIn(
                'complete *Manage profiles*', body,
                f'{name} calls the window complete while it cannot create, '
                'rename or delete a profile')
            self.assertNotIn('completa de *Gestionar perfiles*', body, name)

    def test_the_window_says_what_it_does_with_profiles(self):
        """The sentence has to follow the code in both directions.

        It said "it does not create, rename or delete them", which was true
        and had to stop being said the day it stopped being true. The check
        is on the calls, so it flips on its own either way.
        """
        if self._manages_profiles():
            self.assertNotIn('it does not create, rename or delete them',
                             self.english)
            self.assertNotIn('no los crea, renombra ni borra', self.spanish)
            self.assertIn('create, rename and delete', self.english)
            self.assertIn('crear, renombrar y borrar', self.spanish)
            return
        self.assertIn('it does not create, rename or delete them',
                      self.english)
        self.assertIn('no los crea, renombra ni borra', self.spanish)

    # ------------------------------------------------- custom schedules
    def test_custom_schedules_are_claimed_because_they_exist(self):
        # The claim was false when the audit was written and true after
        # #91: the check is on the code, so it follows either way.
        implemented = uses('setCustomBackupTime', 'prefs.py')
        self.assertTrue(
            implemented,
            'prefs.py no longer writes a custom schedule: the README claim '
            'has to go back to being a promise')
        self.assertIn('custom hours', self.english)
        self.assertIn('horas a medida', self.spanish)

    # ------------------------------------------------------ rsync flags
    def test_rsync_flags_are_not_presented_as_options(self):
        exposed = uses('setRsyncOptions', 'prefs.py',
                       'settings_sheet.py') or uses(
                           'setBwLimit', 'prefs.py', 'settings_sheet.py')
        if exposed:
            self.skipTest('rsync flags are editable now: update this check')
        self.assertNotIn('rsync options, log level', self.english)
        self.assertNotIn('opciones de rsync, nivel de registro', self.spanish)
        for name, body in self.both():
            self.assertTrue(
                'rsyncOptions' in body and 'bwlimit' in body,
                f'{name} does not say which rsync settings are left out')

    def test_what_that_expander_really_holds_is_named(self):
        sheet = source('settings_sheet.py')
        for symbol in ('setUseChecksum', 'setPreserveAcl'):
            self.assertIn(symbol, sheet,
                          f'the sheet no longer writes {symbol}')
        self.assertIn('checksums, ACLs, extended attributes', self.english)
        self.assertIn('sumas de comprobación, ACL, atributos extendidos',
                      self.spanish)

    # --------------------------------------------------------- 1/1/1
    def test_the_retention_claim_is_not_about_every_unit(self):
        for name, body in self.both():
            self.assertNotIn('1/1/1 for every unit', body, name)
            self.assertNotIn('1/1/1 para todas', body, name)

    def test_the_core_really_computes_a_date_for_the_three_units(self):
        """The measurement the corrected sentence rests on."""
        if not CORE_CONFIG.is_file():
            self.skipTest('the Back In Time core is not installed')
        body = CORE_CONFIG.read_text(errors='replace')
        found = re.search(
            r'def _remove_old_snapshots_date\(.*?(?=\ndef |\nclass |\Z)',
            body, re.S)
        self.assertIsNotNone(
            found, 'the core no longer has _remove_old_snapshots_date')
        computed = found.group(0)
        for unit in ('DAY', 'WEEK', 'YEAR'):
            self.assertIn(f'TimeUnit.{unit}', computed,
                          f'the core stopped computing a cutoff for {unit}')
        self.assertIn('date(1, 1, 1)', computed,
                      'the core no longer falls back to 1/1/1')

    # ------------------------------------------------------- roadmap
    def test_the_roadmap_does_not_promise_what_is_already_there(self):
        """An implemented roadmap entry is an out of date claim too.

        Both files listed "a real progress bar during restore" as pending
        while the restore grew one, which tells a reader looking for the
        feature that it is not there.
        """
        window = source('window.py')
        if 'clear_rsync_progress' not in window:
            self.skipTest('the restore still has no progress')
        self.assertNotIn('Real progress bar during restore', self.english)
        self.assertNotIn('Barra de progreso real durante la restauración',
                         self.spanish)

    def test_the_backup_bullet_mentions_the_percentage(self):
        """The backup read the same progress file the restore did.

        It showed only the stage for as long as the copy took, so the
        README described a dialog that "reads takeSnapshotMessage()" and
        stopped there. Measured on the call, which is the thing that puts
        the number on the bar.
        """
        if 'rsync_progress' not in source('window.py'):
            self.skipTest('the backup shows no percentage')
        self.assertIn('a percentage with the estimated time', self.english)
        self.assertIn('un porcentaje con el tiempo estimado', self.spanish)

    def test_the_encryption_bullet_matches_what_can_be_set_up(self):
        """It said "local encryption" while SSH was turned away (#29).

        Tied to the call that creates the remote profile, in both
        directions: dropping the feature has to take the sentence with it,
        and adding it has to update the prose.
        """
        if 'setup_ssh_gocryptfs' not in source('backend.py'):
            self.assertIn('Guided local encryption', self.english)
            self.assertIn('Cifrado local guiado', self.spanish)
            return
        self.assertIn('Guided encryption, local or over SSH', self.english)
        self.assertIn('Cifrado guiado, local o por SSH', self.spanish)
        self.assertNotIn('Guided local encryption', self.english)
        self.assertNotIn('Cifrado local guiado', self.spanish)

    def test_both_readmes_offer_the_aur_package_first(self):
        """It is published, so cloning is no longer the shortest way (#255).

        The Arch section opened with "the package lives in packaging/aur"
        and three ways to build the engine, which was accurate while the
        package existed only here and is now the long way round.
        """
        for path in (ENGLISH, SPANISH):
            text = path.read_text(errors='replace')
            self.assertTrue(
                'paru -S backintime-gnome' in text,
                f'{path.name} never shows the one-line install')
            self.assertTrue(
                'aur.archlinux.org/packages/backintime-gnome' in text,
                f'{path.name} does not link the published package')
            # Inside the Arch section only. The first mention of the 2.0
            # engine package in the file is the compatibility table, which
            # is not an instruction: comparing against that measured
            # nothing and failed on a README that was already right.
            section = text[text.index('### Arch Linux'):]
            helper = section.index('paru -S backintime-gnome')
            manual = section.index('packaging/backintime-cli-2.0')
            self.assertLess(
                helper, manual,
                f'{path.name} still puts building it by hand before the '
                f'package a user can simply install')

    def test_both_readmes_show_the_guided_encrypted_setup(self):
        """The one thing here the Qt frontend cannot do (#219).

        Two releases went into that flow and neither README had a picture
        of it, so anyone deciding whether to install this could not see
        the feature at all.
        """
        for path, folder, name in ((ENGLISH, 'en', 'encryption'),
                                   (SPANISH, 'es', 'cifrado')):
            reference = f'capturas/{folder}/{name}.png'
            # assertIn would print the whole README when it fails.
            self.assertTrue(
                reference in path.read_text(errors='replace'),
                f'{path.name} shows no capture of the encrypted setup')
            shot = ROOT / 'capturas' / folder / f'{name}.png'
            self.assertTrue(
                shot.exists(),
                f'{path.name} points at {reference}, which is not there')
            self.assertGreater(
                shot.stat().st_size, 10_000,
                f'{reference} is too small to be a window')

    def test_the_capture_script_can_still_paint_it(self):
        """Hand-made captures rot; this one has to stay regenerable."""
        script = (ROOT / 'packaging' / 'screenshots.py').read_text(
            errors='replace')
        self.assertTrue(
            'EncryptionSetupDialog' in script,
            'the encrypted setup capture is not produced by '
            'screenshots.py, so it cannot be regenerated in both languages')
        for name in ('encryption', 'cifrado'):
            self.assertTrue(
                f"'{name}'" in script,
                f'screenshots.py does not know the {name} output name')

    def test_the_remote_folder_is_really_inspected_first(self):
        """"before anything is written" is an order, so measure the order.

        The probe has to run before the first config write, not after:
        that is the whole difference with letting the core refuse an
        occupied cipher directory and then rolling the profile back.
        """
        body = source('backend.py')
        if 'setup_ssh_gocryptfs' not in body:
            self.skipTest('there is no remote setup to describe')
        start = body.index('def setup_ssh_gocryptfs')
        end = body.index('def setup_local_gocryptfs', start)
        flow = body[start:end]
        self.assertIn('remote_cipher_state', flow)
        self.assertLess(flow.index('remote_cipher_state'),
                        flow.index('setSnapshotsMode'),
                        'the remote folder is inspected after the config has '
                        'already been changed, so the README claim about '
                        'checking it first is wrong')
        self.assertIn('inspected over SSH *before* anything is written',
                      self.english)
        self.assertIn('se inspecciona por SSH *antes* de escribir nada',
                      self.spanish)

    def test_the_app_still_detects_that_cutoff(self):
        retention = source('retention.py')
        self.assertIn('engine_inert', retention)
        for name, body in self.both():
            self.assertTrue('1/1/1' in body,
                            f'{name} stopped explaining the inert cutoff')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('README_CLAIMS_TESTS_PASSED')
    else:
        raise SystemExit(1)
