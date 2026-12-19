"""Run the encryption suites and compile the application package."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS = [
    [sys.executable, 'tests/test_cron_status.py'],
    [sys.executable, 'tests/test_destination.py'],
    [sys.executable, 'tests/test_prefs_destination.py'],
    [sys.executable, 'tests/test_guards.py'],
    [sys.executable, 'tests/test_stop_timers.py'],
    [sys.executable, 'tests/test_main_thread_work.py'],
    [sys.executable, 'tests/test_delta_cache.py'],
    [sys.executable, 'tests/test_retention_state.py'],
    [sys.executable, 'tests/test_retention_space.py'],
    [sys.executable, 'tests/test_password.py'],
    [sys.executable, 'tests/test_password_dialog.py'],
    [sys.executable, 'tests/test_password_slots.py'],
    [sys.executable, 'tests/test_ssh_check.py'],
    [sys.executable, 'tests/test_ssh_fields.py'],
    [sys.executable, 'tests/test_unmount.py'],
    [sys.executable, 'tests/test_prepare_profile.py'],
    [sys.executable, 'tests/test_copy_messages.py'],
    [sys.executable, 'tests/test_dialogs.py'],
    [sys.executable, 'tests/test_theme.py'],
    [sys.executable, 'tests/test_wizard_dismiss.py'],
    [sys.executable, 'tests/test_encryption_async.py'],
    [sys.executable, 'tests/test_wizard_double_apply.py'],
    [sys.executable, 'tests/test_wizard_encrypted_rollback.py'],
    [sys.executable, 'tests/test_encryption_ui.py'],
    [sys.executable, 'tests/test_encryption_guards.py'],
    [sys.executable, 'tests/test_encryption_integration.py'],
    [sys.executable, 'tests/test_i18n.py'],
    [sys.executable, '-m', 'compileall', '-q', 'bitgnome'],
]

for command in CHECKS:
    result = subprocess.run(command, cwd=ROOT)
    if result.returncode:
        raise SystemExit(result.returncode)

print('REGRESSION_CHECKS_PASSED')
