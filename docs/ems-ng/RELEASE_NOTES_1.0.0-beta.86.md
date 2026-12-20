# Release notes 1.0.0-beta.86

Release on 1.0.0-beta.85 that hardens the backup reserve writer and what the plan shows about it: the writer publishes its remaining financial write budget, a capped financial hold is no longer shown as hold, restart and reload cycles no longer spend the daily financial write budget, and the wear audit and the quarter history are tightened.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. Nothing in this release is proven on the installation yet. The
full CI follows on the release PR, so the gates are listed as evidence with a
test reference, not as pass.

- Gate 7: evidence (financial correctness: the wear rate used to seal a settlement and the displayed applied rate now share one `apply_raise` setting; tests/test_net_return_wear_rate.py, tests/test_sensor_provider.py, tests/test_ems_bridge.py and tests/test_net_return_first_day.py; the full CI on the release PR decides pass)
- Gate 8: evidence (backup reserve writer: tests/test_backup_reserve_writer.py for the restart and reload write budget, the financial write budget and the write log, and tests/test_financial_reserve_handover.py for the handover when the budget is spent; all synthetic; the full CI on the release PR decides pass)
- Gate 9: evidence (diagnostics: tests/test_diagnostics.py, tests/test_diagnostics_ems.py and tests/test_backup_reserve_writer.py for `financial_hold_available`, `financial_writes_remaining`, `write_log_today`, `quarters_filled` and the wear audit; the full CI on the release PR decides pass)
- Gate 10: evidence (regression: tests/test_next_action_refresh.py, tests/test_ems_plan_view_below_floor.py, tests/ems/insight/test_evidence_sections.py and the tests listed under gates 7 to 9; the full CI on the release PR decides pass)
- Gate 11: evidence carried over from 1.0.0-beta.81.2 ([`RELEASE_NOTES_1.0.0-beta.81.2.md`](RELEASE_NOTES_1.0.0-beta.81.2.md), scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md); no restart-cycle run for this release yet (pass or fail is set by the release step only)

## What changed

### Backup reserve writer

- Diagnostics publish `financial_hold_available`, `financial_writes_remaining` and a bounded per-write log `write_log_today` (at most 12 entries, memory only, with time, level, kind and reason). (#3192)
- A restart or reload no longer spends the daily financial write budget: the release-window re-assert no longer requires the target to equal the released level. (#3203)
- Plan and reserve handover: when the daily raise budget is spent, the coordinator hands over no financial hold that would need a new or changed write. An already raised level inside the hysteresis band is still handed over. (#3202)

### Plan and next action

- The plan overlay and `next_action` follow the realised reserve (read-back, else the last written level) instead of the desired one. When the desired reserve is above the realised one and no financial write is left, a modelled hold is shown as `self_consume` with reason `financial_cap`, in every quarter. (#3195)
- The plan view clamps the displayed SoC series to the executed floor when one is known. (#3197)

### Wear audit and settlement

- The `wear_rate_audit` in the `wear_cost` diagnostics block gains `applied_now_mismatch_days` and `applied_now_mismatch`: sealed days whose rate differs from `applied_now` beyond the tolerance. (#3196)
- One `apply_raise` setting (`WEAR_APPLY_RAISE`, true) is used for the displayed applied wear rate and for the wear a settlement is sealed with. Before, the settlement used `apply_raise=False`. (#3196)

### Quarter history

- Quarters without a closed trace get a `quarter_history` row with `measured_reason` `no_trace`; existing rows are never overwritten. Rows with no measured battery energy get `measured_reason` `no_samples`. The runner counts the rows added (`quarters_filled` in the diagnostics evidence counts). (#3194)

### Tests only (no production change)

- Synthetic day-figure parity test for the self-consumption saving, the `battery_return` delta and the insight comparison. (#3193)
- Reconciliation test that `net_return_after_wear` `wear_eur` equals the sum of the `finance_days` `wear_eur`. (#3198)

## How to verify after installation

Not yet proven on the installation; these checks are for the first days after the install.

- The backup reserve diagnostics show `financial_hold_available`, `financial_writes_remaining` and `write_log_today`.
- After a restart or reload the `financial_writes_remaining` figure does not drop.
- When no financial write is left, the plan does not show a hold that the inverter does not hold.
- `wear_rate_audit` in the diagnostics shows `applied_now_mismatch` as false.

## Safety

- Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer.
- The owner's 10 % inverter cutoff is not changed, lowered or overridden.

## Upgrade notes

No settings change. Make a backup first: see [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).
