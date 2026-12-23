"""A refused first run leaves nothing behind in the configuration (#463).

``_apply()`` wrote four settings into the in-memory Config and only then
asked whether any of it could be saved::

    self.cfg.setInclude(entries)
    self.cfg.setScheduleMode(mode)
    self.cfg.setRemoveOldSnapshots(True, 2, year)
    self.backend.set_destination_path(self.destination)
    if not ui.save(self.cfg):
        self._toast(_('No se pudo guardar la configuración'))
        return False

When the save was refused it said so and returned, with all four writes
still in the configuration the app is holding. ``_apply_encrypted()`` ended
the same way, with a raise instead of a toast.

This file's premise is the file's own: ``_apply_encrypted()``'s docstring
already says that includes, schedule and retention written before a refusal
«would have stayed changed in the in-memory Config, for the next save by
any other screen to persist», and that «the file promises that nothing is
written until _apply()». Putting the gocryptfs setup first closed that hole
for a setup that refuses; it did not close it for the save itself
refusing, which is the one failure both branches share.

Measured, with a configuration whose save() answers False:

    antes      include []   schedule DISABLED   retencion (True, 10, YEAR)
    despues    include ['…/datos']   schedule DAY   retencion (True, 2, YEAR)

Nothing of that reached the disk, `_applied` stays False, so _notify()
never fires and the window never reloads either.

The retention is the one that matters: «10 years» silently became «2
years», the user never chose that as a standalone change, and the next
successful save from any other screen writes it out - after which the next
backup deletes everything older than two years.

``backend._save_config()`` handles this correctly for the profile
operations by re-reading before raising, but that is not transplantable:
``_reload_config()`` is ``konfig.Konfig().load(path)``, which only exists on
2.0, and 1.5.5 and 1.7.0 are precisely the engines whose save() returns
False. So the rollback has to be explicit, the way the undo buttons do it.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from bitgnome.wizard import FirstRunWizard  # noqa: E402

from helpers import (TestApp, find_widget_by_label,  # noqa: E402
                     isolated_home)


class RefusedFirstRunTests(unittest.TestCase):
    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.app = TestApp()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.cfg = self.app.backend.cfg

        RefusedFirstRunTests.serial += 1
        root = Path(self.home.name)
        self.source = root / ('datos%d' % self.serial)
        self.source.mkdir()
        (self.source / 'fichero.txt').write_text('hola')
        self.destination = root / ('destino%d' % self.serial)
        self.destination.mkdir()

        self.saves = []
        self.said = []

    def refuse_saves(self):
        # Restored on the way out: on 2.0 the core's Konfig is a singleton,
        # so a save() left stubbed here would follow the next test out of
        # this file.
        self.addCleanup(lambda: self.cfg.__dict__.pop('save', None))
        self.cfg.save = lambda *a, **kw: (self.saves.append(True)
                                          and False) or False

    def portrait(self):
        """The four settings _apply() writes, as the app currently holds them."""
        def ask(fn):
            try:
                return fn()
            except Exception:  # noqa: BLE001
                return '<raised>'
        return {
            'include': ask(lambda: [tuple(e) for e in self.cfg.include()]),
            'schedule': ask(lambda: self.cfg.scheduleMode()),
            'retention': ask(lambda: self.cfg.removeOldSnapshots()),
            'destination': ask(self.app.backend.destination_path),
        }

    def wizard_for(self, encrypt=False):
        wizard = FirstRunWizard(self.app)
        self.addCleanup(wizard.destroy)
        wizard.step = 3
        wizard._render()
        if encrypt:
            find_widget_by_label(wizard.card,
                                 'Cifrar la copia').set_active(True)
            wizard.password_entry.set_text('secreto')
            wizard.password_confirm.set_text('secreto')
        wizard.folders = {str(self.source)}
        wizard.destination = str(self.destination)
        wizard.destination_confirmed = str(self.destination)
        wizard.encrypt = encrypt
        # 'day' and not 'daily': SCHEDULE_CONST only knows hour/day/week/
        # none, and anything else falls back to DISABLED - which would leave
        # the schedule unchanged and quietly stop measuring it.
        wizard.frequency = 'day'
        wizard._toast = lambda message, *a, **kw: self.said.append(message)
        self.app.backend.apply_automation = lambda: True
        return wizard

    def refused_run(self):
        """Press «Empezar» with the save refusing. Returns before/after."""
        wizard = self.wizard_for()
        before = self.portrait()
        self.refuse_saves()
        self.result = wizard._apply()
        self.wizard = wizard
        return before, self.portrait()

    # ----------------------------------------------------------- premise

    def test_the_schedule_name_this_file_uses_is_a_real_one(self):
        # 'daily' is not a key of SCHEDULE_CONST, and using it made the
        # first measurement report the schedule as unchanged.
        from bitgnome.wizard import SCHEDULE_CONST
        self.assertIn('day', SCHEDULE_CONST,
                      'the frequency used below is not a real one, so the '
                      'schedule is never written and this file measures '
                      'one setting less than it claims')

    def test_the_save_really_is_refused(self):
        self.refused_run()
        self.assertTrue(
            self.saves,
            'the wizard never tried to save at all, so a configuration '
            'left unchanged would prove nothing')
        self.assertFalse(
            self.result,
            'the wizard reported success over a save that was refused')

    def test_the_settings_really_do_change_when_the_save_works(self):
        # Without this, a fix that simply stopped writing anything would
        # pass every test below.
        wizard = self.wizard_for()
        before = self.portrait()
        self.assertTrue(wizard._apply(),
                        'control: an ordinary first run was refused')
        after = self.portrait()
        self.assertNotEqual(
            before, after,
            'control: a first run that saved changed nothing at all')

    # ------------------------------------------------- the rollback

    def test_the_retention_policy_is_put_back(self):
        before, after = self.refused_run()
        self.assertEqual(
            before['retention'], after['retention'],
            'the retention policy the user never chose as a standalone '
            'change is still in the configuration the app holds, and the '
            'next save by any other screen writes it out: %r -> %r'
            % (before['retention'], after['retention']))

    def test_the_folder_list_is_put_back(self):
        before, after = self.refused_run()
        self.assertEqual(
            before['include'], after['include'],
            'the app is holding folders the saved file does not have, so '
            'it navigates and searches folders no backup will copy '
            '(same as #458): %r -> %r'
            % (before['include'], after['include']))

    def test_the_schedule_is_put_back(self):
        before, after = self.refused_run()
        self.assertEqual(
            before['schedule'], after['schedule'],
            'the app reports a schedule nothing installed: %r -> %r'
            % (before['schedule'], after['schedule']))

    def test_the_destination_is_put_back(self):
        before, after = self.refused_run()
        self.assertEqual(
            before['destination'], after['destination'],
            'the destination was left in the configuration without a '
            'save: %r -> %r' % (before['destination'], after['destination']))

    def test_nothing_at_all_is_left_behind(self):
        # Asked as a whole as well as piece by piece: a partial rollback is
        # the asymmetry #458 was about, and it would pass the four tests
        # above only one at a time.
        before, after = self.refused_run()
        self.assertEqual(
            before, after,
            'the file promises that nothing is written until _apply(), and '
            'a refused _apply() left something behind')

    def test_the_user_is_still_told(self):
        self.refused_run()
        self.assertTrue(
            self.said,
            'the rollback was done in silence, so the user pressed '
            '«Empezar» and nothing happened and nothing was said')

    def test_the_wizard_is_not_marked_as_applied(self):
        self.refused_run()
        self.assertFalse(
            self.wizard._applied,
            '_applied is what _notify() waits for, and it was set over a '
            'first run that saved nothing')

    # ------------------------------------------- a setter that raises

    def test_a_setter_that_raises_half_way_also_leaves_nothing_behind(self):
        # The other failure of the same try. setInclude() succeeds, the next
        # write raises, and the `except Exception` branch toasts and returns
        # with the folder list already changed.
        wizard = self.wizard_for()
        before = self.portrait()

        def boom(*args, **kwargs):
            raise RuntimeError('el motor no quiso')

        # Same singleton caution as refuse_saves().
        self.addCleanup(lambda: self.cfg.__dict__.pop('setScheduleMode',
                                                      None))
        self.cfg.setScheduleMode = boom
        self.assertFalse(wizard._apply(),
                         'the wizard reported success over a setter that '
                         'raised')
        self.assertEqual(
            before, self.portrait(),
            'a write that raised half way through left the earlier writes '
            'in the configuration the app holds')
        self.assertTrue(self.said,
                        'the setter raised and the user was told nothing')

    # --------------------------------------- a setting that cannot be read

    def test_a_setting_that_could_not_be_read_is_not_invented(self):
        # _config_snapshot() stores a sentinel for a getter that raised, and
        # _restore_config() skips it: there is nothing truthful to put back.
        #
        # Measured on the schedule and not on the retention, which was the
        # obvious choice: the retention is restored with
        # setRemoveOldSnapshots(*value), and unpacking the sentinel raises
        # before the setter is ever called, so a rollback that did try to
        # invent one looked exactly like a rollback that skipped it.
        wizard = self.wizard_for()
        written = []
        self.addCleanup(lambda: self.cfg.__dict__.pop('scheduleMode', None))
        self.addCleanup(
            lambda: self.cfg.__dict__.pop('setScheduleMode', None))
        real_setter = self.cfg.setScheduleMode

        def unreadable():
            raise RuntimeError('no se puede leer')

        def record(value, *args, **kwargs):
            written.append(value)
            return real_setter(value, *args, **kwargs)

        self.cfg.scheduleMode = unreadable
        self.cfg.setScheduleMode = record
        self.refuse_saves()

        self.assertFalse(wizard._apply(),
                         'the wizard reported success over a refused save')
        self.assertEqual(
            1, len(written),
            'the schedule was written twice: once by the apply and once by '
            'a rollback that had nothing truthful to put back, so it '
            'invented one: %r' % (written,))

    def test_an_unreadable_setting_does_not_stop_the_others(self):
        before = self.portrait()
        wizard = self.wizard_for()
        self.addCleanup(
            lambda: self.cfg.__dict__.pop('removeOldSnapshots', None))

        def unreadable():
            raise RuntimeError('no se puede leer')

        self.cfg.removeOldSnapshots = unreadable
        self.refuse_saves()
        wizard._apply()
        self.cfg.__dict__.pop('removeOldSnapshots', None)

        after = self.portrait()
        self.assertEqual(
            before['include'], after['include'],
            'one setting that could not be read stopped the folder list '
            'from being put back')
        self.assertEqual(
            before['destination'], after['destination'],
            'one setting that could not be read stopped the destination '
            'from being put back')

    # --------------------------------------------- the encrypted branch

    def source_of(self, name):
        """The body of a wizard method, with comments cut out.

        Read rather than run: _apply_encrypted() needs gocryptfs and a
        successful setup before its save can be the thing that refuses, and
        a test that skips reports an approval of something nobody checked.
        Comments are cut because a structural check that reads them is
        satisfied by writing *about* the code instead of writing it.
        """
        path = (Path(__file__).resolve().parents[1] / 'bitgnome'
                / 'wizard.py')
        lines = path.read_text().splitlines()
        start = next(index for index, line in enumerate(lines)
                     if line.strip().startswith('def %s(' % name))
        # Cut by indentation rather than by the next `def`: a nested
        # function would have ended the body in the middle of the method.
        indent = len(lines[start]) - len(lines[start].lstrip())
        body = []
        for line in lines[start + 1:]:
            stripped = line.strip()
            if stripped and (len(line) - len(line.lstrip())) <= indent:
                break
            body.append(line.split('#')[0].rstrip())
        return '\n'.join(body)

    def test_the_encrypted_branch_rolls_back_too(self):
        body = self.source_of('_apply_encrypted')
        self.assertIn(
            '_restore_config', body,
            'the encrypted branch writes the same includes, schedule and '
            'retention and ends with the same ui.save(), so a refusal '
            'there leaves exactly the same thing behind')

    def test_the_encrypted_branch_does_not_undo_its_own_setup(self):
        # setup_local_gocryptfs() has its own rollback for mode, path and
        # password, and it saves. Putting the destination back from here
        # would undo half of a setup that succeeded, without a save.
        body = self.source_of('_apply_encrypted')
        self.assertIn(
            'with_destination=False', body,
            'the encrypted branch restores the destination as well, which '
            'is the gocryptfs setup\'s to own and not the wizard\'s')


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=2)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
