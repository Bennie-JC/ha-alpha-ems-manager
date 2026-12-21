# Release notes 1.0.0-beta.89

Release on 1.0.0-beta.88 that keeps a financially raised backup reserve across a normal unload and returns it to the base level on removal, disable or an expired raise at start; protects young runs from premature `quarter_expired` stops; seeds the price history from the stored archive at startup; names the baseline of the net return sensors; and adds diagnostics for the execution age, plan-round failures, the reserve read-back difference, the day-2 price forecast mode, the dashboard backup and a cleared price entry.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. Nothing in this release is proven on the installation yet. The
gates are listed as evidence, not as pass. This release changes workflow files
(a single `ci:heavy` gate and the light tier, and emulated aarch64 smokes), so
Nightly and Restart cycle cannot be dispatched on the programme line. The route
is: the full CI run of the release PR to main, then Nightly and Restart cycle
dispatched on main right after the merge, one after the other. `release.yml` is
dispatched with `prerelease=false` only when both are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the baseline and basis note on the net return sensors and the seeded price history; tests/test_net_return_wear_rate.py and tests/test_price_history_seeding.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: the raise kept on unload, the release on disable and on removal, the start-up return of an expired raise through the managed write route and the read-back difference tracker; tests/test_backup_reserve_writer.py, tests/test_backup_reserve_startup_path.py and tests/test_financial_reserve_handover.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (sensor values and diagnostics: the net return attributes, the planned battery power sensor on the memoised plan series and the new diagnostics fields listed below; tests/test_diagnostics.py and tests/test_diagnostics_backup_reserve_eps.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the tests listed under gates 7 to 9 and the full test shards; the line has had no CI so far, so this is its first full run), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md; this release changes what a restart does to a financial raise), required green before release.yml is dispatched

## What changed

### Backup reserve

- A normal unload (stop, reload, upgrade) keeps a financially raised backup reserve instead of returning it to the emergency level. `async_keep_financial_reserve` writes nothing to the inverter, stores the section and records `last_unload_path` = `kept_on_unload`. Only a disabled config entry still releases it, recorded as `released_on_disable`. (#3346)
- A kept raise is held in memory (`PENDING_RELEASE_DATA_KEY`) so that removing the config entry releases it before the stores are removed. The release is best effort and log-only (`released_on_remove`); setting the entry up again clears the held hand-over. (#3347)
- At start, a stored raise whose end time has passed is returned to the base level through the managed write route (`financial_end`): it bypasses the daily budget but waits for the 15-minute interval (`pending_interval`), and it is retried on every step until the read-back shows the base level. A failed start-up return leaves the raise unended. A kept raise records `kept_at_start`, a dropped one `expired_at_start`. (#3361)
- Diagnostics `backup_reserve` block: `last_unload_path` (persisted, else `null`) and `last_start_path` (runtime only) (#3346, #3361), and `readback_target_differs` plus `readback_target_differs_since_s`: true while a fresh read-back differs from the target, with the age of that difference. A stale read-back or an unknown target is never flagged. The tracker is updated after every writer step and every read-back refresh. (#3363)

### Execution

- A young run is no longer stopped by `quarter_expired` while its own quarter is still running. The new check uses the ended row itself (`_quarter_expired_is_premature_for_row`), so a re-plan that stops yielding the row cannot cut the run short; the stop is recorded as prevented on the ended-row path and on the `end_row` path, and the quarter is carried on. (#3334)
- Every `quarter_expired` stop or prevented stop is logged at info level with plan id, row window and run age; the refresh path now also records its stop. The `recent_stops` records of young stops gain `plan_id`, `row_start` and `row_end`. (#3334)
- A hold quarter that was refused with the gate's `nothing_to_command` verdict is now reported as the refusal `nothing_to_command` (new `REFUSE_NOTHING_TO_COMMAND`) instead of `unsafe`. The verdict itself is unchanged: nothing is commanded. (#3335)
- Diagnostics `execution.published_age_s`: seconds since `execution.published_at` at read time, floored at 0, `null` when it is missing or unparsable. (#3336)

### Prices

- At startup the price history is also seeded from the complete past days of the own price archive (incomplete days are skipped), so day 2 gets the weekday profile after a restart. The history retention is now `PROFILE_DAYS + 1` days (it was 14). (#3357)
- The price-fill diagnostics report how the prices after the published horizon were extended: `forecast_mode` (`profile`, `flat` or `none`), `forecast_history_days` and `forecast_quality` (`ok` or `low`). (#3359)
- Diagnostics `price`: `entry_selected` now follows the same truthiness rule as the price entry discovery (an empty id is not selected); new `entry_cleared_in_options` (the options hold an explicit `None` that shadows the id still in the entry data) and `entry_in_data`; `cross_check_note` appears while no entry is selected. (#3364)

### Sensors

- `ng_net_return_*` and `net_return_after_wear` carry the attributes `baseline` (`house_without_battery`) and `basis_note` (plain English, not translated): the figure is the saving against a house without a battery, not a cash balance, and the stored-energy value is theoretical. The values do not change. (#3360)
- The planned battery power sensor reads the memoised plan series instead of rebuilding it on every attribute update. (#3356)
- The load forecast error trend sensor is documented as unknown with `unavailable_reason` `no_challenger_forecast` (or `comparison_disabled`) while no challenger forecast exists. This is documentation and a test only; no production code changed. (#3355)

### Diagnostics

- `ems_shadow` block: `last_failure` (`at`, `status`, `reason`, `input_reason`) for the latest plan round that produced no plan: statuses `timeout`, `infeasible`, `error`, `no_solver`, or `skipped` for a round without inputs. It survives later successes and the suspend reset. (#3362)
- `dashboard` block: `backup_config` (redacted, over 200 KiB replaced by a `truncated` marker with `size_bytes` and `cap_bytes`) and `backup_hash` (hash of the unredacted config, same function as `stored_hash` and `live_hash`). (#3358)

### CI

- The PR heavy jobs run behind a single `ci:heavy` label gate; light jobs run on the light runner tier; an unrelated label event skips the jobs. (#3339)
- The aarch64 smoke jobs run under QEMU emulation on the project's own x64 pool, with a fail-fast emulation pre-check, instead of a GitHub ARM runner. Emulated aarch64 smokes added; duration to be measured in the release CI. (#3340, Refs #3338)

## Upgrade / after install

1. After an Home Assistant restart with a financial raise active, check `backup_reserve.last_unload_path` (`kept_on_unload`) and `backup_reserve.last_start_path` (`kept_at_start`, or `expired_at_start` when the raise had ended while Home Assistant was down) in the diagnostics. A raise that expired while Home Assistant was down returns to the base level within the 15-minute interval.
2. Nothing else needs to be done. No option or stored value is changed by this release.
