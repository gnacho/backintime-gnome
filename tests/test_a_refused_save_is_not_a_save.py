"""A save the engine refused is not announced as a save (#455).

Both places that write the configuration watched only for an exception:

    # ui.py
    def save(cfg):
        try:
            cfg.save()
            return True
        except Exception:
            return False

and `cfg.save()` answers with a *return value* on the engines
distributions ship. Read in the sources the suite already pins:

    # 1.7.0/common/configfile.py
    except OSError as e:
        logger.error('Failed to save config: %s' % str(e), self)
        self.notifyError(...)

        return False

    # 1.7.0/common/config.py
    def save(self):
        ...
        return super().save(self._LOCAL_CONFIG_PATH)

Its docstring says so outright - «Returns bool: True if successful» - and
1.5.5 is identical. So a configuration that could not be written came back
as False, quietly, with nothing to catch. The 2.0 engine hides it:
Konfig.save() ends in `return True` and lets Path.write_text() raise, so
there the try was enough. It is not enough on the engines legacy_mount.py
exists for, the same set engine_sources.py calls "the engine Debian ships".

Measured, with a config whose save() returns False and raises nothing:

    ui.save(cfg)                    True
    PreferencesWindow._save()       True

and through the window, dropping a folder from the backup:

    include list in memory          []
    what the app said               «Documentos» ya no se copiará

with an «Deshacer» action on it, while the configuration on disk still had
the folder - so the next start copied it again and the user was told the
opposite.

The reading here is `is not False` rather than `bool(...)`: it reacts to
the refusal the engines document and cannot invent a failure out of an
engine that returns None, which would be the same lie pointing the other
way. The same lesson is already written in backend.delete_snapshot():
«Every caller read "no exception" as success, so a refused delete was
announced as done».
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version('Adw', '1')
gi.require_version('Gtk', '4.0')

from gi.repository import Adw, Gio  # noqa: E402

from bitgnome import ui  # noqa: E402
from bitgnome import window as window_module  # noqa: E402
from bitgnome.backend import Backend  # noqa: E402
from bitgnome.window import MainWindow  # noqa: E402

import engine_sources  # noqa: E402
from helpers import isolated_home  # noqa: E402

FOLDER = '/home/alguien/Documentos'


class Refusing:
    """What the older engine does: it says no, and says it with a return."""

    def save(self):
        return False


class Working:
    def save(self):
        return True


class Silent:
    """An engine that answers nothing is not an engine that refused."""

    def save(self):
        return None


class Raising:
    def save(self):
        raise OSError('Read-only file system')


class ThePremiseTests(unittest.TestCase):
    """The claim about the engines, checked against the engines."""

    def test_the_older_engine_refuses_with_a_return(self):
        for version in ('1.7.0', '1.5.5'):
            text = engine_sources.read_or_fail(
                self, version, 'common/configfile.py')
            start = text.find('def save(self, filename):')
            self.assertGreater(start, -1,
                               '%s has no ConfigFile.save()' % version)
            body = text[start:start + 2000]
            self.assertIn(
                'except OSError', body,
                '%s no longer catches the write error' % version)
            self.assertIn(
                'return False', body,
                '%s no longer answers a failed write with a return value, '
                'which is the whole premise' % version)

    def test_the_older_engine_forwards_that_answer(self):
        for version in ('1.7.0', '1.5.5'):
            text = engine_sources.read_or_fail(
                self, version, 'common/config.py')
            start = text.find('def save(self):')
            self.assertGreater(start, -1,
                               '%s has no Config.save()' % version)
            body = text[start:start + 400]
            self.assertIn(
                '.save(self._LOCAL_CONFIG_PATH)', body,
                '%s no longer delegates to ConfigFile.save()' % version)
            self.assertIn(
                'return ', body,
                '%s swallows the answer itself, so the app could not see '
                'it either way' % version)


class WhatUiSaveAnswersTests(unittest.TestCase):
    """The one function every call site trusts."""

    def test_a_refused_save_is_not_called_a_save(self):
        self.assertFalse(
            ui.save(Refusing()),
            'the engine said it could not write the configuration and the '
            'app read that as success')

    def test_a_save_that_worked_still_says_so(self):
        self.assertTrue(ui.save(Working()),
                        'control: the ordinary case must keep working')

    def test_an_engine_that_answers_nothing_is_not_a_refusal(self):
        # bool(None) is False, and reading it that way would report a
        # failure the engine never reported - the same lie pointing the
        # other way.
        self.assertTrue(
            ui.save(Silent()),
            'an engine that returns None was treated as having refused')

    def test_a_save_that_raised_is_still_a_failure(self):
        self.assertFalse(ui.save(Raising()),
                         'control: the 2.0 engine reports this way')


class WhatPreferencesAnswersTests(unittest.TestCase):
    """Its own comment names this case: a value the config never got."""

    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        WhatPreferencesAnswersTests.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeRefusedSavePrefs%d'
                            % WhatPreferencesAnswersTests.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False

    def _dialog(self):
        from bitgnome.prefs import PreferencesWindow
        dialog = PreferencesWindow(self.app)
        # Not destroy(): since libadwaita 1.5 this is an Adw.Dialog and not
        # a Gtk.Window, which is what ui.dismiss() exists to paper over.
        self.addCleanup(ui.dismiss, dialog)
        return dialog

    def test_a_refused_save_is_not_called_a_save(self):
        dialog = self._dialog()
        # The real config object, with only the engine's answer replaced.
        dialog.cfg.save = lambda *a, **kw: False
        self.assertFalse(
            dialog._save(),
            'preferences announced a change the configuration never got, '
            'which is the case its own comment is about')

    def test_a_save_that_worked_still_says_so(self):
        dialog = self._dialog()
        dialog.cfg.save = lambda *a, **kw: True
        self.assertTrue(dialog._save(),
                        'control: the ordinary case must keep working')

    def test_the_user_is_shown_the_failure(self):
        dialog = self._dialog()
        dialog.cfg.save = lambda *a, **kw: False
        dialog._save()
        self.assertIsNotNone(
            getattr(dialog, '_save_dialog', None),
            'the save failed and nothing was put on screen about it')


class WhatTheProfileOperationsAnswerTests(unittest.TestCase):
    """create/rename/delete reported success on the back of the save.

    Measured with a refusing engine, on a real config with two profiles:

        create_profile('Fantasma')   answered '3'    profiles unchanged
        rename_profile(2, 'Otro')    answered True   profiles unchanged
        delete_profile(2)            answered True   profiles unchanged

    They all call _reload_config(), which reads the file back, so a refused
    save does not even leave the change on screen: the app said «Perfil
    creado» while the list on the same screen showed it had not been.
    """

    def setUp(self):
        self.home = isolated_home(self)
        self.backend = Backend()
        if self.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        # A second profile, saved for real, so there is something to
        # rename and something to delete.
        self.pid = self.backend.create_profile('Segundo')

    def names(self):
        return [name for _pid, name in self.backend.profiles()]

    def refuse(self):
        self.backend.cfg.save = lambda *a, **kw: False

    def test_the_second_profile_is_really_there(self):
        self.assertIn('Segundo', self.names(),
                      'premise: the fixture needs a profile that exists')

    def test_a_refused_create_is_not_called_created(self):
        self.refuse()
        with self.assertRaises(Exception) as caught:
            self.backend.create_profile('Fantasma')
        self.assertNotIsInstance(
            caught.exception, AssertionError,
            'the profile was announced as created and is not there')
        self.assertNotIn('Fantasma', self.names(),
                         'control: and it really is not there')

    def test_a_refused_rename_is_not_called_renamed(self):
        self.refuse()
        with self.assertRaises(Exception):
            self.backend.rename_profile(self.pid, 'Otro')
        self.assertIn('Segundo', self.names(),
                      'control: the old name is what is still on disk')

    def test_a_refused_delete_is_not_called_deleted(self):
        self.refuse()
        with self.assertRaises(Exception):
            self.backend.delete_profile(self.pid)
        self.assertIn('Segundo', self.names(),
                      'control: the profile really is still there')

    def test_the_reason_can_be_shown_to_the_user(self):
        # prefs.py puts str(exc) in the toast, so an empty message would be
        # a dialog that says nothing.
        self.refuse()
        with self.assertRaises(Exception) as caught:
            self.backend.rename_profile(self.pid, 'Otro')
        self.assertTrue(str(caught.exception).strip(),
                        'the failure carries no sentence to show')

    def test_the_operations_still_work_when_the_engine_saves(self):
        # Control: the whole fixture is built with a real save, and this
        # pins the ordinary path end to end.
        self.assertTrue(self.backend.rename_profile(self.pid, 'Tercero'))
        self.assertIn('Tercero', self.names())
        self.assertTrue(self.backend.delete_profile(self.pid))
        self.assertNotIn('Tercero', self.names())

    def test_an_engine_that_answers_nothing_is_not_a_refusal(self):
        self.backend.cfg.save = lambda *a, **kw: None
        # Caught rather than let through: a reading that turns None into a
        # refusal raises here, and an uncaught exception is reported as an
        # error, which says "this test is broken" instead of "the code is
        # wrong". The gate for that mutation has to fail by assertion.
        try:
            answered = self.backend.rename_profile(self.pid, 'Cuarto')
        except Exception as exc:          # noqa: BLE001
            self.fail('an engine that returns None was treated as having '
                      'refused: %s' % exc)
        # Only the verdict is measured here. Nothing is asked about the
        # names: this stub returns None without writing anything, so the
        # re-read finds the old name on disk, and asserting otherwise
        # would be asserting that a fake which writes nothing wrote.
        self.assertTrue(answered, 'the rename was not reported as done')


class WhereTheEncryptionSetupSavesTests(unittest.TestCase):
    """The two setups already roll back; a refusal has to reach that.

    `setup_ssh_gocryptfs()` and `setup_local_gocryptfs()` end their try
    block with the save and have an `except` that undoes the whole profile
    - mode, host, port, user, remote path, key, destination and the
    password slots - and then raises with a sentence. With a bare save()
    that branch was walked past: the engine refused, the try completed, and
    an encryption profile that was never written was reported as set up.

    Measured structurally rather than by running it: driving either setup
    for real needs gocryptfs, a destination to initialise and, for the ssh
    one, a server, so a behavioural test here would skip on CI, and a
    premise test that skips reports a pass for a claim nobody checked. What
    is pinned is that neither function writes the configuration behind
    _save_config()'s back.
    """

    def source(self):
        path = (Path(__file__).resolve().parents[1]
                / 'bitgnome' / 'backend.py')
        return path.read_text(encoding='utf-8')

    def body_of(self, name):
        text = self.source()
        start = text.find('    def %s(' % name)
        self.assertGreater(start, -1, 'backend.py has no %s()' % name)
        end = text.find('\n    def ', start + 1)
        self.assertGreater(end, -1, '%s() has no end' % name)
        return text[start:end]

    def code_of(self, name):
        """The body with the comments taken out, trailing ones included.

        Measured twice: a gate that replaced the rollback with
        ``pass  # setSnapshotsMode(previous_mode)`` passed the check below,
        because the text it looks for was still there - in a comment - and
        it passed again when only whole comment lines were dropped. A
        structural test that reads comments is a test that can be satisfied
        by writing *about* the code instead of writing it.

        Cut at the first '#' on each line, which is coarse - a '#' inside a
        string literal would take the rest of that line with it - and
        enough for what is asked here: method calls and an `except` line,
        none of which carry one.
        """
        return '\n'.join(
            line.split('#', 1)[0]
            for line in self.body_of(name).splitlines())

    def test_both_setups_save_through_the_one_place(self):
        for name in ('setup_ssh_gocryptfs', 'setup_local_gocryptfs'):
            body = self.code_of(name)
            self.assertIn(
                'self._save_config()', body,
                '%s() no longer writes the configuration through the one '
                'place that reads the engine\'s answer' % name)
            self.assertNotIn(
                'self.cfg.save()', body,
                '%s() writes the configuration behind _save_config()\'s '
                'back, so a refusal walks past its own rollback' % name)

    def test_the_rollback_is_still_there_to_reach(self):
        # Without this the test above would pass over a function that no
        # longer undoes anything.
        for name in ('setup_ssh_gocryptfs', 'setup_local_gocryptfs'):
            body = self.code_of(name)
            self.assertIn('except Exception as exc:', body,
                          '%s() no longer catches its own failure' % name)
            self.assertIn('setSnapshotsMode(previous_mode)', body,
                          '%s() no longer puts the profile back' % name)

    def test_the_two_deliberate_exceptions_are_written_down(self):
        # _load_config() and set_profile_password() keep a bare save() on
        # purpose. The reason has to stay next to the rule, or the next
        # reader removes one of the two for the wrong reason.
        body = self.body_of('_save_config')
        for name in ('_load_config', 'set_profile_password'):
            self.assertIn(
                name, body,
                '%s still calls save() bare and _save_config() no longer '
                'says why' % name)


class WhatTheUserIsToldTests(unittest.TestCase):
    """The answer has to reach the sentence, not just the variable."""

    serial = 0

    def setUp(self):
        self.home = isolated_home(self)
        self.original_worker = window_module.Worker

        class CapturedWorker:
            def __init__(self, work, done=None, *args, **kwargs):
                return None

            def start(self):
                return None

        window_module.Worker = CapturedWorker
        self.addCleanup(self._restore)

        WhatTheUserIsToldTests.serial += 1
        self.app = Adw.Application(
            application_id=('org.test.BitGnomeRefusedSaveWindow%d'
                            % WhatTheUserIsToldTests.serial),
            flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register(None)
        self.app.backend = Backend()
        if self.app.backend.cfg is None:
            self.skipTest('the Back In Time core is not available')
        self.app.force_wizard = False
        self.win = MainWindow(self.app)
        self.addCleanup(self.win.destroy)

        self.said = []
        self.win.toast = lambda text, *a, **k: self.said.append(text)
        self.win.reload_snapshots = lambda *a, **kw: None

    def _restore(self):
        window_module.Worker = self.original_worker

    def drop_the_folder(self, answer):
        """Stop copying a folder, with the engine answering ``answer``.

        forget_selection() is the branch that rewrites the include list and
        saves it, so it is where a refused save turns into a sentence.
        """
        self.win.cfg.setInclude([(FOLDER, 0)])
        self.win.selected = {'name': 'Documentos',
                             'rel': FOLDER.lstrip('/')}
        self.win._include_roots_state = lambda: ([(FOLDER, 0)], False)
        self.win.cfg.save = lambda *a, **kw: answer
        self.said.clear()
        self.win.forget_selection()
        return ' | '.join(self.said), list(self.win.cfg.include())

    def test_a_refused_save_does_not_say_the_folder_is_out(self):
        said, _include = self.drop_the_folder(False)
        self.assertNotIn(
            'ya no se copiará', said,
            'the app said the folder would no longer be copied over a '
            'configuration that was never written: %r' % said)
        self.assertTrue(said, 'it said nothing at all')

    def test_a_refused_save_leaves_the_folder_in_the_backup(self):
        # The rollback already exists; it just never ran, because the
        # branch it lives in was unreachable.
        _said, include = self.drop_the_folder(False)
        self.assertEqual(
            [FOLDER], [path for path, _t in include],
            'the folder was dropped in memory while the configuration on '
            'disk still had it, so the screen and the disk disagreed')

    def test_a_save_that_worked_still_says_the_folder_is_out(self):
        said, include = self.drop_the_folder(True)
        self.assertIn('ya no se copiará', said,
                      'control: the ordinary case must keep working')
        self.assertEqual([], [path for path, _t in include],
                         'control: and the folder really is out')

    def test_the_two_outcomes_do_not_say_the_same_thing(self):
        refused, _i1 = self.drop_the_folder(False)
        worked, _i2 = self.drop_the_folder(True)
        self.assertNotEqual(
            refused, worked,
            'a change that was saved and one that was refused are '
            'announced with the same sentence')


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=2)
    if not result.result.wasSuccessful():
        raise SystemExit(1)
