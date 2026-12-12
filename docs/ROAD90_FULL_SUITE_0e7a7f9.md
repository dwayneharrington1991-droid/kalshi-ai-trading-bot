# Full repository test suite at 0e7a7f9 (ROAD TO 90 gate item)

Command: `python -m pytest -q -p no:cacheprovider --continue-on-collection-errors tests` (Windows venv, Python 3.12).
Plain `pytest tests` stops at collection with 45 errors, because several modules import `fcntl` or `resource`,
which do not exist on Windows. The run above continues past those errors so the tests can execute.

Result: **65 failed, 2394 passed, 76 skipped, 17 warnings, 47 errors** (724.81 s).

Baseline comparison: commit 1b20b52 gave the same counts (65 failed, 47 errors). The failing and erroring test names
were compared directly: the 112 names are IDENTICAL to the baseline list (no new failures, no fixed failures).
This branch therefore introduces NO regressions. All 112 failures predate it.

The 253 focused ROAD TO 90 tests pass (see the queue record for that run).

Causes seen in the output: missing POSIX-only modules on Windows (`fcntl`, `resource`) and other environment-dependent
tests (browser, service, and Windows-path checks). Each is pre-existing and was not changed by this branch.

Full failing and erroring name list (sorted, from the short summary):
- tests/test_activation_rehearsal.py
- tests/test_archive_8769_journal.py::test_changed_or_open_journal_is_never_removed
- tests/test_candle_integrity_snapshot.py
- tests/test_collector_rollover_pacing.py
- tests/test_combined_opening.py::test_cli_end_to_end_on_real_journal_schema
- tests/test_combined_opening.py::test_live_bot_never_imports_combined_module
- tests/test_dashboard_launcher.py
- tests/test_dashboard_updater.py::test_open_task_reuses_healthy_server_and_restart_task_uses_safe_updater
- tests/test_dual_dashboard_browser_recovery.py::test_horizon_widget_uses_quote_expiry_and_market_close
- tests/test_dual_dashboard_browser_recovery.py::test_opening_refresh_recovers_after_restart_on_browser_without_native_timeout
- tests/test_dual_dashboard_browser_recovery.py::test_scalp_refresh_recovers_and_clears_stale_quotes[/-/api/status]
- tests/test_dual_dashboard_browser_recovery.py::test_scalp_refresh_recovers_and_clears_stale_quotes[/scalp-/scalp/api/status]
- tests/test_dual_dashboard_browser_recovery.py::test_scalp_refresh_recovers_and_clears_stale_quotes[/scalp/-/scalp/api/status]
- tests/test_export_first6_dev.py::test_export_rounds_an_unaligned_start_forward_and_creates_private_directory
- tests/test_export_first6_dev.py::test_source_aware_export_is_accepted_by_price_research
- tests/test_export_verified_order_flow.py::test_export_validates_and_builds_raw_features_for_each_target[first6-0]
- tests/test_export_verified_order_flow.py::test_export_validates_and_builds_raw_features_for_each_target[minute6_final-367]
- tests/test_export_verified_order_flow.py::test_export_validates_and_builds_raw_features_for_each_target[opening_final-0]
- tests/test_export_verified_order_flow.py::test_frozen_bucket_gap_and_timestamp_proxy_cannot_supply_executions
- tests/test_export_verified_order_flow.py::test_reconnect_and_late_checkpoint_do_not_prove_coverage
- tests/test_fixed_threshold_policy.py
- tests/test_holdout_exposure.py
- tests/test_independent_review_opening.py
- tests/test_learning_loop.py
- tests/test_lifecycle_settlement_intake.py
- tests/test_market_settlement_timing.py
- tests/test_model_lifecycle.py
- tests/test_opening_candidate_defects.py
- tests/test_oracle_deployment.py::test_failed_sqlite_backup_does_not_publish_or_leave_partial
- tests/test_oracle_deployment.py::test_live_pipeline_failure_restores_release_pointer_and_prior_health
- tests/test_oracle_deployment.py::test_preview_8768_switch_is_narrow_idempotent_and_rollback_guarded
- tests/test_oracle_deployment.py::test_sqlite_backup_completes_with_concurrent_wal_writes
- tests/test_oracle_deployment.py::test_sqlite_backup_is_consistent_and_has_a_verified_manifest
- tests/test_oracle_preview_installer.py::test_argv_helpers_read_the_running_process_identity
- tests/test_oracle_preview_installer.py::test_artifact_validation_accepts_a_loadable_artifact
- tests/test_oracle_preview_installer.py::test_incompatible_tampered_or_missing_artifact_is_blocked
- tests/test_phase5_data_readiness.py::test_data_readiness_cli_is_read_only_and_refuses_overwrite
- tests/test_phase5_data_readiness.py::test_per_input_status_explains_present_absent_and_excluded_inputs
- tests/test_phase5_data_readiness.py::test_per_input_status_is_metadata_only_versus_the_approved_base
- tests/test_phase5_deploy_orchestrator.py::test_protected_identity_is_pid_and_start_time_only
- tests/test_phase5_deploy_orchestrator.py::test_switch_persists_full_environment_privately_for_manual_rollback
- tests/test_phase5_opening_repair.py
- tests/test_phase5_performance_repair.py
- tests/test_phase5_retire_8769.py
- tests/test_phone_alerts.py::test_cli_check_reads_the_private_file_from_home_and_never_prints_values
- tests/test_phone_alerts.py::test_credentials_only_from_private_file_or_environment
- tests/test_phone_alerts.py::test_default_credentials_file_is_found_via_home_and_reread_at_every_alert
- tests/test_post_promotion.py
- tests/test_production_restart.py
- tests/test_research_export_8768.py::test_timeout_aborts_the_read_and_leaves_the_journal_and_output_untouched
- tests/test_research_registered_runner.py
- tests/test_research_slice.py
- tests/test_retire_old_bots.py::test_refuses_a_looping_launcher
- tests/test_retire_old_bots.py::test_retires_both_old_bots_keeps_8768_and_saves_rollback_bundles
- tests/test_retire_old_bots.py::test_rollback_relaunches_a_retired_manual_service
- tests/test_scalp_bidshadow_v2.py::test_registered_study_records_only_during_its_own_window
- tests/test_scalp_key_installer.py::test_owner_key_bootstrap_publishes_only_a_verified_initial_setup[accept]
- tests/test_shadow_upgrade.py::test_cli_end_to_end_on_a_real_journal_schema
- tests/test_shadow_upgrade.py::test_live_bot_never_imports_shadow_module
- tests/test_signals_account_performance.py
- tests/test_signals_account_readonly.py
- tests/test_signals_advanced_integration.py
- tests/test_signals_connection_diagnostics.py
- tests/test_signals_continuous_learning.py
- tests/test_signals_countdown_timer.py::test_countdown_accuracy_rollover_refresh_in_a_real_browser
- tests/test_signals_countdown_timer.py::test_top_countdown_is_visible_above_cards_without_moving_them
- tests/test_signals_current_api.py
- tests/test_signals_edge_reading.py
- tests/test_signals_edges_and_evaluation.py
- tests/test_signals_ensemble.py
- tests/test_signals_live_model.py
- tests/test_signals_market_history.py
- tests/test_signals_mission_evaluation.py
- tests/test_signals_mission_integration.py
- tests/test_signals_monitor.py
- tests/test_signals_multi_asset.py::test_dashboard_has_compact_market_strip_without_order_controls
- tests/test_signals_opening_models.py
- tests/test_signals_opening_pipeline_repairs.py
- tests/test_signals_opening_research.py::test_cli_opens_journal_read_only_and_refuses_foreign_output
- tests/test_signals_opening_research.py::test_optional_sections_never_abort_the_opening_research
- tests/test_signals_opening_scoreboard.py::test_scoreboard_route_cache_invalidation_and_dashboard_wiring
- tests/test_signals_order_flow.py::test_live_features_are_timestamp_gated_and_scanner_keeps_probability_separate
- tests/test_signals_prediction_engine.py
- tests/test_signals_preview_readiness.py
- tests/test_signals_reconciliation_audit.py
- tests/test_signals_research_resume.py::test_core_report_b_is_written_before_optional_sections_run
- tests/test_signals_responsiveness.py
- tests/test_signals_rigorous_evaluation.py::test_cli_reads_journal_read_only_and_writes_only_its_own_files
- tests/test_signals_scalp_learning.py
- tests/test_signals_scalp_monitor.py
- tests/test_signals_settled_audit.py::test_cli_writes_report_a_first_and_audit_only_stops
- tests/test_signals_storage.py
- tests/test_signals_terminal_dashboard.py::test_terminal_behaviour_in_a_real_browser
- tests/test_signals_upgrade.py
- tests/test_specialist_opening.py::test_runner_refuses_to_start_while_another_evaluation_runs
- tests/test_stale_restart_template.py
- tests/test_upgrade_smart_scalp_horizons.py::test_upgrade_only_restarts_scalp_and_restores_previous_code[bad_postflight-5]
- tests/test_upgrade_smart_scalp_horizons.py::test_upgrade_only_restarts_scalp_and_restores_previous_code[missing_performance-7]
- tests/test_upgrade_smart_scalp_horizons.py::test_upgrade_only_restarts_scalp_and_restores_previous_code[pass-0]
- tests/test_upgrade_smart_scalp_horizons.py::test_upgrade_only_restarts_scalp_and_restores_previous_code[stale_horizon-5]
- tests/test_upgrade_smart_scalp_horizons.py::test_upgrade_only_restarts_scalp_and_restores_previous_code[stale_performance-7]
- tests/test_verify_8768_live.py::test_missing_or_shared_telegram_file_fails_when_required
- tests/test_verify_8768_live.py::test_rolled_back_old_build_is_never_reported_done
- tests/test_verify_8768_live.py::test_stale_data_fails
- tests/test_verify_8768_live.py::test_verified_only_for_exact_build_healthy_ready_fresh_and_telegram
- tests/test_verify_smart_scalp.py::test_installer_only_reports_success_for_both_active_units_and_fresh_paper_state[healthy-True]
- tests/test_verify_smart_scalp.py::test_readonly_verifier_passes_a_healthy_fixture
- tests/test_verify_smart_scalp.py::test_status_http_failure_fails_closed
- tests/test_verify_smart_scalp.py::test_verifier_blocks_secret_like_account_state_without_printing_it
- tests/test_verify_smart_scalp.py::test_wrong_dashboard_at_tailnet_root_fails_even_with_http_200
- tests/test_verify_smart_scalp.py::test_wrong_release_fails_closed_before_dashboard_checks
- tests/test_watchdog_8768.py
