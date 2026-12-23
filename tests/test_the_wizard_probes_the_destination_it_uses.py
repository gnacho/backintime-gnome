"""The wizard probes the destination it uses, not just the one it picked (#461).

``destination_write_problem()`` is the only write probe in the app, and it
says why it exists: «Only the encrypted path ran a write probe, so a
read-only or absent destination was accepted in silence and surfaced as a
failed backup hours later».

In the wizard it was called in exactly one place - the folder chooser - and
``_apply()`` never called it. Its two destination checks both live inside
``if self.encrypt:``, so the ordinary unencrypted first backup wrote
whatever was in ``self.destination`` without asking whether it could be
written to. The engines do not help: ``set_snapshots_path()`` in 1.5.5,
1.7.0 and 2.0.0-rc2 all write the value blindly and validate nothing.

The way in is ``_preselect()``, which fills ``self.destination`` straight
from the stored configuration, plus the ``first-run`` action that reopens
the wizard at any time: a user whose external disk came back mounted
read-only walks through it without ever touching the chooser.

Measured, in the unencrypted branch:

    read-only destination      _apply() -> True, _applied True, said ''
    destination that is gone   _apply() -> True, _applied True, said ''

and ``_apply()`` goes on to Worker(apply_automation), so a schedule was
installed pointing at a destination nothing can write to.

``prefs`` already does this right: ``_set_destination()`` is a single funnel
both ways in go through, and it probes before writing. This is the wizard
catching up, and it is the same gap ``_apply()`` already closed for the
include list in its own words - «Checked again here and not only at the
chooser ... that is exactly the case nobody notices».
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome import backend as _backend  # noqa: E402
from bitgnome.wizard import FirstRunWizard  # noqa: E402

from helpers import (TestApp, find_widget_by_label,  # noqa: E402
                     isolated_home)


class WizardDestinationProbeTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')

        WizardDestinationProbeTests.serial += 1
        root = Path(self.home.name)
        self.source = root / ('datos%d' % self.serial)
        self.source.mkdir()
        (self.source / 'fichero.txt').write_text('hola')

        self.readonly = root / ('solo-lectura%d' % self.serial)
        self.readonly.mkdir()
        os.chmod(self.readonly, 0o555)
        # 000 directories defeat rmtree, and this one is 555 only while the
        # test needs it to be.
        self.addCleanup(os.chmod, self.readonly, 0o755)

        self.absent = root / ('no-existe%d' % self.serial)
        self.writable = root / ('bueno%d' % self.serial)
        self.writable.mkdir()

        self.scheduled = []
        self.app.backend.apply_automation = lambda: (
            self.scheduled.append(True) or True)

    def wizard_for(self, destination, encrypt=False):
        wizard = FirstRunWizard(self.app)
        self.addCleanup(wizard.destroy)
        wizard.step = 3
        wizard._render()
        wizard.folders = {str(self.source)}
        wizard.destination = str(destination)
        wizard.destination_confirmed = str(destination)
        wizard.encrypt = encrypt
        wizard.frequency = 'none'
        self.said = []
        wizard._toast = lambda message, *a, **kw: self.said.append(message)
        return wizard

    def apply_to(self, destination, encrypt=False):
        """Press «Empezar» on ``destination``, returning what was said."""
        self.wizard = self.wizard_for(destination, encrypt=encrypt)
        self.result = self.wizard._apply()
        return ' '.join(self.said)

    # ----------------------------------------------------------- premise

    def test_the_destinations_really_are_what_the_test_claims(self):
        # Without this the rest would pass over three folders that are all
        # perfectly writable, and prove nothing.
        self.assertTrue(
            _backend.destination_write_problem(str(self.readonly)),
            'the read-only destination is writable, so this file measures '
            'nothing')
        self.assertTrue(
            _backend.destination_write_problem(str(self.absent)),
            'the absent destination exists, so this file measures nothing')
        self.assertEqual(
            '', _backend.destination_write_problem(str(self.writable)),
            'the control destination is not writable either, so a refusal '
            'would prove nothing')

    # -------------------------------------------------- the refusal path

    def test_a_read_only_destination_is_refused(self):
        self.apply_to(self.readonly)
        self.assertFalse(
            self.result,
            'the wizard started a first backup into a folder it cannot '
            'write to')

    def test_a_read_only_destination_is_explained(self):
        said = self.apply_to(self.readonly)
        self.assertIn(
            'destino', said.lower(),
            'the destination was refused without telling the user it was '
            'the destination: %r' % said)

    def test_a_destination_that_is_not_there_is_refused(self):
        said = self.apply_to(self.absent)
        self.assertFalse(
            self.result,
            'the wizard stored a destination that does not exist: %r'
            % said)

    def test_a_refused_destination_is_not_marked_as_applied(self):
        self.apply_to(self.readonly)
        self.assertFalse(
            self.wizard._applied,
            '_applied is what stops a second run and what _notify() waits '
            'for, and it was set over a destination that was refused')

    def test_a_refused_destination_does_not_get_a_schedule(self):
        self.apply_to(self.readonly)
        self.assertEqual(
            [], self.scheduled,
            'a schedule was installed pointing at a destination nothing '
            'can write to, so every run from then on fails out of sight')

    def test_a_refused_destination_is_not_written_to_the_configuration(self):
        before = self.app.backend.destination_path()
        self.apply_to(self.readonly)
        self.assertEqual(
            before, self.app.backend.destination_path(),
            'the unusable destination was written into the configuration '
            'anyway')

    def test_nothing_is_left_in_the_configuration_without_a_save(self):
        # The lesson of #458: bailing out after the in-memory writes leaves
        # the app holding a configuration the disk does not have. The probe
        # has to happen before setInclude()/setScheduleMode(), not next to
        # set_destination_path() inside the same try.
        before = [tuple(entry) for entry in self.app.backend.cfg.include()]
        self.apply_to(self.readonly)
        after = [tuple(entry) for entry in self.app.backend.cfg.include()]
        self.assertEqual(
            before, after,
            'the folder list was already written into the in-memory '
            'configuration when the destination was refused, so the app '
            'holds folders the saved file does not have')

    # -------------------------------------------------------- the controls

    def test_a_writable_destination_still_goes_through(self):
        said = self.apply_to(self.writable)
        self.assertTrue(
            self.result,
            'control: an ordinary writable destination was refused: %r'
            % said)
        self.assertTrue(
            self.wizard._applied,
            'control: an ordinary destination did not finish the wizard')

    def test_a_writable_destination_is_written_and_scheduled(self):
        self.apply_to(self.writable)
        self.assertEqual(
            str(self.writable), self.app.backend.destination_path(),
            'control: the destination the user chose was not stored')
        self.assertEqual(
            [True], self.scheduled,
            'control: the schedule is still installed for a destination '
            'that works')

    def test_the_two_outcomes_do_not_say_the_same_thing(self):
        refused = self.apply_to(self.readonly)
        accepted = self.apply_to(self.writable)
        self.assertNotEqual(
            refused, accepted,
            'a destination that was refused and one that worked are '
            'announced with the same sentence')

    # ------------------------------------------------ the encrypted branch

    def test_encryption_still_accepts_a_destination_it_will_create(self):
        # destination_write_problem() refuses a folder that is not there -
        # «a typo must be reported, not turned into a new empty directory» -
        # but the encrypted setup creates it on purpose, through
        # write_probe()'s mkdir(parents=True, exist_ok=True). Probing the
        # encrypted branch with it would break an ordinary new profile.
        wizard = self.wizard_for(self.absent, encrypt=True)
        wizard._apply_encrypted = lambda: True
        # The password entries are built by the toggle, not by the flag:
        # setting wizard.encrypt alone left them absent and this test
        # reported an ERROR instead of measuring anything.
        find_widget_by_label(wizard.card, 'Cifrar la copia').set_active(True)
        wizard.password_entry.set_text('secreto')
        wizard.password_confirm.set_text('secreto')
        result = wizard._apply()
        self.assertTrue(
            result,
            'encrypting into a folder that does not exist yet was refused, '
            'and that is an ordinary new profile: %r' % (self.said,))

    def test_the_way_in_is_real(self):
        # The premise of the whole issue: self.destination does not only
        # come from the chooser. If _preselect() stopped reading the stored
        # destination, this bug would not be reachable and the fix above
        # would be guarding nothing.
        self.app.backend.set_destination_path(str(self.writable))
        self.app.backend.cfg.save()
        fresh = FirstRunWizard(self.app)
        self.addCleanup(fresh.destroy)
        self.assertEqual(
            str(self.writable), fresh.destination,
            '_preselect() no longer carries the stored destination into '
            'the wizard, so this file is measuring a path nobody takes')


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=2)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
