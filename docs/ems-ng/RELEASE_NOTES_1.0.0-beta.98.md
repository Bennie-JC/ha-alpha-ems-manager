# Release notes 1.0.0-beta.98

This release keeps the financial hold through a Home Assistant restart, restores `minimum_soc_forecast`, adds the battery purchase-value inventory with two buckets (display only), hold and per-cycle settlements, the EV shadow planned-versus-actual comparison, richer finance day rows on the meter basis, the SoC-dependent charge ceiling and AC-vs-AC execution progress. It includes everything from 1.0.0-beta.97.

**EV and boiler stay in shadow mode.** Nothing is sent to the charger, the car or the boiler. The purchase-value inventory and the settlements are display only. The one new option, "Hold value counts" (`hold_value_worthy`), is off by default; when you switch it on, the hold value counts in the worthy-hold rule. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched. Register 0x0850 is written only through the managed backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof; practice proof follows after installation. The gates are listed
as evidence, not as pass. The route is: the full CI run of the release PR to
main, then Nightly on main after the merge, then Restart cycle on main, one
after the other. `release.yml` is dispatched with `prerelease=false` only when
they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: finance day rows, meter basis and the like-with-like baseline gap; tests/test_ems_finance_day_store.py, tests/ems/insight/test_day_paths_replay.py, tests/test_floor_yoyo_regression.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: a restored financial hold survives a restart; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 only through the backup reserve writer; tests/test_financial_reserve_replay.py, tests/test_financial_reserve_recovery_round.py, tests/test_backup_reserve_writer.py, tests/test_self_learning_never_loosens_limits.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and sensors: hold and cycle settlements, the charge ceiling table, the purchase-value inventory; tests/test_diagnostics.py, tests/test_diagnostics_ems.py, tests/test_diagnostics_charge_ceiling.py, tests/test_destination_sensor.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards, including the purchase-value store, the 2.13 config migration and the finance day store version 2 tests added on this line; tests/test_ems_purchase_value_store.py, tests/test_ems_finance_day_store.py, tests/test_execution_progress_basis.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Financial hold and restart.** A restored hold is kept to its stored end through a plan-less round and is no longer refused by the last-slot, worthy-hold or minimum-benefit gate. The 12 h refresh runs in plan-less rounds after a restart and also when the daily budget is spent and no write is needed (#3777, #3819, #3813, #3810). When a hold drops and cannot be restored, diagnostics report an estimated loss and a reason (#3824). The reserve decision log records why a hold longer than 12 h ended (#3818).
- **`minimum_soc_forecast`.** It has a value again, because the plan projection uses the LP's rounded cutoff as the floor (#3773).
- **Hold leaks and decisions.** Leaks are detected by lost energy, and `recurring_faults` can name them (#3752, #3753). `next_action`, `economic_action` and `decision_reason` show the hold when execution refused the LP charge row (#3749). `decision_explanation` explains the multi-day trade-off of a hold (#3801).
- **Execution and charging.** Execution progress compares AC with AC, so `ahead_or_behind_kwh` has no false shortfall (#3743). The `charge_not_started` record is written only for grid-charge quarters (#3738). The LP bounds each quarter's charge power by the SoC-dependent ceiling learned per SoC band, and a ceiling table is exposed (#3742, #3745).
- **Battery purchase-value inventory (display only).** A grid bucket and an own-PV bucket, kept in a new store with restart and rollover handling, in diagnostics and as an attribute (#3795, #3800, #3817, #3821).
- **Settlements.** Hold settlements and per-cycle settlements are persisted and shown in diagnostics and in the 7/14/30-day windows (#3786, #3808, #3809, #3815, #3823, #3826, #3828).
- **Worthy-hold shadow and option.** A shadow records what the worthy-hold rule would decide when the hold value counts (#3812, #3822). The option "Hold value counts" (`hold_value_worthy`, advanced options) is off by default; switched on, it makes the hold value count in the live rule (#3827).
- **EV shadow.** The shadow plan is aware of a running session and capped by the measured car power (#3776, #3764), is captured once per plug-in window and compared with the actual session in the EV charge plan sensor and the performance windows (#3829, #3830, #3825). The actual cost is weighted by kWh per quarter (#3807), the counter detection prefers the lifetime counter and says why a delta is missing (#3811), grid kWh per SoC point is learned from completed sessions (#3820), and a per-session power profile is stored (#3775). New optional settings: `ev_soc_age_entity`, `ev_plug_entity`, `ev_window_start` and `ev_window_end` (#3804, #3814, #3816). The shadow reports `peak_sum_kw` and an import-limit hint (#3765).
- **Finance day rows.** Rows add per-day energy flows, meter-basis difference, battery standby, idle residual, realised saving at discharge and a like-with-like `delta_basis_gap_eur` that replaces `baseline_gap_eur` for new rows (#3700, #3722, #3727-#3730, #3734, #3737, #3746, #3803). The evaluation path and the sealed LP day agree to 0.01 EUR (#3726).
- **Cleanup.** Dead code is removed, including the `reserve_enforcement_notice` module (its stored repair issue is swept) and the `_effective_reserve_percent` alias (#3716, #3718-#3721, #3723, #3725). The LP plan series labels its SoC basis (#3736), and the diagnostics execution block shows live lifecycle, ownership and last-send time (#3735).
- **Tests.** A 15 h hold replay with a restart (#3802), integration drift repaired (#3774), an efficiency equality pin (#3717) and a replay fixture for the evaluation path (#3702).

## Install steps

- Install through HACS and do a full Home Assistant restart (not only a reload of the integration). There is no required options step. The config entry moves from minor version 2.12 to 2.13 automatically (the unread `control_horizon_minutes` key moves into `_retired_options`), the finance day store moves to version 2, and the purchase-value store is created on first use.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.98 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). Nothing in this release is proven in practice on the installation yet; practice proof follows after installation.
