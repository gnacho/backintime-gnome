"""Run the encryption suites and compile the application package."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# The assertions are written against the source language. tests/helpers.py
# pins it, but several suites import bitgnome.window (and with it
# bitgnome.i18n, which resolves its catalogue at import time) before they
# import helpers, so the language ended up being whatever the machine's
# locale said. Under a C locale language() answers 'en', the English
# catalogue loads, and three suites fail for that reason alone. Pinning it
# here does not depend on import order. tests/test_i18n.py sets and
# restores the variable itself, so it is unaffected.
ENV = dict(os.environ, BACKINTIME_GNOME_LANG='es')
CHECKS = [
    [sys.executable, 'tests/test_log_view_tags.py'],
    [sys.executable, 'tests/test_log_unreadable.py'],
    [sys.executable, 'tests/test_diff_unreadable.py'],
    [sys.executable, 'tests/test_entry_stat_fails.py'],
    [sys.executable, 'tests/test_deltas_unreadable.py'],
    [sys.executable, 'tests/test_retention_rule_unreadable.py'],
    [sys.executable, 'tests/test_smart_policy_unreadable.py'],
    [sys.executable, 'tests/test_include_unreadable.py'],
    [sys.executable, 'tests/test_window_unreadable.py'],
    [sys.executable, 'tests/test_switch_unreadable.py'],
    [sys.executable, 'tests/test_port_unreadable.py'],
    [sys.executable, 'tests/test_exclude_size.py'],
    [sys.executable, 'tests/test_schedule_unreadable.py'],
    [sys.executable, 'tests/test_log_view_cap.py'],
    [sys.executable, 'tests/test_folder_cap.py'],
    [sys.executable, 'tests/test_cap_comment.py'],
    [sys.executable, 'tests/test_no_dead_code.py'],
    [sys.executable, 'tests/test_desktop_entry.py'],
    [sys.executable, 'tests/test_metainfo.py'],
    [sys.executable, 'tests/test_readme_claims.py'],
    [sys.executable, 'tests/test_file_dialog.py'],
    [sys.executable, 'tests/test_restore_progress.py'],
    [sys.executable, 'tests/test_profile_crud.py'],
    [sys.executable, 'tests/test_backup_percentage.py'],
    [sys.executable, 'tests/test_known_hosts.py'],
    [sys.executable, 'tests/test_ssh_gocryptfs_setup.py'],
    [sys.executable, 'tests/test_encryption_side.py'],
    [sys.executable, 'tests/test_keyscan_thread.py'],
    [sys.executable, 'tests/test_mount_root.py'],
    [sys.executable, 'tests/test_remote_password_slot.py'],
    [sys.executable, 'tests/test_private_key_field.py'],
    [sys.executable, 'tests/test_remote_store_notice.py'],
    [sys.executable, 'tests/test_mountpoint_lock.py'],
    [sys.executable, 'tests/test_mount_state_detection.py'],
    [sys.executable, 'tests/test_release_notes_gate.py'],
    [sys.executable, 'tests/test_srcinfo_current.py'],
    [sys.executable, 'tests/test_run_checks_coverage.py'],
    [sys.executable, 'tests/test_ssh_user_shape.py'],
    [sys.executable, 'tests/test_unmount_notice.py'],
    [sys.executable, 'tests/test_wizard_text_contrast.py'],
    [sys.executable, 'tests/test_dialogs_follow_the_theme.py'],
    [sys.executable, 'tests/test_theme_handler_leak.py'],
    [sys.executable, 'tests/test_cancel_during_setup.py'],
    [sys.executable, 'tests/test_screenshot_tooling.py'],
    [sys.executable, 'tests/test_preferences_a11y.py'],
    [sys.executable, 'tests/test_packaging_deps.py'],
    [sys.executable, 'tests/test_ui_floor.py'],
    [sys.executable, 'tests/test_dialog_presentation.py'],
    [sys.executable, 'tests/test_alert_dialogs.py'],
    [sys.executable, 'tests/test_preferences_dialog.py'],
    [sys.executable, 'tests/test_encryption_offer.py'],
    [sys.executable, 'tests/test_about_engine.py'],
    [sys.executable, 'tests/test_verify_covers_every_package.py'],
    [sys.executable, 'tests/test_engine_matrix.py'],
    [sys.executable, 'tests/test_legacy_gocryptfs_mount.py'],
    [sys.executable, 'tests/test_the_shim_directory_is_private.py'],
    [sys.executable, 'tests/test_the_free_space_follows_the_destination.py'],
    [sys.executable, 'tests/test_encryption_password.py'],
    [sys.executable, 'tests/test_cron_status.py'],
    [sys.executable, 'tests/test_cron_profile.py'],
    [sys.executable, 'tests/test_engine_sources.py'],
    [sys.executable, 'tests/test_engine_surface.py'],
    [sys.executable, 'tests/test_engine_constants.py'],
    [sys.executable, 'tests/test_schedule_on_old_engines.py'],
    [sys.executable, 'tests/test_schedule_controls.py'],
    [sys.executable, 'tests/test_destination.py'],
    [sys.executable, 'tests/test_no_duplicates.py'],
    [sys.executable, 'tests/test_prefs_destination.py'],
    [sys.executable, 'tests/test_destination_inside_source.py'],
    [sys.executable, 'tests/test_guards.py'],
    [sys.executable, 'tests/test_profile_switch_mount.py'],
    [sys.executable, 'tests/test_settings_sheet_guards.py'],
    [sys.executable, 'tests/test_settings_sheet_feedback.py'],
    [sys.executable, 'tests/test_delete_and_created.py'],
    [sys.executable, 'tests/test_app_actions.py'],
    [sys.executable, 'tests/test_app_smoke.py'],
    [sys.executable, 'tests/test_session_guard.py'],
    [sys.executable, 'tests/test_retention_unreadable.py'],
    [sys.executable, 'tests/test_snapshot_name.py'],
    [sys.executable, 'tests/test_stop_timers.py'],
    [sys.executable, 'tests/test_main_thread_work.py'],
    [sys.executable, 'tests/test_delta_cache.py'],
    [sys.executable, 'tests/test_delta_repaint.py'],
    [sys.executable, 'tests/test_failed_count.py'],
    [sys.executable, 'tests/test_retention_state.py'],
    [sys.executable, 'tests/test_retention_unreadable_date.py'],
    [sys.executable, 'tests/test_retention_docstring.py'],
    [sys.executable, 'tests/test_copy_created_nothing.py'],
    [sys.executable, 'tests/test_retention_card.py'],
    [sys.executable, 'tests/test_retention_forms.py'],
    [sys.executable, 'tests/test_retention_units.py'],
    [sys.executable, 'tests/test_retention_space.py'],
    [sys.executable, 'tests/test_password.py'],
    [sys.executable, 'tests/test_password_dialog.py'],
    [sys.executable, 'tests/test_password_slots.py'],
    [sys.executable, 'tests/test_ssh_check.py'],
    [sys.executable, 'tests/test_ssh_host_key.py'],
    [sys.executable, 'tests/test_ssh_argv.py'],
    [sys.executable, 'tests/test_prefs_ssh_test.py'],
    [sys.executable, 'tests/test_schedule_row.py'],
    [sys.executable, 'tests/test_retention_unit_shape.py'],
    [sys.executable, 'tests/test_retention_unit_on_every_engine.py'],
    [sys.executable, 'tests/test_mode_lists.py'],
    [sys.executable, 'tests/test_offered_modes.py'],
    [sys.executable, 'tests/test_ssh_fields.py'],
    [sys.executable, 'tests/test_ssh_field_blur.py'],
    [sys.executable, 'tests/test_unmount.py'],
    [sys.executable, 'tests/test_prepare_profile.py'],
    [sys.executable, 'tests/test_copy_messages.py'],
    [sys.executable, 'tests/test_dialogs.py'],
    [sys.executable, 'tests/test_restore_confirmation.py'],
    [sys.executable, 'tests/test_the_restore_folder_is_a_real_path.py'],
    [sys.executable, 'tests/test_a_restore_cannot_wipe_the_destination.py'],
    [sys.executable, 'tests/test_the_destination_is_an_absolute_path.py'],
    [sys.executable, 'tests/test_an_exclude_pattern_with_a_tilde.py'],
    [sys.executable, 'tests/test_the_exclude_hint_matches_what_it_accepts.py'],
    [sys.executable, 'tests/test_the_retention_report_mentions_the_yearly_rule.py'],
    [sys.executable, 'tests/test_the_scope_note_names_smart_removal.py'],
    [sys.executable, 'tests/test_walks_reach_inside_the_expanders.py'],
    [sys.executable, 'tests/test_an_ssh_profile_with_no_server_says_so.py'],
    [sys.executable, 'tests/test_preferences_keeps_what_you_type.py'],
    [sys.executable, 'tests/test_the_internal_diff_names_binary_files.py'],
    [sys.executable, 'tests/test_the_wizard_does_not_offer_the_whole_home.py'],
    [sys.executable, 'tests/test_the_ssh_probe_does_not_need_a_posix_login_shell.py'],
    [sys.executable, 'tests/test_an_emptied_number_field_keeps_its_value.py'],
    [sys.executable, 'tests/test_a_year_repeat_is_not_shown_as_a_day_repeat.py'],
    [sys.executable, 'tests/test_an_impossible_day_of_month_is_not_shown_as_day_28.py'],
    [sys.executable, 'tests/test_stored_custom_hours_cron_rejects_are_not_silent.py'],
    [sys.executable, 'tests/test_the_weekday_row_tells_two_untruths.py'],
    [sys.executable,
     'tests/test_turning_automatic_deletion_off_keeps_deleting.py'],
    [sys.executable,
     'tests/test_the_retention_row_keeps_warning_after_the_fix.py'],
    [sys.executable,
     'tests/test_one_smart_remove_field_clips_its_neighbours.py'],
    [sys.executable, 'tests/test_prefs_groups.py'],
    [sys.executable, 'tests/test_search_work.py'],
    [sys.executable, 'tests/test_search_limits.py'],
    [sys.executable, 'tests/test_unreadable_folder.py'],
    [sys.executable, 'tests/test_destination_unreadable.py'],
    [sys.executable, 'tests/test_restore_result.py'],
    [sys.executable, 'tests/test_schedule_overdue.py'],
    [sys.executable, 'tests/test_unknown_date.py'],
    [sys.executable, 'tests/test_theme.py'],
    [sys.executable, 'tests/test_wizard_dismiss.py'],
    [sys.executable, 'tests/test_encryption_async.py'],
    [sys.executable, 'tests/test_wizard_double_apply.py'],
    [sys.executable, 'tests/test_wizard_encrypted_rollback.py'],
    [sys.executable, 'tests/test_wizard_first_backup.py'],
    [sys.executable, 'tests/test_gocryptfs_path_rollback.py'],
    [sys.executable, 'tests/test_encryption_ui.py'],
    [sys.executable, 'tests/test_encryption_guards.py'],
    [sys.executable, 'tests/test_remember_password.py'],
    [sys.executable, 'tests/test_encryption_integration.py'],
    [sys.executable, 'tests/test_i18n.py'],
    [sys.executable, 'tests/test_catalogue_fresh.py'],
    [sys.executable, 'tests/test_plurals.py'],
    [sys.executable, 'tests/test_plural_counts.py'],
    [sys.executable, 'tests/test_harness_waits.py'],
    [sys.executable, 'tests/test_copy_links_unreadable.py'],
    [sys.executable, 'tests/test_schedule_mode_unreadable.py'],
    [sys.executable, 'tests/test_password_settings_unreadable.py'],
    [sys.executable, 'tests/test_destination_cannot_be_listed.py'],
    [sys.executable, 'tests/test_schedule_time_unreadable.py'],
    [sys.executable,
     'tests/test_unreadable_config_is_not_a_missing_engine.py'],
    [sys.executable, 'tests/test_refused_schedule_is_not_installed.py'],
    [sys.executable, 'tests/test_engine_messages_are_translated.py'],
    [sys.executable, 'tests/test_a_failed_restore_has_its_own_log.py'],
    [sys.executable, 'tests/test_trust_dialog_shows_what_it_asks_about.py'],
    [sys.executable, 'tests/test_a_copy_that_saved_nothing_says_so.py'],
    [sys.executable, 'tests/test_a_copy_with_an_unreadable_destination.py'],
    [sys.executable, 'tests/test_a_refused_save_is_not_a_save.py'],
    [sys.executable, 'tests/test_an_undo_that_was_refused.py'],
    [sys.executable, 'tests/test_a_stopped_first_backup_says_what_is_left.py'],
    [sys.executable,
     'tests/test_the_wizard_probes_the_destination_it_uses.py'],
    [sys.executable,
     'tests/test_a_refused_first_run_leaves_nothing_behind.py'],
    [sys.executable,
     'tests/test_stopping_from_the_close_button_still_answers.py'],
    [sys.executable, 'tests/test_timeline_geometry.py'],
    [sys.executable, 'tests/test_cairo_bridge.py'],
    [sys.executable, '-m', 'compileall', '-q', 'bitgnome'],
]

# Before anything opens a window. The suite draws on whatever display GTK
# finds, and finding the developer's own is both silent and expensive: it
# took the session down twice before the check existed (#336).
sys.path.insert(0, str(ROOT / 'tests'))
from session_guard import refuse_unless_isolated  # noqa: E402

refuse_unless_isolated()

# The premise suites read the older engines from a cache, which this
# fills once per checkout. Done here rather than inside the tests so that
# a network failure is reported as a network failure, and so that no test
# reaches for the network while it runs. Those suites fail on their own
# if the cache is still missing afterwards, which is the point: they used
# to skip, and a premise nobody checked was reported as a pass (#306).
fetch = subprocess.run(
    [sys.executable, 'tests/fetch_engine_sources.py'], cwd=ROOT, env=ENV)
if fetch.returncode:
    raise SystemExit(fetch.returncode)

for command in CHECKS:
    result = subprocess.run(command, cwd=ROOT, env=ENV)
    if result.returncode:
        raise SystemExit(result.returncode)

print('REGRESSION_CHECKS_PASSED')
