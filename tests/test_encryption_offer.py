"""The wizard must not offer encryption the core cannot do (#237).

On a 1.x core the wizard showed the encryption checkbox for any local
profile and labelled it ``EncFS``, then applied it by calling
``setup_local_gocryptfs()``, which is the only setup the app has. The
two series implement different engines and neither knows the other's
modes::

    1.5.5  : ['local', 'ssh', 'local_encfs', 'ssh_encfs']
    2.0rc2 : ['local', 'local_gocryptfs', 'ssh', 'ssh_gocryptfs']
    files mentioning gocryptfs: 0 in 1.5.5, 14 in 2.0rc2

Asking the core to validate the mode is no protection, because it does
not::

    setSnapshotsMode('local_gocryptfs')  ->  accepted on 1.5.5

This went unnoticed while the only package targeted Arch, where the
dependency is a 2.0 core. The Debian package installs against 1.5.5.

A correction worth keeping, since the first version of this suite was
built on it: ``SNAPSHOT_MODES`` is an *instance* attribute, so
``hasattr(Config, 'SNAPSHOT_MODES')`` is False on 2.0 as well and
separates nothing. The class marker that does is
``localGocryptfsPath``, which mirrors the existing ``localEncfsPath``
check for EncFS.
"""
import os
import re
import sys
import unittest
from pathlib import Path

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from bitgnome import backend as _backend            # noqa: E402
from bitgnome.wizard import FirstRunWizard          # noqa: E402

from helpers import TestApp, isolated_home, widget_texts   # noqa: E402

DESTINATION_STEP = 3

# Markers on the core's Config class, one per series. Patching these is
# how an older engine is simulated: a 1.x core cannot be installed from a
# test, and the app decides what it can offer from exactly this.
GOCRYPTFS_MARKER = 'localGocryptfsPath'
ENCFS_MARKER = 'localEncfsPath'


def core_supports_gocryptfs():
    """Replicated here on purpose, and not imported from the app.

    A test that reaches for a helper the previous code does not have
    fails with AttributeError against it, which proves only that the
    helper is new. This suite has to fail on the behaviour instead.
    """
    config = _backend.config
    return config is not None and hasattr(config.Config, GOCRYPTFS_MARKER)

OFFER = 'Cifrar la copia'

# Since #275 the refusal has two reasons with two different owners, and
# the tests have to tell them apart, because naming the wrong one is the
# whole defect each of them guards against.
#
#   OUR_LIMITATION  the core encrypts and this app cannot drive it (#274)
#   ENGINE_LACKS_IT the core has no gocryptfs at all (1.5.5)
#
# EXPLANATION stays as the "something was said" marker, matching the
# sentence both share, so the tests that only care about silence keep
# working whichever reason applies.
EXPLANATION = 'copias sin cifrar funcionan'
OUR_LIMITATION = 'todavía no puede preparar copias'
ENGINE_LACKS_IT = 'no incluye'

# The sentence used to blame the core for not implementing gocryptfs. The
# core most people have does implement it - Fedora's 1.7.0 reports
# local_gocryptfs - and the app is what cannot drive its mount API, so
# that wording sent someone hunting for a core that was not the problem
# (#274).
BLAMING_THE_CORE = re.compile(r'no implementa|no admite|no soporta|no incluye')

# And the mirror image, which #275 created: telling someone on a core
# with no gocryptfs that the *app* cannot do it yet leaves them waiting
# for a release that will not help, when a newer core would.
BLAMING_THE_APP = re.compile(r'Esta aplicación')

# Any version number in the explanation is the bug of #248: the app knows
# this engine cannot do it and does not know which release could.
A_VERSION_NUMBER = re.compile(r'\b\d+\.\d+')


class EncryptionOfferTests(unittest.TestCase):
    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.assertTrue(
            core_supports_gocryptfs(),
            'this machine runs a core without gocryptfs, so the 2.0 half of '
            'this suite cannot be measured here')

    def pretend_core(self, gocryptfs):
        """Swap the markers the app reads, and put them back afterwards.

        The class itself is patched rather than any function of ours, so
        the same simulation works against code that asks the question a
        different way.
        """
        config_class = _backend.config.Config
        original = {name: getattr(config_class, name, None)
                    for name in (GOCRYPTFS_MARKER, ENCFS_MARKER)}

        def restore():
            for name, value in original.items():
                if value is None:
                    if hasattr(config_class, name):
                        delattr(config_class, name)
                else:
                    setattr(config_class, name, value)

        self.addCleanup(restore)
        if gocryptfs:
            if original[ENCFS_MARKER] is not None:
                delattr(config_class, ENCFS_MARKER)
        else:
            # A 1.x core: EncFS where gocryptfs is not.
            if hasattr(config_class, GOCRYPTFS_MARKER):
                delattr(config_class, GOCRYPTFS_MARKER)
            setattr(config_class, ENCFS_MARKER,
                    original[GOCRYPTFS_MARKER] or property(lambda self: ''))

    def destination_page(self, gocryptfs):
        """The wizard page that offers encryption, on a core of our choosing."""
        self.pretend_core(gocryptfs)
        wizard = FirstRunWizard(self.app)
        self.addCleanup(wizard.destroy)
        wizard.step = DESTINATION_STEP
        wizard._render()
        return wizard, widget_texts(wizard)

    def test_a_2_0_core_is_offered_encryption(self):
        """The floor: if nothing is offered anywhere, the rest is vacuous."""
        _wizard, texts = self.destination_page(gocryptfs=True)
        self.assertTrue(
            any(OFFER in text for text in texts),
            f'the wizard never offered encryption on a core that supports '
            f'it, so this suite is not looking at the right page: {texts}')

    def test_an_older_core_is_not_offered_encryption(self):
        _wizard, texts = self.destination_page(gocryptfs=False)
        self.assertFalse(
            any(OFFER in text for text in texts),
            'the wizard offers encryption the core cannot do, and applying '
            'it writes a mode the engine does not implement')

    def test_an_older_core_is_told_why(self):
        """Silence looks like a bug; the option vanishing needs a reason."""
        _wizard, texts = self.destination_page(gocryptfs=False)
        self.assertTrue(
            any(EXPLANATION in text for text in texts),
            f'the option is gone with no explanation: {texts}')

    def test_an_older_core_is_not_told_it_is_the_app_that_cannot(self):
        """The mirror of #274, which #275 created.

        #274 was right to stop blaming the core: 1.7.0 implements
        gocryptfs and the app was what could not drive it. Once the app
        can (#275), the only cores still refused are the ones with no
        gocryptfs at all, and "this app cannot yet" became the false half
        - it tells someone on 1.5.5 to wait for a release, when what
        helps is a newer core.
        """
        _wizard, texts = self.destination_page(gocryptfs=False)
        said = [text for text in texts if EXPLANATION in text]
        self.assertTrue(said, f'the explanation is gone entirely: {texts}')
        for text in said:
            with self.subTest(text=text[:60]):
                self.assertIsNone(
                    BLAMING_THE_APP.search(text),
                    f'a core with no gocryptfs is described as the app not '
                    f'being ready, which points the reader at the wrong fix: '
                    f'{text}')

    def test_encfs_is_never_named_as_the_engine(self):
        """The app has never had an EncFS setup, so it must not claim one."""
        sources = (ROOT / 'bitgnome' / 'wizard.py').read_text(encoding='utf-8')
        offending = [line.strip() for line in sources.splitlines()
                     if 'EncFS' in line and not line.strip().startswith('#')]
        self.assertEqual(
            offending, [],
            f'the wizard still names EncFS as the engine it will use: '
            f'{offending}')

    def test_the_backend_refuses_on_a_core_without_gocryptfs(self):
        """Defence where it counts: the core accepts the mode regardless.

        The destination is deliberately not empty, so that code without
        the check stops at its own destination test instead of starting a
        real gocryptfs store. This machine has the binary installed, and a
        test is no place to find that out.
        """
        self.pretend_core(gocryptfs=False)
        destination = Path(os.environ['HOME']) / 'dest'
        destination.mkdir(parents=True, exist_ok=True)
        (destination / 'something.txt').write_text('in the way')
        with self.assertRaises(RuntimeError) as caught:
            self.app.backend.setup_local_gocryptfs(
                str(destination), 'irrelevant')
        self.assertIn(
            ENGINE_LACKS_IT, str(caught.exception),
            f'the setup refused, but for the wrong reason: this core has no '
            f'gocryptfs at all, so saying the app cannot do it yet leaves '
            f'the reader waiting for a release instead of updating the core '
            f'({caught.exception})')
        self.assertIsNone(
            BLAMING_THE_APP.search(str(caught.exception)),
            f'the refusal blames the app for a core that genuinely has no '
            f'gocryptfs ({caught.exception})')
        self.assertIsNone(
            A_VERSION_NUMBER.search(str(caught.exception)),
            f'the refusal names a version, which is the mistake of #248 '
            f'({caught.exception})')

    def pretend_mount_api(self, manager):
        """Hide or restore the mount API this app is written against.

        Patched as a module attribute rather than by faking a version,
        for the reason #248 exists: what decides the answer is whether
        the thing is there.
        """
        original = _backend.mount
        self.addCleanup(lambda: setattr(_backend, 'mount', original))

        class FakeMountModule:
            pass

        module = FakeMountModule()
        if manager is not None:
            module.MountManager = manager
        _backend.mount = module

    def test_a_core_that_encrypts_but_we_cannot_drive_is_not_offered_it(self):
        """The hole #274 came out of.

        Fedora's 1.7.0 reports local_gocryptfs, so asking the core
        answered yes, the option was offered, the user picked it, and the
        setup died with "module 'mount' has no attribute 'MountManager'".
        The core can encrypt. This app cannot drive that core's mounts.
        Those are different questions and only the second one decides
        whether an offer is honest.
        """
        self.assertTrue(
            hasattr(_backend, 'can_set_up_gocryptfs'),
            'nothing asks whether this app can set encryption up with the '
            'installed core, so the offer is based on what the core can do '
            'and the user finds out the difference by hand')
        self.pretend_mount_api(None)
        self.assertFalse(
            _backend.can_set_up_gocryptfs(),
            'encryption is still considered available with a core whose '
            'mount API this app cannot drive')

    def test_that_core_is_told_the_truth_about_whose_limitation_it_is(self):
        """And not sent looking for a different core.

        The old sentence said the core does not implement gocryptfs. On
        the core this measures, that is simply false.
        """
        self.pretend_core(gocryptfs=True)
        self.pretend_mount_api(None)
        wizard = FirstRunWizard(self.app)
        self.addCleanup(wizard.destroy)
        wizard.step = DESTINATION_STEP
        wizard._render()
        texts = widget_texts(wizard)
        self.assertFalse(
            any(OFFER in text for text in texts),
            'encryption is offered on a core whose mounts this app cannot '
            'drive, which is the promise that broke')
        said = [text for text in texts if OUR_LIMITATION in text]
        self.assertTrue(
            said,
            'the option is gone and nothing says why, which looks like a bug')
        for text in said:
            with self.subTest(text=text[:60]):
                self.assertIsNone(
                    BLAMING_THE_CORE.search(text),
                    f'the explanation blames the core for something it does '
                    f'do, which sends the reader after a different core: '
                    f'{text}')
                self.assertIsNone(
                    A_VERSION_NUMBER.search(text),
                    f'the explanation names a version (#248): {text}')

    def test_no_user_facing_string_names_a_version(self):
        """Naming 2.0 was wrong advice, not just imprecise wording (#248).

        Measured in clean containers, gocryptfs arrived during 1.x::

            1.5.5  : local, ssh, local_encfs, ssh_encfs
            1.7.0  : local, local_gocryptfs, ssh, local_encfs, ssh_encfs
            2.0rc2 : local, local_gocryptfs, ssh, ssh_gocryptfs

        So someone on 1.5.5 was told to fetch a release candidate when
        1.7.0, which the AUR and Fedora both ship, would have done. The
        app cannot know which release helps, only that this one cannot,
        and the accurate option is to say less.
        """
        _wizard, texts = self.destination_page(gocryptfs=False)
        said = [text for text in texts if EXPLANATION in text]
        self.assertTrue(said, f'the explanation is gone entirely: {texts}')
        for text in said:
            self.assertIsNone(
                A_VERSION_NUMBER.search(text),
                f'the wizard still explains the missing option by naming a '
                f'version: {text!r}')

    def test_the_marker_read_is_the_one_that_separates_the_series(self):
        """SNAPSHOT_MODES is an instance attribute, so the class says nothing.

        That is how the first version of this was wrong: absent on 2.0 as
        well, separating nothing.
        """
        self.assertFalse(
            hasattr(_backend.config.Config, 'SNAPSHOT_MODES'),
            'SNAPSHOT_MODES is on the class after all, so the reason given '
            'for reading a different marker no longer holds')
        self.pretend_core(gocryptfs=False)
        self.assertFalse(
            core_supports_gocryptfs(),
            'the simulated 1.x core still looks like 2.0, so every other '
            'test here is measuring the wrong thing')


if __name__ == '__main__':
    result = unittest.main(exit=False)
    if result.result.wasSuccessful():
        print('ENCRYPTION_OFFER_TESTS_PASSED')
    else:
        raise SystemExit(1)
