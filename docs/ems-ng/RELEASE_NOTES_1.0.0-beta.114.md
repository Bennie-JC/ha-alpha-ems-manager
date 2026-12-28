# Release notes 1.0.0-beta.114

This release adds default-off options and shadow diagnostics around the executed battery plan and its stop sequence, the payback and finance figures with realised and forecast values, a clearer decision card, and year-boundary proof tests.

**Live behaviour with the default configuration equals 1.0.0-beta.113 for the battery plan and the optimizer; in the execution layer only the order of the cleanup writes at a stop differs (D-0497, below).** Every new battery, optimizer or execution change is either an option that is off by default (`dwell_run_shift`, `plan_quarter_start_soc_anchor`, `plan_charge_keep_min_price_advantage`, `execution_stop_on_live_hold`, the immediate stop hold) or shadow only. Two exceptions are on by default by coordinator decision D-0497: `execution_stop_wait_dispatch_inactive` (correction: the stop cleanup waits until the inverter's dispatch register reports inactive, bounded wait, never a cutoff below the actual SoC while a dispatch is active; only the order of the cleanup writes changes, no planning) and the `execution_post_stop_peak_shadow` measurement (records only, no writes). An explicit owner value of either option stays. `execution_single_authority` is on by default from beta.115 per D-0513 (an explicit False stays off). Three fixes change live dispatch or planner input and are marked `[P0 fix]` in the changelog: the dispatch export setpoint (#4573), the LP target window at the first gap (#4569) and the effective inverter AC limit (#4578).

1.0.0-beta.114 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

Content merged after the integration commit (#4726 to #4763) is classified in the changelog: `execution_safe_start_order`, `regret_gap_tolerant_issued`, the regret ladder coverage threshold, the optional inverter grid counter options and the battery investment `not configured` reader are off by default; the flex load-bias euro effect, the bias evidence reason, the planned cost repair and `post_stop_peak` (including the post-START peak, the `mid` kind, #4758, and the `post_write_peak` direction fields, #4759; docs #4760) are shadow or report only; the rest is sensors, stored rows, dashboard cards, diagnostics, tooling, tests and docs. With the default configuration the executed battery plan is identical to beta.113, and so are the inverter writes except the order of the cleanup writes at a stop (D-0497).

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; the finance, payback and separated-figure changes are sensors and stored rows only, with their sum-of-days, month and year reconciliation tests)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer; the year-boundary proofs H4 to H8 check the reserve and floor)
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new `post_stop_peak`, `write_feasibility` lost value, terminal-value and objective breakdown blocks, the quarter history fields, the payback attributes and the decision card attributes are covered by their tests and by the docs in en and nl)
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR, including the option-off comparison tests for every default-off option, the caller guard for `dwell_run_shift` and the stop guard tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Default-off options (#4601, #4602, #4603, #4580, #4582, #4583, #4585, #4676, #4671, #4673, #4686, #4687, #4697):** run shift for charge energy, a quarter-start SoC anchor, planner hysteresis for a charging quarter and three stop-sequence options. All are off by default and change nothing until you enable them.
- **Shadow diagnostics (#4685, #4674, #4694, #4696, #4691, #4599, #4568, #4561, #4572):** peaks after an own stop, planner flaps, the plan objective breakdown, lost value per unprotected hold, the P1 grid integral and the discharge transient after a reserve write. They never steer the plan or a write.
- **Fixes (#4573, #4569, #4578, #4570, #4565):** the export setpoint follows the LP optimum per quarter, the LP target window stops at the first gap, the planner AC limit is `min(helper, option)` with the new `inverter_ac_max_kw` option, and an optional per-phase grid import guard.
- **EV (#4564, #4595):** a persisted write read-back verdict in shadow and an opt-in safe shadow-to-live switch-over order.
- **Finance and payback (#4629 to #4664, #4670, #4675):** day row v3, separated figures per day, month and year, realised and forecast payback attributes and a solar panel benefit source. Sensors and storage only.
- **Decision card (#4579, #4566, #4571, #4589, #4591, #4597, #4600):** the best rejected alternative, a not-calculated reason, and full text.
- **Tests and tooling (#4684, #4690, #4695, #4596, #4554, #4550, #4650, #4658, #4659):** stop guard and matrix tests, a replay of an observed stop transient, year-boundary proofs, a privacy guard and an offline meter reconciliation script.

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.114 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests, CI and replay tests). Nothing here is proven in practice on an installation yet: in particular, no field run has shown the default-off options behaving as intended, and installation figures are reported separately.
