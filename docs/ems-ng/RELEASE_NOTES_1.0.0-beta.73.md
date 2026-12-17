# Release notes 1.0.0-beta.73

## Outage: automatic phase-voltage source

Zero-config detection of the inverter's phase voltages as the outage source, with the confirmation time of `outage_confirm_seconds` (default 30 s). Synthetic tests:

- tests/ems/outage/test_autodetect.py

## Outage: always-present grid outage binary sensor

`binary_sensor.alpha_ems_grid_outage` now exists on every install. Without a source its state is unknown, with the attributes `source`, `detection_state`, `since` and `reason`. The inverter work mode `ups` is no longer a default BAD work mode (unconfirmed). Synthetic tests:

- tests/ems/outage/test_grid_outage_view.py

## Daily financial measurement

The daily financial measurement work gives every figure one set of assumptions, seals one finance row per local day in a persistent store, publishes the rows in diagnostics and lets the daily report tool run from snapshots. Every test below uses synthetic data only.

### Net investment default (#2818)

| Test | File | What it proves |
| --- | --- | --- |
| `test_default_net_investment_is_9750` | tests/test_battery_investment_default.py | With no investment and no subsidy option the net battery investment is 9,750 EUR (11,000 gross minus 1,250 subsidy). |
| `test_explicit_subsidy_zero_is_kept` | tests/test_battery_investment_default.py | An explicitly stored subsidy of 0 wins over the default. |
| `test_payback_uses_default_net_investment` | tests/test_beta42_battery_return.py | The battery payback uses the default net investment instead of being unavailable. |

### One set of assumptions in the report tool (#2819)

| Test | File | What it proves |
| --- | --- | --- |
| `test_all_four_results_share_efficiency` | tests/tools/test_daily_performance_assumptions.py | Planned, actual, baseline and optimum use the same efficiency and wear. |
| `test_assumption_mismatch_refused` | tests/tools/test_daily_performance_assumptions.py | Results with differing assumptions are refused, or flagged with the allow-mismatch option. |
| `test_efficiency_source_named` | tests/tools/test_daily_performance_assumptions.py | The output names the round-trip source and the wear source. |
| `test_sensitivity_line_separate` | tests/tools/test_daily_performance_assumptions.py | The sensitivity line is labelled and does not change the four main results. |
| `test_missing_efficiency_flagged` | tests/tools/test_daily_performance_assumptions.py | A missing efficiency in diagnostics is flagged, not silently defaulted. |
| `test_round_trip_maps_to_every_band` | tests/tools/test_daily_performance_assumptions.py | A round-trip percentage gives charge times discharge efficiency equal to it in every band and keeps the band boundaries. |
| `test_optimum_unavailable_without_package` | tests/tools/test_daily_performance_assumptions.py | Without the integration package the tool still reports the other results and flags the optimum as unavailable. |

### Settlement assumptions (#2820)

| Test | File | What it proves |
| --- | --- | --- |
| `test_settlement_assumptions_block` | tests/ems/insight/test_report.py | `insight.comparison` states the efficiency and wear with their sources once, and each section refers to it. |
| `test_settlement_old_record_loads` | tests/ems/insight/test_report.py | A stored record without the field loads and gives no assumptions plus an unrecorded flag. |
| `test_settlement_assumption_mismatch_flagged` | tests/ems/insight/test_report.py | A section that recorded different assumptions sets the mismatch flag and names the fields. |
| `test_settlement_assumptions_stored_once` | tests/ems/insight/test_daily_evaluation.py | Only one resolved assumption set is stored per day record. |

### Finance day row builder (#2817)

| Test | File | What it proves |
| --- | --- | --- |
| `test_build_day_row_fields` | tests/ems/insight/test_day_history.py | A synthetic day gives a row with all its fields. |
| `test_row_none_not_zero` | tests/ems/insight/test_day_history.py | An unavailable input gives None plus a reason, never 0. |
| `test_aggregate_week_month_year` | tests/ems/insight/test_day_history.py | Week, month and year aggregates sum correctly. |
| `test_aggregate_per_version` | tests/ems/insight/test_day_history.py | The per-version aggregate separates software versions. |
| `test_row_decode_tolerant` | tests/ems/insight/test_day_history.py | Decoding accepts a row with a missing optional field. |

### Persistent finance day store (#2822)

| Test | File | What it proves |
| --- | --- | --- |
| `test_finance_rows_survive_restart` | tests/test_ems_finance_day_store.py | After flush, a new store and a load all rows are present and identical. |
| `test_finance_rows_survive_schema_upgrade` | tests/test_ems_finance_day_store.py | A file from a previous schema version loads without loss. |
| `test_finance_retention_400_days` | tests/test_ems_finance_day_store.py | 450 days keep the newest 400. |
| `test_sealed_row_not_replaced` | tests/test_ems_finance_day_store.py | A sealed row is never replaced by a different row for the same date. |
| `test_finance_store_unknown_version_read_only` | tests/test_ems_finance_day_store.py | A store with an unknown newer version is read-only and not overwritten. |
| `test_day_close_seals_row_dst` | tests/test_ems_finance_day_store.py | A row is sealed once at the local day close, also on days of 23 and 25 hours. |
| `test_entry_removal_removes_finance_store` | tests/test_ems_finance_day_store.py | Removing the config entry removes the finance store. |
| `test_finance_flushed_on_ha_stop` | tests/test_ems_finance_day_store.py | A sealed day survives the Home Assistant stop event, and a failing finance flush does not stop the other flushes. |
| `test_finance_flushed_on_unload` | tests/test_ems_finance_day_store.py | A sealed day survives an entry unload. |
| `test_seal_row_input_sources` | tests/test_ems_finance_day_store.py | The row inputs come from the named sources, and a missing source gives None plus a reason. |

### Plan generation time (#2823)

| Test | File | What it proves |
| --- | --- | --- |
| `test_plan_meta_generated_at` | tests/test_diagnostics.py | `plan_meta.generated_at` equals the time the plan view was built, with its offset. |
| `test_plan_meta_without_plan` | tests/test_diagnostics.py | Without a plan view `generated_at` is None and a reason says why. |

### Finance days in diagnostics (#2824)

| Test | File | What it proves |
| --- | --- | --- |
| `test_diagnostics_finance_days_rows` | tests/test_diagnostics.py | Diagnostics list all stored rows of a synthetic store. |
| `test_diagnostics_finance_days_aggregates` | tests/test_diagnostics.py | The week, month, year and version aggregates are published and the versions are separated. |
| `test_diagnostics_finance_days_empty_reason` | tests/test_diagnostics.py | An absent store gives empty rows and a reason. |

### Daily report from snapshots (#2825)

| Test | File | What it proves |
| --- | --- | --- |
| `test_plan_after_snapshot_rejected` | tests/tools/test_daily_performance_snapshots.py | A plan generated after the snapshot time is refused (exit 2, `plan_after_snapshot`). |
| `test_utc_local_conversion_exact` | tests/tools/test_daily_performance_snapshots.py | UTC to Europe/Amsterdam conversion is exact on a winter and a summer day. |
| `test_dst_change_days_snapshot_times` | tests/tools/test_daily_performance_snapshots.py | The 17:30 local snapshot time is exact on both DST change days. |
| `test_snapshot_dir_report_and_chart` | tests/tools/test_daily_performance_snapshots.py | A snapshot directory gives the report table and the chart data files. |
| `test_times_state_zone` | tests/tools/test_daily_performance_snapshots.py | Every printed time carries zone and offset, and the snapshot time is shown. |
| `test_argument_combinations_validated` | tests/tools/test_daily_performance_snapshots.py | Every invalid argument combination exits 2. |
| `test_plan_time_unknown_flagged` | tests/tools/test_daily_performance_snapshots.py | A plan snapshot without `plan_meta` is flagged `plan_time_unknown`. |

### Quarter battery values from the flow meter, SoC cross-check (#2855, #2856)

The quarter battery power and energy of a closed quarter come from `BatteryFlowMeter` only. A quarter below `MIN_QUARTER_COVERAGE` or not held by the meter is null with `measured_reason`; no instant-sample value is stored, held forward or read as a fallback (wear exposure, achievable-power learning and the hold counters follow). Each `quarter_history` row gets `soc_delta_kwh` and `soc_mismatch` (a flag only); see `QUARTER_WATCH_FIELDS.md`.

| Test | File | What it proves |
| --- | --- | --- |
| `test_values_come_from_the_meter_and_ignore_the_instant_samples` | tests/ems/insight/test_plan_execution.py | Energy and power are the meter's, not the instant samples'. |
| `test_a_single_sample_quarter_is_low_coverage_not_held_forward` | tests/ems/insight/test_plan_execution.py | A thinly covered quarter is null with `low_coverage`. |
| `test_meter_without_the_quarter_gives_not_held` | tests/ems/insight/test_plan_execution.py | A quarter the meter lacks is null with `not_held`. |
| `test_hold_counters_use_the_meter_value_not_the_instant_samples` | tests/ems/insight/test_plan_execution.py | The hold counters read the meter value. |
| `test_runner_never_falls_back_to_a_live_power_read` | tests/ems/insight/test_wear_exposure.py | Wear exposure counts a null quarter as missing. |
| `test_closed_trace_takes_battery_values_from_the_coordinator_flow_meter` | tests/ems/test_plan_execution_runner_wiring.py | The runner wires the coordinator meter into the trace. |
| `test_soc_cross_check_flags_the_beta72_export_quarter` | tests/ems/insight/test_evidence_sections.py | The beta.72.3 quarter is flagged. |
| `test_runner_passes_the_configured_capacity_to_the_history_row` | tests/ems/insight/test_evidence_sections.py | The runner passes the configured capacity. |
