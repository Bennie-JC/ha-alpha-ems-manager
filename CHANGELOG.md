# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.0-beta.130]

1.0.0-beta.130 is a full release, not a pre-release (published by the release gate; HACS offers it as the latest version). Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.130.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.130.md).

### Fixed

- Emergency EV fix (#5735): an Easee charger without any limit read-back entity no longer blocks live writes. The new option `ev_write_without_readback` (default off) accepts a live write whose service call succeeded, unverified.
- The since-start six figures sum the 2026 and 2027 regimes instead of showing one regime only (#5740).

### Changed

- The month and year comparison table no longer overflows: the text bar is gone and each amount stays on one line (#5741).
- The dashboard end-to-end screenshots of the financial view are taken at 390 and 1440 px (#5742).

## [1.0.0-beta.129]

1.0.0-beta.129 is a full release, not a pre-release (published by the release gate; HACS offers it as the latest version). Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.129.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.129.md).

### Changed

- Counter samples store a quarter-boundary anchor and a last sample at shutdown, so a restart quarter can be filled (#5726).
- The counter backfill also retries `counter_unavailable` quarters inside the backfill window, not only `counter_pending` (#5727).
- Reserve write counters: `lifetime_writes_total` and `writes_total` are explained and reconciled (#5728).
- Diagnostics show the counter-fill sub-reason (missing, gap, reset) and the sample-buffer size (#5729).

## [1.0.0-beta.128]

1.0.0-beta.128 is a full release, not a pre-release (published by the release gate; HACS offers it as the latest version). Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.128.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.128.md).

### Added

- Pure counter-delta fill function for battery charge and discharge [shadow] (#5700).
- Inverter energy counter samples are persisted for the battery register [shadow] (#5701).
- Register gaps of restart quarters are filled from the counter delta at quarter close (#5702).
- Energy-weighted register coverage for charge and for discharge (#5703).
- `counter_pending` register quarters are backfilled once the lagging counter catches up (#5704).
- Per-day discharge figure in the register days list (#5705).
- Counter-fill fields in the evidence `quarter_history` row (#5706).
- Idle quarters with noise-level flow are reproduced and classified as `idle_noise` (#5707).

### Changed

- Boiler diagnostics: `settlement_7d` gains a per-day plan over-estimate ratio and the dominant component (#5696).
- Boiler diagnostics explain the comfort penalty and the `zero_rows` plan state with real fields (#5697).
- Diagnostics: one labelled `hold_value_gate_eur` with labelled sub-figures (#5698).
- Reserve decision log records the hold benefit with its write timestamp and basis (#5699).

### Documentation

- The register repair fields are documented in the English and Dutch diagnostics docs (#5708).

## [1.0.0-beta.127]

1.0.0-beta.127 is a full release, not a pre-release (published by the release gate; HACS offers it as the latest version). Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.127.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.127.md).

### Fixed

- Boiler writer: the planned boiler is resolved from `inputs.problem.loads`, so the writer now reaches its gates on real planner inputs. Before, the boiler was never controlled (#5683).
- Airco writer: the airco load and room ids are resolved from `problem.loads`, so the writer runs on real planner inputs (#5684).

### Changed

- Boiler diagnostics report the control status from the writer outcome, not from the plan (#5685).
- Boiler card: shows 'not executed' (`not_executed` control state) when the writer never ran (#5687).
- Diagnostics: `load_double_count_check` records the plan/actual quarter overlap and the threshold per rejected day (#5681).

### Tests

- Guard test: the boiler writer must reach its gates on real PlannerInputs (#5686).

## [1.0.0-beta.126]

1.0.0-beta.126 is a full release (published by the release gate; HACS offers it as the latest version).

### Added

- Backup reserve: a lifetime write counter for register 0x0850 (persisted in a per-entry store) with a 30-day average. One WARNING is logged when the total exceeds 6000 or the 30-day average exceeds 20 writes per day; no notification. Diagnostics `backup_reserve` carries `lifetime_writes_total`, `writes_per_day_30d` and `lifetime_warning` [P0 fix] (#5656).
- Write-budget shadow: the `write_budget_shadow` day figures gain `scenarios.limit_16`, the same six figures at a fixed daily budget of 16 writes (`SCENARIO_DAILY_BUDGET`), independent of the live `FINANCIAL_MAX_WRITES_PER_DAY` (diagnostics only, steers nothing) [shadow] (#5657).
- Option `estimated_price_cap` (advanced options), default off and not switched on by a migration [off by default]: plumbing of the option to the optimizer problem (#5661), the pure helper `cap_estimated_prices` with unit tests (#5662), its application to estimated quarter prices with night-fixture and regression tests (#5663), docs in English and Dutch (#5666).
- Estimated-price cap shadow figure in `insight.price_fill`, always computed and never steering the optimizer [shadow] (#5664).
- Read-only `price_estimate_check` diagnostics block: estimated price versus the later published price, and grid charging on estimated quarters [shadow] (#5665).

### Changed

- Backup reserve writer: the daily financial write budget is raised from 4 to 16 and the raise budget from 6 to 16 (D-0607), so 15 plan slots remain and one write stays reserved for the restore. The emergency path keeps 6 writes per day; the 15-minute interval and the permanent 10 % floor are unchanged [P0 fix] (#5655).
- Sensors `battery_grid_charged_today` and `battery_pv_charged_today` report 0 kWh instead of unknown at the local day rollover, until the first quarter of the new day is recorded; only when the newest register entry is exactly yesterday's, so a stalled register stays unknown [P0 fix] (#5659).
- Sensor `net_return_after_wear`: the bulky six-figure reason text (`..._reason`, per-regime `..._reason` and `..._reason_code`) and the gap edges (`..._missing_first`, `..._missing_last`) are live-only and no longer recorded, so the recorded attributes stay under the 16384-byte recorder limit. Every key stays on the live state and in diagnostics [P0 fix] (#5660).

## [1.0.0-beta.125]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.125.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.125.md). Publish as a pre-release (`prerelease` true, not Latest).

### Added

- Docs and option text: the option `tolerate_role_gaps` is now read by the learner (default off). On, up to 4 missing airco or boiler role quarters per day are filled for the heating-fit base load and a day with at least 72 covered quarters of 96 counts for the double-count check. EN and NL option help and docs updated; no new key (#5610).
- Reserve writer: `write_history` keeps every reserve write of the last 7 days (day, time, level, benefit, source, reason, slot index) across the daily roll and a restart; the reserve decision log reads its writes from it. Diagnostics and accounting only (#5616).
- The option `tolerate_role_gaps` (default off, not switched on at install) is read by the heating fit (`base_kwh` per day, #5626) and lowers the alignment day coverage so the double-count check can reach 3 valid days (#5634). Regression tests pin `financial_raise_min_benefit_floor` and `release_last_slot_without_night_charge` as existing options, default off, absent equal to off (#5635). [off by default]
- Finance reconciliation: savings are reconciled over the days that have a row figure and the excluded days are marked (#5625); the per-day savings reach the reconciliation and the excluded days are published on the sensor and in diagnostics (#5641); finance days without a figure are listed by one shared helper for the dashboard line and diagnostics (#5646); closed gap reasons and a net result rebuild (#5618, #5638).
- Dashboard (Dutch): legend line with the plain input name and day range (#5621), today shown from its own regime (#5620), year net-return card described as markdown (#5622), six-figure tables with one-line amounts, real headers and a fixed column ratio (#5637), technical texts rewritten in plain Dutch (#5640), boiler cards show the real control state (#5642).
- Reserve writer: hold discharge is counted only while the reserve is binding and the rest goes to a separate counter (#5614, #5627); the real gate's worthy verdict is passed to the comparison (#5615, #5627); a multi-day history of financial reserve writes is kept (#5639).
- Write-budget shadow, read-only: a pure evaluator of the four per-day figures (#5636), fed from the hold gate (#5644), persisted in its own Store (#5647), with the `write_budget_shadow` diagnostics block (#5648) and a replay test of the new-year evening hold (#5649). Steers nothing. [shadow]
- Diagnostics: a distinct `quarter_decision` reason `hold_not_executed_write_budget` when a worthy hold is refused because the daily write budget is spent (#5650).

### Changed

- Internal: merge-sync of main and the release 1.0.0-beta.124 bump into the programme line (#5645).
- Docs: the option help and docs describe `tolerate_role_gaps` as read by the learner (#5651).

## [1.0.0-beta.124]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.124.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.124.md). Publish as a pre-release (`prerelease` true, not Latest).

### Added

- Mode: off by default (option `terminal_outlook_net_load` and `terminal_daytype_shadow`, constants `CONF_TERMINAL_OUTLOOK_NET_LOAD` and `CONF_TERMINAL_DAYTYPE_SHADOW`, advanced options). Plumbing only (#5570): both keys are new and default to False, nothing reads them yet. Submitting the advanced form stores both as False; a later change of either DEFAULT needs the stored value changed through the options flow.
- Mode: off by default (option `estimated_price_cap`, constant `CONF_ESTIMATED_PRICE_CAP`, advanced options). Plumbing only (#5661): the key is new and defaults to False, nothing reads it yet. New default of the `advanced` form: `estimated_price_cap` (False); submitting the form stores it as False, so a later change of the DEFAULT needs the stored value changed through the options flow.
- Terminal-value outlook: with option `terminal_outlook_net_load` on, the later-price outlook uses the PV-uncovered (net) load. Off by default, no effect while off (#5601, #5599).
- Terminal-value diagnostics: `plan_terminal_detail` shows the outlook price and the clamp (#5603). Diagnostics only.
- Terminal-value shadow: with option `terminal_daytype_shadow` on, diagnostics record a day-type (weekend) shadow correction of the terminal slope. Shadow only, the plan is unchanged (#5604).
- Mode: off by default (option `open_row_after_campaign_boundary`, constant `CONF_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY`, advanced options). Plumbing first (#5579); #5585 admits the open charge row when a campaign ended on the quarter boundary. Regression test for the quarter-boundary row (#5580).
- Diagnostics: per-day count of published grid-charge rows at a campaign boundary, started and not started (#5595).
- Diagnostics: stored gap codes are counted in the unclassified recurring fault when the regret split is unavailable (#5578).
- Diagnostics field `missed_night_charge` with a pure helper that values a missed night charge from the LP time series (#5596, #5600). Read-only, no option.
- Shadow variant `grid_margin_single_count` in `planner_variant_shadow` with night-charge figures (#5597), per-night figures in `planner_variant_daily` (#5602). The option `grid_margin_single_count` stays off by default. Regression test on the night fixture (#5598).
- Regression test: `write_budget_constraint` removes a `hold_last_slot_reserved` hold from the published night plan (#5594).

### Changed

- Options label: `boiler_planning_enabled` is now "Plan the boiler" / "Boiler plannen" (was "(shadow)"/"(schaduw)"); with `permit_boiler` on it steers the boiler. Regression tests `tests/test_update_keeps_boiler_options.py` pin that the update path and saving one options step keep the boiler options.
- Release acceptance accepts the agreed unknown-sensor reasons `too_few_samples` and EV `not_connected` (#5582, #5584).
- Internal: merge-sync of main (release 1.0.0-beta.123) into the programme line (#5593).

### Fixed

- Price-source 5xx logging (energy-charts) is dampened per outage episode: one WARNING at the start, DEBUG while failing, one INFO on recovery (#5583).

## [1.0.0-beta.123]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.123.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.123.md). Publish as a pre-release (`prerelease` true, not Latest).

### Added

- Expected house load today sensor: new attributes `unadapted_baseline_total_kwh` (the truly unadapted whole-day baseline) and `adapted_forecast_total_kwh`; `baseline_forecast_total_kwh` keeps its key and value as a deprecated alias of the adapted total. Display only, no effect on planning (#5535, #5541).
- Mode: off by default (option `pv_charge_surplus_only`, constant `CONF_PV_CHARGE_SURPLUS_ONLY`, advanced options). Plumbing only: the option reaches `Problem.pv_charge_surplus_only` and nothing reads it yet. Default-change list: submitting the `advanced` form now also writes `pv_charge_surplus_only` = false into the options (one more frozen default); a later change of `DEFAULT_PV_CHARGE_SURPLUS_ONLY` will not take effect on an installation that has submitted the form (#5478). [off by default]
- Mode: off by default (option `release_last_slot_without_night_charge`, constant `CONF_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE`, advanced options). Plumbing with a night-fixture comparison test (#5500), night cases with the option on (#5506), docs en+nl and a diagnostics field (#5509). [off by default]
- Mode: off by default (option `pv_charge_surplus_only`): with it on, the model limits PV charge per quarter to the PV surplus (#5515, #5517), the display shows a plan row with only non-steerable PV charge as hold / PV surplus (#5519), docs en+nl (#5518). [off by default]
- Boiler comfort temperature: option constant `boiler_comfort_c`, derived default and validation helper (#5469), migration 2.17 to 2.18 that adds the comfort value to existing entries (#5488), options form, preferences form, validation, translations and keymap (#5494). Plumbing for the boiler LP below.
- Boiler planning: comfort is the target, min the floor and max the headroom, extra storage only when priced beneficial (#5499); ambient-temperature and water-temperature dependent COP (#5507); release of the upper band while a legionella run is open (#5523); draw profile per workday/weekend and season (#5520); boiler plan errors are recorded in a learned-data section (#5502) and fed back into the draw profile and heat-up rate (#5525).
- Boiler learning: hot-water tap events from temperature drops (#5470), legionella recognition without fixed 60/61 C thresholds (#5471), no setpoint writes and no above-max alarm during a recognised legionella run (#5508), comfort setpoint level 35-60 C in `boiler_intent` (#5516).
- Two sensors: daily grid-charged and PV-charged energy of the home storage, estimated, with coverage (#5522, pure function `battery_charge_split` #5489), docs (#5524). [shadow]
- Dashboard (Dutch): financial view cards for net return after wear and savings, battery return and wear, efficiency and wear, missing days, and the six figures, without horizontal overflow and without raw English or entity text (#5546, #5547, #5549, #5551, #5553, #5555, #5556, #5558, #5559); today cards show "voorlopig" or a dash instead of a guessed zero (#5555). [shadow]
- Finance: interior finance-day gaps are traced and exposed (#5554); per-day cash-to-ledger-to-evaluation savings bridge in the savings reconciliation (#5563); the finance day row keeps the raw negative standby EUR next to the kWh (#5564, pin #5560).
- Diagnostics: `baseline_reserve_respected` in `insight.comparison` (#5557); per-source charge totals and per-row clamp reason for `plan_rows` versus published targets (#5552); quarter cost of `cash_saving_reproduction` split per net source and price estimate (#5514); comfort slack in degrees per load (#5521); `lp_shadow` cost figures without the comfort-slack penalty (#5526). [shadow]
- Diagnostics: a concrete reason when `planned_net_cost` is missing (#5487); `window_totals.planned_sum_kwh` always flagged as not a plan (#5495); expected and missing quarters in the issued-plan state (#5498); `import_energy_check` days that are not an independent check are marked (#5501).
- Docs: trace of the boiler input into the main plan versus the shadow joint (#5486); `trading_gain_vs_self_consumption_eur` includes the end-SoC value (#5532); resolved documentation and follow-up issues (#5490, #5491, #5503, #5504, #5505, #5533).
- Release notes and CHANGELOG of 122 and 123 state the pre-release flag, with a guard test for suffixed versions (#5496).

### Changed

- Diagnostics and display only: the frozen below_reserve hold is shown instead of the LP charge row on next action, explanation and steering status (#5566). [shadow]
- Finance period records are rebuilt after a late wear, flow or planned-cost completion of a sealed day (#5538).
- Sensors for throughput and cycles of the home storage are unknown instead of 0 when nothing was measured (#5550).

### Fixed

- Diagnostics only: exact bucket sums and a null split when there is no cost (#5511); the write feasibility lost value uses the reserve floor and one shared budget (#5537). [shadow]

## [1.0.0-beta.122]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.122.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.122.md). Publish as a pre-release (`prerelease` true, not Latest).

### Added

- Mode: off by default (option `tolerate_role_gaps`, constant `CONF_TOLERATE_ROLE_GAPS`, advanced options). Plumbing (#5437), then a coordinator config field `tolerate_role_gaps` (#5438) that only the `tolerant_shadow` diagnostics block reads; no plan or execution code reads it. Default-change list: submitting the `advanced` form now also writes `tolerate_role_gaps` = false into the options (one more frozen default); a later change of `DEFAULT_TOLERATE_ROLE_GAPS` will not take effect on an installation that has submitted the form (#5437, #5438). [off by default]
- Internal helper `tolerant_day_sums` (`ems_runtime/load_models.py`): a day's base and airco kWh tolerating up to 4 missing airco/boiler role quarters, each filled with the mean of its nearest neighbours. Mode: shadow (helper unwired; no live code calls it) (#5426).
- Diagnostics: new record-only block `role_gap_report` with, per closed day (newest 30), the quarters missing an airco or boiler measurement, a deterministic reason (`role_absent`, `quarters_not_recorded`, `none`), first and last missing slot, household gaps and `base_valid`. Mode: shadow (diagnostics only; nothing in the plan or execution path reads it) (#5424). [shadow]
- Diagnostics: new block `tolerant_shadow` (only with option `tolerate_role_gaps` on, else `null`) showing the extra valid days, the heating fit (`status`, `days`) and the double-count verdict as they would be with tolerance of up to 4 role quarters, next to the live values. Mode: shadow (diagnostics only; learner, `fit_heating` on live days, airco expectation and plan input unchanged). Mode: off by default (option `tolerate_role_gaps`, constant `CONF_TOLERATE_ROLE_GAPS`) (#5440).
- Internal helper `role_backfill` (`ems_runtime/role_backfill.py`) that back-fills missing airco/boiler role quarters from recorder statistics, wired at setup into the learned role series only, with provenance `recorder_backfill` (#5425, #5428). Mode: shadow (diagnostics and learned role series only; the plan and execution paths read nothing new). [shadow]

### Fixed

- Diagnostics only: `unprotected_valuable_hold` no longer shows an old stored hold benefit for a hold refused for lack of a write slot. The `unprotected_holds` entry carries the plan benefit of the refused window, or `benefit_unknown` when there is none, and the block then reports inactive with the new reason `window_value_unknown`. No reserve write, decision or settlement changes. (#5423).
- Hold-gate comparison (diagnostics only, option `hold_value_cumulative`): `hold_discharge_above_leak` no longer counts discharge after the financial reserve ended. The comparison window closes when a financial hold ends, discharge at a released reserve goes to the new `discharge_kwh_gap`, and the flag judges the largest single hold (`discharge_kwh_hold_peak`) instead of the day sum. New fields: `discharge_kwh_gap`, `discharge_kwh_hold_peak`, `hold_level_pct`. No register write and no change to decisions. (#5422).
- Boiler planning: a legionella deadline beyond the problem horizon is no constraint and element steps past the horizon are dropped, so the solve no longer becomes infeasible for that reason; a boiler dropped after an infeasible solve is now reported in the failed list (#5444).
- Battery standby day figure (diagnostics and display): never negative, and quarters without flow data count as unknown with a reason (#5429). Mode: shadow (no plan or execution input changes). [shadow]

### Changed

- Docs only: release notes `docs/ems-ng/RELEASE_NOTES_1.0.0-beta.122.md` and `docs/en|nl/configuration.md` document `tolerate_role_gaps` (#5430): the code default `DEFAULT_TOLERATE_ROLE_GAPS` stays off, the install of 122 switches it on, and the rollback is to switch it off again when the load double-count check deviates after 3 valid days. Default-change list: no code default changes. The advanced form freezes the stored values of its fields on submit, so the coordinator sets the key through the options flow. Mode: off by default (docs only, no code change) (#5430, #5439).
- Docs only: `docs/en/diagnostics.md` and `docs/nl/diagnostics.md` now list the five rollback criteria of D-0552 for the option `hold_value_cumulative`, each with its diagnostics field. The option goes off at once on any of: (1) one minute below the emergency reserve or the 10 % floor (`below_reserve`, `soc_at_or_below_protection`); (2) discharge during an executed hold attributable to the new path (`hold_discharge_above_leak`); (3) a day result more than EUR 0.10 worse than the old rule or a wrong hold decision (`new_rule_worse`, `differing`, `hold_value_shadow`); (4) a missed charge or discharge action (`dispatch_gap_records`, `missed_execution_eur`); (5) a new error or warning line from the new path (`log_summary`). A ±20 % load forecast deviation on 31-12 and 1-1 is no trigger (D-0579). (#5408). [shadow]
- Diagnostics: `recurring_faults` `unclassified.reason_codes` gains `charge_while_plan_hold` for a day whose stored evidence shows a quarter with latest plan action `hold` and a measured battery charge of at least 0.25 kWh (not a proven cause). Mode: shadow (diagnostics only; nothing in the plan or execution path reads the code) (#5405). [shadow]
- Diagnostics: `sensor_states` now classes an empty `expected_boiler` with reason `not_planned` or `not_configured` as `expected_empty`; `invalid_options`, `no_temperature_signal`, `legionella_unreachable` and any other code stay `fault`. Mode: shadow (diagnostics classification only; no planning, optimizer or execution path touched) (#5403). [shadow]
- Mode: off by default (option `financial_raise_min_benefit_floor`, economics options; #5400). With it on, a financial reserve raise that does not protect a planned charge and whose known benefit is below EUR 0.10 is skipped with `hold_below_min_benefit` and takes no plan slot; an unknown benefit is still `hold_benefit_unknown`. Default-change list: `financial_raise_min_benefit_floor` = off; no other default changes. The economics form freezes the stored value on submit, so the coordinator must set the key through the options flow. (#5402).
- Diagnostics: `backup_reserve.unprotected_valuable_hold.hold_value_eur` is now the estimated loss scaled by the remaining share of the hold window (EUR 0.10 minimum applies to that remaining value), and the block gains `valuable_windows` (distinct current window ends; values are never summed). Display only: no planning or execution path touched [shadow] (#5401).
- Diagnostics: the `boiler_plan` block reports `boiler_not_modelled` instead of `zero_rows` when the solve was ok but the boiler is not in the plan (#5445).
- Airco expectation sensor: shows `temperature_correction_reason` instead of `no_temperature_forecast` unless the forecast is truly missing (#5421).
- Internal only: merge of main into the programme line (#5406), tests for learned data across upgrade/downgrade (#5427), the year boundary of the hold-gate comparison rows (#5435) and the learning journal (#5436), and a guarded flush of the `hold_gate_comparison` store on unload with a sampler save after an updated row (#5441).

## [1.0.0-beta.121] - 2026-12-31

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.121.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.121.md). Publish as a full release (Latest) with `prerelease` false.

### Fixed

- Diagnostics `backup_reserve.unprotected_valuable_hold` stays inactive when a fresh reserve readback already covers the hold; the cover is judged by the floor of the SoC only, not by the target comparison (#5389, closes #5386).
- Load forecast metric `since_install`: fixed start at 2027-01-02 local time and restart-safe state, so a restart no longer resets the window (#5393, closes #5390).

### Added

- Option `financial_keep_adjacent_hold` (new, OFF by default): when the plan row covering now is no longer a hold but the plan holds again within the next quarter, the financial reserve stays at the hold level. No `financial_end` is written, so there is no 15-minute interval wait before the next raise and the backup reserve does not fall back to the winter reserve in between. Writer gates (interval, daily cap, last slot, end write) are unchanged; with the option off nothing changes (#5387, #5388).
- Rollback criteria (D-0552): on 31 Dec 2026 and 1 Jan 2027 a load forecast deviation above 20 percent is not a trigger for an automatic rollback to 119, because the holidays distort consumption. The criteria for real faults (exceptions, sensors, execution) apply from installation (D-0579, #5391, #5392). [shadow]

## [1.0.0-beta.120]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.120.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.120.md). Publish as a full release (Latest) with `prerelease` false.


### Added

- Option `holiday_period_day_type` (default off, advanced options): 24 Dec to 1 Jan as its own forecast day type, learned from earlier year-end days; the advanced form now also stores this key as False on submit (#5297). [off by default]
- Diagnostics: `backup_reserve.unprotected_valuable_hold` (`active`, `hold_value_eur`, `reason`, `since`) is active when a current hold worth at least EUR 0.10 was refused for lack of a write slot (`hold_budget_spent`, `hold_last_slot_reserved`, `pending_daily_cap`). Display only: no behaviour change and no notification.
- Diagnostics: expose backup_reserve.unprotected_valuable_hold when a hold worth >= EUR 0.10 was refused for lack of a write slot (PR #5382)
- Learning journal: record each execution or planning deviation with class, cause, EUR effect and correction reference (record only) (PR #5380) [shadow]
- Regression test: learned data survives an upgrade (learned days, bias evidence, decision rows, journal) (PR #5379)
- Learning journal store and diagnostics block: what was learned, error before/after, would the strategy change (PR #5378)
- Solar forecast error: add day-part split and EUR weight to the decision-day row (PR #5377)
- Outlier rule and adoption speed for learned load, proven in shadow (PR #5376)
- Hysteresis on the financial hold last-slot gate: enter at EUR 0.10, leave below EUR 0.05 (PR #5375)
- Scenario test: a running charge is stopped within one tick when the plan turns hold (execution_stop_on_live_hold) (PR #5374) [shadow]
- Add option financial_hold_hysteresis (default on) and its wiring (PR #5373)
- Keep the planned-power display on the executing target through the quarter tail and while a command runs (PR #5372)
- Usable battery energy: measure above the operational floor (reserve readback), expose both floors (PR #5367) [shadow]
- Use the correction overlay in dashboard, performance windows, benchmark and learning (PR #5359)
- Runtime reconciliation of the self-consumption saving: flag a mismatch in diagnostics and show only reconciled amounts with their period (PR #5353)
- Test: every charge/discharge quarter of a synthetic day ends with a booking or a reason (PR #5358)
- Load forecast error by driver (airco, presence, outdoor temperature, weekday, holiday), shared with O-0151 (PR #5357)
- Disable 10 diagnostics-level sensors by default for new installs (PR #5356)
- Battery flow register: explain the energy-weighted gap per quarter with an exact identity (PR #5352) [shadow]
- Count the grid-charge margin once (default off) (PR #5351)
- Set entity_category DIAGNOSTIC on ng_net_return_week and ng_net_return_year (keep enabled) (PR #5355)
- Add a parity test: one window energy and one self-consumption saving across sensor, day records, return levels and learning gate (PR #5348)
- Guard test: learners and KPIs read only reconciled data (window-energy helper and shared saving function) (PR #5347)
- Grid-fed charge only holds the last reserve slot (PR #5342)
- Close O-0151 double-counting gaps: one-time bias scaling test, per-role weather add-back shadow (new key), deferrable line, EV/airco lines not summed (PR #5339)
- Finance display polish (#5273) (PR #5345)
- Learners skip days whose stored plan was infeasible (option, default off), with a trace of what each learner reads (PR #5337)
- Set diagnostic category on 14 internal status sensors (PR #5343)
- Chore: remove duplicate climate and EV departure CONFIG entities (PR #5346)
- Battery flow register: close the `unspecified` loss-gap hole with a writer guard and explicit legacy labelling (PR #5330) [shadow]
- Early-stopped holds: register planned vs actual end and missed EUR; fill minutes_below_reserve from the write floor (PR #5335)
- Energy-balance health check: tolerance band and reason field instead of a warning (PR #5344)
- Boiler: keep heat-pump, element and legionella energy apart in the finance day record and diagnostics (PR #5340)
- EV charging: register actual Audi SoC, plug state, target SoC and available time; learned daily use must never lead (guard test) (PR #5341)
- Give payback_boiler and payback_heat_pump an explicit 'not applicable (device in shadow)' state (PR #5336)
- Diagnostics sensor_states: report only sensors that setup actually created (no false fault entries) (PR #5332)
- Expose the effective financial plan-slot state (charge_ahead, protects_charge, effective slots) in the backup_reserve diagnostics (PR #5331)
- Add the option reserve_slot_requires_grid_charge (default OFF), plumbing only (PR #5328)
- Migrate the stored climate switch values into the new options on upgrade (PR #5327)
- Diagnostics: publish a base-load-basis load-forecast bias next to the current one and label the current figure 'including flexible consumers' (PR #5325)
- Dashboard six-figure table: show the day set per cell and name the real first data day (PR #5326)
- Make the climate automation switches an option: new options, options-flow step and runtime overlay (PR #5324)
- Six-figure sensor: publish days used per figure and the real first data day (PR #5323)
- Deadman gap test must assert last_deadman_refresh_at survives the gap scenario (PR #5319)
- Give every 'unclassified' fault share an explicit reason code (PR #5318)
- Battery flow allocation: prove a reason is always set when loss is unknown, and label reasonless legacy records explicitly (PR #5317) [shadow]
- Add load_forecast_metric.since_install diagnostics block for the first 24 h after install (PR #5300)
- Add a synthetic 14-day regression test for load champion bias and MAE (PR #5299)
- Battery flow register diagnostics: bounded list of quarters without booking or without loss and reason (PR #5295) [shadow]
- Mark the base per day in the load error trend so a window never mixes two bases (PR #5294)
- Switch the savings_vs_self_consumption sensor to the shared saving function and expose its day set (PR #5293)
- Use the window-energy helper in plan_execution (planned_vs_ceiling, daily_not_executed) and negative_prices (PR #5289) [shadow]
- Dashboard six-figure table: 'Vorig jaar' and 'Sinds start' keep showing 2026 with a regime marker (PR #5292)
- Champion subtracts flex roles on the baseline basis (PR #5291)
- Finance day record missing for a sealed day: find the cause and backfill from the ledger or show the gap (PR #5286)
- EV expectation without a connected car: per-day-part expectation from stored sessions, with sessions used (PR #5290)
- KPI windows: second 7-day KPI restated on current assumptions (tuple already stored per day) (PR #5288)
- Mark quarters disrupted by a restart, install or update with fault cause 'external_installation' (PR #5287)
- Battery flow register diagnostics: per-local-day split (grid kWh, solar kWh, coverage, loss coverage) (PR #5281) [shadow]
- Six-figure sensor: pick the regime per period so 2026 stays published after 1 January (PR #5280)
- Cap rows on achievable power per expected SoC (PR #5279)
- Flag unnecessary cycles in decision-day row (schema 7) (PR #5278)
- Correction overlay for recalculated day values (PR #5274)
- State why airco temperature correction is off (PR #5263)
- Use the window-energy helper in the stored decision-day record and practice evidence, and mark the basis (schema 6) (PR #5261)
- Keep the plan in force at each window start in the plan publication log so planned versus executed can be compared over a window (PR #5260)
- H3b: year-boundary harness proves charge and discharge dispatch stay continuous across midnight (PR #5252)
- Label quarter_history planned_battery_kwh as rolling per quarter, add window totals and fix the AC/DC wording (PR #5258) [shadow]
- End-to-end test: a planned net_export row is carried through dispatch write and read-back over a full window (PR #5259)
- Benchmark: document the extended benchmark in BENCHMARK.md (final issue) (PR #5257)
- Complete fault_causes of a sealed finance day once the regret split exists (PR #5256)
- Benchmark: release result table for the director (core figure, previous, this, difference, threshold, status) (PR #5255)
- Benchmark: self-learning effect per learned item, compare result sets with each item switched off (PR #5254)
- Benchmark: release-PR guard test that applies the regression gate (no workflow change) (PR #5253)
- Benchmark: threshold file and pure regression function for the core figures (PR #5250)
- Benchmark: forecast error per horizon for load, PV, airco, EV charger and prices (inventory first) (PR #5251)
- Benchmark: three-level table (theoretical, simulated, realised) with the gaps between levels (PR #5249)
- Benchmark: execution model for the simulated level (reserve per regime, configured floor, replan cadence, dispatch limits) (PR #5247) [shadow]
- Benchmark: pure comparison with the previous version and trend over versions (PR #5246)
- Benchmark: extend the history row with the core figures (missed EUR per cause, forecast and learning slots) and define the figure names (PR #5237)
- Release readiness: benchmark history step and documented rebuild of the private benchmark inputs (PR #5235)
- Dashboard: show the window and day count of every savings figure on the net-return card (PR #5225)
- One shared function for 'savings versus self-consumption' over sealed ledger days, used by return_levels (PR #5224)
- Year-boundary set: add H3, plan and dispatch continuity across midnight on the harness (PR #5212)
- Make the savings-versus-self-consumption sensor use the same finance-day rows and basis as the day rows (PR #5211)
- Add one pure window-energy helper: planned vs executed battery kWh per window, capped per direction from the SoC path, basis named (PR #5203) [shadow]
- Add stored baseline components per day to savings_reconciliation rows so the day gap can be attributed (PR #5202)
- Resolve #5153 (PR #5180)
- Split the headline gap between sensor and day list into window and per-day parts in savings_reconciliation (PR #5184)
- Pin the relation between the old and the corrected (cumulative) hold value, then fix the code or the docstring (PR #5183)
- Every recorded execution stop carries a non-empty stop_reason (timer expiry without extension) (PR #5178) [shadow]
- Expose the sealed dates and both component sums on the savings-vs-self-consumption sensor attributes (PR #5179)
- Dashboard card 'Nettorendement vandaag': show cash, stored value and total with the sentence that charging for later is a cost today (PR #5173)
- Persist hold-leak evidence so it survives a restart (record-only) (PR #5162)

### Changed

- Mode: P0 fix (default on by coordinator decision). New option `financial_hold_hysteresis` (advanced options) and constant `FINANCIAL_LAST_SLOT_EXIT_BENEFIT_EUR` = 0.05; nothing reads them for behaviour yet. `financial_hold_hysteresis` defaults to True in the `advanced` form, so submitting that form freezes it as True in the options (note it in the release default-change notes).
- Mode: off by default (option `learning_skip_external`, advanced options; #5243). With it on, learners and model-error statistics skip a day holding a quarter tagged `external_installation`; off only counts the days in `bias_evidence.external_quarters`. No `DEFAULT_*` changes; the option is new and defaults to off (note it in the release default-change notes).
- Duplicate sensors are disabled by default (`entity_registry_enabled_default=False`) and, on existing installations, once through the entity registry (`disabled_by=integration`, only when the entry is enabled; a user-disabled entry is untouched and nothing is removed): `sensor.alpha_ems_measured_load_so_far` (use `actual_load_so_far`), `sensor.alpha_ems_economic_value` (use `net_return_after_wear`; the diagnostics `economic_value` key is unchanged) and `sensor.alpha_ems_ng_destination_explanation` (use the EV status sensors). The outage trio and both EV status sensors stay enabled because the dashboard reads them. The one-off marker lives in a new store; `sensor_states` skips these keys (#5314).

### Fixed

- Mode: P0 fix (#5364). With `financial_hold_slot_protection` on (default, see #5363) the last financial plan slot is kept for a day-long hold: when a hold window of at least 4 quarters and a plan benefit of at least EUR 0.10 are planned, a raise that is worthy only because it protects a charge no longer takes that slot. Without a planned day-long hold, or with the option off, nothing changes. New diagnostics keys `slot_protection` and `day_hold_planned` in the backup reserve block.
- Mode: P0 fix (#5363). New option `financial_hold_slot_protection` (economics options form, next to `financial_hold_between_charges`; default ON, a coordinator P0 exception to the default-off rule). With it on, a financial reserve raise is no longer trailed with the SoC in steps during a charge block: the remembered level is kept and the reserve is written once after the last charge, so a daily plan slot stays free for a day-long hold. The live handover and both write-feasibility shadow predictions use the same effective value. `execution.hold_between_charges.slot_protection` is new. The default is ON, but an installation that stores the key (the economics form freezes it on submit) keeps its stored value; a later change of the default will not apply there. Off = the #5058 behaviour. [P0 fix]
- Mode: P0 fix (#5361). New option `financial_cap_reserve_at_soc` (economics options form, next to `financial_hold_between_charges`; default ON, a coordinator P0 exception to the default-off rule). A financial backup reserve level above floor(SoC) is lowered to floor(SoC) with the SoC read at the moment of the register write, also for a pending or restored raise, unless a planned charge row targets that level; never below the emergency level or 10 %. The default is ON, but an installation that already stores the key (for example after submitting the options form) keeps its stored value; set it explicitly there. Off = old behaviour.
- Mode: P0 fix. The boiler plan no longer overestimates its electric draw by about 2.7x: with a learned heat rate the measured electric kWh per day is converted to thermal draw with the LP's own factor instead of the reference COP. New option `boiler_draw_lp_consistent` in the `advanced` options form, defaults to ON (off restores the old conversion); `draw_basis` shows `learned_draw_kwh_el`, `planned_draw_kwh_el` and `conversion` (#5298).
- Default change (#5234, coordinator scope decision): option `planner_cap_rows_on_achievable_power` (advanced options) now defaults to ON. Synthetic on/off replay (`scripts/benchmark_cap_rows_replay.py`): net cost including wear -26.955 EUR off versus -35.920 EUR on over 15 cases, rows above the band 30 versus 0; not worse with the cap on. Switching the option off restores the earlier plan.
- Option `planner_cap_rows_on_achievable_power` (advanced options; default ON since #5234, see above). With it on, every planned charge and discharge row is capped on the learned achievable-power band of the SoC the quarter is expected to start at (re-solve with a lowered per-step bound; the excess moves or lapses), and `planned_vs_feasible.quarters_above_ceiling` also counts the rows of the published plan above the band (new `published_rows_checked`). With the option off the plan is identical.
- Mode: shadow. `execution.completed_campaign` (the closing record of the last campaign) is stored with the diagnostics counters and restored after a Home Assistant restart; a malformed or oversized stored record is dropped, and `completed_campaign_is_current` stays false for a restored record (diagnostics only) (#5233). [shadow]
- Mode: P0 fix (with #5193). A dead-man timer that looks stale in the last 90 s of an on-target quarter no longer stops a running campaign with `deadman_not_refreshed`, and neither does a timer reading taken less than 45 s after a dead-man write (the vendor restarts the timer asynchronously, so a refresh within seconds of a 150 to 180 s re-arm can still read the previous end); the real timeout still does. Every abort stop now stores `inhibit_reason`, `last_deadman_refresh_at`, `last_readback_duration_min` and `remaining_objective_kwh` in `execution.last_stop`, `execution.recent_stops` and its `early_stop` gap record, also after a restart. [P0 fix]
- Mode: P0 fix. A dispatch read-back of either dead-man duration (3 or 2.5 min) counts as landed, also on the first write of a run, so a duration-only mismatch no longer stops a running campaign; a real read-back failure of mode, power, cutoff or reserve stops with the new reason `readback_mismatch` instead of `safety` (#5193).
- While an execution target is active (`prepared` or `running`, `grid_charge` or `net_export`), planned battery power, next action and decision explanation show that target instead of the LP quarter row; `display_source`, `target_intent` and `target_power_kw` are added then (display only) (#5186). [shadow]
- Skipped-hold entries report `estimated_loss_eur` in four decimals and `null` with `estimated_loss_reason` instead of a false 0 (display/diagnostics only) (#5172).
- Mode: shadow. `quarter_history` books the admitted `prepared`/`running` target as `planned_action` and `planned_battery_kwh` instead of a late re-solved LP row; the LP row is in new `lp_row_action` and `lp_row_kwh` (record only; derived hold-leak and planned-versus-measured totals follow the target) (#5194). [shadow]
- Docs name where `quarter_history`, `quarter_decision`, `economic_action` and the skip report intentionally differ (#5172).
- `hold_gate_comparison.latest_decisions` also records refused and no-write holds with `outcome` and `reason` (record only) (#5169).
- Fixed benchmark gate: compare a shadow correction with and without it (script-side, injected results) (PR #5383)
- Fix steering_status: a quiet plan shows no false blockers, with a plain-language reason per blocker (PR #5350)
- Fix emergency_backup_hours: hours the emergency reserve holds the expected house load (PR #5334)
- Fix register and recurrence counter: link a fix version to a fault cause and flag its return (PR #5333)
- Stop false deadman_not_refreshed and safety abort stops mid-campaign, and record the trigger of every abort stop (PR #5248)
- Fixed benchmark: list changed planner files between two versions and flag files the benchmark does not exercise (PR #5229)
- Fixed benchmark: `compare` subcommand with a markdown table for two versions (PR #5223)
- Fixed benchmark: record per-strategy net-before-wear, DC throughput, monthly net, regime and input hashes in each history row (PR #5210)
- Finance totals: the ledger total and the sealed day rows must cover the same days (missing row 16-12), with a reconciliation flag above EUR 0.01 (PR #5177)
- Hold settlement: a commanded hold that still discharged must be settled with its leak kWh, never as 0 (PR #5174)
- Do not refuse an export start on a stale discharge-cutoff read-back right after the EMS's own reserve write (PR #5168)

## [1.0.0-beta.119]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.119.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.119.md). Publish as a full release (Latest) with `prerelease` set to false. Entries cite the issue number; where the merging PR differs and is named, it is written as PR.

### Added

- `emergency_reserve.backup_reserve_readback_percent` (diagnostics only, shadow) carries the same read-back as `inverter_cutoff_percent`, which stays for compatibility: with the managed backup reserve it is the EMS's own written reserve, not the owner's physical discharge cutoff. Docs (en, nl) corrected. No register write, no behaviour change (#5086, PR #5088).
- `finance_days.recurring_faults` reports an `unclassified` remainder (execution regret minus the stored fault causes, per day, when positive), flagged and annualised like the other causes. Diagnostics only (shadow): no plan, dispatch or stored-row change (#5085, PR #5087). [shadow]
- `practice_evidence.discharge_blocks`: one summary per block of consecutive planned discharge/export quarters with planned, executed and shortfall kWh, `ratio`, `passed`, `partial_quarters` and an indicative euro shortfall at the export price (#5090, PR #5092). [shadow]
- Dispatch read-back mismatch records carry `delta`, `tolerance` and `retry_landed`, diagnostics add `readback_mismatch_max_abs_delta`, and the warning names each failed field with expected and read value; with `dispatch_readback_settle` on, only a landed attempt 2 marks `retry_landed` (#5093, #5094, PR #5095). [shadow]
- Option `learned_base_subtract_airco` (advanced page, default off): the legacy learned base (`DayRecord.baseline_at`: forecast, learner buckets, measured baseline) also subtracts the `airco` role energy per quarter, like the EV; `baseline_definition` gets `+airco` when on. New default: `DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO = False`; because the advanced form freezes defaults on submit, the coordinator must give the key `learned_base_subtract_airco` explicitly when switching it on. Off: behaviour and executed plan unchanged (#5136, PR #5155).
- Option `plan_rows_suppress_charge_near_full` (default off): no grid-charge quarters below the effective SoC headroom near a full battery, with hysteresis (#5104, PR #5110). [off by default]
- Option `open_row_for_published_grid_charge` (default off): a published executable grid-charge target opens a schedule row after the boundary refresh (#5101, PR #5107).
- Option `execution_carry_within_soc_step` (default off): a mid-quarter target revision within SoC quantisation no longer stops a charge run with `stage_a_hold` (#5103, PR #5109). [off by default]
- Option (default off): a restart after `stage_a_hold` in the same quarter is not refused by the start cooldown (#5102, PR #5108).
- Dispatch read-back accepts the other step of the active dead-man alternation as landed and counts those cases separately (#5097, PR #5098).
- Payback sensor publishes `complete_days` and a short reason per incomplete day (display only) (#5111, PR #5115); a day with at least 95 % measurement coverage counts, with coverage shown per day (#5113, PR #5117).
- Decision-day row carries `error_register` (categories a-f) and per-day `gap_counts{kind,reason}`, record only (#5119, PR #5137). [shadow]
- Diagnostics: shadow value `learned_base_airco_shadow` and the `airco_in_base` verdict of `load_double_count_check` (#5135, PR #5146). [shadow]
- Record why a quarter runs on the fallback dispatch path (`direction_gate` attribution), and the dispatch path per quarter, record only (#5148, PR #5159). [shadow]

### Changed

- `practice_evidence`: `planned_discharge_partial` evidence gains `shortfall_kwh` (planned minus measured discharge, kWh), and a planned discharge measured as zero or as a charge is booked as `planned_discharge_partial` with `ratio` 0 and the full planned kWh as shortfall (#5089, PR #5091). Decision D-0558 unifies this with the released #4955 kind: the separate unreleased shortfall kind and its `share`/`min_share` fields are dropped; released outcomes and `ratio`/`min_ratio` are unchanged. Diagnostics only.

### Fixed

- Execution names the refusal when a published executable grid-charge target has no open quarter, instead of a bare `no_commands` (#5100, PR #5106). [shadow]
- Restart-cycle skips airco sensors the seed does not create (#4996, PR #5142).
- Decision card no longer claims "reserve below the current charge" when the reserve read-back is not fresh; neutral reason when it is unconfirmed (#5133, PR #5158).
- Regime replay refuses to price a registry profile whose purchase markup is unconfirmed, with a labelled opt-in (#5151, PR #5157).

### Tests

- Regression test: quarter sequence 06:00-06:45 with grid-charge targets near full SoC opens no quarter (#5099, PR #5105).
- Payback counts stay stable across the local day change and 31-12 to 1-1 with a restart (#5112, PR #5116); a partial first ledger day is never sealed complete (#5114, PR #5118).
- 2027 coverage, synthetic: the tariff regime label follows the law for every reader (#5138, PR #5144); the 2027 price path has no ODE/SDE or other surcharge, with an exact price (#5139, PR #5147); hold value with export below import (#5140, PR #5143); the storage double energy tax correction lives only in the contract comparison (#5141, PR #5145); a guard that every test name in the new-year tables exists (#5152, PR #5156).

## [1.0.0-beta.118]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.118.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.118.md). Publish as a full release (Latest) with `prerelease` set to false. Entries cite the issue number; where the merging PR differs and is named, it is written as PR.

### Fixed

- Six-figure scopes read the regimes their period covers (#5005).
- EV sensors: show 'not connected' instead of 'unknown' and name a separate 'charger delivers no data' reason (#4997).
- Net-return restore across a month boundary keeps the unsealed last day (accumulator and period totals) (#5003).
- Six-figure periods follow the local date, not the newest sealed day (#5002).
- Month record status follows the calendar; year record shows days with value and total days (#5004).
- Correct the misleading 'adaptive_correction: none' text in the PV evidence diagnostics (text only) (#4976).
- Option `export_running_quarter_row` (on by default, director decision; off restores the beta.117 behaviour): a planned export row for the running quarter is published and executed, or skipped with an explicit reason (#4940). [P0 fix]
- Expected-empty sensors: payback shows an explicit 'insufficient history' status and diagnostics separates expected-empty from real faults (#4959).
- practice_evidence: book planned_discharge_executed only when measured discharge is at least 50 % of the planned kWh, else a partial event with the ratio (#4955).
- Battery flow register: repair the confirmed cause so grid charging matches the inverter counter within 3 % or each gap has a reason (#4948). [shadow]
- Export valuation: never value a post-netting quarter without a known feed-in price at the import price (#4923).
- Repair a None ev_kwh in a finance day row from the hourly statistics of the EV power entity (#5035).
- Persist the open EV session build-up across a restart so a session keeps its first quarters (#5036).
- Finance 7-day performance window compares only efficiency source and wear basis and names the differing field (#5027).
- Dashboard: reserve lines show the inverter read-back (#5062); investment and payback cards show formatted euro, percent and year values and Dutch payback reasons (#5045, #5046); comparison card with euro formatting, compact columns and Dutch reasons (#5044); six-figures card is a compact table with euro amounts as '€ 14,80' (#5043, #5042); the 'Veilige terugvalstand' card shows a status line instead of an empty body (#5047); Dutch display values for recovery mode, reserve level and level source (#5048). Display only.
- Import and export price sensors display 3 decimals instead of six, display precision only (#5041).

### Tests and docs

- Reconciliation test over the 2026/2027 boundary: sensor == stored period record == day report, per day, month and year (#5007).
- Year-boundary integration test: finance history across 31-12 to 1-1 with a restart (#5006).
- Test: every consumption stream sits in the joint plan exactly once (base, EV, airco, boiler, deferrable), including the weather load path (#4998).
- Docs: docs/ems-ng/BENCHMARK.md and a doc test for the fixed benchmark, private input handling and manifest versioning (#4981).
- Regression test: net_export command follows the running quarter's plan row on a 23 h campaign window (29-12 evening shape) (#4988).
- Regression test: planned export row of the running quarter must not be zeroed by direction_gate (29-12 18:15-19:15 shape) (#4970).
- Regression test: replayed export plan for the running quarter must publish an executable export row (29-12 16:15-17:15 UTC shape) (#4938).
- Docs: name one authoritative savings figure per period and document the savings totals (#4911).
- NEW_YEAR_2027_CHECKLIST: map every sub-point and H/I to existing test names (#4928).
- e2e_year_boundary: one continuous scenario with restarts at 23:55 and 00:05 and a closing check of day row, net_return, finance rows and netting room (#4924).
- Test that the tariff regime comes from one source in the LP input and in the day settlement, plus a scan for stray year comparisons (#4925).
- Test and document that sensor forecast reliability follows the learned-day window and differs from diagnostics confidence (#4910).

### Added

- Option `weather_load_add_back_flex` (default off): the weather load path adds back unmodelled flex roles; built only when the P-2488 test proves a missing load (#5000). [off by default]
- Option `hold_value_cumulative` (default off): cap the deliverable energy of a hold run cumulatively; old and corrected value side by side (#5024). [off by default]
- Option `export_campaign_min_kwh` (default 0.0 = off): publish an export campaign only for a run of export quarters contiguous in time whose battery AC energy reaches the minimum; export rows separated by a self-consume quarter are separate runs (#5171). New key in the `advanced` options form: its default 0.0 is frozen on the installation when that form is submitted. [off by default]
- Option `dispatch_readback_settle` (default off): optional short wait before the stage-two dispatch read-back (#5078, merged as PR #5081). [off by default]
- New airco expected-consumption sensors (rest of today, tomorrow), independent of airco planning and steering (#5001).
- EV expected kWh today/tomorrow publish a history forecast without a car, with a source kind (plan, user set or history) shown on the dashboard (#4999). [shadow]
- Finance cell source model: value, source, kind and reason code per cell (#5017); reason why export_revenue_eur stays empty in finance day rows (#5018); marked provisional today value from the running day (#5019); six-figure attributes publish a closed reason code (#5040). Record and display only.
- Cap the displayed hold benefit at the energy that can actually be held (#5020); show a held reserve on the running quarter's decision attributes without changing action or reason (#5021); label a hold quarter whose charge is still running out as charge_tail_running (#5049); dashboard shows the executed action with the plan as second line (#5060). Display only.
- Diagnostics: `rounded_write_floor_percent` on the Usable Battery Energy sensor (#5029); per-decision and per-day comparison of the old and new hold-gate rule (#5026); `reserve_not_binding` when a planned hold does not bind the battery (#5061); `kwh_per_day` and unit in the device demand diagnostics with a corrected boiler power advice text (#5037); which publication the plan_rows belong to in the plan publication log (#5076, PR #5080); first planned action and number of solves per quarter in the quarter history (#5077, PR #5082). [shadow]
- Post-stop peak record: stop_kind, stop-time powers, seconds to peak and cleanup, battery_covers_load (measurement only) (#5054). [shadow]
- Hold evidence records measured discharge in hold-planned quarters where a command was written (#5066, PR #5079); hold settlement adds missed_hold_kwh and missed_hold_eur_indicative, schema 4 (#5067, PR #5083). [shadow]
- Option `financial_hold_between_charges` (on by default): a battery hold of at least two quarters between two charges writes the held SoC to the backup reserve instead of keeping the remembered level; budget, last-slot and value gates are unchanged, off restores the old behaviour, and diagnostics show both floors side by side (#5058). [P0 fix]
- `flex_bias_shadow.live_vs_shadow`: read-only 7-day summary of live versus shadow load forecast (bias, WAPE, MAE-style bias) with a collecting state (#4960).
- `flex_bias_shadow.attribution`: daily and pooled split of the base load forecast error over immature-bucket and mature quarters, also per day type (#4961).
- net_export campaign power diagnostics: show the basis and the running plan row next to the rolling figure (#4989).
- Shadow-only cloudiness factor for the PV forecast: diagnostics comparison against the live series, no activation (#4983).
- Shadow-only diagnostics: PV forecast per Solcast site and a per-site day-part view beside the live series (#4982).
- Fixed benchmark: `run` subcommand that runs a release tag or commit through the archived harness and appends a result row (#4980).
- Fixed benchmark: scripts/benchmark_fixed.py hash check, manifest hash and result-row append (with unit tests) (#4979).
- Fixed benchmark: versioned manifest benchmarks/fixed-2026/manifest.json with per-version tariff hashes, input hashes and 113/117 baselines (#4978).
- Read-only offline report of PV forecast error per day and per quarter, including the euro effect (shadow, no live behaviour) (#4977).
- Shadow euro valuation per quarter: weight the forecast error by the quarter price instead of the daily mean price (#4963).
- Diagnostics: flag a plan_rows / quarter_decision mismatch for the running quarter (export planned, self_consume decided) (#4971).
- Shadow variant: robust ratio factor that leaves out outlier days (candidate EV/boiler days) (#4962).
- Battery flow register: sample the quarter-boundary SoC more reliably so loss is recorded or a per-quarter reason is given (#4950). [shadow]
- Diagnostics: log the published export row (not_executable, hold_reason) next to commanded_battery_kw for the running quarter (#4939). [shadow]
- Diagnostics: per-reason counts for unrecorded quarters and an energy-weighted coverage figure in battery_flow_register (#4949). [shadow]
- Boiler shadow export: per-day on-moments, merged windows, kWh and price in diagnostics (#4908).
- Battery flow register: find why grid-charge quarters go missing (failing test first) and record a reason for every skipped quarter (#4947). [shadow]
- Option `boiler_release_on_gate_close` (default off): restore the base boiler setpoint once when permit_boiler closes (#4907). [off by default]
- Diagnostics: per sealed day in the payback window, export the complete flag, incomplete minutes and the reason (#4937).
- Diagnostics: rebuild a closed day's cash_saving_eur from quarter history via the stored zero-line bridge, EV kWh shown separately (#4912).
- Boiler shadow rows: add ev_charging, battery_grid_charging, grid_peak_kw and over_connection_limit (#4906). [shadow]
- Record a reason for every planned export quarter that never opened as net_export (shadow) (#4916).
- Boiler second writer: test the yield window against an external automation and record yield windows (#4905).
- Boiler setpoint write: expose read-back capability in diagnostics and document the one-shot hardware confirmation (#4904).
- Boiler shadow: count comfort minutes below t_min from the measured water temperature (#4903).
- Regime replay: explicit --force-regime post_netting_2027 switch for runs on real data outside CI, with documented command and assumptions (#4926).
- Boiler legionella: record whether the last cycle was planned by the EMS (fill legionella_under_ems attribution) (#4902).
- Record partial and zero delivery of every published net-export quarter, with planned and measured kWh and all refusal reasons (shadow) (#4915).
- Boiler diagnostics: persist and export the planned-vs-measured breakdown per settled day (#4900).
- Boiler legionella: fix the stale const comment and pin that the EMS never blocks the device's own cycle (#4901).
- Explain month figure gap from day sets (#4909).
- Wire the hold peak tracker into the coordinator and diagnostics, with en+nl docs (#4886).

## [1.0.0-beta.117]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.117.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.117.md). Publish as a full release (Latest) with `prerelease` set to false. 1.0.0-beta.116 was never published: its content (next section) is first published in this release.

### Fixed

- Option `deadman_review_after_stop_guard` is on by default (#4862), carried over from the unpublished beta.116. [P0 fix]
- Payback battery falls back to closed finance day rows when the net-return ledger has no sealed days (#4891). [shadow]
- Test race: the diagnostics test awaits the options reload before the explicit unload (#4894).

### Added

- Insight records, record only: P1 import/export deltas on closed day rows (#4883), SoC-to-reserve margin on peak records, pure 2 kW hold peak tracker with per-peak fields and hour/day aggregation (#4887), P1 integral on no_plan history rows (#4879), open month/year and days with data in finance (#4878), net return sensors for this week and this year (#4882). [shadow]
- Diagnostics: plan_publications export with stable fields (#4868), staged dispatch readback mismatches (#4867), plan rows and publications recorded in the coordinator refresh (#4863), shadow variant daily summary and reliability evidence (#4869), P1 export delta and EMS-vs-P1 export difference in the import energy check (#4881), quarter-history export compared with the day row export (#4880).
- Shadow variants: 48-hour planning horizon cap (#4866), seasonal grid-charge margin (#4865). [shadow]
- Execution: the open quarter's schedule row follows the current LP view while no power is written, behind a default-off option (#4877). [off by default]

### Changed

- Tests: the real-clock quarter tick, watchdog and safety sample are dropped by default in real-clock tests (#4892).

## [1.0.0-beta.116]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.116.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.116.md). Publish as a full release (Latest) with `prerelease` set to false.

### Fixed

- Option `deadman_review_after_stop_guard` is now on by default (#4862): a correct campaign stop is no longer read as a failed short dead-man, so the 5/10 minute fallback no longer refuses every battery start for an hour. An absent key resolves to on, an explicit stored `false` keeps the old behaviour. [P0 fix]

### Added

- Measured battery DC round-trip loss per quarter, per day and in the diagnostics register, record only (#4860). [shadow]
- Shadow planner variants behind a default-off option (#4849, #4854). [shadow]
- Bounded plan publication log module for the insight diagnostics, record only (#4840). [shadow]
- Tests: net-return failure and export rows after a grid-charge takeover (#4841, #4851), write budget regression tests (#4861). Hold explanation wording (#4855).

## [1.0.0-beta.115]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.115.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.115.md). Publish as a full release (Latest) with `prerelease` set to false. 1.0.0-beta.114 was never published: its content (next section) is first published in this release.

### Changed

- Options on by default: `quarter_handover_continues` (#4800, from #4788), `serialize_control_writes` (#4780, from #4798 and #4802) and `execution_single_authority` (#4829, D-0513). An absent key resolves to on, an explicit stored `false` stays off. [P0 fix]
- Option `deadman_review_after_stop_guard` (default off) with options flow, translations and keymap (#4813). Late dispatch start at a quarter boundary fixed behind a default-off option (#4810). The `quarter_history` label agrees with the planned number for a modelled hold, behind a default-off option (#4826).
- `next_action` and `economic_action` never show charge at the charge ceiling or when PV cannot cover the load, `held_at_reserve` is consistent (#4790); `economic_action` no longer shows idle for an LP export row with discharge (#4811); the flex-route load bias is shown as not applied by design (#4830).
- Executed-charge figures in diagnostics are unambiguous and match the inverter counters (#4812); the base-load error trend uses mature learner quarters only (#4827); `payback_total` is created only with two measured-return devices (#4792).
- Hold settlement: the settled volume is capped at what was physically dischargeable and the value is labelled a valuation (#4783, #4785, #4793).

### Fixed

- Single plan authority: a carried export run with no open row and no active dispatch now yields to the newest publication whose charge row starts within the lead time, so a planned night charge is no longer refused as lp_other_intent (#4833, option off keeps beta.113 behaviour) [P0 fix]

### Added

- Per-quarter battery flow allocation record with evidence, day totals and diagnostics, record only (#4819, #4832). `start_refused` record, refused-start steering text and row-size figure docs (#4831). Hold execution diagnostics and a backup reserve write guard test (#4789). Documented source of the "Already running" log lines (#4801). [shadow]
- Tests: restart-cycle scenario with charge ahead (#4791), `no_realised_source` pinned for boiler and heat pump (#4787), replay tests for the commanded export rows and sale (#4825, #4829). Base merge without release (#4786).

## [1.0.0-beta.114]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.114.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.114.md). Publish as a full release (Latest) with `prerelease` set to false.

### Added

- Option `dwell_run_shift` (off by default) keeps the LP charge energy when dwell smoothing drops a charge run after a hold gap: option, translations and coordinator config (#4601, #4581), display callers of `plan_to_quarter_rows` (#4602, #4576), executed rows, runner readers and diagnostics blocks plus a repo-wide caller guard (#4603, #4577). With the default the executed rows and inverter writes are unchanged. [off by default]
- Option `execution_single_authority` (off by default): option plumbing (#4580) and `splice_plan` wired into the affirm path with the 18:30 CET regression test (#4582). With the option off nothing runs. [off by default]
- Option `plan_quarter_start_soc_anchor` (off by default): the quarter-start SoC reaches the bridge snapshot (#4583) and row 0 of the planner starts from it so the elapsed part of the quarter is not discharged twice (#4585). [off by default]
- Option `plan_charge_keep_min_price_advantage` (off by default): the planner keeps an already-charging quarter for a tiny price advantage (#4676). [off by default]
- Option `execution_stop_on_live_hold` (off by default) with a live-hold conflict diagnostic (#4671); with it on, a running own charge row is stopped and not re-armed when the live decision is hold (#4673). [off by default]
- Option `execution_stop_wait_dispatch_inactive` (on by default, correction, coordinator decision D-0497): plumbing (#4686) and a two-phase own stop that defers the dispatch cleanup until Dispatch Start reads 0, with a bounded wait (#4687), plus a stop-reason matrix test (#4690). Only the order of the cleanup writes at a stop changes; no planning changes and a cutoff below the actual SoC is never written while a dispatch is active. An explicit owner value stays. [P0 fix]
- Stop charge to hold: the dispatch hold is armed immediately as part of the stop sequence (option, default off) with a self-consumption gap shadow (#4697). [off by default]
- Shadow diagnostic `execution.post_stop_peak`: battery and grid peaks in the 30 s after an own stop (option `execution_post_stop_peak_shadow`, on by default as a measurement, D-0497) (#4685). [shadow]
- Shadow diagnostic for planner flaps: a charging quarter that moves to another quarter for a tiny price advantage is recorded (#4674). [shadow]
- Shadow diagnostics: terminal-value building blocks and the full plan objective breakdown (#4694), estimated lost value (EUR) per unprotected hold in `write_feasibility` with a per-day total (#4696), grid export, time above the AC limit and write kind of the discharge transient after a reserve write (#4599, #4598). [shadow]
- Quarter history: `grid_net_kwh` comes from the P1 quarter integral and the sample mean is kept as its own field (#4691); the dispatch clamp reason and the export and row targets are kept as diagnostics (#4568). Evidence only. [shadow]
- Diagnostics: the `wear_cost.wear_derivation_chain` block (display only) (#4561), dispatch duration written versus read back with the tolerance verdict (#4572) and a battery, PV, house and net grid naming in the controller diagnostics and simulation output (#4592). [shadow]
- EV: the write read-back verdict is persisted with a read-only read test in shadow (#4564) and an opt-in safe shadow-to-live switch-over order with a charger fallback when the EMS drops out (#4595). [off by default]
- Config: `inverter_ac_max_kw` (AC limit in kW, bounded and defaulting to the supported maximum) and a display-only `inverter_model` (#4570). The effective planner AC limit is `min(helper, option)`, never None (#4578). [P0 fix]
- Per-phase grid import guard from optional P1 phase power sensors; with them unset the guard does nothing (#4565). [P0 fix]
- Finance and payback (sensors and storage only): day row v3 with benefit, regime and source fields and a v2 to v3 migration (#4648), regime and tax year stored on closed days (#4629), the day's own last price values stored energy (#4631), the no-solar-no-battery reference cost (#4647, #4656) with one curtailment rule for negative sell prices (#4655) and a like-for-like total when a sell price is missing (#4660), finance day rows kept permanently (#4635), persistent month and year records (#4653), the six separated figures per day, month and year (#4657, #4661, #4662), month and year totals that mark skipped days (#4664) and the daily price revaluation in the day aggregates (#4663). Display and storage only. [P0 fix]
- Payback sensors: a per-device ROI function with separate realised and forecast blocks (#4634), realised ROI attributes (#4638), forecast attributes (#4649), documentation (#4651), a realised-benefit seam for non-battery devices (#4644), a solar panel source (#4670) and reason `no_realised_source` for devices without a source, kept out of `payback_total` (#4675). Display only. [P0 fix]
- Past days reconstructed from HA long-term statistics as read-only labelled rows (#4659), an offline meter reconciliation script (#4658) and a reconciliation test harness (#4654). Tooling and read-only. [P0 fix]
- Decision card and plan view text: best rejected alternative (#4579), per-quarter alternative and benefit (#4566, #4589), an explicit "not calculated" reason (#4571), full text never cut mid-sentence (#4591, #4600) and one amount and one alternative for a hold (#4597). Display only. [P0 fix]
- Labels for battery power, PV, house load and net grid in the plan view, sensor attributes and dashboard (#4584). Display only. [P0 fix]
- Docs and tooling: grid import limit and guard (en and nl) (#4590), dashboard export options and a decision-card regression test (#4567), simulation README scope line (#4594), a repository privacy guard test (#4650), a pin that the PV and battery investment options stay display-only (#4630) and resolved issue links (#4554, #4570, #4565). [P0 fix]
- Planned cost repair: with `regret_gap_tolerant_issued` on (off by default, report only), startup redoes the day close of the last 7 sealed days whose `planned_net_cost_eur` reason is `no_input`, `no_issued_plan` or `issued_coverage_below_min`, sequentially in a background task; the first reason is kept in `reasons.planned_net_cost_eur_previous`. `planned_cost_by_day` entries add `missing_input` and `previous_reason`. The live plan is unchanged. (#4740) [shadow]
- Day regret: option `regret_gap_tolerant_issued` (off by default, report only) replays a stored issued plan with missing quarters held at 0 kWh when at least `regret_issued_min_coverage` (default 0.8, range 0.5-1.0) of the quarters are stored, so `planned_net_cost_eur` and the split are filled; below the minimum the reason is `issued_coverage_below_min`. Diagnostics `planned_cost_by_day` adds `issued_filled_quarters` and `issued_coverage`. The live plan is unchanged. (#4737) [off by default]
- Bias evidence: a day whose regret split is `unavailable` now reports reason `regret_unavailable`; `flex_bias_shadow.promotion` adds `price_based_saving_eur` and `days_without_regret`. Shadow only; eligibility and `applied` are unchanged. (#4733) [shadow]
- Flex load-bias shadow: `flex_bias_shadow.promotion.indicative_eur` adds a price-weighted euro estimate per closed day (`saving_eur_price_based`, `mean_price_eur_per_kwh`, `total_saving_eur_price_based`) that does not need the regret split. Shadow only; `applied` stays false and no LP input changes. (#4728) [shadow]
- Regret ladder: missing issued-plan quarters are tolerated behind a coverage threshold, pure logic, strict by default (#4730). Report only. [off by default]
- Option `execution_safe_start_order` (off by default): option plumbing (#4750) and the safe write order for own dispatch rows, setpoint first and enable last, never a transient full-power command on a mode switch (#4753). With the option off the write order is unchanged. [off by default]
- Execution: `execution.post_stop_peak` gets a post-START peak (kind `start`) and the docs separate executed from absorbed export (#4756). Diagnostics only. [shadow]
- Shadow: `execution.post_stop_peak` records kind `mid` for battery peaks in hold or idle with no own write in the window (#4758, PR #4761), `post_write_peak` of the backup reserve block adds the release direction and the previous level (#4759, PR #4762), and the docs (en, nl) describe kind `mid`, `mid_peak_day` and the direction fields (#4760, PR #4763). Diagnostics only; the executed plan and the inverter writes are unchanged. [shadow]
- Guard test: starting an own charge or discharge row writes power and mode before the dispatch enable, never above the row's power, never a forbidden register (#4749). Tests only. [P0 fix]
- Optional inverter grid import and export counter options (#4731), read-only and info only, empty by default; the planner and the executed battery plan are unchanged. [off by default]
- Battery investment: finance readers show 'not configured' instead of the fixed 11000/1250 default, behind a default-off option; the planner is untouched (#4741). [off by default]
- Dashboard: a per-component investment card for solar panels and the home battery, realised versus forecast (#4751). Display only. [P0 fix]
- Six figures: feed-in revenue and battery loss (conversion, standby, wear) figures with a reconciliation check (#4735). Sensors only, no planner input. [P0 fix]
- Docs (en and nl): finance periods, new figures, per-component card, comparison view and battery option (#4754). Docs only. [P0 fix]
- Six figures: yesterday, last month, last year and since-commissioning scopes (#4726); diagnostics show the two month figures (insight `net_month_eur` and aggregates `net_result`) side by side with their day sets (#4755).
- Meter basis and finance rows: a pure daily meter-basis function from cumulative P1 and inverter grid counters (#4727), the day row takes the meter basis from cumulative counters when the quarter path is empty (#4739), day counter pairs from HA long-term statistics for the four grid counters (#4734), kWh fields of existing finance day rows repaired from long-term statistics, never 0 (#4742), and `planned_net_cost_eur` recomputed for sealed days with `no_issued_plan`. Sensors and stored rows only.
- Diagnostics: the day `import_kwh` is measured against the P1 counter per quarter (#4748). Diagnose first, no behaviour change.
- Dashboard: one finance card with all periods, realised and theoretical separated (#4738), and a month and year comparison view, this versus last with the difference (#4752).
- Reconciliation script: reads the real HA snapshot format and loads only the meter basis without Home Assistant (#4729), and writes a per-day closure table with a documented re-run on a real snapshot (#4736). Tooling only.
- Docs: `load_basis_offset_eur` is not a meter difference; the counter-based meter basis is described (#4743). Docs only.

### Changed

- Docs (en and nl) and the option help text for `grid_connection_a_per_phase` state that it sets the effective import limit of the executed plan and the battery charge guard (#4431). Docs only. [P0 fix]
- Dispatch: the export setpoint follows the LP optimum per quarter and the AC-limited energy balance; the grid target no longer caps battery power (#4573). Live behaviour fix. [P0 fix]
- LP targets stop the executable window at the first gap (`lp_export_target`, `lp_target_classified`) (#4569). Live behaviour fix. [P0 fix]
- Payback and the 30/90-day trailing mean use only sealed days of the current regime (#4632), return levels publish `last_7_days` per regime (#4633), an unpriced quarter makes the net return incomplete (#4636) and the ISO week 2026-W53 is split per tariff regime (#4637). Sensors only. [P0 fix]
- Execution guard and replay tests: a stop of an own charge row writes only the dispatch stop and cleanup steps (#4684), and a replay of an observed stop transient (#4695). Tests only. [P0 fix]
- Tariff registry: the 28-12-2026 catalogue check findings are applied, data and metadata only (#4700), and the primary sources for the 2027 energy tax and the Frank 2027 evidence note are recorded without value changes (#4701). Registry data only. [P0 fix]
- Integration step for this release: version bump, changelog, notes file and health report (#4702). Release bookkeeping only. [P0 fix]
- Proof tests: replan with the same start delivers export and charge quarters per the energy balance (#4596), year-boundary proofs H4, H5, H7 (#4554) and H6, H8 (#4550), a closed 2026 day keeps its figures (#4652), and executed planned export quarters are counted in `practice_evidence` (#4560). Tests and evidence only. [P0 fix]

## [1.0.0-beta.113]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.113.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.113.md). Publish as a full release (Latest) with `prerelease` set to false.

### Added

- Weather load model promotion: new pure, read-only `ems/forecast/load_promotion.py` with `promotion_status` and `promotion_thresholds` (at least 14 recorded days, MAE gain of at least 5 % with at least 10 days better, bias within 10 % and at most 2 points worse than the champion, 2 grace days). It reports MAE and bias on the same basis plus a `reason` (#4356). The challenger gate state keeps a same-basis `recent` record window (28 days, `champion_mae_kwh`, `challenger_mae_kwh`, `champion_bias_pct`, `challenger_bias_pct`, `n`) (#4354).
- Diagnostics: the `ems_load_gate` block shows the weather load `promotion` status and the `active_source` of the load (#4358).
- Flex shadow row: a fast 2-day ratio estimator (`ratio2_factor`, `ratio2_shadow_kwh`; shadow only) (#4339), an absence or holiday-like low load flag from the measured base load (`absence_flag`, `absence_days`, `absence_ratio`) (#4341) and an intraday re-anchoring shadow with a cumulative pooled ratio and a wider cap (`intraday_replay_factors`, `intraday_*_corrected_pct`) (#4342). `promotion_status` takes a prefix and reports `promotion_fast` and `promotion_intraday`, and `flagged_days` counts flagged days, all with the existing N2 criteria (#4343).
- Plan-input archive v2 (`PLAN_INPUT_SCHEMA_VERSION = 2`): each record carries the estimated flag, the published market price and the outdoor temperature per quarter, with `start`, `columns`, `temperature_reason` and `temperature_source` (#4364).
- Forecast archive retention: the evidence store keeps the plan-input records of a day within `PLAN_INPUTS_MAX_BYTES_PER_DAY` (oldest dropped first, newest kept; a record that alone is too large is refused and counted in `plan_inputs_refused`). New `forecast_archive` diagnostics block with retention, record, byte and schema counts and the price and temperature coverage (#4365).
- Utilisation versus perfect foresight: new `ems/insight/utilisation.py` (`day_utilisation`, `rolling_utilisation`), a `utilisation` block with 7-day and 30-day sum/sum ratios per regime in diagnostics, and the matching decision-row fields in `decision_row.py` and `ems_runtime/missed.py`. Diagnostics only (#4367). Documented in `docs/ems-ng/UTILISATION_FIELDS.md`.
- Quarter history rows carry `export_price_eur_kwh`, `market_price_eur_kwh`, `grid_net_kwh`, `price_estimated` and `price_estimated_reason` (`evidence_sections.py`, `plan_inputs.estimated_for`, runner `_history_prices`). Evidence only (#4366).
- Daily report: new `ems/insight/negative_prices.py` (`day_negative_prices`, `rolling_negative_prices`) with the negative-price import and export quarters, what the EMS did in them and the euros, in diagnostics (`negative_prices`, 7 and 30 days) and decision-row fields. Documented in `docs/ems-ng/NEGATIVE_PRICE_FIELDS.md` (#4368).
- Simulation harness `tools/simulation/` (input bundle format and loader, `assumptions.json`, privacy guard with an input sha256, synthetic fixture) (#4360) and an hourly re-plan loop that runs the production LP over a 48 h horizon and writes `results.json` (`tools/strategy_sim.py` factored with `build_specs`) (#4361). Scenarios `beta113_vs_beta112`: the load-forecast shadows replayed on a historical bundle (#4362) and their LP cost impact on the re-plan harness (#4363). Tooling only; nothing here runs in the integration.
- `docs/CONTRIBUTING.md`: every simulation or backtest keeps its scripts and assumptions (#4359).
- Shadow measurement of the write-budget constrained LP: while `write_budget_constraint` is off (the default) the constrained LP is solved beside the live plan and its result is shown in a new `lp_shadow` diagnostics block. Shadow only; it never steers the plan or a write (#4398).
- Diagnostics: `load_components.load_source` names the load series (`weather`, `learned` or `legacy`) the last plan was built on, with `fallback_reason` and `promotion_gate_switched` (line-115 port: #4389/#4390, #4412/#4409).
- `battery_planned_power` shows `admitted_power_kw`, the average power of the admitted plan row for the same quarter, beside the LP power (line-115 port: #4393, #4397, PRs #4394, #4399; port #4409).
- Dashboard plan view: the action now is separated from the next planned action, which shows its start time (#4406, PR #4408).

### Changed

- The weather load model drives the plan only after its promotion criterion is met on the same-basis gate records (`_promotion_met` in `ems_runner.py`, new runner reason `shadow_not_promoted`). Until then it is composed and scored in shadow and the learned load is used. The latched `switched` flag is informational and never steers. `weather_load_enabled` is an owner permission: explicitly off keeps the model in shadow forever; on (default) means allowed once proven. Option labels in `en.json` and `nl.json` updated (#4357).
- Load forecast monitoring: the issued champion is stored on the base-load basis (flex role means subtracted, floored at 0), the intraday correction keeps scaling on the legacy basis so the LP series is unchanged, and the window bias is pooled (sum predicted minus sum measured, over sum measured) instead of a mean of day biases (#4348).
- Plan load: the day +2 and +3 load follows the Dutch public-holiday profile (`is_holiday` passed to `extend_load_days`) (#4340). While load buckets are immature, the means of modelled flexible roles are removed from the add-back so the boiler is no longer counted twice (`_profiled_means`, `_modelled_means`, `modelled_means` in the add-back skip) (#4347).
- `next_planned_action.planned_kwh` shows the planned LP energy of the action's own quarters, never the room to 100 %; with none it is null with `planned_kwh_reason` `no_planned_energy_in_window` (#4333).
- When `quarter_decision` has reason `below_reserve`, the decision view also names the rounded write floor (`floor_pct`, `floor_basis` `rounded_write_floor`). Display only (#4332).
- EV sensors state `applicable: false` and `not_applicable_reason` `ev_not_connected` while no EV is connected (#4334).
- Export price sensor: `plan_export_basis` follows the strategy regime of the shown quarter (#4405, PR #4407).
- `usable_energy` is counted above the rounded write floor, with `usable_above_resolved_floor_kwh` for the figure above the resolved floor (line-115 port, #4409).
- Write feasibility: a hold that the active backup-reserve raise already covers counts no write in the replay (#4395, PR #4415).
- LP charge ceiling: the learned table stays active when a higher SoC band has a higher limit; the bands are normalised (#4396, PR #4413).

### Fixed

- `readback_age_s` and the differs-since age on the next_action sensor are clamped at 0 and never negative (`backup_reserve.py`) (#4331).
- Plan ownership repair (#4400 and follow-ups #4401, #4402, #4404; PRs #4401, #4402, #4404): the newest publication governs at quarter boundaries, a governing row persists across restart, a decision hold stops a running dispatch, every early stop and off-to-on start is recorded, a landed reset clears the applied setpoint, and stale admitted rows that a newer publication drops are superseded.
- A newer completed `net_export` publication supersedes a frozen `grid_charge` schedule so the export row starts in the same quarter (#4410, PR #4414). A code fix was needed: the admission rule was changed, with regression tests.

### Tests

- Plan horizon default pinned: a runner snapshot without the option yields 192 steps and extended stays off (`tests/test_ems_runner_horizon_default.py`) (#4355).
- Forecast learning data survive save, restore and upgrade with the new shadow fields (`tests/test_flex_bias_shadow.py`) (#4344).
- The simulation scenarios use synthetic and historical bundles; their results are simulation evidence, not observed field behaviour.


## [1.0.0-beta.112]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.112.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.112.md). Publish as a full release (Latest) with `prerelease` set to false.

### Added

- Diagnostics: a read-only `dwell_smoothing` block compares the LP charge total with the published one, counts the `battery_dwell_smoothed` rows with the kWh they lost, and gives the SoC peak of both plans. Numbers only; no plan behaviour changes (#4317).
- Savings reconciliation: each `rows` entry of the `savings_reconciliation` block now also carries the stored term figures of both days (stored-value rate, SoC start and end, `soc_adjust_eur`, `stored_value_eur`, `load_basis_offset_eur`, `day_path_gap_eur`; `None` when missing) and the plain differences `stored_value_rate_diff_eur_kwh` and `soc_end_diff_kwh`. Nothing is recomputed and no cause is claimed; diagnostics only (#4322).
- Diagnostics: each dispatch-start probe sample publishes `deltas_to_now_s`, the offset of every candidate to the sample's own HA time, next to `deltas_to_claim_written_s`. Read-only; no decision reads it (#4323).

### Changed

- Plan translation: when dwell smoothing removes a charge quarter and exactly one plain hold quarter sits before it, `plan_to_quarter_rows` moves that energy into the hold quarter (price-neutral). `battery_transition_issues` is re-run and the smoothed rows are kept if the fill adds an issue. `lp_series_rows` shows the filled row with reason `battery_dwell_gap_filled`. Production change only in `translate.py` and `ems_plan_view.py`; no write path, floor or reserve change. (#4318; PR #4328)

### Fixed

- `ems_shadow.shadow_evidence.last_verdict` reads `skipped_gate_open` instead of a stale `not_recognised` when recognition holds and the shadow solve is skipped because the extended dispatch gate is open. Diagnostics only; `refreshes` and the gate are unchanged (#4314).
- A quarter that had samples but no plan now leaves a `quarter_history` row with `measured_reason` `no_plan`, the measured battery power and the noted `steering` and `battery_held`, instead of a later generic `no_trace` row. Quarters without samples keep `no_trace`. Evidence only; no inverter write, plan or LP change (#4315).

### Tests

- Added a synthetic year-change clock sweep regression test (2026-12-31T22:00Z to 2027-01-01T01:00Z) in `tests/ems/financial_validation/test_year_change_clock_sweep.py`. The clocks and plan windows are synthetic; nothing here is observed in the field (#4313).


## [1.0.0-beta.111]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.111.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.111.md). Publish as a full release (Latest) with `prerelease` set to false.

### Changed

- `return_levels` relabels the `realised_saving` basis from `realised_cash` to `realised_incl_stored_value` (#4301).
- Hold settlement measures `hold_kwh` above the active reserve (capped at the ceiling), not above the 10 % physical floor; without a reserve the physical floor is still used. Measurement only, no reserve or cutoff changes (#4307).

### Added

- Diagnostics block `savings_reconciliation`: per-date ledger saving next to the evaluation saving, from stored figures only (#4302).

### Fixed

- Restart: a config-entry migration that changes the options no longer makes the first start cold. The migration leaves a one-shot in-memory token, so the first restart arm honours an otherwise valid marker (age and profile checks and the four gate guards stay). `restart_gate` now shows `marker_present` and `marker_invalid_reason`, and an INFO log names the reason (#4304).
- `next_action` no longer shows `native` during restart recovery (`lp_gate_pending`, `lp_recovering`, `recovery_timeout`) when the reserve read-back is missing or stale: it shows the last known intent (else the LP row action, else `native`) with new attributes `recovery`, `recovery_reason` and `readback_age_s`. Display only; no write path changes (#4305).

## [1.0.0-beta.110]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.110.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.110.md). Publish as a full release (Latest) with `prerelease` set to false.

### Added

- Insight: per-quarter over-limit battery sample evidence (#4252).
- EV: a read-only shadow-exit readiness checklist in diagnostics (#4276).
- EV connection: one verdict from Easee and Audi with its source, plus a diagnostic on prolonged disagreement (#4275).
- `quarter_history` records the per-quarter EV charger power next to `measured_battery_kwh` (#4283).
- EV session: session kWh and session cost (counter, quarter price, coverage) are persisted across restarts (#4277).
- EV shadow: the full per-quarter shadow plan is stored at session start next to the `ev_q` rows (#4297).
- Practice evidence counts a plan-execution hold in the first quarters after a restart (with its reason) as `hold_kept_after_restart` (#4285).
- Expected house load today lists the measured EV in its includes and exposes `measured_ev_so_far_kwh` (#4292).
- Diagnostics: the effective boiler power and its source are reported in the boiler power diagnostics (#4293).
- Diagnostics for the EV charge-limit replan trigger (#4287) and for the home-battery counter remap (#4291).

### Changed

- EV plan: the readable car charge limit is the only target; the EMS cap is removed from planning (#4278).
- The `ev_charge_limit` option and the EV target number (`ev_doelladingsniveau`) as a limit setting are removed (#4286).
- Config migration 2.15 to 2.16: existing entries end with no EV cap (`ev_charge_limit` is dropped) (#4288).
- EV: every change of the car charge limit triggers a replan through a state listener (#4287).
- Hold settlement: the result is labelled as a price comparison and the measured leak loss is shown separately in kWh and EUR (#4271).
- Boiler: the surplus-export settlement uses the effective boiler power, not the raw option (#4272).
- Expected boiler: quarters with a modelled (unpublished) price are left out of the boiler expectation and plan rows, and this is stated (#4289).

### Fixed

- Hold leak: over-limit battery samples are excluded from the `hold_leak` evidence only, never from the control path (#4253).
- Sealed finance rows: `efficiency_source` is resolved reliably and a labelled source is backfilled for already sealed days (#4284).
- Migration: an `ev_energy_added_entity` that is a home-battery counter is detected and remapped (#4291).
- Runtime guard: a home-battery counter is never read as EV session energy (#4294).
- A fault while building the airco, boiler or EV input for the battery plan is isolated (#4295).
- Stepwise planner fallback without airco and without EV before giving up on the battery plan (#4290).
- The 'Nu laden' stop check uses the session-energy estimate and the car limit, not only the lagging car SoC (#4296).

### Tests

- Regression test: shadow boiler data stays usable across store migration, restart and pruning (#4274).

## [1.0.0-beta.109]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.109.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.109.md). Publish as a full release (Latest) with `prerelease` set to false.

### Added

- Prices: estimated prices are marked explicitly with `prices_estimated` and the first estimated quarter, and `price_source` is correct when there are no prices (#4231, via #4234).
- Flex shadow: a pooled-ratio shadow factor for the base-load part, independent of eligibility (#4237, via #4243).
- Flex shadow: per-quarter WAPE, bias and under-forecast are recorded per closed day (#4238, via #4244).
- Flex shadow: promotion criterion status in diagnostics (`flex_bias_shadow.promotion`) (#4239, via #4245).
- Flex shadow: an indicative euro effect of the corrected base series, from regret attribution (#4240, via #4246).

### Fixed

- Boiler: no LP boiler intents are issued in a modelled-price quarter; the TTL fallback restores the base (#4232, via #4235).
- Health repair issues: after a cold restart, the first health sync now deletes stale `health_*` registry entries whose check is not failing (Home Assistant reloads a non-persistent issue as an inactive stub that only `async_delete_issue` removes) (#4236). (#4236, via #4242).

### Tests

- The no-prices skip is proven: the `last_failure` reason is visible in diagnostics and nothing is written (#4233, via #4241).


## [1.0.0-beta.108]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.108.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.108.md). Publish as a full release (Latest) with `prerelease` set to false.

### Added

- Boiler: the element peak power is also learned from today's quarters, before the day is closed. The stored peak is never lowered, and the minimum-quarters rule still applies. Diagnostics show the counts and a reason code when no peak is learned, and the plan report notes when the legionella fallback drops the cap. The option value is never changed (#4202, via #4224).
- Diagnostics: the boiler shadow settlement block has a per-day `days` list with planned versus measured energy, coverage and a reason (#4204, via #4227).
- Shadow log: an EV row per quarter during a charging session, with planned versus measured kWh (#4209, via #4221).
- Diagnostics: each `data.health.failing[]` item carries `reason` and `params` (#4222, via #4223).

### Fixed

- The boiler plan display models the temperature like the planner: element steps at efficiency 1.0, the learned heat-pump rate, COP otherwise. The shown temperature is clamped at `t_max_c` plus 1.0 K. Display only; the LP is unchanged (#4203, via #4226).
- Shadow joint actual charge uses the running EV charge run, not only the newest closed session (#4208, via #4220).
- Plan-derived insight sensors (plan net cost, solve time) go unknown when a planner round fails, instead of keeping the last plan (#4213, via #4228).

### Documentation

- `docs/ems-ng/FINANCIAL_DEFINITIONS.md` explains why the savings versus self-consumption figure and the 7-day realised saving differ for the same week, pinned by a fixture test (#4214, via #4225).
- `docs/ems-ng/HEALTH_DIAGNOSTICS_FIELDS.md`, `docs/en/diagnostics.md` and `docs/nl/diagnostics.md` describe the new diagnostics fields.

## [1.0.0-beta.107]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.107.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.107.md). Publish as a full release (Latest) with `prerelease` set to false.

### Fixed

- Planner: when the LP is infeasible during a boiler legionella cycle (the boiler legionella-step upper bound made the problem infeasible), the planner retries once without the boiler load and keeps the battery plan instead of losing it (#4196). The plan outcome carries `boiler_dropped` and `boiler_dropped_reason` (`boiler_infeasible`), the `boiler_plan` diagnostics block shows `boiler_dropped`, and a warning is logged.
- EV entity discovery never suggests a home-battery energy counter as the charger energy sensor, and the options flow rejects such a counter as `ev_energy_added_entity` with a new error string in en and nl (#4206, #4207, via #4216).

### Changed

- Execution target tolerance: one shared constant in `const.py` replaces the separate copies (#4189).
- A charge run that execution treats as target met is shown as hold, 0 kW, with reason `below_minimum_delivery` (#4190).

### Tests

- New consistency test: the displayed power agrees with what execution does for the run (#4191).

## [1.0.0-beta.106]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.106.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.106.md). Published as a full release (Latest) with `prerelease` set to false.

### Added

- Option `write_budget_constraint` ("Write budget in plan", advanced options, off by default): after the first solve the holds the daily write budget cannot carry out are forbidden and the plan is solved once more (2 solves at most; the first plan is kept when the second fails or does not improve). With the option off the plan is identical and only one solve runs. The cost with and without the constraint is in `write_feasibility.lp_constraint` of the diagnostics (#4151).
- With `write_budget_constraint` on, the LP discharge limit gets the same 5 % margin as charge (`discharge * (1 - CHARGE_POWER_MARGIN_FRACTION)`, margin only, no discharge band table). With the option off nothing changes (#4152).
- Diagnostics: `normalized_flows_now` carries a `plausible` flag and an `implausible_reason`, computed from the flows and the inverter AC limit; diagnostics only, nothing steers on it (#4160).
- EV: pure helper `soc_estimate` that detects a frozen car SoC and estimates the SoC from the session energy (#4169).
- EV plan sensor: new attribute `soc_unchanged_min`, the minutes since the SoC entity last changed (#4168).
- EV plan sensor: new attributes `soc_source` (`measured` or `estimated_from_session`) and `soc_reason` (#4170).
- EV plan sensor: new attributes `car_limit_pct`, `planned_target_pct`, `target_mismatch` and its reason (`car_limit_above_plan` or `car_limit_below_plan`, tolerance 0.5 point); unknown on either side is no mismatch (#4172).
- EV diagnostics: `soc_energy_entity` names the energy entity (`ev_energy_added_entity`) that feeds the SoC estimate (#4171).
- EV diagnostics: `plan_restore` reports the outcome of the plan restore (`restored`, `empty` or `rejected:` plus a reason code) and a rejected restore is logged with its reason (#4178).

### Changed

- Reserve recovery: the LP and the execution side (`decide_quarter`, `purchase_verdict`) share one shortfall tolerance of 1 % of the battery capacity (`reserve_shortfall_kwh`); a gap inside it is no recovery buy. A larger gap is still recovered in full (#4161).
- LP hard reserve floor: a floor above the start SoC by no more than that tolerance is held at the start SoC, so it forces no charge (#4163).
- EV: when the car SoC is frozen, the session-based SoC estimate is the plan input (#4170).
- EV plan restore: a stored plan is rejected when the planned target moved by more than 0.5 point, and a stored total need is kept so a later move beyond the replan threshold still replans (#4179).
- EV session: the energy-counter snapshot and `running_since` are stored with the session start and restored after a restart when the stored save is at most 900 s old; an invalid or older snapshot starts the counter at 0 as before (#4180).

### Fixed

- Reserve decision log: an entry without an anchor key no longer raises KeyError in the repeat check (#4162).

## [1.0.0-beta.105]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.105.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.105.md). Published as a full release (Latest) with `prerelease` set to false.

### Changed

- EV plan sensors: unknown with reason `not_connected` when no car is connected, and the stale EV plan is dropped (#4139).
- Battery wear today: the DC discharge basis is exposed and the cost per cycle definition is clarified (#4140).
- EV plan: `planned_start` and `expected_end` of the plan view land on quarter boundaries (#4145).
- EV plan: the shadow plan is restored after a Home Assistant restart and stays pinned while the car stays connected and nothing changes; it is dropped when the car is unplugged, the departure, charger limits or efficiency change, or the energy need differs by more than 1.5 kWh (#4147).

### Added

- EV plan store: the shadow EV plan is persisted in its own store (`ev_plan`), backed up and never migrated, with the write site on the safety checklist (#4146).
- Diagnostics: new read-only `planned_vs_feasible` block compares the plan with the learned power ceiling per quarter and passes through the day's skipped-hold counts and last 10 entries (#4149).
- Diagnostics: new shadow-only `write_feasibility` block replays the writer's hold gate (daily budget, reserved slots, spacing, minimum quarters and benefit, last-slot rule) over the planned holds and reports which ones could not be carried out; nothing steers on it and no write changes (#4150).

## [1.0.0-beta.104]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.104.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.104.md). Published as a full release (Latest) with `prerelease` set to false.

### Changed

- Reserve: the hold write gate resolves the benefit from the explanation, then the holding figure, and skips the write when it is unknown (fail-closed) (#4060).
- Reserve: the hold label and the reserve-holds check compare the register read-back with floor(SoC) (#4061).
- Reserve: `next_action` and `next_planned_action` use one shared held-at-reserve decision (#4064).
- Finance: purchase value and stored value follow one valuation rule, shown in diagnostics (#4070).
- Insight: the finance-day efficiency source is sealed from the key the settlement actually emits (#4075).
- Reserve recovery ignores a sub-1-point shortfall that is only the rounding gap above the device stop level (#4122).
- EV: `awaiting_authorization` is shown as its own state, not as fault (#4098); Charge now reports `authorization_required` instead of `takeover_failed` at the deadline (#4103).
- EV: `ev_required_energy_kwh` is an optional fallback, hidden when an EV SoC sensor is linked (#4101).
- EV shadow: the charge is planned while the charger reports `awaiting_authorization` (#4096); the real EV reason is reported beside `no_ev_spec` (#4099); the side plan replans when a new SoC changes the energy need (#4102).
- Economic action sensor no longer announces "Finished" from a stale `stop_reason` of the previous campaign (#4128).
- Price source cross-check fetches the second source once per newly stored day, so `last_plausibility` is not permanently unchecked (#4090).

### Added

- Diagnostics: new `practice_evidence` block with schema, documentation and hold events (#4062), plus planned discharge executed and charge confirmed by SoC change (#4063).
- Savings sensors expose baseline, level, wear and stored-value inclusion (#4066).
- Saving versus no battery and versus plain self-consumption are shown separately per scope, and the zero-line bridge is pinned (#4067).
- Payback time with a seasonal correction as a separate attribute (#4068).
- Diagnostics explain why `planned_net_cost_eur` stays null on sealed day rows (#4069).
- Performance windows report which assumption field or tuple mismatch excludes each day (#4074).
- Load forecast: gap breakdown of champion, legacy total and actual base load, with clamp and maturity counters (#4076).
- Backtest scores the champion as issued against a base-load-native profile on stored days (#4077).
- A base-load-native issued series is recorded in shadow inside the load alignment state, diagnostics only (#4078).
- Double-count check names its rejection reasons and gives a labelled provisional verdict (#4079).
- EV discovery suggests car charge limit, plug, SoC age and energy counter entities (#4097).
- `ev_status` attributes expose the target SoC source and the need source (#4100).
- Shadow quarter log: persistent per-quarter store and pure builder for EV, climate and boiler shadow rows (#4091).
- EV shadow settlement uses the measured session charge also when the joint solve is skipped, and writes EV session rows in the shadow log (#4092).
- Climate shadow settlement: measured airco energy and EUR per room, planned kW from the executed plan when planning is on (#4093).
- Boiler settlement: diagnostics show why a finance day has no `boiler_settlement` and report it in `settlement_7d` (#4088).
- Diagnostics `finance_days` report a missing day in the rows as a gap (#4131).
- Reliability sensor and diagnostics confidence label the basis of both figures (#4129).

### Documentation and tests

- One financial comparison basis documented in `FINANCIAL_DEFINITIONS.md` (#4065).
- A 2027 day-settlement test without netting, with grid and solar stock value and `sum_check` (#4071).
- Day settlement across the 31-12 to 1-1 transition, where netting ends (#4072).
- Supplier switch end-to-end test: the tariff gate follows a changed `supplier_id` across the five registry suppliers (#4089).

## [1.0.0-beta.103]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.103.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.103.md). Published as a full release (Latest) with the `release.yml` default.

### Changed

- Decision reason: at a flat price the decision reason is now `self_consume_flat_price` instead of `discharge_high_price`. Automations that match `discharge_high_price` may now see `self_consume_flat_price` (#4055).
- Load forecast: Dutch public holidays (for example 25-12, 26-12 and 1-1) now use the weekend day type, and diagnostics show the chosen day type and its reason (`day_type_reason`) (#4057).

### Added

- Diagnostics: the peak battery discharge power in the 60 s after a backup-reserve write is recorded in `post_write_peak` and flagged above the discharge ceiling. It is observe-only and writes no register (#4056).

## [1.0.0-beta.102]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.102.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.102.md). Published as a full release (Latest) with the new `release.yml` default.

### Changed

- Climate automation switches (central and per room) moved from the device controls to configuration; they are not removed. Control Mode and the EV controls stay in the controls (#4040).

### Fixed

- Release workflow: full release (Latest) by default, explicit `prerelease` input and a `promote_existing` mode (#4034).
- Backup reserve: a financial charge slot is protected only up to the next local midnight, because the budget resets daily (#4035).

## [1.0.0-beta.101]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.101.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.101.md). All proof is synthetic; nothing in this release is proven on the installation yet. Everything new is shadow or diagnostics only; there is no new automatic control.

### Added

- Climate: per-room inputs computed read-only when airco planning is off (#4015-#4017, #4023); migration 2.14 to 2.15 maps `airco_devices` to a `rooms` option (#4022); stable `climate_rooms` diagnostics block per room (#4024).
- Recognition diagnostics: the AlphaESS recognition checks behind `shadow_evidence` `not_recognised` (#4018, #4025).
- NextEnergy 2027 catalogue: unconfirmed Zonnebonus component (max EUR 75 per contract year), no effect on planning or comparison (#4019, #4021).
- Flex-route load bias shadow: shadow factor (#4001), daily shadow-versus-actual measurement (#4002), evidence gate verdict (#4005); `bias_correction` points at `bias_evidence` (#3997). Measure only.

### Changed

- Finance days compare the hindsight optimum and the realised day at equal end inventory (#4013); the achievable level is explained or filled (#4009).
- Quarter record names the source sensor and last value for an M quarter (#4010); quarter decision shows the effective hold under the backup reserve (#4011).
- Savings figures have one documented definition per level (#4012).
- `next_planned_action` reports price, expected value and net value for a self-consumption discharge (#3996).
- EV plan sensors report `not_connected` as the unknown reason (#3993); `minimum_soc_forecast` stays unknown while the plan holds the reserve floor (#3992).

## [1.0.0-beta.100]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.100.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.100.md). All proof is synthetic; nothing in this release is proven on the installation yet. Install with a full Home Assistant restart. EV, boiler and room control stay in shadow mode unless stated otherwise below: nothing new is sent to the charger, the car, the boiler or an airco. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the managed backup reserve writer.

### Changed behaviour (read first)

- The own price source is always active; the `own_price_source_enabled` option is removed everywhere, and a stored `false` is migrated away. (#3900, #3922)
- The EV charger current limit can be read back from a configurable source; without a readback the live gate stays blocked with a `readback unavailable` diagnosis. (#3896)
- The EV charger-level dynamic limit is written instead of the circuit limit. (#3979)
- The boiler base setpoint is restored when the entry is disabled or removed, and sent as a fallback while the LP is suspended. (#3890, #3910, #3899)
- The price path never falls back to a supplier (Frank) forecast when the own store cannot price a day. (#3882)

### Added

- EV: status sensor with six states and plan attributes (#3952); executor that waits, starts and stops per plan and replans on new prices or deviation (#3981); 24 h plan horizon from plug-in, no car means no plan (#3976); number and time entities for target SoC and departure time (#3919); the car's charge limit is used as target SoC (#3973); defined fallback for a stale or missing SoC (#3917); adopting or leaving an external running session is defined and shown (#3969); the "charge now" switch survives a restart (#3967); read-only check of the Easee service contract and target device in the diagnostics (#3901); the charger limit is cleared on unload, best effort (#3974); a guard against circuit and max-current Easee services (#3980).
- Rooms: room datamodel and reader (#3942), comfort band helper (#3954), idempotent migration of `airco_devices` to rooms (#3955), options flow for rooms (#3957), room control blocks and store (#3961), per-room airco inputs and comfort band in the airco LP load, shadow (#3962), per-room gate in the airco write path (#3968), central climate switch and per-room auto switches (#3971), observe manual airco changes and block the room (#3977).
- Boiler: learned heat-up efficiency per temperature band (#3903), element peak power (#3884), hot-water draw profile per quarter (#3958), legionella extra energy (#3963); the LP prices heat stored above the efficient band (#3873) with the learned factor (#3913); planned kWh per quarter is persisted (#3909); settlement planned against measured per quarter and day in euro (#3918), shown in the day report and diagnostics (#3923); ownership read-back and yield to another writer (#3885); ownership, yield window and last write state in the diagnostics (#3939); shadow plan empty-reason diagnostics (#3898).
- Optimizer and insight: LP cost allocated per load (#3959); no home-battery discharge into the EV in EV quarters, with a `battery to car` field (#3956); surplus-export missed-value module (#3953); shadow surplus routing rule against the joint solve export (#3975); shadow check whether the executed plan's grid import exceeds the connection limit (#3920).
- Grid connection: per-phase connection option and `phase_limit_kw` in the planner problem, shadow first. (#3915)
- Diagnostics: mean forecast load and base-profile evidence in `load_components` (#3895); weather backtest `no_temperature_history` diagnosis and fix (#3960).
- Tariff catalogue 2027: Zonneplan (#3867) and Tibber (#3888) confirmed from public sources.

### Fixed

- Boiler temperature: single false readings are rejected (median of 3, jump limit). (#3892)
- Boiler planning: the legionella element is modelled with efficiency 1.0 (#3978); the measured maximum power is used when lower than the setting (#3921); boiler energy is counted once in the LP load series (#3868).
- EV: the self-reinforcing measured power cap stops after the EMS lowered the limit itself. (#3902)
- Financial hold: valued against direct discharge (#3964), label compares like with like (#3966), and the plan and dashboard no longer show a hold the write gate refuses or that is worth 0 EUR (#3965).
- LP load series no longer adds back flex roles on immature learner buckets (#3970); load alignment accepts restart days with enough quarters (#3941).
- Price watch no longer creates a PriceWatch on Frank entities (#3889); price backfill guards against consumer prices stored as market prices (#3904).
- Display fix, no effect on planning: `forecast_total_kwh` on the expected house load today and tomorrow sensors now equals the sensor state (whole-day house load incl. EV); the EV-excluded baseline moves to the new `baseline_forecast_total_kwh` attribute. (#3986)

### Tests and CI

- Pins: device load across the 31-12 to 1-1 boundary after 2027-01-01 (#3883); reserve and writer unchanged on `stale_prices` and `no_prices` (#3843).
- CI: the six aarch64 arm-runner jobs are replaced by a static aarch64 wheel check. (#3972)

## [1.0.0-beta.99]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.99.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.99.md). Small release on top of beta.98: one fix for the restored financial hold. All proof is synthetic; nothing in this release is proven on the installation yet. Install with a full Home Assistant restart. EV and boiler stay in shadow mode.

### Fixed

- A restored financial hold now waits, instead of ending, while the SoC is unknown, steering is inactive or the outage gate is pending. Diagnostics of the backup reserve gain a `restored_hold_state` key. (#3887)

## [1.0.0-beta.98]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.98.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.98.md). All proof is synthetic; nothing in this release is proven on the installation yet. Install with a full Home Assistant restart. EV and boiler stay in shadow mode: nothing is sent to the charger, the car or the boiler. The battery purchase-value inventory and the settlements are display only. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the managed backup reserve writer.

### Fixed

- A financial hold restored after a restart is kept to its stored end through a plan-less round, and the last-slot, worthy-hold and minimum-benefit gates no longer refuse it. (#3777, #3819)
- The 12 h hold refresh runs in plan-less rounds after a restart, and it proceeds when no write is needed and the daily budget is spent. (#3813, #3810)
- `minimum_soc_forecast` has a value again: `plan_projection` uses the LP's rounded cutoff as the floor. (#3773)
- Execution progress compares AC with AC, so `ahead_or_behind_kwh` has no false shortfall. (#3743)
- The `charge_not_started` dispatch-gap record is written only for grid-charge quarters. (#3738)
- `next_action`, `economic_action` and `decision_reason` show the hold when execution refused the LP charge row. (#3749)
- Hold-leak detection uses the energy lost instead of a SoC drop above 1 point, and `recurring_faults` can name a hold leak as a fault cause. (#3752, #3753)
- The idle residual reports only what lies above the named battery-standby and meter-difference lines. (#3746)
- The actual EV session cost is weighted by kWh per quarter instead of the mean quarter price. (#3807)
- The EV counter detection prefers the lifetime counter and reports why the counter delta is missing. (#3811)
- The shadow EV plan is aware of a running charge session and its power is capped by the measured car power. (#3776, #3764)
- The baseline gap uses a like-with-like `delta_basis_gap_eur` instead of the mixed-basis `baseline_gap_eur` (rows that already hold the legacy value stay legacy). (#3700)

### Changed

- The LP bounds each quarter's charge power by the SoC-dependent ceiling learned per start-of-quarter SoC band, and a SoC-band charge ceiling table is exposed. (#3742, #3745)
- Config entry minor version 2.13: the unread `control_horizon_minutes` option key moves into `_retired_options` automatically (an existing entry there wins). (#3724)
- The finance day store moves to storage version 2 (store migration) and its rows gain per-day energy flows, meter-basis difference, battery standby, idle residual, and realised saving at discharge including wear. The net-return "without battery" baseline is booked on the P1 meter basis. (#3722, #3727-#3730, #3734, #3737, #3803, #3821)
- The evaluation path and the sealed LP day agree to 0.01 EUR using the replay split. (#3726)
- The LP plan series labels its SoC basis and adds the start-of-quarter SoC per row. (#3736)
- The diagnostics execution block overlays live lifecycle, ownership and last-send time. (#3735)
- `decision_explanation` explains the multi-day trade-off of a hold (display only). (#3801)
- The 12 h reserve decision log records the reason a hold longer than 12 h ends. (#3818)

### Added (option)

- Option "Hold value counts" (`hold_value_worthy`, advanced options, default off): when on, the hold value counts in the worthy-hold rule. With the option off the rule is unchanged. (#3827)
- Optional EV entities and window: `ev_soc_age_entity` (the car's own data age for the SoC age), `ev_plug_entity` (compared with the charger connected status, informational) and `ev_window_start` / `ev_window_end` (restrict the shadow plan steps to the charger window). (#3804, #3814, #3816)

### Diagnostics, sensors and shadow measurement

- Battery purchase-value inventory with a grid bucket and an own-PV bucket, persisted in a new store with restart and rollover handling, in diagnostics and as an attribute. Display only: sunk cost, no actuator effect. (#3795, #3800, #3817, #3821)
- Hold settlements and per-cycle settlements (charge cycle detection, purchase cost, conversion loss, standby, wear, net yield) are persisted and shown in diagnostics and in the 7/14/30-day performance windows. (#3786, #3808, #3809, #3815, #3823, #3826, #3828)
- A shadow hold value and what the worthy-hold rule would decide with it, recorded as a shadow; it follows the live rule while the option is off. (#3812, #3822)
- A hold that drops and cannot be restored reports an estimated loss (EUR) and a reason. (#3824)
- EV: the shadow plan is captured once per plug-in window and attached to the folded session, planned versus actual is compared in the EV charge plan sensor and the performance windows, the grid kWh per SoC point is learned from completed sessions and feeds the shadow need, and a per-session power profile is stored. EV and boiler stay in shadow mode. (#3775, #3820, #3825, #3829, #3830)
- Shadow `peak_sum_kw` (car + battery + house) and an import-limit hint in the joint shadow. (#3765)
- Removed dead code: unused DP classes in `economic_snapshot.py`, the `reserve_enforcement_notice` module (its stored repair issue is swept), helpers only tests used, and the `_effective_reserve_percent` alias. (#3716, #3718-#3721, #3723, #3725)

### Tests

- A 15 h financial hold replay test with a restart in the middle. (#3802)
- Integration drift repaired on the beta.98 line. (#3774)
- Battery efficiency equality between the bridge and `battery.build_limits` / `plan.py` is pinned. (#3717)
- Replay fixture with a per-term split of the evaluation path against the sealed LP day. (#3702)

## [1.0.0-beta.97]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.97.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.97.md). All proof is synthetic; practice proof follows after installation. Install with a full Home Assistant restart. EV and boiler stay in shadow mode: nothing is sent to the charger, the car or the boiler, and the legionella protection is unchanged. The self-learning additions only measure and run in shadow: they never change the reserve, the write floor or the dispatch.

### Fixed

- Energy-balance monitor: a failed, non-gross check right after a house-load step (more than 150 W since the previous check) is attributed to the new `load_transition` regime. It no longer advances the consecutive-failure counter that gates the warning, and is counted in `load_transition_failures`. Sustained or gross imbalances still warn after the same three checks; the tolerance is unchanged. (#3676, #3678)
- The LP and the plan use the rounded write floor, so no discharge below it is planned. (#3632)
- `decision_reason` shows a hold at the reserve (`held_at_reserve`) instead of `discharge_high_price`. (#3631)
- `next_planned_action` derives planned kWh and EUR from the LP plan over the action's own quarters, and names a later reserve-lowering `self_consume` discharge while the battery is held at the reserve. (#3634, #3612)
- Price refresh: a `not_published` next day no longer adds to the failure backoff, and `next_attempt` is exposed. (#3633)
- Tariff gate: any unconfirmed supplier profile reason reports status `missing`, never `announced`. (#3611)
- The restart marker is deleted when the config entry is removed. (#3619, #3670)
- EV shadow joint solve: it is no longer skipped when the extended dispatch gate is open. (#3646, #3663)
- Expected EV need sensor says `ev_shadow_only` instead of `not_planned` while EV runs in shadow stage. (#3690)
- Destination explanation sensor stays available with state `unknown` and a reason attribute while the shadow joint result is not ok. (#3692)
- The 2.11 to 2.12 config entry migration stores `ev_control_stage` explicitly as `shadow` when it is absent. (#3623)

### Diagnostics and sensors

- `last_reload_reason` records why the integration last unloaded and set up (in memory). (#3618, #3625)
- Price diagnostics add `source_in_use`, naming the price source the EMS really uses. (#3615, #3622)
- Diagnostics add `import_price_breakdown` for the current quarter, with the VAT basis of the purchase markup. (#3691)
- The emergency postcode option is redacted in the entry and options blocks. (#3616, #3638)
- The decision-destination sensor shows the boiler alternative's EUR/kWh. (#3624)
- Diagnostics expose the top planning-regret quarters of the last closed day. (#3626)
- Shadow joint diagnostics: the grid import limit and its source (#3671), a comparison of the joint plan and the side plan on equal assumptions (#3673), and the actual charge of the session with null reasons (#3675).
- The flex route's load bias correction has its own reason code instead of a silent `below_minimum_evidence`. (#3644)
- Forecast quality metrics show the real number of days behind the 7d and 30d windows and name each system's basis. (#3645)

### Self-learning foundation (measurement and shadow only)

- Per-day load forecast alignment (LP load against actual base load) for the last 7 closed days (`load_alignment`). (#3643)
- One leading load-forecast metric with honest 7/14/30-day windows (`load_forecast_metric`). (#3665)
- Seven-day double-counting verdict for the LP load series (`load_double_count_check`). (#3658, #3672)
- Regret attribution: a pure module that splits each quarter's regret into forecast load/PV, price, non-executable, execution, model and unknown (#3664), computed at day close and stored as an `attribution` section (#3667), with a per-day category summary and a recurring-category flag (2 or more days within 7) (#3669).
- A new persistent decision-day store (90+ day retention, hard size cap, version guard) (#3666), a compact decision row with regret categories and bias/WAPE (#3668), one row per closed day written at day close with late completion, and a `decision_days` diagnostics block (#3674).
- Passive bias-evidence collector for the flex route (`bias_evidence`); the correction stays inactive. (#3677)
- Forecast-error storage: the per-day sum of actuals in the champion trend and `missed_forecast_eur` in the finance day rows. (#3679)
- `performance_windows` diagnostics for 7/14/30 days from existing daily finance rows (#3680), with forecast-error KPIs (load and PV bias/WAPE, forecast share of regret) (#3681).

### Docs and tooling

- The dispatch HOLD fallback is removed from `docs/ems-ng` and the reserve-based hold is described. (#3636)
- Diagnostics and learning-limits docs (EN and NL) describe the new blocks.
- `scripts/aarch64_wheel_check.py`: static aarch64 musl wheel and ELF check for the highspy pin. (#3689)

### Tests

- Self-learning diagnostics never loosen the reserve, the floor or the dispatch. (#3662, #3682)
- Flaky test repaired: `tests/test_beta38_authority_does_not_shield.py::test_a_safety_hazard_still_stops_an_opened_row[grid_charge]`. (#3617)

## [1.0.0-beta.96]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.96.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.96.md). All proof is synthetic; practice proof follows after installation. Install with a full Home Assistant restart. EV and boiler stay in shadow mode: nothing is sent to the charger, the car or the boiler, and the legionella protection is unchanged.

### Financial hold fixes

- The financial reserve hold survives a night charge and the 12 h raise limit until the valuable discharge; the raise is refreshed after the limit. (#3587, #3592)
- While the LP does not steer, the effective battery state is reported instead of `hold` (next action, reason, explanation). (#3557, #3565)
- Fix for the hold sequence of #3558. (#3558, #3566)
- `quarter_history` gains `steering` and `battery_held`, and books `native` instead of `hold` for quarters the LP did not steer. (#3559, #3560, #3575)
- Replay regression test: the 22-12 financial hold sequence through the real handover call site. (#3526, #3577)
- Diagnostics flag quarters where the SoC falls while the plan says hold and no hold was written. (#3527, #3600)

### EV shadow (nothing is sent to the charger or the car)

- Hard EV shadow gate: no charger or car service call can be sent by default. (#3512, #3522)
- EV connected state from a status sensor (`ev_state_entity`). (#3513, #3524)
- EV energy registered from power, reconciled with the lifetime counter without double counting. (#3514, #3523)
- Pin that EV is never a flex role and never subtracted twice. (#3515, #3521, #3602)
- Unified EV permit key: `permit_ev`, with `ev_control_enabled` as legacy fallback. (#3516, #3528)
- Stale parked-car SoC tolerated with an explicit age, falling back to the manual need, never 0. (#3517, #3540)
- LP-neutral shadow charge plan with expected cost. (#3518, #3550)
- EV shadow fields in diagnostics and docs (EN/NL). (#3519, #3578)
- Options UI, EN/NL translations and dashboard card for the EV shadow. (#3520, #3574)
- `ev_shadow_joint_enabled` option (default off). (#3529, #3588)
- Versioned store for learned EV charge sessions that survives upgrades. (#3530, #3539)
- Pure `explain_destination` function with a value per kWh per alternative. (#3531, #3538)
- Separate shadow joint problem (battery, boiler, EV, export) beside the executed LP. (#3532, #3593)
- Pure estimator of the expected EV need for a non-daily charging pattern. (#3533, #3541)
- Minimum charge current (6 A x 3 phases) modelled in the shadow EV, with a count of sub-minimum steps. (#3534, #3598)
- Learned EV expectation feeds the shadow EV need; the departure SoC stays a hard minimum. (#3535, #3601)
- Shadow joint result in diagnostics (net cost, EV kWh, per-device split). (#3536, #3596)
- Additive decision-destination sensor fed by the shadow joint result, with a field-name doc. (#3537, #3597)
- Extended charge session record with optional plug-in, unplug, window and SoC fields. (#3542, #3556)
- Pure connection tracker turning charger status into plug-in and unplug windows. (#3543, #3551)
- Measured windows attached to charge runs. (#3544, #3563)
- Measured window in the session expectation, never assumed. (#3545, #3564)
- Live recording of plug-in, unplug and charge sessions into the session store. (#3546, #3572)
- EV session window evidence in diagnostics, with the learned-data fields documented. (#3547, #3589)

### Boiler shadow (nothing is sent to the boiler; legionella unchanged)

- Diagnostics: boiler role evidence block. (#3579, #3591)
- Finance day rows: realised boiler energy and cost. (#3580, #3590)
- Planner uses the measured daily demand and keeps legionella runs out of the learned value. (#3581, #3603)
- Boiler sensors: single source of truth, resolver, double-count validation and config migration. (#3582, #3595)
- Water temperature stored per quarter in the day store. (#3583, #3594)
- Boiler options page: choose the energy and power sensors (EN/NL). (#3584, #3604)
- Planner learns the heat-pump power level and never plans a normal heating quarter above it. (#3585, #3605)
- Self-learning of heat-up rate and standing loss from the sub-meter and the stored water temperature. (#3586, #3606)

### Tariffs

- Frank Energie dynamic 2027: registry notes only (the supplier site shows 7.00 EUR/month; `fixed_monthly` stays 7.25 confirmed and `purchase_markup` stays 0.01815 confirmed, no downgrade). (#3548, #3549, #3552, #3562)
- Guard test: unconfirmed or missing Zonneplan and NextEnergy components are never used as reliable. (#3553, #3567)
- Year-boundary replay with the real catalogue: tariff switch at 23:00 UTC on 31-12. (#3554, #3568)
- A plan running over midnight across the year boundary is priced per quarter and blocked without user terms, with no SoC jump. (#3555, #3573)
- Frank Energie dynamic 2027 feed-in is max(market + 0.01815 EUR/kWh, 50 % of the bare supply tariff). (#3569, #3570, #3571, #3576)

### Tests

- Pin that EV is never a flex role and never subtracted twice. (#3515)
- Winter charge cycle replayed through the financial hold handover. (#3599)

## [1.0.0-beta.95]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.95.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.95.md). All proof is synthetic; practice proof follows after installation. Install with a full Home Assistant restart. Includes the 1.0.0-beta.94.1 restart gate fix (#3456, #3502).

### Financial hold and reserve write budget

- The financial reserve raise is kept through a charge quarter when another hold follows. (#3480)
- The last financial raise slot of the day is reserved for a valuable hold. (#3495)
- New diagnostics field for planned financial holds that were not written. (#3499)
- Test: a financial hold is re-raised after the last of several non-contiguous charge quarters. (#3441)
- Restart gate: a refused charge row far ahead in the horizon no longer keeps the gate shut (same fix as 1.0.0-beta.94.1). (#3502)

### Battery noise floor

- Battery power at or below the noise floor is ignored in measured-flow accounting, so the phantom charge of about 50 W at a flat SoC is gone. Steering, reserve guards and the power sensor are unchanged. (#3483, #3492)

### Consumption forecast

- Causal load-forecast backtest in diagnostics (bias, MAE per hour block, scored-quarter count). (#3494)
- Weather-path base profile with recency and day-type weights, without double-counting heating. (#3497)
- The heating load is spread over the day with a learned hourly pattern; the day sum is unchanged. (#3503)
- The component bias is persisted across restarts. (#3506)
- The base load has a P10/P90 band from the backtest spread (export margin and terminal value only). (#3507)
- Boiler and air-conditioning add-back are temperature- and day-type-aware. (#3510)

### Aligned financial calculations

- The evaluation path uses the same flows as the seal path, with a replay consistency test. (#3500)
- The evaluation path uses the day's sealed stored-value and wear rate. (#3498)
- The circular day `sum_check` is replaced by a two-route check. (#3465)
- Finance day rows: sealed opening/closing SoC and stored-energy rate, `hindsight_cost_eur`, per-day execution fault causes, `gross_cash_saving_eur`, the load-basis offset, and the opening-stock price revaluation as a separate information term. (#3454, #3453, #3458, #3459, #3501, #3462)
- `finance_days.return_levels` and `finance_days.recurring_faults`. (#3457, #3460)
- Week, month, year and version aggregates gain `cash_saving`, `stored_value`, `net_result` and `conversion_loss`. (#3496)
- Meaning of `baseline_gap_eur` and the bridge between `saving_vs_baseline` and `net_return` documented; `savings_vs_no_battery` is labelled gross of wear and stored value. (#3464, #3493, #3472, #3481, #3463)

### 2027 year transition

- Year-boundary replay with consecutive real runner rounds from 31 December 22:00 to 1 January 02:00 on a fixed clock. (#3466, #3482)
- Finance day rows and aggregates across the 31-12 / 1-1 boundary. (#3490)
- Feed-in value of negative-price quarters across the year boundary, confirmed versus unconfirmed 2027 profile. (#3491)

### Practice validation

- Diagnostics added for checking the installation after the update: the load-forecast backtest (#3494), the unwritten-hold field (#3499), `return_levels` (#3457) and `recurring_faults` (#3460). Practice proof follows after installation.

### Fixed

- The decision explanation lost `reserve_level`, `level_source` and `recovery_mode` when the battery is held at the reserve; it now keeps them. (#3504, #3505)
- The expected-boiler sensor showed unknown or not planned while `plan_rows` held a full boiler plan, because `boiler_buffer` was not mapped to the boiler category. (#3508, #3509)

## [1.0.0-beta.94.1]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.94.1.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.94.1.md). Hotfix on 1.0.0-beta.94. The proof is synthetic; practice proof follows after installation. Install with a full Home Assistant restart.

### Fixed

- Restart gate: after a restart the gate could stay shut for many hours when the plan's only charge rows were refused by the purchase rule far ahead in the horizon (for example a night charge at the end of the horizon before the next day's prices are published). The gate now blocks on a refused charge row only when it starts within the next two hours (`RESTART_GATE_PURCHASE_WINDOW_QUARTERS = 8`); refused far rows stay refused and are never executed. (#3456)

### Added

- Restart gate diagnostics: `purchase_class_block` (null, or `{start, kwh, class}` of the blocking row). (#3456)

## [1.0.0-beta.94]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.94.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.94.md). All proof is synthetic; nothing is proven on the installation yet. Install with a full Home Assistant restart.

### Fixed

- 2027 year boundary: a next-year supplier profile counts as confirmed when every blocking kind is catalogue-confirmed, so the tariff gate no longer blocks trading at the year boundary. `classify_update` reports a unit switch as `unit_changed:<kind>`. A regression test covers the 31 December to 1 January midnight span. (#3434, #3436)
- `next_year_ready` includes the next-year profile confirmation, so diagnostics never report ready while the gate would block. (#3435, #3437)
- Reserve after a restart: the backup reserve step runs again in the round where the LP becomes the live source; the first financial raise after a restart is logged as kind `financial` with its benefit and the reassert budget stays correct. (#3426, #3427, #3428, #3429)
- Wear: an unknown cycles-per-year estimate resolves to a fixed prior, never factor 1.0. (#3409, #3421)
- Settlement baseline uses the real AC load instead of house load with conversion losses. (#3411, #3413, #3414, #3419)

### Added

- Diagnostics: `next_year_block_reason` (`none`, `kind_missing`, `kind_unconfirmed`, `profile_unconfirmed`), `executed_basis` and `own_mode_far_row_guard` (diagnostic only). (#3417, #3420, #3435)
- Wear exposure history back-fill from measured battery counters, idempotent. (#3410, #3418)
- Finance day row: rolling 7- and 30-day missed value per regime; execution faults reported apart from the hindsight gap; wear fields completed after the seal, with back-fill of existing rows. (#3415, #3416, #3423, #3424, #3430, #3431, #3432, #3433)
- Tests for the seal deferral cap boundary and the planner wear value with unknown cycles per year. (#3412, #3422)

## [1.0.0-beta.93]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.93.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.93.md). All proof is synthetic; nothing is proven on the installation yet.

### Fixed

- LP selector: a blocked modelled-price row far ahead in the plan horizon no longer puts the selector into own (native) mode when no charge or discharge target is active. Only a blocked modelled row in the current or the next quarter does. Otherwise the LP keeps steering and the hold reserve is still written or reasserted. (#3406)

## [1.0.0-beta.92]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.92.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.92.md). All proof is synthetic; nothing is proven on the installation yet.

### Changed

- Tariff gate: diagnostics show the awaited 2027 components and from when the gate blocks. (#3389)
- Tariff catalogue (`data_version` 17 → 20): 2027 energy tax 0.08802 and tax reduction 519.58 confirmed from the Ministry of Finance document (the statute text was not read). (#3390)
- Tariff catalogue: Frank Energie dynamic 2027 `purchase_markup` and `fixed_monthly` (7.25) confirmed. (#3396, #3397)
- Financial reserve: holds with a low expected benefit are skipped and hold is not toggled for a single quarter. (#3384)
- Financial reserve: every write reports its reason and benefit in diagnostics, with a persistent daily summary (additive optional keys, no migration). (#3385)
- Financial reserve: write budget is kept for the planned charge protection when raising for intraday holds. (#3386)

### Fixed

- Tariff gate: a confirmed 2027 profile that lists only non-blocking kinds (such as `fixed_monthly`) as unconfirmed no longer blocks the gate. (#3395)

### Tests and documentation

- 2027 year-boundary regression tests for the tariff gate. (#3387)
- `RULES_2027` constant notes reconciled with the registry; status stays announced. (#3388)

## [1.0.0-beta.91]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.91.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.91.md). All proof is synthetic; nothing is proven on the installation yet.

### Fixed

- Net return: a finished day is no longer sealed with the fallback wear rate while the cycles-per-year estimate is unknown; the seal waits (at most 12 refreshes, same month only) and reports `deferred` / `wear_estimate_unknown`. (#3373, #3377)
- Planner rate: the shared `WEAR_APPLY_RAISE` is passed at every planner-rate `resolved_wear_dc` call, so finance day rows and the wear rate in insight/finance match the planner rate. (#3375, #3379)

### Changed

- Finance day row: stores the sealed wear rate (`wear_rate_eur_per_dc_kwh`) and its `wear_cpy_known` flag; both are optional and additive, row `schema` stays 1, older stored days load unchanged (the fields read as `None`). No migration. (#3376, #3380)
- Daily comparison: an `incomplete_inputs` record carries `coverage_quarters` and `min_coverage_quarters`. (#3374, #3378)

### Tests

- Regression test: a user-confirmed Frank Energie 2026 dynamic profile passes the trading gate end to end. (#3381, #3382)

## [1.0.0-beta.90]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.90.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.90.md). All proof is synthetic; nothing is proven on the installation yet.

### Changed

- Tariff field status: a component the catalogue does not confirm but the user confirmed now reports `source` `user` with `reason` `user_confirmed` in `field_status` (it was reported as `catalogue` / `catalogue_confirmed`). (#3367, #3368, #3369, #3370)
- Tariff catalogue (`data_version` 16 → 17): NextEnergy 2026 dynamic `fixed_monthly` 5.99 → 7.99 (profile version 1 → 2), still unconfirmed (`assumed`). (#3371)
- Tariff catalogue: Zonneplan dynamic profiles gain `feed_in_fee_per_kwh` 0.0 (two entries), unconfirmed (`assumed`): only fixed feed-in costs are excluded by the source. (#3371)

## [1.0.0-beta.89]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.89.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.89.md). All proof is synthetic; nothing is proven on the installation yet.

### Added

- Backup reserve: a normal unload keeps a financial raise (`last_unload_path` = `kept_on_unload`); only a disabled entry releases it (`released_on_disable`); removing the entry releases a kept raise. (#3346, #3347)
- Backup reserve: an expired stored raise is returned to the base level at start through the managed write route (interval held, daily budget bypassed, retried each step); `last_start_path` records `kept_at_start` or `expired_at_start`. (#3361)
- Diagnostics: `backup_reserve.readback_target_differs` and `readback_target_differs_since_s`. (#3363)
- Diagnostics: `execution.published_age_s`, and `plan_id`, `row_start` and `row_end` on young `quarter_expired` stop records. (#3334, #3336)
- Diagnostics: `ems_shadow.last_failure` for plan rounds that produced no plan. (#3362)
- Diagnostics: price-fill `forecast_mode`, `forecast_history_days` and `forecast_quality`. (#3359)
- Diagnostics: `dashboard.backup_config` (redacted, capped at 200 KiB) and `dashboard.backup_hash`. (#3358)
- Diagnostics: `price.entry_cleared_in_options`, `price.entry_in_data` and `price.cross_check_note`. (#3364)
- Net return sensors carry the attributes `baseline` (`house_without_battery`) and `basis_note`. (#3360)
- CI: single `ci:heavy` gate on the PR heavy jobs with the light jobs on the light tier (#3339).
- CI: the aarch64 smoke jobs stay on the arm runner; moving them to the own x64 pool under QEMU emulation (#3338) is deferred, because the emulation failed on the current CI pool (exec format error).

### Changed

- A hold quarter refused with the `nothing_to_command` verdict is reported as the refusal `nothing_to_command`, not `unsafe`. (#3335)
- The price history is seeded from the complete past days of the own price archive at startup; the history retention is `PROFILE_DAYS + 1` days (was 14). (#3357)
- `price.entry_selected` follows the price entry discovery rule: an empty id counts as not selected. (#3364)
- The planned battery power sensor reads the memoised plan series. (#3356)
- Every `quarter_expired` stop is logged with plan id, row window and run age; the refresh path now records its stop. (#3334)

### Fixed

- A young run is no longer stopped by `quarter_expired` on the ended-row and `end_row` paths while its own quarter is still running. (#3334)

### Documentation

- The load forecast error trend sensor is documented as unknown while no challenger forecast exists (documentation and test only). (#3355)

## [1.0.0-beta.88]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.88.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.88.md). All proof is synthetic; nothing is proven on the installation yet.

### Added

- Dashboard rebuild with a backup first, as an options step, plus a fixable `dashboard_outdated` repair. (#3298, #3299)
- Wear: the cycles-per-year estimate logs why it is missing, each day is sealed with its wear inputs, and a parity test pins planner wear to settlement wear. (#3301, #3302, #3304)
- Diagnostics: `unsplit_ev_intervals`, the named load-forecast fallback and a bounded plan_inputs summary. (#3296, #3308, #3321)
- Plan-input records after each successful solve, with 28-day per-section retention. (#3318, #3319, #3320)
- CI: the restart cycle runs as a matrix; Lint and the HiGHS smoke gate run on the light runner tier. (#3294, #3258)

### Fixed

- The plan series no longer pins the SoC at the floor while the battery discharges. (#3300)
- The applied-now mismatch audit compares a sealed day with its own reference. (#3303)
- House load keeps the measured total when the EV sample is missing. (#3307)
- Device-demand confidence is computed per role; the dashboard gates the EV view and the start-advice reference. (#3295, #3297)
- A flaky Solcast capability recovery test. (#3326)

## [1.0.0-beta.87]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.87.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.87.md). All proof is synthetic; nothing is proven on the installation yet.

### Added

- Boiler legionella: run recognition, persisted window list, `next_due`, recorder backfill and planning of the run's extra energy; Dutch boiler dashboard card. (#3246, #3247, #3265, #3268)
- Daily performance: actual versus hindsight optimum on one cost basis, failing loudly when the optimum is worse. (#3229, #3230)
- Diagnostics: reserve decision log, read-back age, SoC-capped financial target, price cross-check status, 2027 tariff gate fields. (#3244, #3280, #3282, #3283, #3284)
- Load forecast corrected per part of the day from the actual load so far. (#3261)
- `startup_check` steering status during the restart gate. (#3220)

### Changed

- Financial hold: combined raise cap, small SoC drops ignored, restore after a spent plan-update budget and across a restart, raise kept until the charge has SoC headroom, minimum estimated benefit before release. (#3228, #3242, #3267, #3269, #3279)
- Backup reserve: `write_log_today` persisted across a restart, reserve level proven right after a restart, read-back refreshed every 5 minutes. (#3241, #3264, #3283)
- Plan and quarter decision state the executable action with a separate reason when a hold cannot be executed. (#3281)
- Wear: smooth blend of the cycles-per-year estimate instead of the hard 14-day gate; diagnostics show why evidence days are not counted. (#3215, #3216)
- Boiler permission has one source of truth, `permit_boiler`; the legacy flag is retired. (#3243)
- Role sub-meters without a usable power entity are reported. (#3271)

### Fixed

- The short dead-man read-back is no longer judged "not applied" after a restart. (#3221)
- After a dead-man stop the legacy Force Charging arm is skipped cleanly without an ERROR. (#3245)
- The repeated EV charger unavailable warning after an HA restart is rate-limited. (#3285)
- Boiler legionella run energy is kept out of learned boiler demand. (#3248)

### Fixed (after the first line runs)

- Docs formatting of the terminal value review note. (#3288)
- The full-profile dashboard golden hash is repaired after the boiler card. (#3289)
- The SoC cap wins over the small-drop rule for the financial hold. (#3290)
- Diagnostics record why a financial hold was kept or a charge campaign did not start. (#3291)

### Tests

- Pins: shifting discharge carries no extra wear, zero-benefit charge releases nothing, 31-12 plan with an incomplete 2027 profile, dashboard e2e without missing entities; research test of the terminal battery value. (#3259, #3260, #3262, #3270, #3286)

## [1.0.0-beta.86]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.86.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.86.md). All proof is synthetic; nothing is proven on the installation yet.

### Added

- Backup reserve diagnostics: `financial_hold_available`, `financial_writes_remaining` and `write_log_today` (bounded to 12 entries, memory only). (#3192)
- Plan view: reason `financial_cap` for a modelled hold shown as `self_consume` because the desired reserve is above the realised one and no financial write is left. (#3195)
- Wear audit: `applied_now_mismatch_days` and `applied_now_mismatch` in `wear_rate_audit`. (#3196)
- Quarter history: a row with `measured_reason` `no_trace` for each elapsed quarter without a closed trace (today and the rest of the previous day), `no_samples` when no measured battery energy exists, and `quarters_filled` in the evidence counts. (#3194)

### Changed

- Plan overlay and `next_action` follow the realised reserve (read-back, else last written level) and not the desired one; a capped financial hold counts as self-consumption in the plan, in `next_action` and in the cache inputs. (#3195)
- Plan and reserve handover: with the daily raise budget spent, no financial hold is handed over when it would need a new or changed write; a raise already in place within the hysteresis band is kept. (#3202)
- Backup reserve writer: the release-window re-assert no longer requires the target to equal the released level, so restart and reload cycles do not spend the financial write budget. (#3203)
- Wear: one `apply_raise` setting (`WEAR_APPLY_RAISE`) for the displayed applied rate and for the rate a settlement is sealed with (settlement was `apply_raise=False`). (#3196)
- Plan view: the displayed SoC series is clamped to the executed floor when one is known. (#3197)

### Tests

- Synthetic day-figure parity test (self-consumption saving, `battery_return` delta, insight comparison). (#3193)
- Reconciliation test: `net_return_after_wear` `wear_eur` equals the sum of `finance_days` `wear_eur`. (#3198)
- New and extended tests for the items above; no production change for #3193 and #3198.

## [1.0.0-beta.85]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.85.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.85.md). All proof is synthetic.

### Added

- Tariff catalogue: an unconfirmed Zonneplan `fixed_monthly` component of 6.25 EUR (status `assumed`, `confirmed: false`) in the 2027 profile (version 2). The source states neither a VAT basis nor a year. The calculator counts only confirmed `fixed_monthly` components, so it is never priced and a confirmation of the other components leaves it unconfirmed. (#3188; PR #3189)

### Changed

- Tariff catalogue: the 2027 statutory energy tax is 0.08802 EUR/kWh excl. VAT (was 0.088), source Rijksoverheid table 35; its status stays `announced`. The built-in fallback in `ems/tariffs/rules.py` (`RULES_2027`) carries the same value. (#3188; PR #3189)
- Tariff catalogue: `data_version` 16 (was 15), with `generated_at` and the `registry_index.json` checksum updated. (#3188; PR #3189)
- Docs: `docs/en/economics.md` and `docs/nl/economics.md` name 0.08802 and link the Rijksoverheid source for the 2027 energy tax and the tax reduction rows. (#3188; PR #3189)

### Tests

- New tests that Zonneplan 2027 `fixed_monthly` is unconfirmed and not priced, and stays unconfirmed after confirming the other components (`tests/test_supplier_catalogue.py`); the expected registry entry in `tests/ems/test_tariffs_registry_fields.py`. (#3188)
- Updated tests for the 2027 energy tax 0.08802 and `data_version` 16 in the tariff registry, rules, statutory, rule status, automatic rules, from-options, registry notice, statutory wiring and year transition tests. (#3188)

## [1.0.0-beta.84]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.84.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.84.md). All proof is synthetic.

### Added

- Insight: `execution_gap` in the per-quarter `execution` evidence entry (`not_commanded`, `not_executed`, `discharged_instead`, else `null`) when a planned charge reached less than a quarter of the plan. (#3181; PR #3185)
- Sensors: `battery_return` `daily_delta_eur` entries carry `soc_adjust_eur` and `total_eur`, and the sensor has `daily_delta_basis` (`realised_excluding_soc_revaluation`). (#3179; PR #3183)
- Insight: `basis` (`baseline_cost_minus_realised_cost`) in the report `comparison`. (#3179; PR #3183)
- Sensors: the realised savings attributes carry `wear_rate_applied_now_eur_per_dc_kwh`. (#3180; PR #3184)
- Diagnostics: `wear_rate_audit` in the `wear_cost` block (`applied_now`, `sealed_days`, `evaluation_days`, `mismatch_days`, `reason`). (#3180; PR #3184)

### Fixed

- Finance: a sealed `finance_days` row whose day evaluation arrives after sealing is completed (`FinanceDayStore.complete_row`, `complete_finance_row` on day close, `complete_open_finance_rows` at setup). Only empty `actual_net_cost_eur`, `plain_self_consumption_cost_eur` and `missed_eur` are filled; existing values are never overwritten. (#3178; PR #3182)

### Tests

- Tests for the row completion, the day figure labels, the wear rate audit and the execution gap. (#3178, #3179, #3180, #3181)

## [1.0.0-beta.83]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.83.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.83.md). All proof is synthetic.

### Added

- Backup reserve: a raise to the level of the raise just released, inside that raise's end (a restart or install cycle), is a `financial_reassert` write with its own counter (cap 2 per day) inside the 6 raises per day bound. The released level and end are persisted, validated on restore and single use. (#3170; PR #3174)
- Diagnostics: `writes_today_financial_reassert`, `release_failed` and `release_failed_at` in the backup reserve snapshot. (#3170, #3172)

### Fixed

- Backup reserve: a restored financial anchor is kept through rounds without a plan (empty or gated rounds right after startup) until the 12 h cap has passed, then cleared. The anchor is never moved. (#3171; PR #3173)
- Backup reserve: a failed or timed-out financial release on unload is logged as a warning, persisted as `release_failed_at`, restored at startup and cleared by the first successful step. (#3172; PR #3175)

### Tests

- Tests for the re-assert counter, the released-raise memory, the restored anchor and the failed-release flag. (#3170, #3171, #3172)

## [1.0.0-beta.82]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.82.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.82.md). All proof is synthetic.

### Added

- Planner: self-consumption is preferred over battery export below a small margin. (#3125)
- Holding: a threshold mode for financial holding (off, fixed, dynamic; default off) with a minimum net benefit. (#3145)
- Insight: the financial benefit of holding is exposed in what_if and the explanation. (#3146)
- Forecast: day+2 PV forecast, with graceful degradation when the provider lacks it. (#3136)
- Diagnostics: plan horizon length and the reason for a short horizon. (#3149)
- Diagnostics: the raised backup reserve is shown as active, until when, and that it stays if Home Assistant is down. (#3135)
- Export-limit shadow: a pure decision function (#3142), published in diagnostics with per-day counters (#3151). Diagnostics only, no inverter write.
- Tools: an offline strategy simulation tool, `tools/strategy_sim.py`. (#3147)

### Changed

- Wear: the calculation uses the usable capacity, an evidence-gated calendar factor and a stress case. (#3124)
- Forecast: the fallback household load forecast uses a day-of-week split and measures MAE. (#3126)
- Planner: the terminal value uses a full-day stand-in when the horizon is shorter than 96 quarters. (#3150)
- Planner: the LP curtail is forced to 0 under ems_lp steering while no executable PV-curtail path exists. (#3144)
- Planner: economic_action follows the current quarter's plan instead of a stale grid_charge intent. (#3163)

### Fixed

- Dispatch: a zero-power hold is released when the run ends. (#3123)
- Backup reserve: the financial_end release no longer counts against the daily financial write budget. (#3166)
- Backup reserve: the 12 h financial reserve anchor is persisted across restarts. (#3167)

### Documentation

- Correction to beta.81: the statement that the reserve returns to the emergency level when the EMS or Home Assistant fails while it is raised does not hold for a complete Home Assistant outage. The inverter keeps the last written level, including a financially raised one, until Alpha EMS runs again; no inverter-side timer is known. Only a clean unload or reload returns the raise to the emergency level. (#3129)
- Docs that still described PV-off being sent are corrected (dead PV-off code removed). (#3148)
- A raised backup reserve stays in force while Home Assistant is down. (#3143)

### Tests

- Startup path of a stored raised reserve, with no plan target and with a failed first refresh. (#3134)
- Synthetic acceptance test: the planner makes room for tomorrow's solar. (#3152)
- The seal-visibility test fixture freezes the wall clock. (#3162)

## [1.0.0-beta.81.2]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.81.2.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.81.2.md). Hotfix on 1.0.0-beta.81.1. All proof is synthetic.

### Fixed

- Backup reserve: when a financial raise is released and no emergency level is resolved at that moment (unload, a stored raise at startup, a failing resolver or handover), the reserve returns to the last resolved emergency level, which is now persisted. Otherwise it returns to the season default (winter 40, otherwise 30). It never returns to the 10 % protection floor. (#3083; PR #3157)
- Backup reserve: the financial raise target is rounded down to the current SoC, never above it, so the inverter never charges from the grid to reach the reserve. (#3083; PR #3157)

## [1.0.0-beta.81.1]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.81.1.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.81.1.md). Hotfix on 1.0.0-beta.81. All proof is synthetic.

### Fixed

- Backup reserve: after a financial raise the integration returns to the resolved emergency reserve (season, weather, outage risk) instead of keeping its own written raised level as the floor. The floor stays the inverter's fixed 10 % protection. The financial raise end is capped at 12 h from the start of a continuous raise instead of rolling forward every planning round. (#3083; PR #3153)

## [1.0.0-beta.81]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.81.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.81.md). All proof is synthetic; nothing is yet proven on a live installation.

### Safety

- Emergency power safety: a charge or discharge run is started only in dispatch mode 2 with a dead-man of at most 180 s. No run starts when the inverter fallback is 5 or 10 min (reason `deadman_not_short`), and a running run is stopped at once if that condition is lost. Runs are renewed without interruption. (#3077, #3078; PR #3094, #3095)
- Fail-safe for a financially raised backup reserve: the raise has a bounded end time, is persisted, is enforced again on startup and is released on unload. When the EMS or Home Assistant fails while the reserve is raised, it returns to the emergency level. A failing financial handover never blocks the emergency reserve write (repair PR #3110). (#3083; PR #3106, #3110)
- No HOLD via dispatch is written any more: the coordinator callers, timers, dispatch situations, helper modules and the stored `floor_hold` record are removed, with a tolerant read of old data. (#3086, #3088, #3089; PR #3112)

### Reserve control

- New backup reserve layer: the effective reserve is the maximum of the emergency reserve and the financial target. The target never exceeds the current SoC, uses hysteresis and a minimum duration, and writes are counted per day. The write limit never blocks a return to the emergency level. (#3081; PR #3096)
- The planner computes the financial reserve target and its end time. (#3085)

### Execution

- A resumed own charge run is not withdrawn by the first quarter refresh after a Home Assistant restart. (#3082; PR #3097)
- A planned charge row starts at once after a campaign ends; no `quarter_expired` stop follows seconds after a start, and every non-start has a reason. (#3084; PR #3111)
- The register read probe stops re-reading blocks the inverter does not answer. (#3101; PR #3104)
- The own floor hold in dispatch mode 1 is recognised as `own_hold`, so a planned charge quarter can start over it. (#3065)
- Under a guard inverter the EMS writes and renews no reserve/floor HOLD, also not for explicit LP hold rows; no financial HOLD and no HOLD in dispatch mode 1. (#3071, #3076)

### Finance

- Post-netting quarters are gated by the tariff gate when no supplier profile is resolved, so no silent default tariff is used. (#3098; PR #3099)
- Days with a bounded number of gap quarters are sealed. Gap quarters are excluded from every benefit term and the coverage is published in diagnostics. (#3100, #3103; PR #3105, PR #3113)
- The LP computes `hold_value_eur` per plain hold row and publishes it. Information only. (#3072)
- Added the unavailable reason `legacy_baseline_pending` for `savings_vs_self_consumption`. (#3067)

### Diagnostics and UI

- Diagnostics for the financial reserve layer: writer snapshot keys, the unarmed fallback shape, and the new `eps_safe` (false until proven) and `eps_safe_state` (`unproven`) fields. Per-dispatch diagnostics show mode, `eps_safe` and the dead-man applied. (#3087; PR #3112, #3095)
- The `lp_plan_series` quarter series is computed once per plan revision instead of on every state write, and is recomputed when an input changes: the plan view (a new solve), the plan limits, the grid-charging setting, the hold execution record, the maximum discharge power, the executed floor or the effective reserve. (#3102; PR #3108)
- The plan series shows the reserve-covered current quarter as hold and carries the modelled SoC shift into the following rows. (#3107; PR #3109)

### Fixes

- Dashboard syncs are serialised across an entry reload, so diagnostics never show a false `user_modified`. (#3090; PR #3092)
- The options form sanitises stale stored numeric values before pre-filling, so a save never fails validation. (#3091; PR #3093)
- The first `no_forecast` skip after a Home Assistant start is logged at INFO instead of WARNING. (#3068)

### Upgrade notes

- The backup reserve is now the only financial hold mechanism. HOLD via dispatch no longer exists.
- The stored `floor_hold` record is discarded on first load. Other stored options, the reserves and the learned data stay as they are.
- The diagnostics report `eps_safe` false (`eps_safe_state` unproven) until emergency power is proven.

- No change to which registers are written: 0x0850 only by the managed backup reserve writer, never 0x0712 or 0x084F. The inverter's own 10 % cutoff is unchanged.

## [1.0.0-beta.80]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.80.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.80.md). All proof is synthetic; nothing is yet proven on a live installation.

- Reserve-hold cleanup to one guard (D-0381; #3012-#3020). Exactly one guard protects the reserve: the inverter when the 0x0850 read-back is fresh and matching, otherwise the EMS hold as fallback. Diagnostics now carry one guard block (the duplicate enforcement and floor_hold blocks are gone); the loose hold attributes are removed from the reserve-reason sensor and the dashboard card (it shows `reserve_guard`); the extra restore paths of the hold are cleaned up (tolerant read of the stored `floor_hold`, no save when the record is unchanged, learned data and options kept); the dispatch dead-man is one simple financial timer; regression tests cover an outage and a read-back mismatch with both guards; helper scripts, the fake inverter and the restart-cycle and dashboard-seed checks follow the guard block; the docs (en and nl) are rewritten for the single guard. (#3013, #3014, #3016, #3017, #3019, #3020, #3029, #3030, #3039, #3047, #3048, #3054, #3055)
- The legacy Force Charging helpers are no longer written after a reload or a restart in a rest row, and a new outage reload and restart test (with a control case) covers it. (#3026, #3027, #3028)
- Savings and report fix. The end-of-day battery value is now counted on both sides: `trading_gain` and the missed-value baseline value the end state of charge with one price, a baseline total (cash plus end-SoC value) is sealed per day for self-consumption, and the stale docs wording is fixed. The wear rate is recorded per sealed day and sums over days are consistent (a `sealed_wear_rate_range` helper and attributes on the savings sensors and the net-return sensor). (#3031, #3033, #3034, #3036, #3041, #3043, #3046)
- Wear as marginal cost. A pure marginal wear cost function over expected throughput; a new option `wear_basis` with `current`, `marginal` or `throughput-bound`. The default is `current`, so the default wear value is unchanged. The legacy warranty-cycles option is relabelled as expected technical life (label and description only, no migration, stored values stay). A wear scenario matrix tool (wear basis by annual throughput, on the replay harness) is added. (#3032, #3035, #3037, #3038, #3040, #3042, #3044, #3045)
- Tariff catalogue updates. The statutory 2027 entry records the adoption of the Belastingplan 2027 by the Eerste Kamer (status stays announced). The next-year diagnostics explain why a conditional feed-in bonus (Zonneplan 10 %) shows as unconfirmed (`reason` per field status, `condition_pending_kinds`). Tibber feed-in records the sales fee of 0.0180 EUR/kWh as an assumed 2027 value and the profiles are consistent. (#3049, #3050, #3051, #3052, #3056, #3060)
- Planned battery power sensor and plan rows. The planned battery power sensor shows the power of the executed decision; the modelled self-consume power moves to an estimate attribute. Plan-series rows stay consistent after the self-consume overlay and dwell smoothing. Diagnostics `hold_execution` shows the running hold record's reason. (#3057, #3058, #3059, #3061, #3062, #3063)
- Dispatch-time register naming and docs. `DISPATCH_TIME_REGISTER` is verified: 0x0887 is the one used duration register and the 0x0888 low word is documented as unconfirmed, in the code comment and the docs. (#3018, #3053)
- No change to which registers are written: 0x0850 only by the managed writer, never 0x0712 or 0x084F. The inverter's own 10 % cutoff and the learned data are unchanged. The default wear value is unchanged.

## [1.0.0-beta.79.2]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.79.2.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.79.2.md). All proof is synthetic; nothing is yet proven on a live installation.

- Fix for running charges or discharges that stopped 2.5-5 minutes into a quarter. The dispatch dead-man is 180/150 s, but a run was only re-armed by the quarter refresh, so the dispatch went inactive and the run lost ownership until the next quarter. The minute tick now renews the dead-man of an own admitted run on every tick until its real end, whichever guard holds the reserve, also in the hold-at-zero rest. A lapsed timer is never restarted, and a run without authority, ownership or coherent measurements, or during an outage, is not renewed. No new write site. (#2946)
- The floor hold no longer writes an off/on reset over a run that has just started and is still settling. A fresh enabled dispatch record owns the battery for the ownership claim window; a start that never goes active still gets the hold after that window. (#2946)
- After a Home Assistant restart or an options reload, the open admitted quarter resumes for its rest: at plan power, with the energy figures scaled to the part of the quarter still ahead and no catch-up. A dispatch that still runs is taken over in place; one whose dead-man lapsed during the restart is armed once. Before the first refresh the tick leaves an adopted dispatch alone instead of stopping it. No plan, an outage, a row not admitted or no authority still stops the run. (#2946)
- No change to which registers are written: 0x0850 only by the managed writer, never 0x0712 or 0x084F. The inverter's own 10 % cutoff and the learned data are unchanged.

## [1.0.0-beta.79.1]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.79.1.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.79.1.md). All proof is synthetic; nothing is yet proven on a live installation.

- Fix for a reserve feedback loop with `managed_backup_reserve`. The EMS took the inverter's discharge-cutoff read-back as the physical floor, but in managed mode that read-back is the backup reserve the EMS itself writes to 0x0850. It then added a 4 h load margin on top (target 40 became a reserve of 52.6 %), which caused an unneeded grid charge and could raise the written reserve in steps.
- The physical/protection floor is now always the fixed 10 % (`OWNER_PROTECTION_FLOOR_PERCENT`), never the 0x0850 read-back or the cutoff sensor, also with the option off. In managed mode the EMS reserve equals the target written to the inverter, with no load margin; sensor, LP floor, `battery_plan` and recovery use that one figure. New loop tests show no second write, also after a restart or an options reload.
- Diagnostics: `emergency_reserve.floor_source` is now `hard_minimum` or `configured_minimum` (or `default` when the cutoff is unreadable); `inverter_register` is no longer reported. The cutoff stays visible in `inverter_cutoff_percent`.
- No change to which registers are written: 0x0850 only by the managed writer, never 0x0712 or 0x084F. The inverter's own 10 % cutoff and the learned data are unchanged.

## [1.0.0-beta.79]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.79.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.79.md). All proof is synthetic; nothing is yet proven on a live installation.

- The EMS can manage the inverter backup reserve register 0x0850 itself (new option `managed_backup_reserve`, default OFF). It writes only on a reserve level change, reads back after settling and fails safe: on a mismatch it does not retry and the EMS hold stays. Never below the inverter's permanent protection value (10 % minimum). (#2985)
- Exactly one reserve guard: when the managed reserve read-back is green and fresh, the inverter guards the reserve and the permanent EMS dispatch hold is not used; otherwise the EMS hold stays as the fallback. Kill switch option `inverter_guards_reserve`, default ON. The diagnostics show the active guard (`inverter` or `ems_fallback`). (#2986)
- Register probe read interval is configurable from 60 to 900 s (option `probe_interval`, default 900) on the advanced options step. (#3010)
- Registers 0x0712 and 0x084F are never written. The inverter's own 10 % cutoff and the learned data are unchanged.

## [1.0.0-beta.78]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.78.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.78.md). All proof is synthetic; nothing is yet proven on a live installation.

- Read-only register probe (function code 03 only, optional Modbus hub and unit id on the advanced options step, empty by default, once at start-up then every 900 s, 120 s round budget) with per-block changes in the diagnostics. (#2966, #2967, #2968, #2969, #2970)
- Grid outage: the inverter work mode is a live release source, outage sensors always have a state or a reason, the shadow runs when a detection source is configured, and the phase-voltage listener state is in the diagnostics. (#2947, #2953, #2961, #2982, #2983)
- Plan and reserve: plan and executed floor agree, the reference simulation applies the emergency reserve, and no grid-sourced SoC rise is shown as a hold row without a reason. (#2950, #2951, #2954)
- KNMI weather-warning dataset name verified and its 404 handling pinned. (#2952)
- daily_performance: unsealed reasons, documented gap filling with a missing-quarter count, window actual from statistics, plan snapshot default 16:30. (#2962, #2963, #2964, #2965)
- Diagnostics: `control.device` carries its own read time and age; `execution.device_readback.dispatch_time_s` reads the dispatch time register. (#2981, #2984)
- Decision explanation and next action report a hold at the emergency reserve. (#2988)
- No write to inverter registers 0x0850, 0x0712 or 0x084F. The inverter's own 10 % cutoff, the reserves, the options and the learned data are unchanged.

## [1.0.0-beta.77.1]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.77.1.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.77.1.md). All proof is synthetic; nothing is yet proven on a live installation.

- The dispatch command carries a 180 s / 150 s dead-man renewed every 60 s, with a fail-safe 5/10 min fallback; `deadman_fallback_active` in the diagnostics shows whether the inverter took the short dead-man. (#2946)
- The outage input age comes from `last_reported`, and the diagnostics show age and reason per phase. (#2956)
- The hold is released within seconds from an UNKNOWN outage-source baseline and lapses while a configured source is blind. (#2957)
- `next_action` follows the hold execution record. (#2958)
- No write to inverter registers 0x0850, 0x0712 or 0x084F; the regression test `tests/test_dispatch_deadman_short.py::test_no_inverter_register_0x0850_0x0712_0x084f_is_ever_written` is present and green. The inverter's own 10 % cutoff, the reserves, the options and the learned data are unchanged.

## [1.0.0-beta.77]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.77.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.77.md). All proof is synthetic; nothing is yet proven on a live installation.

### Grid outage

- Outage detection also runs on phase-voltage changes, so a running hold stops within seconds of a confirmed outage and the grid-outage sensor follows the voltage events. No new setting. (#2941)
- Outage discovery uses the states scope also when the SoC entity's registry entry has no device and no config entry (YAML platform with unique id). (#2930, PR #2931)

### Execution

- The explicit-hold floor hold is not released at a quarter boundary while the LP row is stale (bounded grace, none during a confirmed outage). (#2899, PR #2936)
- A release of the EMS's own floor hold records a receipt, so a stale read-back is not treated as foreign. (#2900, PR #2940)
- The charge command clamp uses the planner charge-power margin and the learned limit. (#2901, PR #2942)
- A skipped plan round is retried a limited number of times instead of waiting for the next quarter. (#2924, PR #2934)
- Quarter-boundary bookkeeping is isolated per step so a failing step cannot block the plan refresh; a watchdog forces a refresh when no round ran. (#2923, #2925, PR #2938)
- The post-arm observation timer is cancelled on unload or reload. (#2937, PR #2939)
- The execution trace and the hold execution close each quarter with the SoC of the sample or tick that opens the next one. (#2926, PR #2928; #2927, PR #2929)

### Optimizer

- New option `min_charge_net_benefit_eur` (default 0.02, 0 switches it off) and its pure function. (#2902, PR #2933)
- The per-charge net-benefit gate is applied to planned grid-charge runs; PV and recovery charges are never blocked. (#2907, PR #2944)

### Campaigns and reporting

- A campaign that realised a charge is judged on measured battery energy and is no longer closed as `Canceled 0.00`. (#2904, PR #2935)
- The net-return sensor and the insight report show the cash result and the stored-energy value as separate figures with their sum. (#2906, PR #2932)

## [1.0.0-beta.76]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.76.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.76.md). All proof is synthetic; nothing is yet proven on a live installation.

### Grid outage

- Outage phase-voltage discovery falls back to the state machine when the SoC entity has no entity-registry entry. The diagnostics entry `outage.discovery.scope` then reads `states`. (#2916)
- The options form offers a manual choice of the three phase-voltage sensors for grid-outage detection. All three are needed; empty means automatic discovery. (#2917)

## [1.0.0-beta.75]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.75.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.75.md). All proof is synthetic; nothing is yet proven on a live installation.

### Execution

- A charge run whose first plan row is the current quarter is no longer refused as `opened_too_long_ago` when the takeover happens late in that quarter. It is re-anchored to the next quarter boundary (new outcome `reanchored_next_quarter`), so the charge is written within a quarter. New e2e scenario `charge_write_mid_quarter` and restart-cycle scenario `planned-charge`. (#2893, PR #2895)

### Grid outage

- Phase-voltage discovery for grid-outage detection now searches every device of the same integration entry as the battery, not only the SoC entity's device. The diagnostics carry a new `outage.discovery` summary without entity ids. The EN and NL emergency-power docs are corrected. (#2894, PR #2896)

### Diagnostics

- The financial diagnostics section now shows the reason per unsealed finance day (`unsealed_by_reason`, `unsealed_days`, `seal_pass_blocked_reason`) when no day is sealed yet. Diagnostics only. (#2903, PR #2908)
- Hindsight evaluation records its assumptions also when the day inputs are incomplete. A closed day with at least 90 covered quarters is evaluated with the gap quarters left out and carries `coverage_quarters` and the `partial_coverage` flag. Diagnostics only. (#2905, PR #2912)

## [1.0.0-beta.74]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.74.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.74.md). All proof is synthetic; nothing is yet proven on a live installation.

### Battery wear and life

- Self-adjusting marginal wear cost: the marginal wear value is scaled by a factor from the observed cycles per year, limited by the calendar life. New options `calendar_life_years` (default 15) and `marginal_wear_floor` (default 0.25), and new fields in the wear_cost diagnostics block. The dispatch hurdle stays max(margin, wear), not a sum. (#2871)

### Dispatch

- The hold is mode 1 only for a PV-storing hold behind the mode-1 gate, above the floor refusal and outside an outage; every other hold stays mode 2. Documented per situation; mode-1 behaviour for a 0 W hold is unconfirmed on the device.

### Monitoring

- Quarter battery power and energy come from the battery flow meter, with coverage and a reason and no carried-forward value; the SoC cross-check sets soc_mismatch. (#2855, #2856)

### Fixes after the first notes

- Quarter battery energy prefers the energy-counter delta when both counters are configured. (#2857, PR #2890)
- A floor hold written on an unknown command is released once the known step is a discharge that stays above the floor. (#2865, PR #2887)
- The weather challenger load forecast is remembered and scored under flexible loads. (#2868, PR #2891)
- Grid-outage phase-voltage discovery ignores ovp/uvp protection-limit sensors; only the source search changes. (#2883, PRs #2884 and #2889)
- URL literal removed from dispatch.py. (#2877, PR #2888)

## [1.0.0-beta.73]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.73.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.73.md), with the named synthetic tests per change. All proof is synthetic; nothing is yet proven on a live installation.

### Emergency reserve at a grid outage

- Outage detection: phase voltage default source, configurable work-mode BAD list, grid-outage diagnostics entry. (PR #2833)
- Outage: zero-config phase-voltage source auto-detection with confirmation time. (PR #2845)
- Outage: always-present grid outage binary sensor with source and detection attributes. (PR #2850)
- Outage gate: one 'outage active or suspected' signal that stops all dispatch writes. (PR #2809)
- Replan at once on grid restoration and restore the reserve. (PR #2815)
- Confirmed outage: floor value is the protection floor only (no learned raise). (PR #2821)
- Tag outage quarters and exclude them from settlement and learning. (PR #2831)
- Mark backup behaviour as unconfirmed in the emergency dispatch test fake. (PR #2812)

### Battery wear and life

- Publish the wear cost unit and both unit values in the wear_cost diagnostics block. (PR #2792)
- Split technical expected life from warranty terms: new battery_expected_life_cycles option; warranty terms stay 3110 cycles / 10 years. (PR #2839)
- Diagnostics: flag when the fallback wear value does not use the residual value. (PR #2840)
- Lifetime throughput counter in wear_exposure and an expected life derived from measured cycles per year (display only). (PR #2846)
- Publish battery state of health separately and the wear cost per kWh at nominal capacity (display only). (PR #2848)
- Battery payback and wear default use the net investment of 9,750 EUR (11,000 minus 1,250 subsidy) when the options are unset. (PR #2829)

### Supplier and tariffs

- tariffs_updated must reflect user-confirmed tariffs instead of staying unknown. (PR #2816)
- tariffs_updated must reflect user-confirmed tariffs instead of staying unknown. (PR #2844)
- Plan on published market prices when the supplier series ends early: published quarters replace forecast fills. (PR #2834)
- Replan when published prices replace forecast-filled quarters. (PR #2838)
- Price fill diagnostics: name which horizon quarters are forecast and whether a published source had them. (PR #2814)

### Hold equals execution, reserve floor tolerance, restart burst resume and netting

- Count the reserve floor as reached when the LP plan SoC is within a small tolerance of the write floor. (PR #2813)
- economic_action fallback must not show export when the battery discharge exceeds the grid export. (PR #2807)
- Resume steering within two quarters after the last restart in a restart burst. (PR #2836)
- Add restart_gate.steering_gap diagnostics (gap duration and cause). (PR #2827)
- Netting baseline options: constants, coordinator, runner wiring and keymap. (PR #2793)
- Netting baseline options form fields and translations on the Advanced page. (PR #2808)

### Learning

- Use AC-side battery counters to learn the inverter factor of the efficiency learner and expose source and confidence. (PR #2837)
- Learned battery data from before the counter-based change survive an upgrade. (PR #2849)

### Monitoring and financial validation

- Replace the dead DP-versus-LP comparison block with a daily plan-versus-reality settlement in euros. (PR #2811)
- Settlement (insight.comparison) carries one assumptions block (efficiency, wear, sources) and flags a mismatch. (PR #2832)
- daily_performance: one set of assumptions (efficiency and wear from diagnostics) for planned, actual, baseline and optimum. (PR #2830)
- Pure daily financial row builder and week/month/year/per-version aggregates. (PR #2828)
- Persistent day-history store, sealed at the local day close, 400+ days, survives restart and upgrade. (PR #2835)
- Source cost_without_battery_eur of the finance day row from the measured no-battery counterfactual of the realised window. (PR #2842)
- Diagnostics publish the generation time of the current plan (plan_meta.generated_at). (PR #2847)
- Diagnostics expose the finance day rows and week, month, year and per-version aggregates. (PR #2851)
- daily_performance: run from history plus snapshot directory, report table and chart data, refuse a plan newer than the snapshot. (PR #2852)

### Test drift repairs

- test(upgrade): allow payback_battery unknown without realised benefit. (PR #2843)

## [1.0.0-beta.72.3]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.72.3.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.72.3.md).

### Fixed

- In a hold quarter the battery now stays at 0 kW. Before, a plain hold above the reserve with a house deficit fell back to self-consumption and spent energy meant for dearer quarters. If the hold cannot be executed, the quarter stays self-consumption and the plan reasons say `hold_not_executable`. (PR #2732, Closes #2717). Tests: in `tests/ems/test_hold_quarter_end_to_end.py` `test_ac2_lp_strictly_prefers_keeping_energy_so_the_quarter_stays_at_zero`, `test_ac4_hold_not_executable_models_self_consumption_and_says_so`, `test_ac5_flat_prices_still_choose_self_consumption`, `test_ac8_a_flip_of_hold_executable_resolves_every_time`, `test_ac9_step_has_no_battery_command_stays_pure_and_default_unchanged`, `test_ac4_each_failing_precondition_is_not_executable_with_its_reason`, `test_hold_executable_true_when_all_preconditions_hold`, `test_ac1_ac6_ac7_end_to_end_hold_quarter`, `test_ac7_live_targets_feeds_the_flag_into_the_runner`, `test_ac7_other_select_calls_keep_the_default_false`; in `tests/ems/insight/test_plan_execution.py` `test_executable_hold_quarter_counts_no_hold_divergence`.
- The first export refusal per published net-export quarter is stored and shown in the diagnostics gap report as an `export_not_armed` record, so a planned export that was not executed has its reason on record. Execution stops are stored across restarts. (PR #2734, Closes #2730, Closes #2731). Tests: in `tests/test_export_refusal_records.py` `test_admission_refusal_of_a_net_export_is_recorded_once`, `test_admission_refusal_of_another_intent_is_not_recorded`, `test_every_gate_refusal_is_recorded_with_its_exact_constant`, `test_the_cases_cover_every_refusing_constant`, `test_abandoned_admission_code_is_recorded`, `test_only_the_first_refusal_per_quarter_is_kept`, `test_the_record_dict_is_bounded_and_drops_the_oldest`, `test_the_note_never_raises`, `test_round_trip_through_the_counters_block`, `test_corrupt_or_missing_refusals_restore_as_empty`, `test_refusals_appear_in_the_diagnostics_gap_report`, `test_gate_hook_fires_through_a_real_refresh`, `test_admission_hook_fires_through_a_real_refresh`; in `tests/test_execution_stop_evidence.py` `test_stops_round_trip_through_the_counters_block`, `test_empty_limited_by_and_missing_stops_restore`, `test_persisted_stops_are_bounded`, `test_stand_alone_charge_quarter_survives_its_first_physical_tick`.
- The options steps no longer lose the Frank Energie entry id: it is kept from the entry data across every step and upgrade. (PR #2741, Closes #2737). Tests: in `tests/test_options_sources_keep.py` `test_frank_id_in_entry_data_is_not_shadowed_by_empty_dropdown`, `test_flag_only_key_ignores_empty_value_but_honours_the_flag`.
- The Frank Energie 2027 profile only gets `purchase_markup` and `fixed_monthly` from a primary published source; until then it is reported as not ready and never copies the 2026 values. (PR #2742, Closes #2736). Tests: in `tests/ems/test_tariffs_status_check.py` `test_frank_2027_is_not_ready_while_markup_and_monthly_fee_are_unpublished`, `test_frank_2027_values_never_copy_2026_unless_confirmed_from_source`.
- `quarter_decision` now reports the plan row's action when the plan row holds, so the decision and the plan series agree. (PR #2743, Refs #2738). Tests: in `tests/ems/test_hold_quarter_end_to_end.py` `test_2738_decision_action_equals_series_action_for_holds`, `test_2738_genuine_self_consume_stays_self_consume`, `test_2738_held_row_only_rewrites_the_not_executable_zero_kw_self_consume`.

### Added

- New owner option `emergency_reserve_allow_load_below_target` (default off). When on, the reserve may be sized on the expected load below the level target. Off keeps the level target as a floor (beta.72.2 behaviour). (PR #2733, Closes #2724). Tests: in `tests/ems/test_emergency_reserve_sizing.py` `test_default_off_low_load_gives_the_level_target`, `test_allow_load_below_target_uses_the_load_need`, `test_allow_load_below_target_keeps_the_target_when_load_needs_more`, `test_allow_load_below_target_never_below_the_physical_floor`; in `tests/ems/test_emergency_reserve_runtime.py` `test_the_load_below_target_option_reaches_sizing_and_diagnostics`.
- The netting headroom resolver accepts a dated manual baseline plus the statistics delta since its date (source `baseline`). Not active by default: the runner passes no baseline yet, so behaviour is unchanged until the baseline options (#2774, #2775, not in this release) exist. (PR #2787, Closes #2773). Tests: in `tests/ems/test_netting_headroom.py` `test_baseline_plus_delta`, `test_baseline_outside_period_ignored`, `test_statistics_basis_row_beats_baseline`, `test_baseline_partial_coverage_is_reliability_partial`.
- The tariff status check reports next-year readiness for every supplier in the catalogue; diagnostics key `tariff_status_check_all`, the existing `tariff_status_check` is unchanged. (PR #2784, Closes #2768). Tests: in `tests/ems/test_tariffs_status_check.py` `test_all_suppliers_ready_and_incomplete_are_told_apart`, `test_all_suppliers_are_not_ready_while_statutory_fields_are_unconfirmed`, `test_all_suppliers_without_next_year_profile_is_no_profile`, `test_all_suppliers_follow_the_year_rule_and_need_local_today`, `test_all_suppliers_match_the_single_check_for_the_bundled_catalogue`, `test_all_suppliers_diagnostics_block`; in `tests/test_diagnostics.py` `test_diagnostics_price_block_carries_the_all_supplier_check`.

### Changed

- The diagnostics `warranty_terms` block shows the residual value the wear calculation really uses, with its source. (PR #2744, Closes #2735). Tests: in `tests/ems/optimizer/test_wear_derivation.py` `test_warranty_terms_residual_matches_the_calculation`.
- The diagnostics record, per executed explicit hold quarter, the written command, the read-back power and the SoC (last 96 quarters). (PR #2745, Closes #2718). Tests: in `tests/test_hold_execution_diagnostics.py` `test_entry_has_all_fields_and_means_the_readbacks`, `test_quarter_change_closes_the_entry`, `test_buffer_keeps_96_and_drops_the_oldest`, `test_held_boundary`, `test_missing_readback_is_null_never_derived`, `test_coordinator_feeds_log_and_diagnostics_block`, `test_coordinator_ignores_hold_that_was_not_written`, `test_refresh_explicit_hold_row_feeds_the_log_through_the_tick`, `test_refresh_explicit_hold_row_closes_on_quarter_change`.
- Diagnostics: `configured_min_soc_percent` is split. The plan block and the usable-energy sensor attribute publish `resolved_floor_percent` (the floor the plan and writer use); the reserve block publishes the manual option as `manual_min_soc_stored_percent`. Display only; no floor behaviour changes. (PR #2746, Closes #2740). Tests: in `tests/test_diagnostics_reserve_min_soc.py` `test_three_distinct_floor_values_land_under_distinct_names`.
- Hold divergence also trips on a sustained battery power deviation in a hold quarter, not only on grid flow. (PR #2747, Closes #2739). Tests: in `tests/ems/insight/test_plan_execution.py` `test_hold_sustained_small_discharge_is_battery_divergent`, `test_hold_noise_is_not_battery_divergent`, `test_hold_alternating_flow_counts_by_absolute_power`, `test_hold_power_counter_resets_between_quarters`, `test_hold_quarter_without_samples_stays_unmeasured_not_divergent`.
- The plan-execution trace carries, per closed quarter, the planned action, import price, SoC at start and end, and whether a command was written. (PR #2751, Closes #2748). Tests: in `tests/ems/insight/test_plan_execution.py` `test_new_trace_fields_default_to_none`, `test_action_price_soc_and_command_flag_land_on_the_trace`, `test_soc_does_not_leak_into_the_next_quarter`, `test_command_with_none_power_is_not_written`; in `tests/ems/test_plan_execution_runner_wiring.py` `test_closed_trace_carries_action_price_and_soc`, `test_price_comes_from_the_problem_import_price`, `test_failing_reads_leave_none_and_do_not_raise`, `test_non_finite_soc_is_dropped`.
- A sub-minimum export quarter is shown as self-consumption / PV pass-through, with its reason, in the plan series. (PR #2752, Closes #2749). Tests: in `tests/test_lp_plan_series.py` `test_a_192_step_plan_gives_192_rows_with_exactly_the_twelve_keys`, `test_sub_minimum_export_is_self_consume_with_its_reason`, `test_sub_minimum_export_current_quarter_gives_negative_self_consume_kw`; in `tests/dashboard/test_plan_section.py` `test_upcoming_shows_a_sub_minimum_export_as_self_consume_from_real_rows`.
- The last 96 executed quarters are persisted and shown in the diagnostics as `quarter_history`. (PR #2753, Closes #2750). Tests: in `tests/ems/insight/test_evidence_sections.py` `test_history_entry_has_every_field_and_unmeasured_is_null`, `test_history_entry_planned_kw_is_kwh_over_a_quarter_hour`, `test_runner_writes_one_history_row_and_replaces_on_repeat`; in `tests/test_diagnostics.py` `test_quarter_history_block_shape_with_and_without_a_store`; in `tests/test_ems_evidence_store.py` `test_recent_quarter_history_bounds_orders_and_keeps_newest`, `test_recent_quarter_history_survives_flush_and_reload`.
- Diagnostics `insight.missed` falls back to the stored daily evaluation when no in-memory report exists, and states a reason when no figure exists. (PR #2762, Closes #2755). Tests: in `tests/ems/insight/test_report.py` `test_missed_falls_back_to_the_stored_evaluation`, `test_missed_memory_report_wins_over_the_stored_record`, `test_missed_stored_not_computed_gives_its_reason`; in `tests/test_diagnostics.py` `test_insight_missed_reads_stored_evaluation_when_memory_is_empty`.
- The netting headroom lower bound uses a p90 of the daily export, and a successful lower bound reports its own reason `lower_bound_used`. (PR #2785, Closes #2769). Tests: in `tests/ems/test_netting_headroom.py` `test_lower_bound_reason_is_lower_bound_used`, `test_empty_coverage_keeps_no_row_at_period_start`; in `tests/test_diagnostics.py` `test_insight_netting_headroom_fallback_shows_reason`.

### Test and CI

- Netting headroom is proven one minute before and at the turn of the year 31-12/1-1, and unconfirmed 2027 tariffs mask only 2027 quarters. (PR #2783, Closes #2770, Closes #2771). Tests: in `tests/ems/test_netting_headroom.py` `test_headroom_one_minute_before_new_year`, `test_headroom_zero_at_new_year`, `test_restart_at_midnight_is_stateless`; in `tests/ems/financial_validation/test_netting_horizon_crossing.py` `test_unconfirmed_2027_masks_only_2027_quarters_in_bridge`, `test_unconfirmed_2027_block_does_not_depend_on_the_window_start`.
- Profitable grid charging is not blocked by the default profit threshold and margins; below break-even it stays blocked. (PR #2786, Closes #2772). Tests: in `tests/ems/test_optimizer_margins.py` `test_default_margins_allow_charging_above_break_even`, `test_default_margins_block_charging_below_break_even`.
- Restart-cycle and dashboard e2e harness: the Solcast stub PV curve is pinned to one instant shared with the price seed, and a redirected switch write keeps its own direction (a stop is no longer sent as `turn_on`). Test seam only; no production behaviour changes. (PR #2763, Refs #2723). Tests: in `tests/test_write_targets.py` `test_switch_write_keeps_its_direction`, `test_only_switch_directions_are_kept`, `test_harness_mapping_sends_a_stop_as_a_stop`; in `tests/test_dashboard_e2e_harness.py` `test_seed_pins_now_on_the_pv_curve_whatever_the_hour`, `test_seed_shifts_prices_and_pv_from_one_instant`, `test_solcast_stub_without_a_shift_follows_the_wall_clock`, `test_solcast_stub_reads_the_shift_from_its_entry`.
- Tests only: the Frank-shaped 2026/2027 boundary keeps the safe fallback, the feed-in mark-up is added and the feed-in fee deducted, an unconfirmed bonus never counts, and the fixed monthly fee is not double-taxed and missing is not zero. (PR #2782, Closes #2764, Closes #2765, Closes #2766). Tests: in `tests/ems/test_tariffs_calculator.py` `test_frank_boundary_2027_keeps_safe_fallback`, `test_frank_boundary_2027_missing_terms_are_flagged_not_zero_filled`, `test_feed_in_markup_is_added_not_deducted`, `test_feed_in_fee_per_kwh_is_deducted`, `test_unconfirmed_bonus_never_counts`, `test_fixed_monthly_incl_vat_not_double_taxed`, `test_fixed_monthly_missing_is_not_zero`.
- New script `scripts/tariff_source_watch.py`: a tariff source watch for five suppliers that flags unconfirmed changes (`unconfirmed_change`, `unreadable`) and never modifies the registry. A script outside the integration; no production behaviour changes. (PR #2789, Closes #2767). Tests: in `tests/test_tariff_source_watch.py` `test_unchanged_pages_give_no_findings`, `test_extract_amounts_ignores_script_and_reads_labels`, `test_changed_amount_is_unconfirmed_change_and_registry_untouched`, `test_unfetchable_page_is_unreadable`, `test_page_without_amounts_is_unreadable_not_guessed`, `test_missing_single_amount_is_unreadable_only_for_that_kind`, `test_rounded_page_amount_is_not_a_change`, `test_real_registry_lists_all_five_suppliers_and_is_not_modified`, `test_main_exit_zero_without_findings`, `test_integration_has_no_http_client`.

## [1.0.0-beta.72.2]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.72.2.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.72.2.md).

Hotfix on 1.0.0-beta.72.1. No other change.

### Fixed

- Emergency reserve sizing (PR #2726, Closes #2723). The level target is now a floor: the reserve is `max(target, needed)` instead of `min`, so expected load may raise the reserve but never lowers it. Targets (the option values): winter 40 %, normal 30 %, elevated 60 %, storm 80 %, announced 100 %. Before the fix the active reserve in winter was 18 % with `percent_basis` load while the target is 40 %. The learned suggestion stays load-only. EN and NL docs are updated.
- Tests: in `tests/ems/test_emergency_reserve_sizing.py` `test_basis_load_clamped_to_max_soc_is_cap`, `test_basis_target_when_the_load_need_is_below_the_target`, `test_basis_load_when_the_load_needs_more_than_the_target`, `test_low_load_gives_the_level_target`, `test_risk_window_low_load_gives_the_level_target`, `test_load_above_the_target_raises_it`, `test_custom_option_value_is_respected`, `test_never_below_the_physical_floor`; in `tests/test_floor_hold_reserve_floor.py` `test_winter_low_load_reserve_plan_and_hold_agree`. Existing reserve tests were adjusted to the new rule.

## [1.0.0-beta.72.1]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.72.1.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.72.1.md).

Hotfix on 1.0.0-beta.72. No other change.

### Fixed

- Reserve gate deadlock after a restart (PR #2720, Refs #2508). With the emergency reserve on, the gate stayed closed after a restart: without a plan the runner did not know the SoC, so the reserve attempt (`async_prepare`) never ran and no plan was ever built (fallback `plan_missing`). The bridge now falls back to the measured SoC while the plan is missing. `emergency_reserve.enabled` in the diagnostics follows the option (reason `gate_closed` or `no_decision`, never `reserve_disabled`).
- Logging: a skipped plan round logs a WARNING, and an ERROR with the reason from the third round in a row. An isolated exception while building the plan logs an ERROR with a stack trace from the third refresh in a row. No Home Assistant repair or notification is added.
- Tests in `tests/test_reserve_gate_deadlock.py`: `test_restart_with_reserve_on_opens_the_gate_and_builds_a_plan`, `test_real_runner_and_bridge_use_the_measured_soc_without_a_plan`, `test_real_runner_attempts_the_reserve_while_the_gate_is_closed`, `test_skipped_rounds_log_warning_then_error`, `test_isolated_plan_exception_logs_error_with_trace_when_it_persists`.

## [1.0.0-beta.72]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.72.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.72.md). Evidence per gate point: [`docs/ems-ng/RELEASE_GATE_BETA72.md`](docs/ems-ng/RELEASE_GATE_BETA72.md).

Release: published as a full release (`release.yml` dispatched with `prerelease=false`). The line has no open issues: #2482, #2544, #2557, #2558, #2559, #2576, #2577, #2578, #2579 and #2580 are part of this release.

### Reserve enforced physically (gate point 1)

- Gate plan and battery commands until the emergency reserve attempt completes after a restart (#2522).
- Floor hold: write a 0 kW hold when the LP command is unknown and SoC is within the re-arm margin of the floor (#2598).
- Drop the manual minimum SoC from the physical floor when the automatic reserve is on, and show it as ignored in diagnostics (#2513, #2583).
- Clamp the battery plan trajectory and make plan projection and minimum SoC forecast read the single resolved floor (#2573, #2581, #2586).

### One shared export rule, no shadow evidence in active mode (gate point 2)

- The planner bounds battery export at 0 for any closed gate reason; execution refuses a `net_export` with the gate's own reason (#2572, #2564).
- The extended dispatch gate no longer requires shadow evidence in active control mode (#2554).

### Options steps keep settings and keys (gate point 3)

- Shared keep-on-absent merge helper with an explicit clear checkbox and a guard that never stores the redaction marker (#2570).
- Emergency, battery, grid, solar, EV, boiler, airco, control, economics, supplier, supplier_advanced, advanced and supplier_terms steps keep stored values when a field is absent (#2556, #2584, #2588, #2593, #2600).

### Winter reserve reaches the planner (gate point 4)

- The season level reaches the sizer, so steps outside a risk window keep the winter target; the season is per LP step and a change re-plans with a dwell (#2547, #2560, #2567).

### Wear only on extra throughput, plus the export threshold (gate point 5)

- Wear cost derived from investment, warranty cycles and residual value, charged once per cycle, with an options step (#2568, #2597).
- Export margin on battery-sourced export in the LP objective, as a documented option, plus a capped forecast-uncertainty margin; self-consumption wins ties (#2549, #2569, #2590, #2563, #2574).

### Netting and tariffs

- Planned export consumes the netting headroom, in the bridge and the runner snapshot (#2555); test on the 2027 switch and the 2026 DST changes (#2546).
- One consistent VAT basis and value for a supplier's 2026 feed-in and purchase markup (#2548).
- A partial year ledger gives netting headroom 0, so export is valued at the feed-in price; a full year keeps using the balance (#2578).
- `insight.year_totals` reports a reason per import and export meter (statistics missing, no row at the start of the year, not configured) (#2579).
- New optional setting `netting_ytd_balance_kwh`: a manual year-to-date netting balance, used only when the statistics are missing and only in 2026 (#2580).

### Dashboard

- Remove the `dashboard_modified` repair, clear stale ones at setup, report the dashboard state in diagnostics, and keep the one-time started listener (#2596).
- No cards or references for sensors that deliberately do not exist (#2511).

### Diagnostics

- New report-only `emergency_reserve.floor_hold` block (armed, threshold, floor, last write, last reason and a counter and flag for SoC within the margin without a hold) (#2540, #2561).
- `emergency_reserve` reports `configured_min_soc_percent`, `inverter_cutoff_percent`, `inverter_cutoff_entity_class` and `binding` separately; `floor_source` is `inverter_register` only when the read inverter cutoff binds (#2520, #2565).
- `wear_cost` block and wear counter on the shared value, one leg only (DC discharge) (#2599).
- New `plan_execution.hold_divergence`: per day, the number of quarters without a battery command in which plan and reality diverge (#2482); fields in `docs/ems-ng/QUARTER_WATCH_FIELDS.md`.
- New `wear_cost.time_bound`: equivalent full cycles per year against the time-bound warranty limit, display and flag only (#2559).
- The live status and the lifecycle mark carry the measured battery-side campaign total (`campaign_battery_kwh`, `campaign_battery_measurable`, mark `battery_kwh`) (#2576).
- The campaign booking report is judged on the battery side (`booked_battery_kwh`, `basis`), with a parity test (#2577).
- Per-quarter campaign booking rows reconciled against measured kWh; `net_value_eur` beside the gross expected value; the price-blind battery advice is removed (#2490, #2492, #2512).

### Wear, accounting and planning

- Measure battery charge and discharge per quarter from every power sample; count measured throughput in the net return steps and unplanned quarters in the wear counter; keep throughput in sealed days; parity test (#2575, #2587, #2582, #2589, #2591).
- Plan quarters without a battery command as natural self-consumption (#2585, #2592); the load champion is scored on base load so the forecast reliability sensor can fill (#2514).

### Reserve and own run

- A running `net_export` run is stopped when the reserve rises above its volatile cutoff; the floor hold takes over. A lowered floor never changes a running run (#2544).

### Tools and tests

- Offline tool `tools/daily_performance.py`: planned versus actual net cost per 24 h window, with the hindsight optimum; see `docs/DAILY_PERFORMANCE.md` (#2557, #2558).
- Repair of stale tests after integration (insight purity, floor source, docs tables, matrix harness for the reserve gate, registry index sha); no behaviour change (#2571, PR #2610).

- Synthetic scenario-comparison harness with an optional replay mode (#2562, #2566).
- Test files per gate point are listed in `docs/ems-ng/RELEASE_GATE_BETA72.md`.

### Usage-dependent battery wear; the stored wear option is a floor (#2624)

- The plan takes the derived, usage-dependent marginal wear as the source. The stored `battery_throughput_cost_eur_per_kwh` is now only a floor: `value = max(derived, floor)`. A stored 0.0 has no effect, and clearing the option returns to the derived value. No new option and no config-entry migration; stored values are unchanged.
- Documented defaults and unit: an installation investment of 11000 EUR (inverter and installation included, hybrid boiler excluded; an upper bound for the module cost) and a rated life of 10000 cycles at 22.8 kWh give about 0.0241 EUR per kWh throughput, with charge and discharge each counted and wear once per cycle. These are defaults the user can change; the unit is EUR per kWh throughput everywhere.
- Warranty terms are sourced from the AlphaESS SMILE-G3 EU warranty conditions: years (10), throughput (3.11 MWh per kWh) and end capacity (70 %) are `confirmed`; residual value (40 %) and product family are `assumption`. Residual value (economic) and end-of-warranty capacity (physical) are kept apart.
- The option label and description (EN and NL), `docs/en/configuration.md`, `docs/nl/configuration.md` and `docs/ems-ng/LP_SETTINGS.md` now say floor instead of override (#2624).

### Wear correction: defaults, floor and provenance (gate point 10)

- Defaults of the derived wear cost: investment 11000 EUR, 10000 warranty cycles, residual value 0 %, giving about 0.0241 EUR per kWh throughput, counted once per cycle. The stored `battery_throughput_cost_eur_per_kwh` is only a floor (#2621, #2679, #2703); `parameter_provenance.wear` names the source (#2621).
- Diagnostics `wear_cost` explains source, floor and warranty terms; the user-entered warranty cycles are an `assumption` (#2623, #2710). The option texts, docs and notes say floor instead of override (#2624, #2707).
- Pure usage-dependent marginal wear model with a learned usage ratio, fed into every wear reader (#2620, #2632, #2622, #2698).
- Calendar-ageing report and expected remaining life; the calendar share of 0.3 is an assumption, not a measurement (#2635, #2711).
- Tests pin the winter reserve and the wear value after a restart and on an idle day (#2643, #2712). Options keep-tests cover the winter window and the wear floor fields (#2638, #2708).

### Netting headroom resolver and settlement period (gate point 11)

- Pure netting headroom resolver, wired into the runner and the bridge so the headroom drives the planner (#2667, #2669, #2685, #2700).
- Optional netting settlement period start (#2668, #2689).
- Diagnostics show the headroom source, period, reliability and fallback, and the netting budget with a bridge-level `partial_year` test (#2670, #2704, #2646, #2694).

### Price watch, replan and price sensors (gate point 12)

- Generic `PriceWatch` with per-day content signatures, wired into the coordinator for every price source; a new price day or a corrected price triggers a replan (#2659, #2661, #2673, #2697).
- Retry once after the remaining wait when the planner rejects a price event inside the 60 s window (#2660, #2675).
- Diagnostics `price.watch` and `plan.last_replan` (#2662, #2705).
- `next_day_available` is defined per target day in both price paths; a missing current quarter names its own reason and the add-time window is pinned (#2658, #2663, #2664, #2687, #2690).

### 2027 supplier terms (gate point 13)

- Complete the 2027 supplier terms in the registry with sources; unpublished values stay unconfirmed and unpriced (#2647, #2681). Registry hygiene for confirmed components (#2640, #2676).
- A confirmed statutory year from 2027 needs a source and a matching quoted value (#2651, #2702); generic 2027 completeness test over every bundled profile (#2652, #2701).
- Tariff gate and fallback tests run over every supplier and contract of the bundled registry; unconfirmed markup keeps reserve recovery and blocks arbitrage (#2654, #2706, #2649, #2671).
- Year-transition tests with real calculator tariffs and a restart around the new year (#2648, #2672).
- Daily local next-year tariff status check in diagnostics (#2653, #2692); dashboard safe-fallback card while tariffs are unconfirmed (#2650, #2666).

### No Home Assistant repair issues for tariffs (gate point 14)

- The registry-update repair issue and the tariff-notice repair issues are removed and leftovers are deleted at startup; no Home Assistant notification is created (#2655, #2656, #2686, #2691).

### Floor hold and hold rows (gate point 15)

- The floor hold arms on an SoC change inside the margin, also between quarter ticks (#2677, #2693).
- An explicit LP hold row above the floor is executed with a volatile dispatch hold; a hold that is not executed is modelled as `self_consume` in the plan row and the sensor (#2629, #2665, #2627, #2633, #2628, #2642, #2630, #2682).
- Restart and idle cases, a scenario test and an LP-intent basis for `battery_plan` (#2636, #2684, #2631, #2695, #2634, #2696).
- Winter reserve: configurable winter window (start and end month) in the options flow and the reserve runtime, per-step levels, the winter-season decision in diagnostics, and tests for every level and the never-zero floor (#2616, #2626, #2617, #2674, #2618, #2678, #2619, #2680, #2639, #2657).
- Round-trip efficiency is equal in sensor, diagnostics and LP input, also after a restart (#2615, #2625, #2637, #2644).

### CI and test repairs (gate point 16)

- Tests only, plus a None guard: repairs of integration drift on the line (PRs #2610, #2613, #2683, #2688, #2699, #2709, #2713, #2714). CI image pulls use the public ECR mirror with retry (PRs #2614, #2645).

### Merged PR and issue index

Every merged PR of the line with the issue it closes (PR #2611 and #2601 are the earlier release-docs PRs for #2571; this integration step supersedes them).

- PR #2713: no issue
- PR #2714: no issue
- PR #2703: #2621
- PR #2710: #2623
- PR #2712: #2643
- PR #2705: #2662
- PR #2711: #2635
- PR #2707: no issue
- PR #2708: #2638
- PR #2709: no issue
- PR #2706: #2654
- PR #2704: #2670
- PR #2698: #2622
- PR #2702: #2651
- PR #2701: #2652
- PR #2700: #2669
- PR #2697: #2661
- PR #2699: no issue
- PR #2681: #2647
- PR #2692: #2653
- PR #2696: #2634
- PR #2683: #2660
- PR #2695: #2631
- PR #2693: #2677
- PR #2691: no issue
- PR #2694: #2646
- PR #2690: #2664
- PR #2688: no issue
- PR #2679: #2621
- PR #2685: #2667
- PR #2689: #2668
- PR #2687: #2658
- PR #2686: #2656
- PR #2684: #2636
- PR #2680: #2619
- PR #2682: #2630
- PR #2678: #2618
- PR #2676: #2640
- PR #2675: #2660
- PR #2674: #2617
- PR #2673: #2659
- PR #2672: #2648
- PR #2671: #2649
- PR #2657: #2639
- PR #2666: #2650
- PR #2665: #2629
- PR #2645: no issue
- PR #2644: #2637
- PR #2642: #2628
- PR #2633: #2627
- PR #2632: #2620
- PR #2626: #2616
- PR #2625: #2615
- PR #2614: no issue
- PR #2613: no issue
- PR #2612: #2580
- PR #2607: #2576
- PR #2610: no issue
- PR #2611: #2571
- PR #2609: #2557, #2558
- PR #2608: #2544
- PR #2606: #2578, #2579
- PR #2605: #2559
- PR #2604: no issue
- PR #2603: #2482
- PR #2601: #2571
- PR #2599: #2553
- PR #2600: #2526
- PR #2598: #2542
- PR #2597: #2552
- PR #2592: #2481, #2483
- PR #2596: #2594, #2595
- PR #2593: #2525
- PR #2591: #2498
- PR #2590: #2538
- PR #2589: #2497
- PR #2587: #2494, #2496
- PR #2588: #2524
- PR #2586: #2507
- PR #2585: #2479, #2480
- PR #2584: #2523
- PR #2583: #2506
- PR #2582: #2495
- PR #2581: #2505
- PR #2575: #2493
- PR #2573: #2504
- PR #2574: #2550
- PR #2572: #2519
- PR #2570: #2521
- PR #2569: #2534
- PR #2568: #2551
- PR #2567: #2545
- PR #2563: #2535
- PR #2565: #2520
- PR #2566: #2539
- PR #2564: #2518
- PR #2560: #2543
- PR #2561: #2540
- PR #2556: #2515, #2516
- PR #2562: #2536
- PR #2555: #2527, #2530
- PR #2554: #2517
- PR #2549: #2533
- PR #2548: #2528, #2531
- PR #2547: #2541
- PR #2546: #2529
- PR #2514: #2501, #2502
- PR #2522: #2508, #2509, #2510
- PR #2513: #2503
- PR #2512: #2499
- PR #2511: #2500
- PR #2491: #2484
- PR #2492: #2485
- PR #2490: #2486
- Also referenced without being closed: #2641 (CI image pull retry, PR #2645), #2655 (PR #2691), #2663 (PR #2690).

## [1.0.0-beta.71]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.71.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.71.md).

Release: #2457 is resolved by publishing beta.71 as a full release (`release.yml` dispatched with `prerelease=false`), so HACS and the update entity name it as the latest version. The workflow is unchanged.

### Fixed

- Keep the learned round trip over a learning round without valid windows (#2441, issue #2434).
- Cap the stored-energy valuation in the net-return ledger at price x one-way efficiency and the plan's terminal value (#2442, issue #2403).
- Derive tomorrow availability and reason in the own-led price forecast (#2443, issue #2437).
- Name the real export basis on the export price sensor under netting (#2446, issue #2435).
- Scale the floor-hold rearm margin by maximum discharge power and tick length (#2448, issue #2439).
- Clear the `fqp_no_longer_needed` repair once the user has dismissed it (#2463, issue #2458).
- Describe `self_consume` quarters as discharge for own use in the decision explanation (#2464, issues #2450, #2455, #2456).
- Recognise the real mode-1 dispatch label by number in `dispatch_mode_of` (#2470, issue #2459).
- Loosen the AlphaESS recogniser to the documented dispatch modes and make version sensors informational (#2466, issue #2451).
- Close the planner's battery-export bound whenever `allow_battery_export` is off, in every control mode, and report what closed it under `battery_export_plan_gate` in the control diagnostics (issue #2476).
- Refuse a Live `net_export` in `authorize_export` with `battery_export_not_allowed` when `allow_battery_export` is off; planner and execution share one rule (issue #2477).

### Added

- Expose why the forecast reliability sensor is unknown (#2444, issue #2436).
- Make the three 'today' house-load totals traceable: name baseline, adapted and sensor totals in `battery_plan.forecast.today` (#2445, issue #2404).
- Record a reason for planned grid-charge quarters that never opened (#2447, issue #2438).
- Add `sample_days` and `needed_days` to `payback_battery` attributes while history is insufficient (#2465, issue #2452).
- Diagnostics: bounded, privacy-safe log summary of the integration's own warnings and errors, with an error counter (#2471, issue #2460).
- Scored-quarter diagnostics for the load forecast error trend (#2467, issue #2453).

### Tests and CI

- Restart round-trip test for the load forecast error trend (#2467, issue #2453).
- Options-flow menu walk test: every step opens, submits unchanged, saves stable options and writes no inverter setting (#2473, issue #2449).
- CI alignment fixes (#2469, #2474).

### Documentation

- CHANGELOG documents the removal of `emergency_next_change` and the conditional `payback_total` (#2468, issue #2454).

### Removed

- The `emergency_next_change` sensor (`sensor.alpha_ems_emergency_next_change`) was retired in 1.0.0-beta.70. Its information is now in the `next_change_at` and `next_change_reason` attributes of the emergency reserve reason sensor (`sensor.alpha_ems_emergency_reserve_reason`).

### Changed

- The `payback_total` sensor is created only when at least two devices have an investment amount (already the case since 1.0.0-beta.70).

## [1.0.0-beta.70]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.70.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.70.md).

Learning chain (#2425, #2424, #2428, #2429, #2430): efficiency resolved with the configured value as anchor, a last-trusted value, age and expiry; the daily battery job uses the 7-day window round trip; the last trusted round trip is persisted and used by the planner; a restart and upgrade regression suite covers every self-learning component; new diagnostics `learning.learners.*` and `battery_efficiency.resolved.last_trusted_age_days` / `not_used_reason`. Tests only: #2427.

### Fixed

- Fix (#2418): the planner no longer plans battery export while export is refused.
- Fix (#2422): the own 0 kW floor hold is released while SoC is above the floor and the admitted action is not executed.
- Fix (#2396): a charge that hits the load guard is reduced or paused instead of stopping the row.
- Fix (#2373): the dead-man expected end.
- Fix (#2413): the load and PV forecast-error trends now get samples.
- Fix (#2333): `self_consume` battery discharge shows in upcoming actions.
- Fix (#2408): padded price quarters no longer copy the import price as the export price.

### Added

- Charge headroom margin and ceiling flag (#2393); catch-up request capped at the inverter ceiling (#2379).
- Persisted last execution stop and stop tick (#2407).
- Bounded learning of power limits, forecast bias and reserve raise; inverter class detection and loss model (#2419, #2414, #2421).
- Supplier terms step offers the next upcoming tariff profile (#2349).

## [1.0.0-beta.69.1]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.69.1.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.69.1.md).

Patch release on top of 1.0.0-beta.69.

### Fixed

- Fix (#2360, PR #2365): the charge load guard reduces the charge power, or pauses the charge for one tick, instead of stopping the whole row. A paused row keeps its ownership and resumes when the load drops.
- Fix (#2366, PR #2370): the dead-man check judges the timer against the expected end of the last duration write (write time plus written minutes), within a 60 second tolerance.

## [1.0.0-beta.69]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.69.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.69.md).

1.0.0-beta.68 was never published, so this release also carries everything listed under 1.0.0-beta.68 below. The minimum Home Assistant version is 2025.6.0.

### Fixed

- Fix (PR #2260): discharge and export rows, not only charge rows, are blocked in forecast-priced quarters.
- Fix (PR #2252): in own mode the reserve recovery charge starts when SoC is below the reserve floor, without waiting for the LP recovery streak.
- Fix (PR #2250): an options-update reload of the config entry counts as a warm restart, so the LP steers again within two plan cycles.
- Fix (PR #2251): the minimum-SoC forecast sensor uses the real reserve floor, not the hard minimum.
- Fix (PR #2246): orphaned expected-boiler and expected-heating/cooling sensor registrations are cleaned silently when their option is off.
- Fix (PR #2263): the legacy informational battery plan no longer contradicts the real quarter decision in diagnostics and attributes.
- Fix: `reserve_pct` on `lp_plan_series` shows the write floor, consistently with the sensor helper `_plan_reserve_pct`.

### Safety

- Safety (PR #2244): no write path sends a dispatch cutoff below the known inverter cutoff. The inverter's own cutoff is only read, never written or lowered.
- Safety (PR #2247): the own floor hold is re-asserted right after load, so the hold gap during an HA restart no longer depends on the first physical tick.

### Features

- Feature (PR #2259): the own price source is polled every 15 minutes after 15:00 until tomorrow is complete.
- Feature (PR #2261): one debounced plan refresh is requested when the own price source stores a new price day.
- Feature (PR #2245): the generated 'Upcoming actions' card shows the expected SoC and the reserve level.

### Diagnostics

- Diagnostics (PR #2262): reserve-shortfall diagnostics compare SoC with the current step floor and the level target.
- Diagnostics (PR #2253): a stopped or replaced campaign records why its dispatch keeps running, and why booking skips energy.
- Diagnostics (PR #2248): every silent fall-through in the start branch has an explicit refusal reason.
- Diagnostics (PR #2264): the diagnostics counters that must survive an HA restart are persisted.

### Tests and CI

- Test (PR #2258): regression test that a thin-spread night charge is admitted with default options and blocked with margin 0.05.
- Harness (carried from the beta.68 branch): the e2e harness follows the trial control mode, onboarding requirements, a pycares pin below 5, the dashboard check against the seeded profile, and an optional FQP repair notice in the restart-cycle checks.

## [1.0.0-beta.68]

Never published; included in 1.0.0-beta.69.

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.68.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.68.md).

### Fixed

- Fix (#2213, PR #2216): a partial submit of the advanced options step no longer wipes the meter and learned-override values.
- Fix (#2195, PR #2217): negative feed-in keeps curtailment off under `ems_lp`, reports why, and is tested for avoidance by other means.
- Fix (#2225, PR #2228): the restart marker is refreshed on the 60 s safety tick, so a restart that crosses a quarter boundary is still warm.
- Fix (#2236): the declared minimum Home Assistant version is now 2025.6.0, the first core whose `async_register_admin_service` accepts `supports_response` (used by the contract-comparison service). Older cores could not set up the integration.

### Safety

- Safety (#2229, PR #2235): the last read-back inverter discharge cutoff is persisted in the EMS store. The cutoff is only read, never written.
- Safety (#2186, #2187, PR #2222): the emergency reserve diagnostics show whether the percentage comes from the level target, the expected load, the floor or the cap, and list unavailable sources.

### Features

- Feature (#2196 to #2199, #2202 to #2205, PR #2207 to #2210, #2219): the 2027 regime and tariff gate. The registry audit pins the 2027 supplier profiles, a pure tariff-gate state (regime, status, safe behaviour) is derived in the snapshot builder, the year change is tested per quarter under its own regime, and the bridge outcome for announced 2027 tariff values is pinned.
- Feature (#2200, #2201, PR #2220, #2224): the season strategy. A season resolver picks winter or summer by date and PV outlook, and the single LP applies the season as a season factor on the grid-charge margin (no second planner).
- Feature (#2194, #2212, #2214, PR #2210, #2218): the charge audit checks the margin, hold-rounding and wear for double counting in the grid-charge path, and reads the configured grid import energy counter as a per-quarter delta for the meter reconciliation.
- Feature (#2236, PR #2238): `reserve_pct` attribute on `lp_plan_series` exposes the plan's reserve floor.

### Diagnostics

- Diagnostics (#2198, PR #2215): a `tariff_gate` block with documented field names.
- Diagnostics (#2200, PR #2220): a `strategy_season` field.
- Diagnostics (#2186, #2187, PR #2222): the emergency reserve percentage source and unavailable sources (see Safety).
- Diagnostics (#2221, PR #2223): the dashboard guard derives the scanned domains from `PLATFORMS` and pins the default-name prefix.

### CI

- CI (#2206): the full suite runs once per release, and programme-branch PRs run lint only.

## [1.0.0-beta.67.5]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.5.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.5.md).

### Fixed

- Fix (#2184, #2185, PR #2188): with the emergency reserve ON, the physical floor is max(configured minimum SoC, read-back inverter discharge cutoff, the fixed protection floor `CONTROL_CUTOFF_MIN_PERCENT`) instead of the fixed protection floor alone. `build_reserve_snapshot` takes a new `protection_floor_percent` that only lifts the protection floor, and a readable cutoff gives floor source `inverter_register`, confirmed. The shadow and outage-shadow budgets use the same corrected manual floor (`manual_floor_percent`) instead of the raw option, and the diagnostics publish that floor as `protection_floor_percent`. The inverter's cutoff is only read, never written.
- Fix (#2191, PR #2192): the own floor hold keeps being renewed after a failed or unverified start. The renewal now ends only when a run really owns the battery (`_run_owns_battery`: its record exists and its dispatch is active); a leftover run record with nothing running is cleared and the hold is renewed. This removes the known limitation of 1.0.0-beta.67.4.
- Fix (#2113): a same-direction start in the very next quarter window, right after the previous own run stopped with `window_ended`, is exempt from the 900 s start cooldown and re-arms it once it lands (`start_continues_previous_window`). Two starts in one window, a direction reversal, a power increase in the same window and a start after any other stop reason stay under the cooldown. This is a code defect found by tests (a late-started run continuing into the next window was refused `cooldown` when its start fell a few seconds short of 900 s); it was not observed live.
- Fix (#2113): an ended run's own delivered energy is published in `execution.carried.last_ended.battery_realized_kwh`. When no completed-quarter row covers the run, the figure is the delivery `execution.progress` measured when the run ended, with `figures_source: run_progress`; before, it stayed `0.0` with `pending_completed_quarters_row`. A recorded quarter row still wins, and an unmeasured run stays pending.
- Fix (#2113): `delivered_since_forward_kwh` publishes the measured forward-cap delivery (`_forward_now`) while a forward cap is in force, instead of the `0.0` the stored cap was built with. It stays `null` when no forward cap is in force (a quarter-authority run, no run, an ended run); that is by design.

## [1.0.0-beta.67.4]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.4.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.4.md).

### Fixed

- Fix (#2113, PR #2189): the own floor hold no longer arms the start cooldown. The cooldown now counts from the last authorised start or power increase that landed (`_last_start_write`), not from the last control write of any kind, so the hold, its renewal, row-end stops and cleanups no longer keep a planned recovery charge refused with `cooldown`. Two real starts within the cooldown are still refused; `_last_control_write` keeps its diagnostic meaning.
- Fix (#2113, PR #2189): the floor hold is written after a refused start. Under LP steering the enforcement passes the read-back power of a running own dispatch to `decide_lp_floor_hold` instead of the frozen decision power, so a charge whose start was refused no longer returns `step_not_hold`.
- Fix (#2113, PR #2189): the floor hold is written after a failed or unverified start. `_run_owns_battery` counts a run record as busy only while its dispatch is active (or without a read-back), and the hold clears a leftover record before it is written. Known limitation: if a start fails while the own hold is still active, its renewal stops; the previous hold keeps the floor cutoff until it expires (its dead-man duration of about 20 minutes, at most 25 minutes), then a fresh hold is written. Only volatile dispatch registers are written; the inverter's own discharge cutoff is never written.

## [1.0.0-beta.67.3]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.3.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.3.md).

### Fixed

- Fix (#2113, PR #2177): floor hold gaps below the emergency reserve. An LP step that the quarter's frozen decision does not execute (below the minimum delivery, a refused charge, a `hold` with reason `below_reserve`) counts as a hold step in `decide_lp_floor_hold`, so it no longer keeps the floor hold away. `_run_owns_battery` counts only a run record: an admitted run without a record (window still closed, or open with nothing commanded) and its open quarter no longer count as busy, in the enforcement and in the physical tick. The admitted quarter's reserve-recovery charge (`reserve_recovery_buy`) is now commanded at its own clamped rate beside a `hold` / `below_reserve` decision of a newer plan (`align_with_decision(..., recovery_charge=True)`, `_recovery_quarter_open`); every other charge beside a hold is still dropped. Includes the commits of the closed PR #2176.
- Fix (#2113, PR #2181): the EMS's own floor hold is marked as owned. `plan_dispatch_floor_hold` claims the owner marker first, at every hold-writing site (enforcement, renewal after an expiry or an enable-off reset, row-end stop), and the new `_async_write_floor_hold` records the hold claim before the first write and restores the previous claim when the write does not land. With the marker on, an exact own-hold match reads as `own_hold`, so the next planned run can start over the hold instead of being inhibited. The renewal no longer drops the hold for a merely carried run and re-claims the marker on every renewal, and the tick re-writes the hold while the battery is below the reserve floor and no run record exists. Only volatile dispatch registers are written; the inverter's own discharge cutoff is never written.
- Fix (#2171, PR #2174): net-return day sealing is retried. A day skipped because the start SoC or the flows were missing is retried at the next refresh on the same local day and sealed once both exist; a day is marked handled only after it was processed. New reason `sealing_pending` for the LP ledger, net-return, savings and payback sensors when learned finalised days exist but no day is sealed yet. The diagnostics gain `net_return_last_seal` (date, outcome and reason of the last seal attempt) and an `ems_runtime_store` block (`loaded`, `read_only`, `load_error_trend_samples`, counts only).
- Fix (#2172, PR #2178): `minimum_soc_forecast` reports the time the plan reaches the effective floor, the larger of the hard minimum SoC and the plan's reserve floor, so the sensor can be reached while the emergency reserve is active. With the reserve off the behaviour is unchanged; the hard floor, the inverter cutoff and all write paths are unchanged.
- Fix (refs #2150, PR #2180): the weather warnings source of the emergency reserve gets its own fetch budget (`FETCH_BUDGET_S`, primary and fallback provider plus a margin) and the refresher grants it a per-source `timeout_s` just above that budget. A budget hit now goes through the source's own error path, so the fallback provider is tried and the last good report is kept within the grace window with cause `timeout`, instead of the source staying in `error` / `timeout`. The refresher's outer cap stays as a hard limit for every source.

### Changed

- Change (#2125, PR #2175): the expected EV charging today and tomorrow sensors are only created when EV planning is enabled, like the expected EV need sensor; their registry entries are removed at setup while EV planning is off. The generated dashboard no longer shows the EV expectation cards then (new `ev_planning` flag in the dashboard profile). The entity docs (en and nl) describe the condition.
- Change (#2173, PR #2179): the expected boiler sensor reports why the boiler is not planned, with the new reasons `invalid_options`, `no_temperature_signal` and `legionella_unreachable` (texts in en and nl); an active planning state without boiler load stays `not_planned`. The expected-boiler dashboard card is rendered only when boiler planning is on (new `has_boiler_plan` profile flag); the payback boiler view is unchanged.

## [1.0.0-beta.67.2]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.2.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.2.md).

### Fixed

- Fix (#2113, PR #2169): the floor hold is never written below the emergency reserve while the plan floor is missing (plan unknown, plan data still loading, or a known plan without its own discharge floor, as in the first cycles after an HA restart before the first reserve decision). The hold cutoff is now max(plan floor if known, rounded emergency reserve, read-back inverter discharge cutoff); while the plan floor is missing, a recorded hold or an active dispatch cutoff also keeps its floor. It is never below the read-back inverter cutoff. Once the plan carries its floor, a hold above it may settle to that floor. A confirmed outage still releases the reserve, and with the reserve set up but no read-back the floor enforcement status reports `no_cutoff_readback` instead of `no_floor`.
- Fix (#2167, PR #2168): a reserve deficit below 1 kWh is recovered again. The earliest grid-charge quarters that cover the reserve shortfall are exempt from the per-quarter minimum and from the charge-campaign minimum (`MIN_CHARGE_CAMPAIGN_KWH`), so they are no longer rounded to hold. An ordinary small charge campaign below 1 kWh is still dropped.
- Fix (#2146, PR #2165): the runtime store (`EmsRuntimeStore`) is now wired. The coordinator creates it, loads it at setup and restores the stored forecast error trend before the sensors read it, and flushes it at shutdown. The learned load-error trend survives a restart, so the forecast reliability sensor can publish again without waiting for new samples.
- Fix (#2151, PR #2164): the savings, net-return and payback sensors report `no_finalised_days` instead of `no_day_data` when learned history exists and no day is sealed yet, under every steering mode. `first_day_in_progress` stays for a genuine first day without learned history.
- Fix (#2145, PR #2163): the discovery reader iterates the device registry without the deprecated `devices.values()` access, which removes the deprecation warning at start-up. Older Home Assistant versions with a plain dict keep working.

### Changed

- Change (#2125, PR #2166): `sensor.alpha_ems_expected_ev_need` is only created when EV planning is enabled, like the other EV plan sensors; an EV charger alone no longer creates it. The two EV day sensors are unchanged. The entity docs (`docs/en/entities.md`, `docs/nl/entities.md`) describe the new condition.

## [1.0.0-beta.67.1]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.1.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.1.md).

### Fixed

- Fix (#2113): the EMS's own floor hold (`own_hold`) counts as ours in the safety gate. Before, only a run with a record and the marker passed the active-dispatch check, so control stayed `inhibited` with `dispatch_active` while the hold was in place, and a planned charge, discharge or export was blocked. Stop and sustain decisions keep the strict ownership rule, and a dispatch without a matching own hold record still inhibits.
- Fix (#2113): after a restart the floor hold is never written below the last known reserve. While the plan data is still loading, the renewal and the stop path keep the restored hold at max(recorded hold floor, read-back inverter cutoff) instead of ending it with the resting cleanup at the read-back cutoff. A known plan without a floor still ends the hold.
- Fix (#2113): while the plan loads, no stop, renew, abort, reset or Off path lowers the active dispatch cutoff. A row or campaign stop over an active dispatch keeps a floor hold at max(active dispatch cutoff, read-back inverter cutoff), and every resting cleanup writes no cutoff below the dispatch cutoff register. Once the plan is known the renewal moves the hold to the plan floor or ends it.

## [1.0.0-beta.67]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.67.md).

### Added

- Add (#2137, #2139, #2140): the load forecast is composed from a base, a heating and a boiler part, with a safe fallback to the plain learned load when a part is not usable (no temperature, no history, too few heating days). Each part has its own bias correction, and the diagnostics show the per-component forecast, bias, fit status and fallback reason (aggregates only).
- Add (#2110): the heating component is a non-negative slope on heating degree-days, stored in the thermal state.
- Add (#2156): the learned boiler profile feeds the composed load forecast. Forecast only: nothing is written, and the boiler is not counted twice when it is an LP asset.
- Add (#2107, #2108, #2097): a weekly legionella cycle is planned for the boiler in shadow planning (pure rule with a feasible due step), a `t_max` above the device maximum of 60 C is rejected or clamped, and the boiler state `legionella_unreachable` is reported when the target cannot be reached.
- Add (#2109, #2141): a synthetic load series generator and acceptance tests for the temperature-aware load forecast (tests only).
- Add (#2154): the forecast reliability sensor is published once the load-error trend holds enough samples.
- Add (#2157): the net-return restore outcome (counts, day, reason; no amounts) is shown in the EMS diagnostics.
- Add (#2159): the weather warnings diagnostics show a sanitised failure cause (no URL, query string or key), and `source_unavailable:<name>` is reported for a feed that never succeeded.

### Changed

- Change (#2143): the temperature-aware load model (`weather_load_enabled`) is on by default, and the forecast model version is raised from 2 to 3. It falls back to the plain learned load without a temperature or enough history; switch it off in the options to always use the learned load.
- Change (#2106): the default boiler `t_max` is 60 C instead of 65 C.
- Change (#2155): auto-generated dashboard device cards omit entities that are unavailable or unknown, and a device left without entities gets no card. States are read at sync time only.
- Change (#2158): the return and payback sensors report the existing reason `no_finalised_days` instead of `first_day_in_progress` when learned history exists (en and nl translations added).

### Fixed

- Fix (#2153): no start-up deprecation warning in the discovery reader; it reads the device's single config entry id.
- Fix (#2157): sealed net-return days are restored per record, so one unusable record no longer discards the others.
- Fix (#2159): the first failure of the weather warnings source is logged at warning level, and the last good report is kept through the grace window.

### Includes 1.0.0-beta.66.1 and 1.0.0-beta.66.2

Users who skip 66.x get these safety fixes with this release:

- The EMS's own floor hold no longer blocks the EMS's own LP runs, and it stays classified `own_hold` at every quarter boundary, also for a hold step or a hold restored after a restart (#2113, #2126). Any other dispatch stays foreign.
- A planned start whose volatile cutoff is below the read-back inverter discharge cutoff is refused (#2113); the inverter cutoff is also read from the sensor variant and the floor is never lowered below it (#2115).
- The restored control mode is set before the first refresh (#2114), and a minimal floor hold record is persisted and restored after a restart (#2116).
- Dashboard device cards show only relevant entities (#2122), and the EV plan sensors are not created while EV planning is disabled (#2125).

### Upgrade notes

- No manual action is needed.
- The owner's inverter discharge cutoff is unchanged and remains a hard limit; nothing new is written to the inverter.
- The temperature-aware load model is now on by default; switch `weather_load_enabled` off in the options to keep the previous behaviour.

## [1.0.0-beta.66.2]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.66.2.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.66.2.md).

### Fixed

- Fix (#2113): the EMS's own floor hold is classified `own_hold` at every quarter boundary, also when no run intent is executing (a hold step) or the hold was restored after a restart. Before, the ownership rule also required a signed read-back match, which needs an executing intent, so the exact hold match became `foreign` and inhibited the next planned run. A dispatch that differs from the recorded hold (mode, power, cutoff beyond 0.5 pp, duration) or has no recorded hold stays foreign. No new writes, and the inverter cutoff is untouched.

## [1.0.0-beta.66.1]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.66.1.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.66.1.md).

### Fixed

- Fix (#2113): the EMS's own floor hold no longer blocks the EMS's own LP runs (in-memory takeover); this is the ownership fix that beta.66 wrongly claimed (see the beta.66 note on #2069/#2087).
- Fix (#2113): a planned start whose volatile cutoff is below the read-back inverter discharge cutoff is refused, also when the start replaces a floor hold; an unreadable inverter cutoff leaves the start as it was.
- Fix (#2115): the inverter discharge cutoff is also read from the sensor variant, and the floor is never lowered below it.
- Fix (#2114): the restored control mode is set before the first refresh.
- Fix (#2116): a minimal floor hold record (held percent and write time) is persisted and restored after a restart when it is younger than the longest dead-man; ownership still requires the exact read-back match.
- Fix (#2126): while the LP steers a hold step that has reached the floor, the volatile floor hold is written and renewed (decision helper added in #2121); the hold write is skipped when the dispatch is foreign.
- Fix (#2122): auto-generated dashboard device cards show only relevant entities (visible power and energy sensors, and one switch for a switchable load) instead of every entity of the device.
- Fix (#2125): the EV plan sensors (`ev_charge_plan`, `ev_expected_soc_at_departure`) are not created while EV planning is disabled, and orphaned registry entries are removed.

### Changed

- Change (#2124): `minimum_soc_forecast` reports the reason `not_reached_within_horizon` when a plan exists and the minimum is not reached in the horizon (en and nl translations added).
- Change (#2123): a 404 from a price source is logged at DEBUG instead of WARNING, because it is the normal "not published yet" answer.

### Upgrade notes

- No manual action is needed.
- The owner's inverter discharge cutoff is unchanged and remains a hard limit.
- The two EV plan sensors disappear while EV planning is off.

## [1.0.0-beta.66]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.66.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.66.md).

### Fixed

- Fix (#2077): the dispatch floor hold, its verify step and the stop cleanup never write a cutoff below the read-back inverter discharge cutoff.
- Note (#2087): this entry originally claimed a fix for the floor-hold ownership problem. That claim was wrong: #2087 only added `tests/test_floor_hold_ownership.py`, which pinned the blocking behaviour, and no production fix shipped in beta.66. The real fix ships in 1.0.0-beta.66.1.
- Fix (#2090, #2076): when only a later tariff step is unconfirmed, the confirmed prefix of the horizon is still steered; the tariff block is reproduced and pinned at the year boundary.
- Fix (#2073): the planner restart marker stays valid across a release change, while the stored plan snapshot is not reused.
- Fix (#2070): the options steps grid and solar open without an empty "Error" (an undefined suggested value was not JSON serialisable).
- Fix (#2049): the economics step lets users clear the battery investment, subsidy, credit and date fields; the fields are kept.
- Fix (#2055): repair flows no longer abort on start; the form is shown in a confirm step and validated on submit (device role and supplier terms).
- Fix (#2088): the battery efficiency sensor shows the applied value when the learned value is rejected.
- Fix (#2044, #2041): savings versus self-consumption include flexible loads, and the netting headroom is no longer shrunk to the partial-year ledger counters.
- Fix (#2072): a missing tariff override file is logged at debug, not warning.
- Fix (#2075): orphaned sensor registry entries that the current options no longer create are removed.

### Changed

- Change (#2084, #2085): the price sources treat an empty answer (HTTP 204 or empty body) or HTTP 404 as `not_published`, not as a health failure; real Nord Pool and Energy-Charts responses are stored as parser fixtures.
- Change (#2089): the Energy-Charts request for a day asks `start=day, end=day`, so an unpublished day is a clean `not_published`.
- Change (#2091, #2092): tests show that a primary price outage still yields a complete 96-quarter day from a fallback, in both directions, and the `unknown_fallback` state of the fallback sensor while tariffs block steering is traced.
- Change (#2086): the house-load forecast blend is re-weighted towards recent data (7/14/28-day windows) to remove the seasonal under-forecast. The forecast model version becomes 2.
- Change (#2046): the export price sensor names its valuation basis.
- Change (#2083): diagnostics get an `entry` block with version, minor version and redacted options and data.
- Change (#2071): releases are published as full (non-pre) GitHub releases marked Latest, keeping the beta version name, so HACS reports the installed tag as the latest version. The docs no longer ask for "Show beta versions" (#2053).
- Change (#2045): the nightly run also runs the full suite on the programme branch merged with main.
- Change (#2043, #2042): research and characterisation tests for LP grid charging at a high price and for boiler planning while boiler control is off; behaviour is unchanged.

### Removed

- Remove (#2057): `device_function_*` repair issues are no longer raised, and existing ones are removed on setup.

### Upgrade notes

- No manual action is needed.
- Stale device-function repair notices are removed automatically.
- The forecast model version changes, so the forecast error statistics restart.

> Note: installation figures in the entries below (battery size, floor, power, derived
> energies) are neutral example values, recomputed where the arithmetic still applies.

## [1.0.0-beta.65]

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.65.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.65.md).

### Configuration

- Change (#1970, #1988, #2027): one central `control_mode` option with off, trial and active, plus one permit per device. The select now offers off/trial/active, and the old `shadow` value maps to `trial`.
- Change (#2020, #2000): one options page per device, with basis fields first and technical fields under advanced; translations for control mode, permits and the device list (en and nl).
- Change (#2010): the battery step hides the manual minimum SoC while the emergency reserve is ON; the stored value is kept.
- Change (#1967): the options pages show where each value comes from (auto, learned, user or unconfirmed) and record `value_origin` on save.

### Recognition

- Change (#1817, #1818, #1846, #1893, #1895, #1898, #1905, #1917, #1939, #1953, #2011): discovery recognises the grid meter, home battery, PV, EV, charger and price-source roles from evidence, and a synthetic multi-vendor conformance suite guards it.
- Change (#2015): diagnostics and the wizard show the recognition evidence and ask only for roles that are still uncertain.
- Change (#1830, #1820): appliance function classifier with a confidence score.

### Actuation and steering

- Change (#1977, #1976, #1943, #1946, #1949, #1979): the battery, boiler, EV and several air conditioners are written through one `DeviceActuator` path, with retry, a block reason and a repair notice when enforcement fails.
- Change (#1995, #1959): the runner steers from one joint plan for battery, EV, boiler and all air conditioners.
- Change (#2019): per-device steering status.
- Change (#1944): PV curtailment actuator behind the existing model/firmware allowlist.
- Change (#2018): safe behaviour on HA restart, communication loss, fallback and a missing plan.
- Change (#2017, #2012): the `fallback_reason` sensor options gained `recovery_timed_out` and `gate_pending`; reasons for `fallback_reason`, `tariffs_updated` and the plan sensors, with a next-change status and translations.
- Change (#2014): the battery return sensors explain themselves while the first LP day is open.

### Emergency reserve and recovery

- Change (#1858, #1897, #1903, #1906): one reserve floor rule and one rounding for the planner and the enforced floor, in the OFF, ON and raised states.
- Change (#1902, #1954, #1960, #2022): recovery modes normal, elevated risk and outage imminent, each with its own recovery window; recovery buys are classified per quarter row and carry the reason `reserve_recovery_buy`.
- Change (#1856): the outage layer (`emergency_backup_hours`) is sized from the physical floor.
- Change (#1888, #1942, #1980, #1990): the LP recovery is bounded in plan cycles, the recovery start survives a restart, and the streak and restart source are in the diagnostics.
- Change (#1957): the winter temperature source feeds the emergency reserve.

### Dispatch

- Fix (#2026): an owned dispatch ends at a non-executable quarter boundary; an unverified stop stays open.
- Change (#1936, #2003, #2004): the dispatch is renewed before expiry, renewals rewrite mode and power, and every field is read back with one retry.
- Change (#1962): per-situation dispatch mode table.
- Change (#1904): one frozen per-quarter `Decision` is the single source for the dashboard, diagnostics and steering status.

### Finance

- Change (#2021): optional per-device investment amounts (boiler, PV, heat pump/airco) on the economics options page.
- Change (#1991, #2001): one shared financial module for savings, net return, residual value and payback, defined in `FINANCIAL_DEFINITIONS.md`, with replay fixtures for 2026/2027 netting.
- Fix (#2006, #1930): the net-return accumulator has its SoC source and lives in its own module.
- Fix (#2008, #1986): measured sensors read the measurement store, never the LP plan.

### Dashboard

- Change (#2025): the dashboard shows recovery, net return, savings and payback.
- Change (#2016, #1987): devices view grouped by area, with boiler, heating/cooling and outage filled.
- Change (#1928, #1966, #1996): recovery mode, level and source, the one reserve floor and rule, and the floor enforcement status are shown.
- Change (#1915, #1998): four-state layout (measured, forecast, planned, realised); the dashboard refreshes on registry changes and respects user edits.

### Learned data and the release gate

- Change (#1908, #1920, #1945, #2023): learned stores survive the beta.63 and beta.64 upgrade intact and are used after it; `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py` are the gate.
- Change (#1969, #1884, #1993, #2029): release gate 11 (restart cycle), the restart scenarios and fake AlphaESS scenarios for recovery levels and an HA restart mid-recovery.
- Change (#1907, #2024): read-only verification plan with the seven-point final validation matrix.

### Removed

- The backup/UPS options are removed and dropped by the 2.9 migration.
- The EV, boiler, airco and extended release gates are removed. The permission checks stay, and the default stays off/trial.
- The diagnostics-only `reserve.authoritative` calculation and `dynamic_battery_reserve`, and the `dp_removed` leftovers.

### Upgrade notes

- The 2.9 migration drops the removed options and maps `shadow` to `trial`; learned data is kept.
- `emergency_backup_hours` stays: it is the outage energy layer.
- The investment per device can be adjusted in the options.

## [1.0.0-beta.64] - 2026-12-14

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.64.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.64.md).

- Change (#1676): the twin LP nets energy chronologically per quarter, so the twin matches the real optimizer.
- Fix (#1677): the "no tariff profile" notice is no longer raised when the covering supplier profile is only unconfirmed.
- Fix (#1678): every supplier terms override field shows the correct unit (EUR/month for monthly kinds).
- Fix (#1681): `next_action` and `decision_reason` show the effective decision while the LP does not steer.
- Change (#1682): the plan and economic sensors name the reason for the fallback state, and `steering_status` stays consistent with it.
- Fix (#1683): `ems_fallback_lp_recovering` is no longer raised during a normal cold-start recovery.
- Fix (#1688): with confirmed tariffs the LP starts from the measured SoC, also when it is below the minimum, and recovers to the floor with a soft, charge-only floor that does not depend on the tariff block; the recovery budget is sized independently of the tariff block.

## [1.0.0-beta.63] - 2026-12-14

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.63.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.63.md).

- Financial tariff handling fixes and a fixed financial validation before release.
- Fix: without an LP plan, expected house load today is now measured so far (EV included) plus the remaining baseline forecast, the same definition as the plan path; both days publish `includes`, `base_kwh`, `ev_kwh`, `components` and `measured_so_far_kwh` in that fallback.
- Change: expected house load today and tomorrow are now base load plus EV in the plan path and in the fallback, and are named "(incl. EV)" (entity ids unchanged). Tomorrow without a plan adds the EV expectation (0 without a plan or reliable pattern) and lists `includes: ["base", "ev"]`. Fix: a measured quarter whose EV reading exceeds the house reading is no longer dropped from today's measured total.

## [1.0.0-beta.62] - 2026-12-13

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.62.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.62.md).

A guided setup wizard, automatic installation discovery, installation health checks,
supplier and tariff confirmation, a managed dashboard and an automatic config-entry
migration. Shadow mode stays the default and automatic emergency-power control stays off.

### Setup and discovery

- Discovery from the Home Assistant registries (grid meter, house load, PV, battery,
  inverter, EV and charger, UPS, network equipment, price sources) with sign and unit
  detection from short history and a redacted profile export in diagnostics.
- Setup wizard with a detected-installation step, a missing-data step, a safety-critical
  confirmation step and a supplier/contract and personal preferences step. The classic
  setup steps and aliases are removed.
- Managed dashboard (`auto_dashboard`, on by default, url path `alpha-ems`) generated
  from the entity registry, with an end-to-end check for zero error cards.

### Tariffs and prices

- **Price fix.** Trading and steering are blocked while the tariffs or the supplier profile
  are unconfirmed (LP-builder block plus a second check in the runner); a repair notice asks
  you to confirm them. The statutory export floor is kept in the live price.
- An empty tariff rules date now means automatic rules (netting until 2027-01-01, then the
  post-netting rules); the date field is removed from the form and a stored date stays an
  override. Rule status model (confirmed / announced / missing) and a per-field status in
  diagnostics, including 2027.
- Supplier catalogue with confirmed public terms, per-component confirmation or entry of an
  amount, a price provider with per-source health and fallback history, and a repair
  notice when all price sources are down.

### Planner and battery

- Battery throughput cost default changes from 0.0 to 0.005 EUR/kWh; the old value is kept
  in the migration backup.
- One reserve model (dynamic, emergency and outage hours without overlap), a learned
  emergency reserve, split charge/discharge efficiency with a confidence value, and a
  forecast-error guard that releases the battery in charge rows.

### Sensors

- New: `decision_explanation`, `system_status`, `battery_efficiency`, with unavailable-reason
  codes and translated names, HA currency and display precision. The household total
  includes EV.
- Retired sensors are removed from the entity registry at setup (history kept).

### Health

- Health check engine and repair layer: sensors available, units and signs, energy
  balance, solver and writer conflicts, mapped to repair issues with NL/EN text.

### Migration

- Config entry minor version 2.5 to 2.7: a `migration_backup` marker, an old-to-new key
  mapping, and the retired options `ev_label` and `boiler_control_confirmed` moved into
  `_retired_options`. Data, unique ids and learned stores are untouched.

### Tests and CI

- Install-type test matrix with per-case assertions, an end-to-end proof from discovery
  to dashboard, and a dashboard e2e workflow behind the heavy label.

## [1.0.0-beta.61] - 2026-12-13

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.61.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.61.md).

Outage management, an automatic emergency reserve, universal EV optimisation and one
central energy expectation. Automatic emergency-power and EV control are off by
default and shadow mode is the default. Storage is unchanged; normally an upgrade needs
no action.

### Outage (emergency power) management

- Confirmed-outage state machine, energy budget, priorities, per-device actions,
  shedding of non-essential equipment, actuation gate, recovery register, shadow mode
  and export, simulation and validation tests, sensors, dashboard cards and handbook.
  Auto-control sits behind a validation gate and falls back to shadow mode on failure.

### Emergency reserve in the LP

- A time-dependent emergency SoC floor per LP step from weather-warning, Liander outage
  and calendar sources, with a risk model, options flow, optional sensors and the
  financial impact of the reserve.

### EV

- Universal EV optimisation: charge need from SoC, kWh or km with weekday departures, a
  soft target SoC in the LP, a generic charger adapter behind the existing write gates, a
  charge-now switch, options flow, dashboard sensors and docs. EV charging is allowed
  only in outage state NORMAL.

### Sensors

- **One central expectation.** The expectation sensors read a single source (the LP plan
  and the learned models), including a day-type model for day +2/+3. Added:
  `expected_base_load`, `expected_pv`, `expected_heating_cooling`, `expected_boiler`,
  `expected_ev_need` (remaining plan of today, `tomorrow_kwh` attribute),
  `actual_load_so_far`, `expected_remaining_load`, `expected_net_import`,
  `expected_net_export`, `expected_energy_cost` and `forecast_reliability`.
  `expected_house_load_today` = `actual_load_so_far` + `expected_remaining_load`.
- **Retired:** `learning_confidence` (use `forecast_error_trend_load`) and
  `forecast_error_7d` (use `forecast_reliability`); `forecast_error_yesterday` now points
  to `forecast_reliability`. Repair notices name the replacements.
- Forecast error trend per forecaster and the backtest tool
  `scripts/backtest_energy_expectation.py`.

### LP, economics and tariffs

- Optional grid import limit, charge from PV only, PV curtail, minimum dwell, minimum
  charge-campaign size, per-campaign trade result.
- Tariffs 2027: confirmed profiles for five suppliers, local registry override, source URL
  and status per rule value, statutory feed-in floor, configurable tax reduction.

### Other

- Flexible loads: boiler and airco write call sites in shadow, gates closed; a default-off
  AlphaESS firmware allowlist gate.
- Storage readers moved to the new stores (activation with backup and rollback).
- Diagnostics, tests and CI repairs.

### Known limitations

- The validation gate needs a shadow export plus owner approval, not 30 shadow days.
- Boiler and airco execution gates are closed.
- The 2027 energy tax and some supplier tariffs are unconfirmed.
- The component expectation sensors cover the remaining plan only.
- The backtest needs your own statistics.

## [1.0.0-beta.60] - 2026-12-12

Full release notes: [`docs/ems-ng/RELEASE_NOTES_1.0.0-beta.60.md`](docs/ems-ng/RELEASE_NOTES_1.0.0-beta.60.md).

The LP is now the only optimizer and the integration builds its own day-ahead prices.
Anything that writes to a device is still off by default. Two things are on by design:
the LP steering and the own price engine.

### Planning

- **The dynamic-programming optimizer is removed.** The LP is the only optimizer and
  the default; when the LP fails, the inverter's own (native AlphaESS) mode takes
  over. A stored former default steering option migrates to LP. The
  dynamic-programming sensors and the safety-buy concept are retired: `safety_buy` is
  removed (its attribute `safety_buy_kwh` and the `safety_buy` value of
  `economic_action` and `next_planned_action` are gone) and the fallback reason
  `dp_unavailable` no longer exists. The runner and coordinator no longer compute a
  dynamic-programming outcome.
- Test coverage: the tests that only asserted dynamic-programming behaviour were
  removed. The live-execution safety tests (restart adoption, dead-man, stop order,
  zero writes, 60 s correction, export, grid pace, ledger) were ported to LP-sourced
  targets, and 180 previously skipped tests run again. 9 tests that assert
  dynamic-programming-only behaviour stay skipped and are listed for beta.61.
- The supplier profile is applied in the runner, with a repair issue when the profile
  changes.
- Retired sensors: `battery_recommendation`, `current_campaign` and
  `last_campaign_result`. Config entry migration 2.4 to 2.5 removes them from the entity
  registry. `battery_planned_power` keeps its entity and now shows the LP step power
  (kW, signed; unknown without an LP plan).
- Price staleness is judged by coverage of the planned quarters. The age of the price
  data is only a 40 h cap that catches a source that stopped updating.
- The reserve-floor projection reports `not_reached_within_horizon` when the plan never
  reaches the floor, and the new sensor `minimum_soc_forecast` publishes the moment it does.
- `expected_house_load_today` and `expected_house_load_tomorrow` gain the LP house-load
  series (`lp_house_load_kw`, `lp_house_load_total_kwh`, `plan_source`, `basis`) under
  the LP view. Their states stay the forecast totals.
- All planning sensors publish instants in one ISO UTC format. The entity docs show the
  LP source per planning attribute.
- New option `dry_run`, **off by default**. When on, the full control path runs but the
  command list is only logged and counted; nothing is written to the inverter.

### Prices

- The own price engine is **on by default** (`own_price_source_enabled`) and leads the
  price path. It tries Nord Pool, then Energy-Charts; an ENTSO-E token is optional.
  Frank Quarter Prices (FQP) is only the fallback and is **optional** in the config flow
  and the docs.
- New sensors `import_price` and `export_price` (own all-in prices, pinned to the LP
  tariffs).
- Prices are kept in an own store (`price_retention_days`) and seed the plan after a
  restart. A diagnostics block reports the source state without the token.
- Opt-in supplier selection with a confirm/correct step and bundled profile data for
  dynamic suppliers. Nothing is stored until a supplier is chosen.

### Sensors

- Five measured mirror sensors: `house_load_power`, `solar_power`, `grid_power`,
  `battery_power` (kW) and `battery_soc` (%). House load, solar and SoC are zero or
  positive; grid is positive when importing and negative when exporting; battery is
  positive when charging and negative when discharging. Attributes: `source_entity`
  and `sign_convention`.
- New `binary_sensor.alpha_ems_problem` (device class problem) with an `issues`
  attribute (`repair_open`, `fallback_active`, `stale_data`). Informational deprecation
  notices do not count.
- New `battery_throughput` (kWh, no device class and no state class, so it never
  reaches the Energy dashboard). `ng_throughput_today` is deprecated.
- `learning_days` and `forecast_error_yesterday` are deprecated and carry a
  `deprecated_use` attribute, with informational repair notices. `forecast_error_7d`
  gains the yesterday attributes.
- `economic_value` publishes its realised attributes from the LP ledger under the LP
  view (`basis` is `lp_ledger`); the load-shifting split is unavailable there and says
  so.

### Migration

- The config entry migrates in steps to minor **2.5** (`CONFIG_ENTRY_MINOR_VERSION = 5`):
  2.1 to 2.2 adds the defaulted `steering` option; 2.2 to 2.3 rewrites the stored former
  default steering value to `ems_lp`; 2.3 to 2.4 moves an FQP setup to `supplier_id` and
  `contract_id` (the Frank supplier profile) and the own price engine, and raises the
  repair notice `fqp_no_longer_needed`; 2.4 to 2.5 cleans the three retired sensors out of
  the entity registry. Options are only added, never overwritten (apart from the
  steering rewrite).

### Accounting and comparison

- Net-return flows are priced in their own quarter.
- Contract comparison: an annual cost simulator per contract (quarter flows, fixed
  costs, VAT, bonuses, annual netting), a per-contract LP re-run on a rolling horizon,
  the `compare_contracts` service and a diagnostics report page with disclaimers.

### Storage

- New storage layout (quarter-measurement store with monthly partitions, price store,
  runtime store), a migration engine with verification, a dual write behind an internal
  flag (default off), an atomic sealed cursor across the old and new stores, and a
  reader adapter for the EMS runner readers.
- **All of it is passive in beta.60.** Nothing calls the migration, the dual write is
  off, and every reader stays on the old store until beta.61. Rolling back to beta.59 is
  therefore safe; see
  [`docs/ems-ng/BACKUP_AND_ROLLBACK.md`](docs/ems-ng/BACKUP_AND_ROLLBACK.md).

### Known limitations, deferred to beta.61

- The remaining readers and diagnostics on the new stores, and the storage layout
  documentation.
- The per-campaign trade result.
- The weather entity texts.
- Review the 9 remaining skipped tests that assert dynamic-programming-only behaviour.

### Documentation

- A migration guide from Frank Quarter Prices to the own price sensors, generic
  dashboard YAML, and refreshed entity docs with a migration and replacement table
  (EN/NL).

## [1.0.0-beta.59] - 2026-12-11

**EMS Next Generation.** This release brings an LP-based planner next to the legacy
planner, a battery owner state machine, a weather forecasting chain, an airco model, a
weather-driven house load, gated write paths and the 2027 tariff options. Steering stays
on the legacy planner by default and every new feature that plans or writes is off by
default, so an upgraded installation behaves as before until you change an option.

### LP planning

- LP planner (HiGHS) for battery, PV and grid with energy balance, SoC dynamics,
  piecewise efficiency bands, one wear cost, curtailment, export limits and negative
  prices. One solve per cycle, with a solve time limit and a fallback chain
  LP, then DP, then the inverter's own mode.
- 48 h horizon; an optional 96 h horizon behind a flag falls back to 48 h on a solver
  timeout. The terminal value comes from multi-day scenarios.
- LP quarter rows are classified as `charge`, `export`, `self_consume` or `hold`; rows
  of another intent never enter a target. Export targets come from LP export rows, and
  the last good plan is reused on an idle cycle within an age limit.
- The site export limit and the inverter AC limit are fed into the LP and the export
  clamp.
- The new option "who steers" (legacy DP, EMS LP, inverter's own mode) defaults to the
  legacy DP. Under steering `ems_lp`, grid charging is not steered on modelled prices,
  and price and PV inputs have an age limit.
- The shadow runner plans with the LP next to the DP and never sends.

### Battery owner

- New `battery_owner` sensor, `take_over` and `release` services; see
  `docs/ems-ng/BATTERY_OWNER.md`.
- The owner state machine is driven from the existing 60 s safety sample (one reading)
  and the quarter boundary (expiry only), without a new timer.
- While the owner is not `automatic`, runs are neither started nor continued.
- When the battery owner leaves `automatic`, the dispatch claim is released and the
  running campaign is closed. Two new abort-class stop reasons say who took over:
  `manual_takeover` (shown as "Manual Takeover") and `external_writer` (shown as
  "External Control"). The campaign closes as `partial`, so energy that already
  moved stays reported. While the owner is `manual` or `external` these reasons win
  over `ownership_conflict`; with owner `automatic` that reason closes `canceled`
  as before.
- An external-writer listener covers conflict families and companion entities, a family
  flip refreshes immediately and raises an owner repair issue, and the plan is
  recomputed on the live SoC before the owner returns.

### Weather

- Options for a primary and an optional second weather entity. Forecasts come from
  `weather.get_forecasts` with an hourly-then-daily fallback, a feature check and a
  timeout.
- Hourly and daily forecasts become one quarter-hour series, with temperature
  uncertainty by lead time as P10/P50/P90.
- Source chain: primary, secondary, last stored forecast, seasonal profile, current
  temperature. The last good forecast and the last 48 raw forecast issues are kept in
  the learned state. The forecast refreshes every 30 minutes, on a state change and at
  startup. Learned bias and sigma feed the bands.

### Airco

- Airco intent (mode and offset within ±2 K, never heating and cooling together) and
  plan checks; an airco comfort band and COP model as an LP asset.
- Airco write path, gated and **off by default**, covered by an AST write-site test.
- Learned COP with an evidence gate: a mode is only replaced by a learned COP with
  enough days in a contiguous run of temperature bins; otherwise the prior stays.
  Optional solar gain term; a per-step outdoor series is fed to the LP.

### House load

- Self-learning consumption forecast with rolling bias correction, a base-load signature
  that does not double count the airco, and a weather-driven house load series.
- The runner load source `weather_load_enabled` is **off by default**; it is skipped when
  the airco is modelled separately, and any error falls through to the next load source.
- Boiler support (planning in shadow mode, gated write path, default off).

### EV gating

- EV options with defaults off, preserving existing settings. EV planning and EV control
  are off by default.
- Charger writes are refused while the battery owner is not `automatic`, and the EV
  write path yields when the limit was changed externally. The Easee-style write path
  sends a time-to-live and restores its last written limit after a restart.

### Tariffs 2027

- 2027 tariff model with export margin, tax and negative prices. Optional export price
  floor and per-kWh feed-in fee, both off by default.
- New option `tariff_rules_from`: from 2026-12-01 an empty value raises a
  `price.tariff_rules.missing` diagnostics flag and a daily log warning. Set it before
  the 2027 rules start; while empty, supplier prices stay as they are.

### Insight and diagnostics

- Insight sensors (next action, reason, plan horizon, expected value, solve time,
  strategy, fallback), net-return accounting, savings versus the legacy strategy,
  missed opportunities and forecast quality metrics.
- Weekly reconciliation rollup, wear check and diagnostics flag.
- `weather` diagnostics section with a `weather_degraded` repair issue, and weather
  forecast quality in the insight block.
- Campaign stopped and removed events carry `interruption` and `owner_state`.

### CI

- A light "Guard checks" job for the static guard tests; heavy tests run in balanced
  shards.
- Shard planning is recursive, so the files under `tests/ems/` now run in a shard.
- HiGHS smoke workflow on native arm64, and a Home Assistant 2026.11 integration smoke
  on amd64 and aarch64.
- HACS install test of the program branch (hassfest, HACS, clean install with HiGHS).

### Migration

- Config entry version 2, minor 1 to minor 2; existing options are kept. The learned
  state document gains a weather section (v2 to v3) in a separate store; program-only
  files are created next to the existing ones.
- `highspy==1.16.1` is a new hard requirement in `manifest.json`.
- Covered by upgrade, migration and beta.58 entry startup tests, and a rollback
  migration test.

### Release work

- Proof that every new active control path is off by default after a beta.58 upgrade
  and on a fresh install: `tests/test_ems_ng_default_off_control.py` (#483).
- Release documentation: README state, install and update via HACS, configuration guide
  and rollback guide under `docs/ems-ng/` (#484).
- A manually dispatched release workflow that tags the version and publishes a GitHub
  pre-release with the release notes as its body (#486).
- Recursive shard planning, so `tests/ems/` runs in CI (#478).
- HA 2026.11 integration smoke on amd64 and aarch64 (#479, #480).
- Release notes: `docs/ems-ng/RELEASE_NOTES_1.0.0-beta.59.md`.

## [1.0.0-beta.58] - 2026-09-11

**A mixed-buy charge campaign could be throttled to a trickle by the run before it.**

On a live afternoon this integration planned to put 11.71 kWh into the battery across
twenty-one quarter-hour rows, buying in the cheapest hours. It delivered 0.633 kWh. The
battery sat at 26 % through the whole cheap window, charging at about 0.3 kW.

The plan was right. The prices were right. The schedule covered its own target to the
cent and put the biggest purchases in the cheapest quarters. What was wrong was a single
number handed to the executor.

### What was happening

Each quarter-hour row carries two separate allowances: how much energy the **battery**
may take, and how much of it may be **bought from the grid**. They are different
measurements and must never be confused -- a charge row can be worth more than any grid
budget, because the difference is your own solar the planner expects to absorb.

A run-level figure meant to let a revised plan shrink work that had not started yet was
being taken from the *grid* budget and applied to the *battery* allowance. Worse, it was
read from the run that was just **finishing** rather than the one starting. That
outgoing run had nearly spent its grid budget, so the incoming campaign inherited
85 Wh -- and every one of its twenty-one rows was capped at 85 Wh, including the ones
asking for 2.5 kWh. The campaign was already impossible at the moment it was admitted,
and nothing in the diagnostics said so.

### What changed

- **Battery and grid authority are kept in their own measurement domains.** The
  run-level allowance is now the admitted run's own battery target less what that same
  run has already delivered. Grid purchase is still capped exactly as before, by each
  row's own import ceiling and by the run's grid budget -- neither was relaxed.
- **Forward authorisation now uses measured battery delivery.** The figure that lets a
  newer plan reduce an admitted one was never being written, so it could not reduce
  anything. It is now fed from the delivery actually recorded. It remains
  reduction-only: it can never enlarge a run, a row, or a purchase.
- **Campaign reachability is published.** `campaign_reachable`,
  `campaign_max_reachable_kwh`, `campaign_authorised_remaining_kwh`,
  `campaign_unreachable_reason` and `deficit_not_recoverable_kwh` say whether a
  campaign's frozen target can still be met from the authority its rows actually carry,
  and how much is stranded if not.

### What deliberately did not change

No optimiser, planner, Stage A or pricing change of any kind. No change to how a
campaign starts, ends or is judged, and no new campaign outcome. A quarter that
under-delivers still records its shortfall and still never enlarges the next one --
energy stranded that way stays stranded. beta.58 makes that visible; it does not grant
authority to recover it. Reserve, headroom, pack-capacity and export protections are
untouched.

## [1.0.0-beta.57] - 2026-09-10

**How the Alpha app's Impact figures map onto this integration's metrics.**

Documentation only. No integration code is touched: no optimiser or planner change, no
Stage A or Stage B change, no change to any import or export decision price, no change
to a realised accounting formula, no change to Battery Return, sealing or historical
ledgers. Every runtime behaviour is identical to beta.56.

## The question this answers

A parity check against the Alpha app raised a specific worry: that
`realised_export_value_eur` might be reporting all physical grid export, battery-origin
energy included.

**It is not, and it never was.** It is accumulated from measured production, measured
house load and the recorded export price alone --
`SUM max(0, PV_i - Load_i) * export_price_i` -- so no meter reading appears in the
expression at all. It is the no-battery counterfactual: what an array like yours
*without* a battery would have sold. That is the export leg of the energy-value
decomposition, and it is deliberately not the meter.

What the Alpha app's *Verkopen aan net* row corresponds to is the **metered** export
pair beta.56 added, `realised_metered_export_kwh` and
`realised_metered_export_revenue_eur` -- which does include battery-origin export,
because a grid meter cannot tell where a kilowatt-hour came from. On the audited day the
volumes agree in shape; the euros need not, because the two apps can treat the export
price differently.

So `realised_export_value_eur` corresponds to **no row in the Alpha app**, and the docs
now say so beside the pair that does.

## What is not claimed

The audited day showed Alpha reporting 18.0 kWh / EUR 2.98 of self-consumption against
this integration's `realised_self_consumption_value_eur` of EUR 2.668.

This release deliberately **does not explain that difference**. There is no published
self-consumption volume on this side, so the two definitions cannot be shown to cover
the same energy -- and this integration's figure counts solar used as it was made,
excluding production that went into the battery first, which appears once inside load
shifting instead. A flow-definition difference and a price-basis difference could each
account for part of the gap and **cannot currently be separated**, so the documentation
states both figures and the uncertainty and attributes the cause to neither.

Load shifting and the two totals are likewise documented as **not expected to
reconcile**: the Alpha app organises its rows by where energy physically went, while
this integration's three components are two successive comparisons -- what solar panels
changed, then what adding a battery changed on top. `total_economic_value_today_eur` is
named explicitly as the wrong row to compare, since it also carries what the plan still
expects and how stored energy has been revalued.

## Changed

- `docs/en/economics.md`, `docs/nl/economics.md` -- a *Comparing with the Alpha app*
  section with the full row-by-row mapping, immediately after the existing metered-export
  section.
- `docs/en/troubleshooting.md`, `docs/nl/troubleshooting.md` -- a *numbers do not match
  the Alpha app* entry, linking to the mapping above.
- Version metadata for this release.

Dutch and English carry the same identifiers and the same figures, verified rather than
assumed.

## [1.0.0-beta.56] - 2026-09-10

**Three things the example installation reported wrongly, and one bound it could
not reach.**

Validated against a live export soak on the example installation before release: a
9.10 kWh export objective realised 8.401 kWh at the meter against 9.226 kWh measured out
of the pack, closing `partial` with reason `window_ended`. The ~0.70 kWh shortfall on
that campaign is accepted for this release and is not addressed here.

No planner decision changes. The five neutrality suites pass unchanged and were not
re-baselined; `economic.py` is touched in two places, neither of which enters the
objective. No storage change, no migration, no sealing change, no new entity.

## A charge that filled the battery, filed as an abandoned one

The 2026-09-10 charge campaign ran from 09:00 to its own planned end at 16:30, took
7.2 kWh into a 10.0 kWh pack, and finished at 100 %. The logbook recorded:

```
Campagne geannuleerd —> 6.54 kWh / 7.19 kWh        (canceled / plan_replaced)
```

Every figure in that line is correct. The sentence is wrong three times over, and the
three faults are independent.

**The reason was invented.** `_decide` compared the ended run's minted **run id**
against the selected publication's **plan id**. A run id is
`sha256(intent|window_start|admitted_at)`; a plan id is `sha256(intent|window_start)`.
Two identity namespaces, so the inequality carries no information at all -- it is
structurally true on every refresh where a run ends and a later publication is
actionable. `plan_replaced` was then asserted as fact, with a withdrawal basis reading
"a different run was running" that nothing had established. The carry machine had
watched the run end and recorded `window_ended`, and its verdict is now preferred here
for the same reason the neighbouring branch has always preferred it. A genuinely
displaced run -- a carried run whose own minted id differs, or a foreign run with
nothing ended -- still reports `plan_replaced`. The stop, the reset and the selected
target are byte for byte what they were: only the reported string changed.

**The outcome had no rung for it.** `plan_replaced` lives in
`EXECUTION_WITHDRAWAL_STOP_REASONS`, which `_close_campaign`'s ladder never branched
on, so it fell through to the generic `elif stop_reason` and became `canceled`. The
`superseded` remap below it required `outcome == partial`, which a withdrawal with a
known target could never reach -- so the word beta.42 added for exactly this case was
dead for exactly this case. `_recovered_outcome` had the rung all along, under a
docstring claiming it applied "the same precedence `_close_campaign` applies". It did
not: identical evidence closed `canceled` live and `superseded` after a restart. The
rung is added in the position the recovery ladder already uses, the dead remap is
gone, and a test now sweeps every stop reason across both ladders rather than trusting
a paragraph.

**The physical evidence never left diagnostics.** `battery_measured_total_kwh` has
been computed at close since beta.54 and reached the diagnostics download and nothing
else. So the four terminal fields a reader needed did not exist, and the shortfall
looked like a plant failure.

It is not one, and the arithmetic says so exactly. A campaign's frozen target sums each
row's **uncapped** allowance while its realised figure sums `min(measured, allowance)`
**per row**, with no redistribution between rows -- so on a sunny day the shortfall
*is* the absorbed production, by construction:

```
6.54   objective        (credited against the plan)
+ 0.66   free sun beyond the row allowances
= 7.20   battery_measured_total_kwh
```

against a 0.6423 kWh "shortfall". The two agree to 0.018 kWh. The success tolerance was
0.36 kWh, so this campaign could never have been recorded as a success -- and that is
a fact about the two definitions, not about the inverter.

`battery_measured_total_kwh`, `absorbed_extra_kwh`, `battery_full_at_close` and
`headroom_at_close_kwh` are now published on the terminal, the campaign event and the
`Last Campaign Result` sensor, and the Activity line says *Partial — Battery Full —
Extra Solar Absorbed* where the evidence supports it. `absorbed_extra_kwh` is derived
from `battery_measured_total_kwh - objective_realized_kwh`, which already includes the
row that caused the close -- summing per-row figures would be short by one row on every
campaign, because beta.35's stop-before-record rule files the terminal first. It is
**null** for a meter-bound export objective, where the realised figure is grid energy
and the pack total is battery energy: their difference is house load the battery
covered, and calling it absorbed sun would be an invention.

**Absorbed production is still not objective progress, and that is deliberate.** If it
were counted, a sunny afternoon would drive the realised figure past a target the plan
had not finished buying towards and `_completion_scope` would end a live campaign
early. The known charge/export asymmetry behind the gap therefore stays as it is; what
changes is that the surface can now explain itself. Nothing about `objective_kwh`,
the frozen target, per-row authority or cross-row catch-up moves.

## The meter's own export had no entity

`realised_export_value_eur` is a **counterfactual**: what an array like yours *without
a battery* would have sold. It has to be, because measured export includes energy the
battery sent to the grid and that sale already sits inside the load-shifting term.

But a dashboard tile reading *Verkoop aan net — 0.49 kWh · € 0.11* is asking the other
question, about the meter, and no entity published it. The figures existed --
`realized_grid_export_kwh` and `realized_export_revenue_eur` have been summed in
`realized_window` since beta.31 -- and reached the diagnostics download and nothing
else. So the only export figure a card could bind to was the counterfactual, and it was
the smaller number.

`realised_metered_export_kwh` and `realised_metered_export_revenue_eur` are now
published on `Economic Value`, projected from the window rather than recomputed. The
volume is meter-bound and carries no efficiency factor anywhere in it; the revenue is
that volume at the export price recorded for each interval, which may have been
reconstructed from the market price and the configured feed-in adjustment -- so the pair
is a measured quantity at a possibly modelled price rather than a settled invoice, and
`metered_export_rule` says so beside it. A quarter that exported with no recorded sell
price is skipped, never valued at zero, so the pair is understated rather than wrong
when a price is missing.

`realised_export_value_eur` keeps its exact meaning and its exact value, and the pair is
deliberately **outside** the decomposition identity: adding it to
`realised_energy_value_eur` would count the same electricity twice under two
conventions. Both spellings are mapped in `_basis_map`, because an unmapped euro
attribute publishes `unclassified` on a `MONETARY` entity silently.

Today-scoped only. A lifetime figure is not publication-only -- a sealed day stores
three keys and would need a storage bump -- and is out of scope here.

## The headroom economics were right and the payload said otherwise

The same day charged to 100 % while every published target read
`required_headroom_kwh: null`, `max_end_energy_kwh: null`, `headroom_until: null`,
`headroom_constrained: false`. As a group that reads as an optimiser that never
protects room for forecast production.

It is not, and the audit is arithmetic. `edge_creditable_energy_kwh` caps how much
terminal inventory may be *valued* at `ceiling - forecast_surplus`, inside the
objective's cost term, and on that refresh it was live and binding at
`10.0 - 1.5 = 8.5` -- exactly the `edge_creditable_kwh` in the dump. Beside it, every
absorbed kilowatt-hour is charged its own foregone export revenue per interval, a full
pack loses the absorption move outright, and the backward pass sees that from the
afternoon. Filling to 100 % was the right answer: net demand was positive from 16:45
onward so no forecast surplus remained to protect, the marginal value of a stored kWh
(0.3701) still cleared the import price (0.3255), and the evening export emptied the
pack to its reserve floor leaving ~17 kWh of room for the next day's 13.46 kWh of sun.

The published triple is a **different mechanism**. `headroom_of` computes
`ceiling - landed[run.end_index]`, where `landed` is the plan's own solved end energy --
no price, no forecast, no comparison. It asks the DP's answer whether the DP's answer
needs constraining, so it can only restate a decision already taken, and it goes null
whenever the plan absorbs nothing further: silent in precisely the case a reader most
wants explained. That restatement is a real job -- `headroom_ceiling_kw` reads
`max_end_energy_kwh` to stop Stage B overshooting the plan -- and it is kept.

What was wrong was the words. The published `headroom_rule` claimed the triple was
"decided here because how much headroom is worth keeping is an economic question",
which is true of a function in another file that the payload never mentioned. It now
describes what it is, names where the economics live, and every target carries a
`headroom_reason`: `plan_landing_energy` when the cap is set, and otherwise
`no_reserve_projection`, `no_planned_landing_energy` or `plan_absorbs_nothing_later`.
Three facts that used to arrive as one silence.

**No hard headroom constraint was added**, and none should be. A headroom term in the
violation element would become safety-class, outrank every price in the horizon and
could make states unreachable; in the cost element it would triple-count, since
`edge_creditable_energy_kwh` already subtracts the whole forecast surplus and the
per-interval pricing already charges the foregone export. The ~0.58 kWh that did reach
the grid that day (~€ 0.16 in hindsight) is forecast under-prediction of surplus, not a
planning error.

## A retention bound the battery could not reach

`retain_until_dc_kwh` walks the value curve in whole lattice buckets and returns the
level at the top of the last paying step. The lattice is sized `ceil(ceiling / bucket)`,
so its top level sits up to one bucket above the pack -- and the example installation
published **10.01 kWh** as an authorisation bound for a 10.0 kWh battery. Same error
class as the export floor that once read 10.7 kWh on this pack and was interpreted as
"never export".

No dispatch was ever endangered: Stage B has always taken `min(until, ceiling)` before
commanding anything. But a bound nobody can reach is not a bound.

The clamp is applied where the row is published, in `quarter_schedule_for`, which
receives the pack ceiling from the layer that owns every physical bound. It is
deliberately **not** on `RetentionGate`: that gate holds prices, a value curve and the
lattice pitch and nothing physical, so that a physical limit has exactly one home. A
first attempt did put it there and the beta.40 neutrality suite rejected it by name,
which is what that test is for. The gate's verdict is untouched, and the clamp may only
ever reduce a bound the economics set lower.

## Deliberately unchanged

- beta.54 Stage B execution fidelity: `decide_charge`, the dispatch clamp order,
  compulsory purchase semantics, frozen row authority, no cross-row catch-up, no
  deficit transfer.
- beta.55 publication: `grid_purchase_kwh`, `production_charge_kwh`,
  `grid_purchase_blocks`, `charge_source`, `next_grid_purchase_at` and
  `next_grid_purchase_end_at`.
- The meter-bound export objective and the battery-bound purchase objective, each at
  its own boundary. P1 stays authoritative for metered export; battery telemetry stays
  authoritative for battery-bound charge progress.
- Reserve feasibility stays lexicographically above cost.
- The decomposition identity, every sealed figure, and `Battery Return`.
- The charge/export `objective_kwh` asymmetry, and the ~60 seconds per quarter the
  accrual does not integrate across a row boundary. Both are recorded and both are
  someone else's release.

## Behaviour change to be aware of

A campaign a newer plan displaced now reads `superseded` where beta.55 read `canceled`,
and one that ran to its admitted window end reads `partial` with reason `window_ended`
where beta.55 read `canceled` / `plan_replaced`. **A dashboard or automation matching
on `result == 'canceled'` to catch replans must move to `'superseded'`.** The Trading
Log documentation carries the new mapping, the physical clause and the reason line
`canceled` never had.

## [1.0.0-beta.55] - 2026-09-09

**The charge window now says which hours it buys in.**

No planner change. `economic.py` is not touched at all, and the five neutrality
suites pass unchanged and were not re-baselined. No Stage B change, no accounting
change, no storage change, no new entity. Everything here is publication, plus a CI
split that is finally balanced.

## A nine-hour charge campaign was never nine hours of buying

A production-absorption quarter is **transparent to a charge run and to nothing
else** -- deliberately, so a sunny quarter does not split a paid charging window in
two and pay the switching fee twice -- and there is no bound on how many may pass. So
one morning purchase, hours of free solar and one afternoon purchase are grouped as a
single campaign: one run, one fee, one nine-hour span. Every figure published about it
was then a battery-side aggregate.

Measured through the production solver on the reference shape: a charge campaign
moving **14.722 kWh**, of which **1.493 kWh was bought and 13.229 kWh arrived free**.
Ninety per cent absorption, across **five** separate stretches of buying. The source
had already recorded the scale in a comment -- absorption was *62 % of the live charge
campaign's energy* -- and named this as a campaign-level question left for later.

## The optimiser was never the problem, and is unchanged

Its objective contains **no term** depending on interval count, run duration or power
density. Every cost the recursion accumulates is an energy at a price, a fee at a run
start, or a per-kWh rate. So for a given charge energy the cheapest quarters are
strictly best, and ties already break to the *smallest* charge. The one shape-sensitive
term, the switching fee, rewards *fewer* runs -- it points the other way.

Adding a concentration preference would therefore have perturbed every plan's
arithmetic to buy a property the solver already has. It was investigated and rejected
on that evidence, and a characterisation test now pins the property so a future change
cannot quietly lose it.

## What is published

**`next_grid_purchase_at` / `next_grid_purchase_end_at`** -- the next *contiguous*
stretch of quarters that actually take energy off the grid.

A block, not a span, and the distinction is the release. Publishing the first purchase
to the last would have restated the same misreading one size smaller: on a day that
buys a quarter at 07:15, absorbs until 15:45 and buys again at 16:00, first-to-last
reads 07:15-16:15 and calls nine hours a purchase window. Each block ends at the first
quarter that buys nothing. A later stretch stays a later stretch, and becomes the next
one when the horizon advances past this one -- so no clock comparison is written.

A quarter counts as buying when its **grid** authorisation clears the actuator floor.
The grid figure, not the battery figure: an absorbing quarter carries a large battery
objective and a grid authorisation of exactly zero, so asking the battery figure would
call every sunny quarter a purchase. A sub-floor import forms no block and, just as
importantly, cannot bridge two.

**On each campaign:** `grid_purchase_kwh` and `production_charge_kwh` -- how much of
the charge is bought and how much arrives free, summing to the objective exactly --
`charge_source`, and `grid_purchase_blocks`, so "one block" is distinguishable from
"the first of five" without publishing an array.

**Unchanged:** `next_charge_projection_at` and `_end_at` keep describing battery
charging, which is what they always measured, and now say so in
`charge_window_rule` beside them. `objective_kwh`, `objective_boundary`, every export
figure and all of beta.54's execution and accounting behaviour are exactly as
released. No published value changes meaning.

## CI: a shard split that reflects the suite

The shard manifest had not been regenerated since beta.42, and
`scripts/shard_plan.py` assigns any unplanned file to shard 1 by design -- silently
skipping a new test file being the worse failure. Every test file added in twelve
releases was therefore landing on shard 1, which ran **29.40 minutes** against 12-17
for the others and set the whole run's wall clock.

Regenerated from the beta.54 timing artifacts and split eight ways, with the pytest
worker count **pinned at four** rather than following the runner's size, so the timing
artifacts stay comparable between runs.

Measured, whole run **29.67 -> 16.02 minutes**; slowest pytest step **27.82 -> 12.72**.
All eight shards started within 1.7 minutes of each other, so the added shards run
concurrently rather than queueing.

**One measurement worth recording, because it bounds what any future split can buy:**
`tests/test_beta40_hard_floor.py` is 26.78 minutes of summed test time -- 25.9 % of the
suite -- and it occupies a shard alone at four shards and at ten. That shard is now the
run's wall clock at **12.72 minutes**, so no shard count reduces this further and
splitting the file is the only remaining lever. Recorded, not done.

Two things the timings say that the projections did not. The single large file
parallelises well at four workers -- 26.78 minutes of tests in 12.72 -- while the
multi-file shards barely do: 10.95 projected against 6.00-11.98 actual, because
collection and fixture setup are real time that per-test durations do not record. So
summed time per shard matters more than the projections imply, which is why eight
shards helped where a regenerated four-way split would have left roughly 25 minutes of
tests on each of three shards.

## [1.0.0-beta.54] - 2026-09-09

**A compelled purchase now buys the production its forecast promised, and an
unavailable investment return finally says why.**

No planner decision, no campaign creation or selection, no reserve, no reachability,
no terminal value, no switching cost, no grid-charge margin, no export permission, no
economics. Seventy-nine neutrality tests pass unchanged and were not re-baselined.
Stage B behaviour moves in exactly one place, described below, and it cannot move for
a discretionary purchase.

## The third instance of one defect

A charge row's objective is fed from two places: whatever production arrives, and
purchase bounded by the row's frozen `grid_authorised_kwh`. That authorisation is the
import the charge was *predicted* to cause, computed inside the solve from forecast
production. Since the plan sized the objective as `forecast_surplus +
forecast_grid_share`, the ceiling the two bounds jointly impose is `measured_surplus +
forecast_grid_share` -- so

    ceiling - objective_rate  =  measured_surplus - forecast_surplus

and **the battery is throttled by exactly the production forecast error.**

The 2026-09-09 campaign is what that looks like. A 13.63 kWh objective over thirteen
quarters is 4.194 kW; against a 2.2 kW production expectation that did not arrive the
controller commands 1.90 kW. The campaign delivered **6.334 of 13.63 kWh at a
1.95 kW mean**, ending `partial` / `window_ended` with the pack at 74 % and 5.5 kWh of
headroom unused. Reconstructed prediction 6.175 kWh against 6.334 observed: 2.5 %.

beta.36 stopped the row's authorisation capping battery power directly. beta.40
stopped the run's remaining budget doing it as a flat pace. This is the same coupling
surviving as *forecast* production, one level further out.

**Two rival explanations were excluded rather than argued away.** A collapsed headroom
ceiling commands 0.00 kW and the deadband holds 4.00 kW, so neither can produce a 46 %
delivery over that window. All three signatures are pinned by tests.

## What changed, and where it cannot reach

Energy **physical reachability compelled** -- safety and coverage purchase -- may now
be bought at the rate that finishes it, past the split its forecast assumed. The pack
must reach its floor whether or not the sun arrived.

Discretionary purchase is **bit-for-bit unchanged**. Buying more than the optimiser
priced is a decision, and the fifteen-minute rolling replan is what makes it.

**This is not catch-up.** The bound is the row's own frozen compulsory share less what
it has already taken; the run's compulsory energy is apportioned across its rows in
proportion to their objectives, so one run's rows can never together claim it more
than once. No earlier row's deficit is reachable, nothing carries between quarters,
and every clamp -- inverter power, pack headroom, state of charge, the actuator step
-- applies unchanged and in the same order. A row that used the authority says so, and
only where the raise actually changed the command.

Where the attribution could not be formed, no compulsory authority is granted. Absent
is not zero, and both read as "no authority" -- the only direction that cannot
over-buy.

## The investment return says why it has nothing to say

beta.51 computed a refusal for every unsealed past day and published it. beta.52 then
bounded the return to the accounting period, which made the sample count zero on an
installation whose sealed days all predate its purchase -- and routed the payload into
the one branch that omitted the refusals. `unsealed_day_reasons` is reachable through
`_roi_provenance` alone, which was spread into the available branch alone. So the
release that added the explanation and the release that needed it cancelled out, and
on the example installation the answer existed, was recomputed every refresh, and
could not be read from the entity or the diagnostics download.

Same argument beta.52 wrote twice for the three figures beside it: published even
here, and especially here.

Beside it, the sealing pass now reports itself -- `last_seal_attempt_at`,
`days_sealed_last_pass`, and `seal_pass_blocked_reason`. The pass opens with a refusal
when no battery plan could be built, and `_build_battery_plan` turns every exception
into `None`, so a site in that state sealed nothing on every refresh and published no
reason for it. A pass that has not run and a pass that found nothing to move are now
different statements.

## Which series, and how much of it

Every unsealed day now carries its missing-interval counts per series -- measurement,
load boundary, price, production, both grid legs -- with `terminal` beside them. One
lost quarter and a lost afternoon are both `intervals_missing`, and only one of them is
worth suspecting a sensor over. Production and grid intervals can go missing
independently of the house series, which the single reason string could not show.

A day the integration was not running for is now classified `terminal` and counted:
`unsealed_day_reasons` iterates the records that exist, so such a day was previously
absent from every published figure -- neither sealed nor unsealed.

## Historical days are not reconstructed

**An interval nobody measured cannot be recovered, and beta.54 does not pretend
otherwise.** Nothing writes a measurement retroactively, and inventing one would put a
fabricated number inside a sealed euro figure. Days that are terminally incomplete stay
unsealed and now say exactly why.

What changes is forward. The open quarter's integral is recorded on every
sixty-second tick rather than only at a graceful stop, so an ungraceful restart has
something to resume instead of starting the quarter from zero -- and the resumed
quarter accrues nothing across the downtime, because the held power is still
discarded. A snapshot whose outage already puts the quarter below its coverage
threshold is now refused up front with its own reason, rather than adopted and then
losing its interval anyway.

**Honestly bounded:** the snapshot deliberately schedules no write of its own. The
store serialises a year of quarter data -- measured at 1.31 MB -- so a per-minute
write of it is roughly two gigabytes a day onto whatever card Home Assistant runs
from. It rides the next routine write instead, which narrows the window rather than
closing it. On an executing campaign, arms and execution records make those writes
frequent; on an idle quarter the nearest one may be the boundary itself.

## Also

A charge row files its own reconciliation row, in the beta.48 block and with the same
vocabulary: the AC energy the pack took, the grid share attributed to it, the
production remainder, and the window each was measured over. It **withholds a
verdict** -- there is no cumulative grid-import counter in this integration, and an
export counter cannot audit an import, so publishing `exact` would be auditing our own
arithmetic against itself.

Two campaign figures gain the bases the old pair could not express, both additive with
no published number changing value: `objective_planned_final_kwh`, the objective as the
plan last stated it rather than the high-water mark it never falls below, and
`battery_measured_total_kwh`, the same measurement without the per-row cap.

## [1.0.0-beta.53] - 2026-09-08

**Three questions answered with the planner's own numbers instead of estimates of
them.**

No planner decision, no dispatch, no campaign lifecycle, no reserve policy, no
terminal value, no export behaviour, no sealed accounting, no storage change, no
migration, no new entity. Everything here is observability, and one figure that was
published without the label it needed.

## The dashboard was re-deriving the plan, badly

Three cards -- how full the pack will be before the next purchase, before the next
sale, and how long before it reaches its minimum -- each estimated the future state
from coarser inputs than the plan used: a daily load total spread flat over
twenty-four hours, a forecaster's own half-hour rows, an approximate conversion loss,
and a guess at which meter face a published objective was measured at. Three
estimates, three different answers, and none of them the plan's.

The plan already holds the exact series. So `Next Planned Action` now carries it as
bounded scalars: `battery_before_next_charge_dc_kwh` and its state of charge, the
same pair for the next sale, and `minutes_until_reserve_floor`, each with the instant
it refers to, the instant that segment closes, and the campaign identity it belongs
to.

**Read, never recomputed.** There is no second simulation here, no conversion factor
and no load or production series of its own -- the plan applied every physical
conversion once, where it belongs, and applying one again here is exactly how the
figure and the plan it describes came to disagree in the first place.

**Each projection is self-describing.** `upcoming` is capped at eight rows, so a bare
number could not always be attributed to a campaign. Every projection now states its
own instant and its own campaign id, and stays complete when the campaign it names is
the ninth and therefore absent from that list.

Null where the plan makes no such claim -- no purchase ahead, or a horizon that never
takes the pack to its floor -- and never zero. Where no projection could be formed at
all, `projection_unavailable_reason` says which fact was missing. That is the same
rule under which a projected state of charge was deliberately *not* published until
now: a young installation whose forecast is still withheld has no honest answer, and
zero would read as "the pack will be empty" rather than "nobody knows yet".

## The most misreadable figure this integration publishes now says what it is

`planned_kwh` changes boundary with the action -- the battery terminals for a purchase
or a discharge, the grid meter for a sale, neither for a curtailment -- and carried no
statement of which. Its own source says reporting one number for all four would be
wrong for three of them, and then published it unlabelled.

`objective_boundary` is now beside it, derived from the same action the energy is, so
the two cannot come apart. And the rule beside that says the thing a dashboard has to
know: **every objective energy published here is AC.** The boundary names the meter
face it is measured at; it is not an AC/DC flag, and no conversion factor should be
applied to any of them.

## Where the realised value actually came from

The accounting published a correct battery comparator and a correct household
position, and nothing that answered the question an owner asks first: how much of
this came from using my own solar, how much from selling it, and how much from moving
it in time.

Three worlds and two transitions answer it exactly. `Economic Value` now carries
`realised_self_consumption_value_eur`, `realised_export_value_eur`,
`realised_load_shifting_value_eur` and their sum `realised_energy_value_eur`.

They do not overlap, and the case that makes that non-obvious is production that went
into the pack and came out after dark. It was not used as it was made and it was not
sold, so it is in neither solar component; it appears exactly once inside the shifting
term, as the import it displaced less the export it gave up. For the same reason the
export component is what a bare array *would* have sold rather than what the meter
recorded -- measured export includes energy the battery sent to the grid, which
belongs to the shifting term and would otherwise be counted twice.

The total is derived from its own two ends and never by adding the three components
up, so their sum is a real check on the split rather than a restatement of it. There
is no plug term and no residual.

**Beside the existing figures and never instead of them.** `realised_today_eur` and
`total_economic_value_today_eur` keep their exact meaning and their four-term
reconciliation. Those are the household's whole position, two of whose terms are
planner valuations; these are measured cash against a stated counterfactual. Two
legitimate questions, and the basis published on each figure says which is which.

## A component that would be wrong is withheld, not published

Two known conditions bias an individual component. Where either holds, the affected
figures are null with `decomposition_unavailable_reason` naming the first one, and the
coverage counts that decided it are published beside them.

The first is a real defect in the existing ledger: the counterfactual export *volume*
accumulates on every interval while its *revenue* accumulates only where a sell price
was recorded, so an interval that spilled production without one contributes
kilowatt-hours at nothing. That understates the export component by exactly what it
overstates the shifting one. The errors cancel in the total -- which is why they were
easy to miss -- and cancellation makes the total sound without making either component
honest.

The second is coverage: actual cash accumulates on every priced interval while the
counterfactual also needs a load and a production reading, and where the two counts
differ the comparison is not like for like.

Self-consumption survives the first condition, because both of its inputs are priced
on the import leg alone and the export hole cannot reach them. That is a precise
split, not a convenience.

**Every existing figure keeps its current value, including where that defect biases
it.** `battery_benefit_eur`, `no_battery_export_revenue_eur`, `realised_today_eur`,
the day identity, `recovered_percent` and every sealed figure are unchanged.
Repairing the ledger changes a write-once sealed number and the recovery percentage
built on it, which needs its own release and a migration; what this one adds is
`counterfactual_intervals_missing_sell_price`, which is what makes the size of it
measurable first. The new figures are held to a stricter standard than the ledger they
sit beside, and that asymmetry is deliberate.

## For a dashboard

Absence is still not zero. `Battery Return` publishes its investment figures only when
`available` is true; when it is false the payload carries `unavailable_reason` and what
was earned outside the accounting period, and the recovery figures **do not exist as
keys**. A card must read `available` first and render the reason. The same applies to
every figure above: a null decomposition rendered as `0,00` would turn a refusal into
a claim.

## [1.0.0-beta.52] - 2026-09-08

**The investment return now covers the investment, and nothing before it.**

No planner change, no economics, no Stage A, no Stage B, no dispatch, no campaign
lifecycle, no export behaviour, no reserve, no safety, no config flow, no storage
change. How a day's benefit is measured is untouched; what changes is which days
the return is allowed to count.

## A date that was published and applied to nothing

`accounting_start_date` has appeared on this sensor since beta.42 and nothing has
ever used it. The cumulative figure summed every sealed day on disk, the trailing
windows looked only at their own width, and the sample count counted everything --
so benefit earned before the battery was bought was subtracted from what remained
to recover, and drove the recovered percentage.

That is not a conservative approximation. Money saved in a week the battery did not
exist cannot recover its cost, and counting it moves the headline number in the
flattering direction. The published attributes said so plainly: `sealed_through`
could sit *before* `accounting_start_date` -- an accounting period ending three days
before it began.

The purchase date is now a hard lower bound on the cumulative benefit, the sample
count and mean, both trailing windows, the remaining-to-recover figure, the
recovered percentage and the payback estimate.

## Nothing is thrown away

Days before the purchase are still measured, still sealed, still on disk, and are
now published under names that say what they are: `sealed_days_before_accounting_start`
and `benefit_before_accounting_start_eur`. Upgrading does not lose them; it stops
them being counted as recovery of a cost they predate.

Without a configured purchase date there is no period to be outside of, and the
figure covers everything it always did. The bound is the operator's statement about
when the battery started earning, not a default.

## When every sealed day predates the purchase

The return reports itself unavailable with its own reason,
`no_finalised_days_in_accounting_period`, rather than the existing "no history".
The two call for different actions -- one installation is waiting for evidence, the
other for the battery to earn something -- and reporting the second as the first
would send an operator looking for a fault in a measurement that is working. What
was earned earlier is published beside the refusal.

## Evicted days are placed whole, never split

Days aged out at the retention edge survive as a running total with a cursor and no
start date. When that cursor falls before the purchase, every day it covers is
outside the period and it is dropped in full. When it reaches into the period the
total is included and `pre_investment_days_included` says it may also cover earlier
days. It is never pro-rated: an estimated share would put a model term inside a
figure whose whole value is that no model can reach it.

## What you may see after upgrading

The cumulative figure, sample count, trailing windows and recovered percentage can
all fall, and on an installation whose sealed days all predate its purchase date the
return will read unavailable. Nothing has been lost and nothing recalculated -- the
figure has stopped counting days that were never part of this investment.

## [1.0.0-beta.51] - 2026-09-08

**A lifetime figure that stops moving can now say what it is waiting for.**

No planner change, no economics, no Stage A, no Stage B, no dispatch, no campaign
lifecycle, no export behaviour, no reserve, no safety, no config flow, no storage
change. Every published euro figure is computed exactly as it was in beta.50.

## The refusal was worked out and thrown away

The sealing pass has always asked, for every retained past day, whether it can be
sealed and why not -- and then kept only the yes or no. So an operator watching the
return sit still had nothing to go on. The per-session rejection counters could not
help either: they are reset by the very restart that made the hole.

Every unsealed past day is now counted under a named refusal, with the last seven
listed individually beside the counts. The counts stay complete; only the per-day
detail is trimmed, because attributes are re-read on every state update.

The refusals are split into the ones that are final and the ones that are not.
Nothing writes a measured interval retroactively and a past day can never gain a
price issuance, so those are finished. A day whose price partition simply is not
loaded gets it on the next pass. Reporting both as "unsealed" was true and useless.

## A completeness claim that never looked inside its own span

`lifetime_history_complete` compared the first day of evidence against the purchase
date and nothing else. On an installation with a three-week hole in the middle of
its accounting period it read `true`.

It now also requires that no day inside the period is unsealed, and publishes
`unsealed_days_in_accounting_period` beside it -- a number, where there was a
boolean that could not be wrong in the direction that mattered. When it is false it
names why: no purchase date, evidence starting after the purchase, or days missing
inside the period.

Holes *before* the purchase date are published as `unresolved_holes_total` and do
not make the flag false. They reach no figure the return is built from, and letting
them pin it false forever would make the flag useless on exactly the installations
with the most history. Counted, not weighed, and not hidden.

## Days that sealed at a quietly short number

The predicate has claimed in prose since beta.42 that nothing is skipped for want of
a price. It never checked. It confirmed that a price *object* came back, while the
lists inside it carry gaps wherever an interval was never published -- and it made
no check at all on generation or the two grid legs.

What that cost is not noise. An interval that cannot be valued is dropped, an
interval with neither grid figure is dropped, and the no-battery comparison needs
generation the actual legs do not -- so a missing generation quarter removed the
avoided-import term while the legs it is differenced against still counted. Every
omission shrinks the day in the same direction.

Such a day is now refused rather than sealed short, exactly as a day short an
interval is. Days already sealed are untouched: the figure is written once and the
pass skips a day that has one, so nothing is retroactively unsealed. Generation is
only required where a source was configured to produce it.

## Also

The export-price basis was cached against a count that moves only when a day is
evicted at the retention edge, while the work it guarded walks the days that are
still retained. An ordinary seal therefore left a stale basis published until the
civil day turned. Latent while sealing was broken; corrected before it could bite.

## [1.0.0-beta.50] - 2026-09-08

**Two ways a finished day was locked out of the lifetime return, and both are fixed.**

No planner change, no economics, no Stage A, no Stage B, no dispatch, no campaign
lifecycle, no export behaviour, no reserve, no safety, no config flow. Nothing here
touches a decision; it changes only which days the accounting is allowed to read.

## A reload cost a whole day

The quarter-hour measurement lives in memory, and every setup builds it fresh --
a restart, an options change, a version upgrade. So the quarter a reload landed in
closed on whatever was observed after it and nothing before, which fails the 80 %
coverage threshold and is never written.

That single missing interval was permanent. Sealing needs every interval of the day
and nothing writes one retroactively, so the whole civil day was refused forever:
a thirty-second options change, and a day of realised benefit gone. On an
installation that reloads most days, the lifetime figure simply stops moving.

The partial integral is now written at a graceful stop and resumed on the next
start. The downtime itself still contributes nothing -- the held reading is
deliberately not restored, so an outage is reported as missing coverage and never
integrated across. A short reload keeps its quarter; a long outage still loses it,
and says so. A crash or power cut writes no snapshot and behaves exactly as before.

All five measurement series resume together -- house, vehicle, generation and both
grid legs. Restoring house alone would have turned a day that could not seal into a
day that sealed at a quietly short number, which is the worse outcome.

## A past day could not reach its own prices

Price evidence is stored per month and loaded on demand, and a refresh only ever
loads today, tomorrow and yesterday. The sealing pass was synchronous, so it could
not load anything -- and it read "this month is not in memory" as "this month never
had prices". A day that was complete and correctly priced was refused as unpriced.

The refusal was also unrecoverable: once the civil clock moved past a month, nothing
would ever load it again. Any day left unsealed at that point was lost for a second,
independent reason.

The pass now makes the evidence it needs reachable before judging, bounded to a
month of candidate days per refresh so a large backlog drains over successive
refreshes rather than in one. Days whose prices were genuinely never recorded
trigger no load at all. The three cases -- never recorded, not currently loaded, and
recorded but missing -- are now distinguished rather than reported as one.

## What you may see after upgrading

**Historical figures can move upward on the first refresh.** Days that were being
refused for a reason that was not true may now seal, so `sealed_through`,
`sample_days` and the cumulative realised benefit can all advance at once. That is
recovery of evidence that was always on disk, not a recalculation: how a day's
benefit is computed is unchanged, and a day already sealed is never touched again.

**Existing measurement holes are not filled in.** A day that is genuinely missing an
interval -- from a reload before this release, or from a real outage -- stays
unsealed. Nothing is reconstructed and nothing is estimated. This release stops new
holes being made and lets already-complete days be read; it does not repair old ones.

Storage moves to minor version 9. The new key is additive and written only at a
graceful stop, so documents from earlier releases load unchanged.

## [1.0.0-beta.49] - 2026-09-07

**Two additive fields on one lifecycle event, and a worked Home Assistant example.**

No planner change, no economics, no Stage B, no dispatch timing, no reserve, no ownership, no safety. No new event, no new sensor, no new lifecycle kind, no new persisted subsystem. Both new fields are publication-only and a structural test says so.

## What a start line could not say

A Trading Log renders one sentence when execution physically begins:

```
Verkopen gestart —> 4.52 kWh —> economische verkoop
```

Neither figure in it existed.

`planned_kwh` on the `started` event is the **creation** snapshot -- written once when the campaign opened and never rewritten, identical on every later kind. It is the right number for the plan-created line and the wrong one here. The execution target frozen at first activation was published **nowhere**: at terminal it is recoverable as realised plus shortfall, but at `started` there is no shortfall yet.

And nothing captured the classification at first execution. `classification_at_creation` is the wrong instant; `final_classification` is the terminal-time **live** value, and the live value legitimately moves -- a campaign spanning two admitted plans reads one category and then another under one unchanged instance id. Rendering either would make a sentence already sitting in a user's history describe a different campaign later.

### Added

- **`frozen_target_kwh`** on the `started` payload -- the execution target as it was frozen at first confirmed activation. `null` when unknown, never `0.0`.
- **`classification_at_start`** on the `started` payload -- frozen at the same instant, from the live value, so a start line cannot change its meaning afterwards.

Both ride the existing exactly-once guard: `started` still fires once per campaign instance, not once per physical arm, so a multi-row campaign re-arming at every row boundary and every `serve_load` gap still logs one start. And neither appears on `planned` or `plan_closed`, which carry no instance id and may carry no execution figures.

## docs/TRADING_LOG.md

A worked example, and the reasoning behind it. **The repository owns no Home Assistant configuration and this release does not change that** -- there is no runtime dependency on `logbook.log` or on any template. The file is documentation to copy from.

Its central point: trigger on the **event**, not on the two campaign sensors. Those are projections, recomputed every refresh, and a trigger on them re-fires whenever any attribute moves even when the state does not -- which is where duplicate lines come from. `current_campaign` also does not return early when idle: it emits its full attribute set with every value `None` and `classification: "unknown"`, so a state-driven template can read a well-formed campaign made entirely of nulls. And `last_campaign_result` **does not survive a restart**, so its disappearance must never be read as a campaign ending.

The event carries none of those hazards. Each kind fires once behind guards the integration already maintains -- including a **persisted** latch on the terminal -- so exactly-once needs no bookkeeping in Jinja, attribute refreshes produce nothing, and a restart replays neither `created` nor `started`.

The example also fixes the mapping: `superseded` is **not** a failure. The integration only renames a `partial` to `superseded` when a plan replaced it, so a displaced campaign that met its tolerance stays `success` and one that did partial work reads as partial work. A reason is shown for `failed` alone, and `unknown` classification renders no type segment rather than the word "unknown".

### Validation

- **8 focused tests**, including one proving a start line cannot change its meaning after the fact
- **38 passed** on the lifecycle-event and beta.45 lifecycle suites
- Neutrality anchors **unchanged and not re-baselined**
- **Mutations: b49 7/7 -- 0 survived, 0 anchors lost.** Three survived a first pass and all three were vacuous tests: two set the frozen fields directly instead of exercising the code that freezes them, and the announcement test looped over events that never fired, so it passed on an empty loop. All three were rewritten; no mutation was weakened.
- Lint and format clean; one sharded full suite green

### Live validation pending

No campaign completed during implementation, so the rendering is **not yet validated against real history**. The next live day should show, per campaign: exactly one campaign-ID line, exactly one plan-created line after it, zero or one start line, an appropriate result line, and exactly one terminal -- with no duplicate `planned` or `started` lines, no reason on a normal completion, no visible `unknown`, and the correct denominator on each line.

## [1.0.0-beta.48] - 2026-09-07

**An audit release. It measures the accounting; it does not correct it.** No planner
change, no economics, no Stage B, no reserve, no ownership, no dispatch timing. The
accumulator this release indicts is deliberately left exactly as it was.

### The dropped-interval defect, now confirmed

Code inspection said `_accrue_quarter_progress` discards the whole sample interval in
which the `(claim_id, quarter_start)` key changes: the reset nulls the cursor and the
next line returns on `previous is None`. The cursor is not among the eight fields
`_capture_quarter_progress` preserves, and `_async_end_row` resets on every handover.

That was a **mechanism**, not a magnitude. Five deterministic tests -- fixed
timestamps, constant 8.0 kW export -- now fix the magnitude, and the numbers correct
the naive reading:

- **A new claim mid-row loses exactly 45 s / 0.100 kWh**, not a full tick. The
  discarded interval carried export only for its last 45 seconds, because the vendor
  register does not go active until after the solve.
- **A row boundary under one claim loses exactly 60 s / 0.1333 kWh**, split as 30 s
  missing from the closing row and 30 s from the opening one. Asserted on both rows,
  since a single total would hide which was short.
- **Two changes on one tick cost one interval, not two.** The reset condition is a
  single `or`.
- **Two changes on different ticks are additive** -- 0.2667 kWh -- and that is the
  shape of every real arm, because the row advances at the boundary while the claim
  cannot land until the refresh has finished its solve.

So it is now a **confirmed accounting defect**, one-sided: it can only under-count.
Whether to repair it is a separate decision, because changing realised energy changes
campaign outcomes and every downstream euro figure.

### Added

- **`sampled_from`, `sampled_to`, `measured_seconds`, `unmeasured_seconds`** on every
  completed row. The nominal window and the measured one are no longer conflated, and
  the gap between them is the defect above, published as a number. It is a duration,
  never converted to an energy: that would need a rate for an interval nobody sampled.

- **An optional cumulative grid export counter** (`grid_export_energy_entity`) and a
  `meter_reconciliation` diagnostics block. This is the point of the release. Every
  other kWh the integration reports is a numerical integral of the one instantaneous
  grid power sensor, so a scaling error, a wrong sign convention or a publication
  stall corrupts all of them identically and **none of them can detect it**. A counter
  the meter maintains itself can.

  Each audited export row states four things and refuses to blur them:
  `physical_export_kwh` (the counter delta -- the only physically independent figure),
  `attributed_export_kwh` (what the accounting accrued over **exactly** the same
  measured window, so the two compare like with like), `unmeasured_seconds`, and
  `unexplained_kwh`.

  **Ambient production is subtracted from neither side.** The realised export figure
  deliberately includes it -- using the marginal figure as the objective *"would
  under-export by exactly the production the site was exporting anyway"* -- so
  subtracting it here would manufacture a discrepancy out of correct behaviour.

  Following the `daily_house_load_entity` precedent exactly: optional, validated by
  unit rather than by a `device_class` selector filter (which is frontend-only and
  would hide entities the integration accepts), no auto-discovery, and **no
  `CONFIG_ENTRY_VERSION` bump** -- an entry saved by an older release loads unchanged.

### Refusals, which are the substance

`not_configured`, `unavailable` and `reset_detected` are all statuses, and none of
them is ever a zero delta. A counter that goes backwards is **rejected, never
wrapped**: one reading cannot distinguish a reset from a rollover. And without a
configured counter the verdict can never be `exact` -- Path A and Path B agreeing
proves only that our own arithmetic is self-consistent, since both integrate the same
sensor. `uncertain` is a pass; a fabricated `exact` would be the one result worth
nothing.

### Validation

- **14 tests**, five of them the deterministic A/B/C proof above
- **193 + 108 passed** across quarter execution, diagnostics, config flow,
  translations, migration, campaign accounting and the beta.44/46/47 arm suites
- **79 passed** on neutrality; planner digests and the beta.40/41 anchors **unchanged
  and not re-baselined**
- **Mutations: b48 14/14 -- 0 survived, 0 anchors lost.** Two survived the first pass
  and both were vacuous tests: nothing inspected a row that was never measured, and
  nothing ever reached the tolerance branch with a real discrepancy. Both gaps were
  closed with tests rather than by weakening a mutation. One of the mutations, C1,
  reproduces a bug found during implementation: reading the counter at the end of the
  interval compares it against itself and reports a zero delta for real energy.
- Lint and format clean; one sharded full suite green

### Live validation pending

The audit is **not yet hardware-validated**, and the example installation has not
configured a counter entity -- which is expected, and works honestly as
`counter_status: not_configured`. The next live export day should provide, over at
least two export arms:

1. `unmeasured_seconds` non-zero on every row, and consistent with the A/B/C figures.
2. With a counter configured: `physical_export_kwh` present, and `unexplained_kwh`
   either within tolerance or explained by a named flow.
3. A control interval with no Alpha EMS export, proving the audit attributes nothing
   it should not.

The observed ~0.63 kWh gap of 2026-09-06 is **still not called a bug**: its window
endpoints were never aligned, and misalignment alone is arithmetically sufficient to
explain it. The instrument now exists to settle it properly.

## [1.0.0-beta.47] - 2026-09-06

**An observability release. No dispatch is made faster.** The battery starts exactly
when it did before: no planner change, no economics, no Stage B authorisation, no
reserve, no ownership or dead-man semantics, no quarter trigger second, and no
boundary-aligned arming. What changes is *when the controller looks*, and what it can
say about what it saw.

The 2026-09-06 evening export session took ~40 s from ownership claim to the vendor
register reading active, and ~80 s to controller-observed delivery. Two separate
causes, and neither was the vendor.

### Fixed

- **The controller was not watching.** `_observe_arm` ran only inside the
  sixty-second physical tick, whose phase is whatever instant setup happened to
  finish. So the delay between the register going active and this component noticing
  was uniform on `[0, 60)`: the three export arms measured **37.1 s, 42.5 s and
  45.2 s** of pure waiting. That delay was charged to `delivery_latency_s`, which is
  prorated into `objective_forgone_to_activation_kwh` -- so an arm that began
  delivering promptly could report having forgone roughly twice what it really did.
  The dispatch register is now subscribed directly, and a **bounded** post-arm sweep
  (10 s, at most 12 passes) covers attributable delivery, which depends on battery
  and meter readings a register event says nothing about. This is a correction to a
  published economic figure, not only to a diagnostic.

### Added

- **Activation latency is decomposed, and every term is measured.** The capture
  showed `solve_ms` of 32.4-35.2 s against `activation_latency_s` of 38.6-41.5 s,
  which says **84-86 % of it is our own Stage A solve** rather than the vendor -- the
  opposite of what the code had assumed since beta.44. Saying so is not measuring it,
  so the interval is now published in parts:

  ```
  activation_latency_s ~= claim_to_write_latency_s
                        + dispatch_write_duration_s
                        + enable_to_register_latency_s
  ```

  The middle term is measured rather than assumed. An identity with an estimated term
  is not a reconciliation, and a residual that silently absorbed the write path would
  hide the one stage nobody has ever timed.

- **`enable_to_register_latency_s` is the first figure this component has published
  about anything outside itself**, and it is named for exactly what it measures: our
  activation write against *the AlphaESS integration's register entity* changing.
  That is not the vendor device and it is certainly not the battery. It was
  deliberately **not** called a vendor latency.

- New arm-measurement keys, all additive and all `null` before evidence exists:
  `dispatch_write_started_at`, `dispatch_enable_written_at`,
  `claim_to_write_latency_s`, `dispatch_write_duration_s`,
  `enable_to_register_latency_s`.

### Not changed

`claim_written_at` keeps its meaning and its value. It precedes the actual write by
the whole solve, and ownership provenance is measured from it -- moving it would have
shrunk the published activation latency with no real improvement, which is a prettier
measurement rather than a faster one. `activation_latency_s`, `observation_latency_s`,
`delivery_latency_s`, `battery_delivery_latency_s` and
`objective_forgone_to_activation_kwh` keep their definitions and their origins; every
attribution and coherence rule is untouched, and ambient production is still never
credited to a dispatch on either boundary.

### Validation

- **5 hypothesis tests**, written and green against the pre-change tree, pinning the
  diagnosis itself: no activation can be written while the solve runs; the tick
  cannot arm an inactive dispatch; a second refresh over a running dispatch never
  re-arms; and both halves of a later boundary-aligned arm -- an admitted row *can*
  build a seven-step sequence without a solve, and *cannot* authorise one without
  recomputing `start_index`, which `INHIBIT_STALE_PLAN_INTERVAL` refuses.
- **21 focused tests**, including a three-term reconciliation that fails if the write
  duration is dropped
- **266 passed** across the arm, Stage-B, ownership, restart and lifecycle suites
- **63 passed** on neutrality; planner digests and the beta.40/41 anchors **unchanged
  and not re-baselined**
- **Mutations: b47 22/22, b44 18/18, b45 23/23, b46 18/18 -- 0 survived, 0 anchors
  lost.** Seven b47 mutations survived the first pass and every one was a vacuous
  test: the reconciliation never exceeded its own terms, the sweep was never run to
  its bound, and the activation predicate was never shown a stop sequence -- which
  writes the enable *first* and then cleans up. The tests were rewritten and one
  predicate was moved where it could be tested; no mutation was weakened.
- Lint and format clean

### Live validation pending

This prerelease is **not yet hardware-validated**. The next live day must show, over
at least two charge arms and two export arms, reported as median and worst case:

1. `activation_latency_s` **statistically unchanged** from the 39.8 s median baseline
   -- beta.47 is not supposed to make dispatch faster, and a change means something
   unintended moved.
2. register-to-observed **under 2 s median**, against the 42.5 s baseline.
3. `enable_to_register_latency_s` present on **every** arm, and never exceeding
   `activation_latency_s`.
4. The three-term identity reconciling to within ~0.2 s on every arm.

## [1.0.0-beta.46] - 2026-09-06

**An arm-observability fix, and nothing else.** No planner decision, no economics, no
buy or sell scheduling, no reserve, no export protection, no admission, no dispatch
behaviour, no actuation timing and no campaign-lifecycle change. This is not Phase 9
and adds no activation cost to the planner.

The 2026-09-06 charge ran for eight hours, moved 13.72 kWh against a 15.11 kWh promise,
and filed an arm measurement that said:

```
objective_kwh: 0.0
objective_forgone_to_activation_kwh: null
delivery_latency_s: null
delivery_evidence: sources_incoherent
battery_delivery_latency_s: 43.4
```

Three separate defects, all of them in the read-only measurement layer.

### Fixed

- **The arm objective was the wrong quantity, and was structurally always zero.**
  `_observe_arm` captured `_objective_kwh_for(self._quarter)`, which returns the
  *realised* objective of the row in flight -- `min(realised, allowance)`. An arm opens
  the instant its claim is written, when nothing has been realised, so the figure was
  `0.0` on every arm that has ever run. It now sums the **planned** objective of the
  arm's own maximal contiguous stretch of executable rows, read off the frozen schedule
  Stage B holds, at `QuarterRow.objective_kwh`'s own boundary: battery for a charge,
  meter export for an export. Published beside it: `objective_boundary`, `row_count`
  and `planned_span_s`, so the derivation is legible rather than asserted.

- **`objective_forgone_to_activation_kwh` could not exist, and would have been wrong
  the moment it could.** It is derived from the objective, and zero times anything is
  zero, which the guard then correctly withheld -- the right answer for the wrong
  reason. It was also prorated over a single quarter, which against a real multi-row
  objective charges the arm's entire promise to its first fifteen minutes. It is now
  prorated at the arm's mean planned rate over `planned_span_s`, and the delay is
  clamped to that span, so an arm can never forgo more than it ever planned to deliver.

- **Delivery evidence compared a dataclass to a string.** `self._coherence` holds a
  `ControlCoherence`; `COHERENCE_OK` is `"ok"`. So
  `self._coherence not in (None, COHERENCE_OK)` was true on **every** tick that carried
  a verdict at all -- which is every tick after the first of a run, the field being
  `None` only while idle. Delivery was therefore evaluated exactly once per arm, before
  the setpoint had reached the pack, and every later sample was discarded as
  `sources_incoherent`. The gate now reads the state. The live 43.4 s
  `battery_delivery_latency_s` was the honest half of that same tick.

- **One bad tick no longer labels the whole arm.** The incoherent reason was written
  with `setdefault`, so the first hiccup latched for the arm's life. Evidence is a
  statement about the observation that produced it, so it is assigned; and a tick whose
  sources were all readable with nothing above the production surplus now says
  `incomplete` rather than wearing an older failure.

- **The beta.44 arm test rig fabricated a type production never produces.** It set
  `coordinator._coherence` to the *string* `"ok"`, which is why an object-versus-string
  comparison passed a suite written to protect it. The rig now builds a real
  `ControlCoherence`.

### Not changed

Stage A's objective and every planner decision; buy and sell economics; reserve
feasibility, headroom and the export gate; tomorrow-price handling; run count,
direction changes and campaign grouping; scheduling; Stage B setpoints, ownership, the
dead-man and admission semantics; the beta.45 campaign lifecycle and restart recovery.
The attribution rules themselves are untouched: ambient production is still never
credited to a dispatch on either boundary, an unreadable surplus still refuses to
attribute, and `null` is still never zero.

`arm_measurements` remains session-local and is read by the diagnostics block alone --
retention is not redesigned here.

### Validation

- **17 new tests**, and the beta.44 arm suite corrected to the real coherence type
- **277 passed** across the arm, Stage-B, ownership, restart and lifecycle suites
- **98 passed** on neutrality; planner digests and the beta.40/41 anchors **unchanged
  and not re-baselined**
- **18 mutations killed, 0 survived, 0 anchors lost** (`tools/mutation/b46.py`). Four
  survived the first pass, every one of them a vacuous test: the gap test never
  exercised the backward walk, the forgone test never exceeded its own span, and the
  evidence test never asked a healthy arm to go blind. The tests were rewritten; no
  mutation was weakened. Two beta.44 anchors pointed at lines this release rewrote and
  were re-anchored on the current source, same claim and same test: b44 is 18/18 again.
- Lint and format clean
- **Final full suite: 5005 passed, 0 failed, 3 pre-existing skips** -- one sharded
  run at `-n 16` with `PYTHONHASHSEED=0`, no serial rerun

## [1.0.0-beta.45] - 2026-09-06

**Every campaign that started published a failure moments later, and then finished in
silence.** The live trading log read:

```
Laden gestart — doel 15,11 kWh — economic buy
Campagne mislukt — 0.0 kWh van 15,11 kWh — quarter progress unknown
```

while that same charge went on running for five more hours. The 2026-09-06 capture
shows both halves at once: `campaign_realized_kwh` at **6.323 kWh** and still
accumulating across thirteen closed quarters, beside a public result of `0.0`.

**Nothing was wrong with the execution, the accounting or the planner.** Stage B was
running, ownership was `owned`, and the thirteen quarter figures sum to 6.324 kWh
against the 6.323 the campaign held. The defect was entirely in the publication.

### Fixed

- **A live campaign was recovered as a restart corpse, on the refresh after it
  started.** `_recover_campaign_lifecycle` runs on every report — deliberately, since a
  never-started instance cannot be classified at restore time — and asked only whether
  a persisted mark existed and which marks it carried. Neither question can tell a mark
  left by a previous process from the mark of the campaign this process is running. So
  the first report after `started` found `started` present and `stopped` absent, took
  the branch labelled *"the restart is the stop"*, and published `failed` /
  `quarter_progress_unknown` — with `recovered_after_restart: true`, when no restart had
  happened. It then latched the instance closed, so the genuine terminal was refused by
  `_lifecycle_removed`'s own exactly-once guard and the campaign ended with no line at
  all. A campaign is now recoverable only when its instance is **not** the one open in
  memory; on a real restart that attribute is `None`, so recovery is untouched.
- **The realised figure a restart recovers was structurally zero.** The mark's
  `realized_kwh` was written once at creation and refreshed only by a campaign-scoped
  stop, so even a *legitimate* restart mid-campaign reported `0.0` and filed `failed`.
  The realised total, the frozen target, its tolerance and measurability now move with
  the campaign, on the save the caller already schedules. A genuine restart files
  `partial` against the real figure.
- **The published `window_end` was the row in flight, not the campaign.**
  `_campaign_end_utc` is a high-water mark of rows already executed — its own
  declaration warns that conflating the two is how a thirty-three-row campaign reported
  a window three rows in — and it was published as `window_end` on every event and on
  the persisted mark. The capture had 10:15Z against a planned end of 15:00Z. The
  public window is now the planned end, with the observed one as a fallback only.
  `campaign_end` keeps its name and meaning in diagnostics, and `planned_end` is
  published beside it.

### Added

- **A plan line, before the action.** Two new lifecycle kinds, `planned` and
  `plan_closed`, and a `planned` state on *Current Campaign*. `planned` fires about one
  planning cadence before the first executable row, carrying the purpose, the objective
  boundary, the promise and the window — and no plan id in any rendered field.
- **Continuity that survives replanning.** An announcement cannot be tracked by
  `campaign_id`: that identifier is a digest of the campaign's *end*, and the end moves.
  The same live charge was published as `af82a579ac6a803a` (end 15:00Z) and ninety
  minutes later as `c9d9217306560d3a` (end 14:45Z), because the optimiser ends a charge
  earlier as the pack fills. Continuity is therefore *same purpose, and the windows
  genuinely overlap* — **both** halves of the overlap, strictly, on half-open intervals.
  The one-sided form the executor uses for runs is sound there only because a carried
  run is already executing; an announcement has no such footing and would match a
  campaign lying entirely in the past.
- **Policy C on a material change:** the first `planned` event stands and the attributes
  move under it. The tail moves on nearly every refresh, so a "replanned" line per
  wiggle would rebuild exactly the per-quarter noise this surface exists to replace. A
  campaign that does *not* continue the announcement closes it `superseded`; a window
  that passes unstarted closes it `not_executed`.

### The accounting fence

A planned-only announcement exists before any instance is minted, so it can end without
a campaign ever having existed. That ending is **publication-only**: it carries
`campaign_instance_id: null` and **no `realised_kwh` key at all** — not `0.0`, not
`null`, because a null invites a template to render a zero and "0.0 kWh" against a
promise is the precise lie this release removes. It never enters `_close_campaign`,
`_lifecycle_removed` or `_publish_recovered_terminal`, never latches an instance, never
writes the campaign mark, and **never updates `last_campaign_result`** — which answers
"how did the last campaign that actually ran turn out", a question an announcement has
no answer to. One rule spans both vocabularies: *no announcement event uses a campaign
kind, and no campaign event carries a null instance id.*

### Not changed

Stage A's objective, every planner decision, reserve, Safety Buy, Coverage Buy, the
switching cost, the grid-charge margin, PV retention and absorption, the controllability
floor, Stage B's equations, rolling required power, setpoint correction, ownership,
`releasing`, the beta.44 arm instrumentation, economic-value and battery-return
accounting, and the `campaign_id` algorithm itself. **No physical stop timing moves:**
`_campaign_still_published`, `_campaign_row_is_final` and `_completion_scope` are not
touched, and the diff contains no line naming any of them.

The `campaign_id` churn documented above is real and remains **deferred**. It is masked
by the frozen-schedule clause of `_campaign_row_is_final` for a campaign inside one
admitted plan, which covers both shapes on the example installation today.

### Verification

- 31 new tests; **23 mutations, 23 killed, 0 survived, 0 anchors lost**. One survivor in
  the first pass was a vacuous test — it gave the orphan a different `campaign_id` from
  the live campaign, so a campaign-keyed guard reached the right answer by accident. The
  test was rewritten to the shape that actually matters, one campaign attempted twice.
- Neutrality digests and the beta.40/41 anchors **unchanged** — a pass, not a re-baseline.
- One beta.42 test changed by design: it pinned the vocabulary at exactly four kinds. It
  now asserts the stronger rule — the campaign kinds are exactly those four and the
  announcement kinds are disjoint from them.

### Not validated

No beta.45 code has run on hardware. This is a prerelease for live validation.

## [1.0.0-beta.44] - 2026-09-06

**One economic campaign can ask for several physical arm cycles, and no published
figure said so.** The optimiser prices a campaign as one uninterrupted run and charges
one fee for it. Stage B may arm, stop and re-arm several times inside that same
campaign: a `serve_load` gap between two exports, or a PV-only `hold` inside a charge,
each force a stop and a fresh marker claim. On the 2026-09-05 horizon that was **eleven
arms against two direction changes** — nine of them free.

The reason is structural and is now measured rather than guessed at. The DP's state is
`(interval, bucket, carry, run_state)` and `run_state` is a *direction*: both
`ECONOMIC_ACTION_EXPORT` and `ECONOMIC_ACTION_DISCHARGE` set `_RUN_DISCHARGE`, so
`export → serve_load → export` costs the objective exactly nothing. The codebase already
called those splits reporting artefacts. They are — for the fee. Underneath each one is
a real arm cycle.

**Nothing in the planner moved, and that is this release's hard gate.** The DP
objective, `minimum_trade_gain_eur`, the grid-charge margin, the throughput cost,
terminal value, reserve feasibility, reachability, headroom, Safety Buy, the
battery-side charge objective, the meter-side export objective, PV retention and
absorption, and every beta.43 behaviour are untouched — proven by the seven neutrality
digests and the beta.40/41 anchors passing **unchanged**, not re-baselined.

### Added

- **An arm plan.** `arm_count`, `campaign_count`, `segment_count`,
  `executable_segment_count`, `direction_changes` and `runs_total` published together,
  so the eleven-against-two gap is readable without reconstructing it by hand. An arm is
  one maximal contiguous stretch of executable rows, because a non-executable row makes
  the tick stop the dispatch and the next executable row claim the marker again — it is
  **not** inferred from the campaign or direction-change counts.
- **Per-arm detail**, bounded: `arm_index`, `intent`, `starts_at`, `ends_at`,
  `objective_kwh` at the boundary it is paid at, and `marginal_value_eur`.
- **The plan-versus-execution mismatch.** `runs_refused_nothing_armable`,
  `energy_planned_on_refused_runs_kwh` and `value_planned_on_refused_runs_eur` — runs
  Stage B can never arm because no row of them is executable. Value is measured as the
  advantage over leaving the battery alone, so ambient production and unavoidable
  household import sit inside the idle counterfactual on **both** sides of the
  difference and neither can be reported as dispatch-caused.
- **Per-arm physical measurement, with the two clocks kept apart.** The live capture is
  why: one arm's claim was written at 22:15:05.2, the vendor register's own
  `last_changed` was 22:15:42 — **37.3 s** — and the first tick that saw it was
  22:16:36.9, giving **91.7 s**. A single figure would have reported the vendor as two
  and a half times slower than it is, and a later release would have priced an arm
  against our own sixty-second cadence.
  - `activation_latency_s` — the vendor's clock, accepted only across an observed
    inactive-to-active transition at or after the claim. Precision is bounded by the
    source integration's poll interval, which is disclosed and never corrected for.
  - `observation_latency_s` — our clock, and it includes our cadence on purpose.
  - `delivery_latency_s` — the first coherent delivery **attributable to the dispatch**:
    caused export above the measured production surplus at the meter, or grid-caused
    charge above it at the battery.
  - `battery_delivery_latency_s` — any battery charge, published beside it precisely so
    ambient absorption can never be read as proof that a dispatch started.
  - `objective_forgone_to_activation_kwh` — derived, not measured, with its formula
    published, and an upper bound because ambient behaviour may have delivered part of
    it anyway.
  - `null` is never zero. Missing evidence names itself: `no_observed_transition`,
    `register_predates_claim`, `sources_incoherent`, `delivery_not_attributable`,
    `restarted_before_evidence`, `incomplete`.

### Fixed

- **A duplicated attribution computation.** `_coverage_attribution` was called twice
  with byte-identical arguments; the second call is removed. No figure changes.
- **A docstring describing a solve that has never existed.** `_safety_buy_attribution`
  claimed `build_outcome` re-solves under the coverage economics where coverage was
  promoted. It does not, and never has — it carries the compelled total forward instead.
- **A stale `solve()` docstring** that described the recursion as three-dimensional. The
  carry axis has been a dimension since beta.41.

### Not changed, deliberately

An **activation cost inside the objective** is not added here. Making the DP see an arm
boundary requires widening `run_state`, which is roughly a third more work on five or
six full backward inductions — 31–35 s becomes ~41 s on the reference hardware, on a
host where beta.43 already documented that budget as the cause of two-cadence staleness.
And the figure it would be calibrated against does not exist yet: two live tracking
errors, −0.017 kWh on a 0.25 kWh objective and −0.047 kWh on a 1.02 kWh one, cannot
separate a fixed per-arm loss from a proportional one. This release produces that
measurement.

An **export-threshold alignment** was designed, challenged and withdrawn. `caused_export`
is derived *from* `flows.export_kwh` and never feeds back into it, and the cash term
prices `flows.export_kwh` unconditionally — so moving that threshold changes the label
and the permission and not one euro. It would also have stopped sub-threshold export
remainders from needing the export permission, loosening `allow_battery_export`.

A **charge-side materiality gate** is not added, and the question is not closed:
`charge → HOLD → charge` mints a second arm while `run_start` stays false, so
`minimum_trade_gain_eur` does not cover every physical charge arm. No additional gate is
currently justified; revisit only if these measurements expose an uncovered
economically relevant shape.

### Verification

- 25 new tests; **18 mutations killed, 0 survived, 0 anchors lost**. Two survivors in the
  first table were vacuous tests and both were rewritten — one asserted a bound on a
  ring the test itself had constructed, so the declaration it was meant to protect was
  never executed.
- Neutrality digests and the beta.40/41 anchors **unchanged**.
- No new entity, no new persistent store, no configuration key. Everything lands in
  existing bounded diagnostic rings.

### Not validated

No beta.44 code has run on hardware. This is a prerelease for live validation.

## [1.0.0-beta.43] - 2026-09-06

**A row's measured energy did not survive its own boundary, and a campaign with more
than one row could not report what it had done.** On the sixty-second tick the
executing slot advanced to the successor row and the accumulators were rebased onto it
*before* the ended row was read — so the row that had just finished recorded `0.0`.
The capture/restore pair inside `_async_end_row` was written to protect those totals
across the physical stop, which happens two statements later than the loss.

The outcome depended on something with nothing to do with the plant: a row **with** a
successor recorded zero, and a row that ended with nothing after it recorded the truth,
because that path returns early and never resets.

Measured on the example installation, 2026-09-05. The 20:15–20:30 export row filed
`realized_grid_kwh: 0.0` with a 100 % shortfall while the physical decision ring held
`grid_realized_kwh: 0.494` for that same row twenty-three seconds before it ended. All
nine completed rows of that capture split exactly along "has a successor", across two
campaigns and both directions — which is why a 3.62 kWh charge campaign reported an
empty result beside five recorded rows.

**Nothing in the planner moved.** The DP objective, the reserve, the three purchase
categories, terminal value, PV retention and absorption, Stage A authority, Stage B
admission, the meter-side export objective, the battery-side charge objective,
household-load compensation, charge ramping and every safety gate are unchanged —
proven by the seven neutrality digests and the beta.40/41 decision anchors being
byte-identical.

### Fixed

- **The boundary.** The ended row's totals are captured before the slot advances and
  handed to the row-closing path, so a row is recorded and accrued from its own
  measurement. beta.35's stop-before-record rule is untouched: only the accounting
  moved, never the physical write.
- **The accrual reaches the campaign.** `_async_end_row` now accrues before the stop,
  which is what beta.36 did for its sibling `_async_end_quarter` and only that one —
  the stop reaches `_close_campaign`, which nulls the campaign identity, so the
  accrual afterwards early-returned on its own guard.
- **A row is judged at its own allowance.** `_record_completed_quarter` has stated
  since beta.35 that *"the subject is a parameter, not `self._quarter`"* and then read
  three figures off properties resolving against the field. Both recording callers
  arrive after the slot has moved, so a finished charge row was capped by the
  **successor's** envelope — zeroed outright where that successor was a `serve_load`
  gap. Export was never affected; its objective is a plain metered field.
- **The terminal is not read through a rebased row.** `_async_stop_dispatch` cleared
  the executing slot and the exactly-once accrual latch *before* `_close_campaign`,
  making the open-quarter term it promises to include structurally zero. Both moved
  after the terminal.
- **`rows_completed` is a real count.** It was the same local as `quarters_admitted`
  published twice, which read as corroboration: on 2026-09-05 both said 2 while three
  completed rows carried the campaign id. It now counts rows, and the closing row that
  beta.35 deliberately records *after* the terminal is counted through the accrual
  latch rather than dropped.
- **`objective_row_count` is set on both branches**, so a campaign read through the
  `execution_targets` fallback no longer publishes the previous campaign's count.

### Added

- **The campaign target may grow, and still may never shrink.** A campaign that opened
  with one published row froze a 0.25 kWh target, ran three rows whose meter
  objectives summed to 1.50 kWh, and filed `success` at `0.233 of 0.25` beside
  1.206 kWh of recorded export. The freeze exists so Stage A changing its mind cannot
  make a shortfall retroactively successful; it was never meant to cap a campaign at
  the fraction of itself that happened to be published when it started. Monotonic,
  identity-guarded, and read only from the live publication — nothing recorded is
  rewritten.
- **`releasing`, for a dispatch we armed and have already stopped.** The vendor's
  dead-man keeps `dispatch_active` true for minutes after our own quarter-boundary
  stop releases the marker and clears the causal record, so `ownership_of` answered
  `foreign` about our own cleanup — and `_decide` turned that into
  `ownership_conflict`, a reason in neither the failed nor the completion set, which
  falls through to `canceled`. **Authorisation-identical to `foreign`**: no write, not
  owned, every gate refusing on "not owned" refuses on it unchanged. Reachable only
  against a release receipt whose recorded dead-man deadline still matches the
  register's and has not passed; without that proof the answer stays `foreign`, and no
  fixed grace period is invented.
- **A controllability floor for `net_export`, beside the resolution floor and not
  instead of it.** `MIN_EXECUTABLE_QUARTER_KWH` keeps answering *can the actuator
  express this?* — one step held for a quarter. The new
  `MIN_CONTROLLABLE_QUARTER_KWH` answers *can the loop hold it?* and is derived from
  the deadband the controller will not correct inside plus one step it cannot express.
  The live row that made it necessary published a 0.04 kWh meter objective, 0.16 kW
  average: its entire incremental export revenue was 0.0083 EUR against 0.010 EUR of
  deadband exposure, while the 0.21 kWh of avoided import beside it — the great
  majority of the row's published value — needed no dispatch at all. Export only; a
  charge objective is battery-side, its rows are continuations inside one arm, and
  `retention_authorised` is how 62 % of the live charge campaign's energy reached the
  pack. **A skipped row is not a failure**: self-consumption continues and the energy
  stays for a window that can be steered.
- **`upcoming` on Next Planned Action** — the campaigns ahead, at most eight, ordered
  by start, each with absolute instants, the objective at the boundary it is paid at,
  `will_execute` and `skip_reason`. A dashboard no longer has to parse the diagnostics
  download to show a trading log.
- **Join keys.** `open_campaign` gains `campaign_instance_id` and `campaign_end`;
  `admitted_plan` publishes the `campaign_id` and `campaign_end` it has carried since
  beta.32.
- **`objective_rows_realised` on the terminal** — the rows the total was summed from,
  so a terminal that disagrees with its own history is visible from one payload.
- **`seq` and `cadence` on every lifecycle transition.** Three cadences write the
  trail and the quarter refresh threads one instant through a body that takes 31–35 s
  on the reference hardware, so it stamps transitions half a minute stale while the
  tick stamps fresh ones — the 2026-09-05 trail holds `cleanup_complete` at 17:30:20
  followed by `foreign` at 17:30:05. `at` is unchanged; the order is now readable
  without inventing a clock.
- **`published_at` and `completed_campaign_is_current`**, and `completed_campaign` is
  re-rendered at the write boundary alongside the two blocks that already were.

### Verification

- 38 new tests across four files; 19 mutations killed, 0 survived, 0 anchors lost.
  Five survivors in the first table were tests aimed at the wrong surface and every
  one was rewritten — including a gap test whose fixture allowances made two
  equal-and-opposite errors cancel exactly in the sum, so it now asserts per-row
  accrual increments.
- The mutation runner is hardened. `read_text`/`write_text` is not a round trip on
  Windows: it rewrote every line ending in an LF file, its own content hash then
  reported drift on a file it had just restored correctly, and `restore()` reached for
  `git checkout` — which discards uncommitted work on the dirty tree this harness is
  designed to run against. Reads and writes now preserve line endings, and recovery
  restores captured content instead of `HEAD`.

### Not validated

No beta.43 code has run on hardware. This is a prerelease for live validation.

## [1.0.0-beta.42] - 2026-09-05

**The figure labelled "realised net value" was never a battery comparator, and an
investment return built on it would have said the battery destroys value.** Written
out, `realized_net_value_eur` equals `TRUE − Σp·min(I,N) + Σs·X`: it subtracts the
household's whole unavoidable import bill and credits back PV export that needed no
battery. `Σp·min(I,N)` dominates, so the number is structurally negative for any
household that imports anything. Its own docstring was accurate — *"what the
household is better off by"* — it was the name that misled, and this release adds the
comparator rather than renaming that one.

Two further Phase-7 defects were found alongside it and are fixed here. The
no-battery export leg `max(0, PV − L)` **did not exist anywhere**, so PV surplus
revenue was credited to the battery. And the counterfactual was differenced against
the wrong meter: `baseline_at` excludes the electric vehicle, `grid_import_at`
includes it, so on any interval the vehicle drew, `max(0, load − pv) − import`
collapsed to zero and the battery's contribution vanished from the realised figures
with nothing saying so. Only one of the two terms had ever been re-based.

Nothing in the planner moved. The DP objective, the reserve, the three purchase
categories, Safety Buy and Coverage precedence, terminal value, PV retention, Stage A
authority, Stage B admission, opened-row authority and the no-catch-up rule are all
unchanged — proven by the seven neutrality digests and the beta.40/41 decision
anchors being byte-identical.

### Added

- **Realised battery benefit.** `realized_battery_benefit_eur` = no-battery net cash
  less actual net cash, over four measured cash legs. It reads no state of charge, no
  capacity and no efficiency, which is what makes it the only figure here an
  investment return may be built on — and a test pins that rather than assuming it.
- **The no-battery export counterfactual**, with `realized_no_battery_export_kwh` and
  `realized_no_battery_export_revenue_eur` published beside the import leg.
- **`DayRecord.total_load_at()`**, the whole-household reading, carrying
  `baseline_at`'s validity rule: `None` when an expected flexible-load sample is
  missing, because the total is then unknown by exactly the amount nobody measured.
  `baseline_at` is unchanged — the forecast and learning paths legitimately want it.
- **Historical persisted-day pricing.** A past day is priced from the issuance stored
  for it, on the basis published at the time, never on a setting the operator has
  since changed. `realized_window` previously reported `days_priced: 1` on every
  installation because `price_forecasts` only ever holds today and tomorrow.
- **Day finalisation and a sealed lifetime total.** `day_finalizable` refuses a day
  for five named reasons; a qualifying day's benefit is sealed once and folded into a
  running total when the record is evicted at 365 days. Storage minor 2.7 to 2.8,
  additive.
- **Battery Return sensor**, state in percent so Economic Value stays the only
  EUR-valued state. Optional gross investment, subsidy, other credit and a purchase
  date. Trailing 30- and 90-day figures, a payback estimate from the 90-day mean, and
  two named refusals: below 30 priceable days it is arbitrary rather than
  conservative, and at a non-positive mean it withholds rather than dividing.
- **Campaign lifecycle events and two sensors.** `alpha_ems_campaign` fires
  `created`, `started`, `stopped` and `removed` at most once each per
  `campaign_instance_id`, persisted so a restart replays none of them.
  `current_campaign` and `last_campaign_result` publish the same state a dashboard
  needs. Two new outcomes, `not_executed` and `superseded`.
- **A missing-tomorrow-prices regression**, captured live at 01:00: a 91-interval
  horizon `limited_by: prices`, no bridge requirement, no Safety Buy, no violation.
  Across eight starting states the compelled purchase is byte-identical to the
  complete-horizon solve, so an unpublished day can never manufacture a Safety Buy.
- **A `forecast` ledger basis**, the seventh word. `planner_derived` was carrying two
  claims: the optimiser valuing energy that *exists*, and its estimate of energy that
  has not moved. Only one of those can still be falsified by the weather.
- **`figure_basis` on the Economic Value entity.** The basis map existed for four
  releases and the entity could not see it — an operator saw fifteen adjacent euro
  attributes spanning four kinds of number, distinguished only by their names, on an
  entity Home Assistant labels `MONETARY`.
- **`source_incompatible` daily-validation status.** A 220 kWh whole-site counter
  against a 20 kWh house published roughly -91 % beside the word `comparable`. The
  observed ratio is now published and no unit is reinterpreted.
- **Persisted solve timing.** `solve_ms` and `solves` join the decision ring, so
  "what does a refresh cost, and has it moved?" is answerable from inside the
  codebase.

### Fixed

- **`realised_net_value_eur` was labelled `measured`** while one of its addends is
  attributed. A total is no stronger than its weakest addend.
- **The published `solve_rule` misdescribed the pass structure it exists to
  explain**: three unconditional passes claimed, four actual, `coverage` named
  nowhere.
- **`reconciliation_error_eur` advertised a check it does not perform.** The total is
  *defined* as the sum of the addends, so the residual can only ever be rounding. It
  now says what it actually verifies.
- **Plausibility sanitisers on the grid-budget path.** A PV spike could drive the
  measured surplus high enough that the grid-import ceiling accrued nothing for a
  whole quarter, removing the only bound on buying.
- **Control-grade freshness on the safety gate.** The actuation path was handed the
  300-second diagnostics bound where the 90-second control bound exists for exactly
  this, and the state-of-charge entity is not in the coherence source set — so a
  reading between 90 and 300 seconds old was caught by nothing.
- **Two stale execution claims that ship to readers**, including the `contract_rule`
  carried inside *every published execution target*, which still said only a charge
  can execute — untrue since beta.27 admitted `net_export`.

### Verification

- Suite 4790 to 4894 tests. Serial 90 min to 51:33; `-n 16` 34 min to 14:06; the
  development tier is 28 s; the slowest single test 14.2 min to 4.2 min. No test was
  removed and no assertion weakened.
- Solve grids for the four hot files are memoised behind a shared cache that refuses
  anonymous callables, so a key collision is not expressible.
- Deterministic sharding from measured JUnit timings, with the manifest committed
  and CI reading it. **Measured on GitHub: 29.6 min total against beta.41's 127 min**,
  on 4-core runners at `-n auto`. The four shards ran 27:52 / 15:46 / 16:03 / 13:51 --
  a 1.94x spread rather than the 1.00x the plan projected from local timings, because
  a 4-core runner parallelises differently from a 16-worker development machine.
  Re-planning from the CI artifacts closes the spread on paper and gains almost
  nothing in practice: `test_beta40_hard_floor.py` alone is 26.92 min of CI processor
  time, which is 97 % of an ideal shard, so the slowest shard was already at the floor
  no split can beat. Splitting that file further is the next real gain and is not
  attempted here.
- Mutation testing moved into `tools/mutation/` and hardened: content-hash snapshots,
  deterministic restore, a lock, and — new here — refusal of any anchor that does not
  match **exactly once**. Six anchors were ambiguous and had been silently mutating
  their first match; four of those predated this release.
- 352 mutations killed, 0 survived, 0 anchors lost. The beta.42 table found five
  vacuous tests, including both guarding this release's own headline corrections;
  every one was rewritten rather than the mutation weakened.

### Not validated

No beta.42 code has run on hardware. This is a prerelease for live validation.

## [1.0.0-beta.41] - 2026-09-04

**The optimiser could not value stored energy above the export rate, so it stopped
buying entirely.** On 2026-09-03 at 20:45, live on `beta.40`, the example
installation held 4.6 kWh in a 10.0 kWh pack against a 2.0 kWh floor, tomorrow's
day-ahead prices were fully published, tomorrow forecast 3.6 kWh of production
against 10.1 kWh of load, and the pack reached the floor at 02:45 and could not
refill itself. Stage A returned `runs: []`, `run_count: 0`,
`reason_code: no_material_economic_action`.

The figure that explains it is `stored_energy_marginal_value_eur_kwh: 0.15013`,
which is exactly `discharge_efficiency x terminal_export_price`
(0.948683 x 0.15825). Break-even for any grid charge was therefore **0.0924
EUR/kWh** -- below the cheapest quarter this installation has ever recorded
(0.15285). **No price cleared it, ever.** The user's 0.20 EUR minimum trade gain
and 0.05 EUR/kWh grid-charge margin were never reached: the per-kWh gate refused
first, and would have refused at a zero margin too. They are unchanged by this
release, and the settings were never the cause.

Two defects locked together to produce that number, and neither substitutes for
the other.

### Fixed: the solver held two different beliefs about how much energy was in the pack

The recursion measured the hard floor, the reserve, reachability, the terminal
credit, the worth of storage and the export permission against the **lattice
level** -- the addressable state -- while the forward reconstruction subtracted
household self-consumption **afterwards**. Two representations of one physical
quantity, and on the live horizon they were 2.5 kWh apart: the optimiser believed
it held 4.5 kWh where the pack held 2.0, published `battery_discharge_ac_kwh:
5.15` alongside `battery_throughput_kwh: 0.0`, and paid a terminal credit on
energy the household had already eaten. Holding cost nothing *and* depleted
nothing, which is an unbounded free-energy source, and the same kilowatt-hour
could be credited twice.

**The state now carries the drain.** A second axis was added to the dynamic
program: `(lattice_bucket, carry)`, where `carry` is sub-bucket household service
accumulated so far in eight sub-divisions of one bucket, and physical energy is

    physical = lattice_energy - carry * bucket_kwh / 8

read from one place by every physical constraint. The axis advances
deterministically with the interval rather than with a decision, so it adds states
without adding transitions -- a linear cost rather than the quadratic one a finer
lattice would carry.

Both alternatives were measured before this one was chosen, and both were
rejected on evidence rather than taste:

* **A one-dimensional coordinate transform is not exact.** Over the live
  108-interval horizon 95.4 % of intervals have a residual load below one lattice
  discharge step, so sub-lattice service is the dominant mode, and the
  unconditional drain totals 17.34 kWh against 5.62 kWh of room above the floor.
  The pack is exhausted after 32 of the 103 sub-lattice intervals and must then
  *stop* serving and import instead. A state at the floor therefore needs two
  successors -- serve, and suspend -- differing by a sub-bucket amount. No
  relabelling of a single grid carries both.
* **Refining the lattice is quadratic and still not enough.** Halving the bucket
  costs 3.6x, quartering 13.6x, eighths 52.9x (82 to 656 buckets, 1 390 to 84 093
  moves, 101 ms to 5 356 ms). Quantising the drain down to the grid leaks
  `103 x step` kWh, so a 0.5 kWh tolerance needs roughly a 730x solve. Ruled out.

Two things were corrected during implementation, both found by measurement rather
than by reading. The served amount is **differenced from the two states** rather
than derived from the step count, because the top of the lattice is clamped to the
pack ceiling and is not uniformly spaced -- a closed form was 8.9e-03 kWh out on
exactly that interval. And the floor stayed a **reserve** rather than becoming a
state exclusion: excluding below-floor states made every survival horizon report
`economic_terminal_unreachable` and plan nothing, which is the beta.31
immobilisation under another name. Only negative energy is excluded; the floor is
enforced through `violations`, lexicographically above cost, exactly as before.

The `_ambient_*` drain helpers and the whole-horizon drain bound are deleted rather
than corrected. There is no second representation left to reconcile.

### Fixed: the post-horizon demand window collapsed the moment the day-ahead published

`TerminalValue.credit_eur` is piecewise-linear: a first segment serving
post-horizon household demand at the displaced import price, a second exporting
the spare at the export price. It is concave **only because** the first segment's
rate is higher. With `demand_ac_kwh = 0.0` that segment has zero width and the
whole curve flattens to `discharge_efficiency x export_price` -- the beta.34 cliff
the class was written to replace.

It was zero every afternoon. The window was built from `demands[horizon_intervals:]`,
the horizon ran to the last interval carrying both a price and a demand, and the
demand series is only ever "the rest of today, then all of tomorrow". So once
tomorrow's prices published, the horizon consumed the entire series and the tail
was empty. `build_horizon` had been publishing the tell all along -- `limited_by`
flipped from `"prices"` to `"complete"` -- and nothing read it.

**The window is now a clock-matched replay of the horizon's own tail.** The
post-horizon window begins where tomorrow ends, so the day-after's overnight
profile, matched by civil-time slot, *is* tomorrow's own overnight profile --
already in the series, with its own production forecast, at a price that is known
by construction. Extending the forecast a third day was rejected: production
cannot be forecast that far on the free Solcast tier, and a missing production
figure makes the free-refill break silently unreachable, which would credit a whole
day of load at the import price and license hoarding.

Sourcing the estimator from the priced prefix only is a structural guarantee that
no unknown-price interval is ever read. Five break rules each shorten the window
and record why in `post_horizon_window_stopped_by`; every one of them errs toward
understating the worth of stored energy, which is the safe direction -- overstating
it authorises real spending on a day nobody has published a price for.

### Fixed: two clock defects in the estimator, both live

The clock-matched price estimator computed an **absolute** civil-day slot and then
read it out of an array whose zero is the **head** of the horizon. With a 14:00
head, tomorrow's 02:00 was priced at today's 16:15. It also used a modulus against
a fixed 96 intervals, which is wrong on the two days a year that have 92 or 100.
Both now use the same head-relative arithmetic the price alignment already used,
with an unmatchable sentinel so a missing interval count degrades to an empty
window rather than raising.

`_terminal_value` had no test coverage at all. It has a family of its own now.

### Added: minimum-cost coverage of energy the household will buy anyway

Separate from safety, and separate from discretionary trading.

Where the forecast says the pack will reach the floor and the household will then
import at the meter, that import is going to be bought. The only open question is
*when*. Buying it earlier at a cheaper reachable quarter is not a trade and does
not answer to the thresholds that govern one -- the 0.20 EUR minimum trade gain and
0.05 EUR/kWh margin exist to demand a *profit*, and there is no profit here, only
the same purchase at a better hour.

The coverage counterfactual is built so that a purchased kilowatt-hour has exactly
one way to pay for itself: **export is forbidden**, so nothing bought can be sold;
**the terminal spare segment earns nothing**, so nothing bought can be parked at
the horizon edge and credited; and the discretionary gates are set aside. What is
left is displacement of household import the forecast says will otherwise happen.
Every grid charge in that solve is coverage **by construction** rather than by
inspection. The reserve, the hard floor, the power limits and the physical state
are identical to the ordinary solve: this changes what a purchase must *earn*,
never what the pack may *do*.

It is promoted **whole** or not at all -- the two plans are never spliced, so
whatever executes is a single complete solution with one physical trajectory -- and
only when it leaves the household better off in cash **including the inventory each
plan ends with**, buys more than discretion would by more than one bucket, and is
no less safe. A plan that merely spends less because it bought less is not cheaper,
and valuing the terminal inventory under the rule the executed plan will be judged
by is what stops that being mistaken for a saving.

Purchases now carry three disjoint categories, in precedence order: `safety_buy_*`
is what physical reachability compels and is price-blind; `coverage_buy_*` is
household import moved to a cheaper reachable hour; `economic_buy_*` is a
discretionary trade and answers to the user's own thresholds. Each kilowatt-hour
belongs to exactly one.

On the live case coverage contributes **nothing**, and that is the intended result:
once the state model and the terminal window are corrected, ordinary economics
already buys the useful energy. Measured on a horizon where the gates genuinely
bind -- a 0.25 against 0.42 band -- discretion buys 0.000 kWh and coverage buys
8.611 kWh, saving 0.247 EUR, with export structurally zero.

### Fixed: Safety Buy could absorb coverage energy and publish it as compulsory

The safety attribution differences two solves and calls the difference compulsory.
That is sound while the two differ *only* in the reserve, and the coverage
counterfactual also sets the gates aside -- so the difference is partly the reserve
and partly the gates, and attributing all of it to the reserve published
discretionary energy as physically mandatory. Measured: the band fixture above
reported all 8.611 kWh of coverage energy as Safety Buy.

Where the pair is not comparable the compelled quantity is now the bridge itself,
which is what physical reachability actually demands and is price-blind by
construction. The published safety figure remains identical at 0.02 and at 0.90
EUR/kWh.

### Added: the two household-service quantities are published separately

Exact meter-side household energy and quantised state movement are two different
numbers, and both are now published, reconciled by a signed residual:

    ambient_self_consumption_ac_kwh (exact, meter side)
    battery_state_service_dc_kwh    (how far the modelled state moved)
    battery_state_quantisation_residual_kwh  (the signed difference)

The meter figure is untouched and stays exact -- every grid figure on the interval
is split against it, which is what makes the beta.39 no-battery counterfactual
arithmetic rather than an estimate. Substituting the solver's quantised movement
for it was tried and fabricated export across 230 rows of Stage B. The residual is
bounded by one carry step per interval and reaches no decision; publishing it is
what makes the pair one model rather than two accounts.

### Changed: the frozen execution claim carries the curve the plan obeyed

`reserve_floor_kwh` is documented as "Stage-A physical limits Stage B must honour,
frozen with the schedule". It was filled from the **autonomy** projection -- the
counterfactual that asks what the pack would need if the grid vanished, which read
10.3 kWh against a 10.0 kWh pack on the live horizon. It now carries
`horizon.planning_reserve_kwh`, the enforced reachability curve the recursion
actually obeyed, still floored at the hard floor.

Inert before and after: all ten references were checked one at a time and every one
is a declaration, a pass-through or a serialisation. `dispatch.py` never mentions
it. What enforces the floor is the configured state of charge, which never reads
this field. This is a provenance correction made before something starts trusting
it, and no claim schema changes -- the field's shape is unchanged, so pre-upgrade
claims parse identically.

### Deliberately not changed

* **The user's settings.** The 0.20 EUR minimum trade gain and 0.05 EUR/kWh
  grid-charge margin are passed through untouched and remain authoritative for
  discretionary trading. The reported fault was a defect, and weakening a setting
  to hide it would have been the wrong fix.
* **Reachability's grid credit still ignores `allow_grid_charging`.** With the
  switch off the plan may still spend down to the hard floor plus margin and let
  the household import at the meter, because the *physical* reachability answer
  does not change with a preference. Gating it collapses reachability to autonomy,
  which nothing can satisfy, and the optimiser would then hoard regardless of
  price -- the beta.31 immobilisation verbatim, for the default configuration. Now
  stated in `reserve.py` as a recorded decision rather than a latent surprise.
* **`terminal_bucket` is not raised by the drain.** On a no-production horizon that
  collapses to "end no lower than you are now", which is exactly what beta.18
  removed after measuring it selling nothing into a 1.20 EUR/kWh peak and buying
  2.2 kWh at peak prices.
* **`CLAIM_SCHEMA_VERSION` is still written and never read.** Validation is by
  parsing, which is the right design; the constant's docstring overstates what it
  does and is now the only thing that says so.

### Schema

Additive only. `EconomicInterval` gains `battery_state_service_dc_kwh` and
`battery_state_quantisation_residual_kwh`; `EconomicOutcome` gains
`coverage_buy_attribution`, `coverage_buy_runs`, `coverage_saving_eur` and
`coverage_baseline_charge_ac_kwh`; `TerminalValue` gains `window_basis`,
`window_intervals` and `window_stopped_by`. Every new field is defaulted.
Diagnostics gain `coverage_buy_ac_kwh`, `coverage_saving_eur` and
`coverage_baseline_charge_ac_kwh` alongside the existing `safety_buy_ac_kwh`. No
stored claim, entity or option changes shape.

`coverage_baseline_charge_ac_kwh` is what the discretionary plan would have bought,
published so the coverage attribution is checkable from outside: coverage is a
difference against that plan, and without the figure "coverage never takes credit
for energy discretion would have bought anyway" is a property only the solver could
verify.

### Verified

The live 20:45 horizon is replayed verbatim as a fixture. Before: 0 runs, stored
energy worth 0.15013 EUR/kWh, the pack projected to the floor and staying there.
After: **2 runs** -- 3.889 kWh the reserve compels at 0.270, and 12.778 kWh bought
economically in tomorrow's cheap window at 0.160 -- stored energy worth 0.3809
EUR/kWh, the two decided endpoints identical, zero violation and zero export.

**The test suite was strengthened because mutation testing said it had to be.** Of
the first 37 mutations written against this release, 24 survived -- and not because
the code was over-guarded. Almost every property of a solved plan is a
*self-consistency* property, and self-consistency survives breaking the state model:
replace the physical-energy function with the identity and the recursion, the
forward walk, the terminal credit and both published endpoints all move together,
back to the beta.40 model exactly, with every "the walk closes onto the endpoint"
assertion still passing because both sides moved.

Two files were added rather than the mutations weakened. One anchors every physical
claim on the **exact meter-side household figure**, which the state model cannot
touch: a trajectory reconstructed from it is what the pack really does, and the
published one has to match -- measured across 42 shape-and-state combinations at
1.72 carry steps, against the old model's divergence of the whole of consumption.
The other pins the rounding directions, the materiality thresholds and the
precedence arithmetic on the functions themselves. Four mutations were removed as
provably equivalent, each with the reason recorded beside it.

## [1.0.0-beta.40] - 2026-09-03

**Free production stopped going to the meter while the pack had room for it.** On
2026-09-03 at 12:14, mid-campaign and working exactly as designed, the example
installation had PV at 3.309 kW against a 0.792 kW house -- 2.517 kW of surplus --
with 12.61 kWh of pack headroom, `lifecycle.state: executing`, `ownership: owned`,
25 of 25 safety checks passing, and **8.527 kWh of grid authorisation still unspent
and still intended to be bought later at 0.1745 EUR/kWh**. The battery was taking
1.490 kW of the surplus and **0.942 kW was crossing the meter outward**.

Nothing had malfunctioned. `decide_charge` seeds its command from the frozen row's
objective and every line after the seed only reduces, so the row's objective was
also the ceiling on storing production nobody had to buy. Its own `desired_grid_kw`
came out **-1.027** -- the controller predicted the export in watts before anybody
measured it, which is the same signature `beta.36` was diagnosed from with the
binding term the other way round.

**The plan was not the problem, and that finding narrowed the fix.** The schedule's
three 2.50 kWh rows are exactly the three cheapest quarters in the window: the
optimiser already concentrates its purchase at full inverter power. The fifteen
0.28 kWh rows are one lattice bucket each (`10.0 * 0.25 / 9`, the 1.111 kW the
payload publishes three times), sized to the *forecast* surplus -- 0.22 kWh of
production against 0.06 kWh of grid at interval 49, i.e. 0.88 kW. Reality delivered
2.517 kW. The row was right about the forecast; a frozen row turns a forecast into
a hard cap.

### Added: Stage A says whether keeping free production beats selling it

One economic question, asked per interval and answered from the optimiser's own
dual:

    keep beats sell   <=>   eta_charge * eta_discharge * V  >  export_price

`V` is the gradient of the cost-to-go table across one bucket -- the figure the
Economic Value sensor already publishes as
`stored_energy_marginal_value_eur_kwh`. On the capture that is
`0.90 * 0.2237 = 0.2013` against `0.10134`, so keeping wins by **0.0999 EUR/kWh**.
Priced against the purchase it would displace instead
(`0.90 * 0.1745 - 0.10134`) the same decision is worth **0.0557 EUR/kWh**. Both are
published; neither is averaged into the other, and neither is extrapolated to a
day.

The verdict travels as `retention_authorised` on each published quarter row, with
`retention_gate` saying why. **The refusals are the load-bearing half**:
`refused_export_superior` is the tariff answering that selling wins, which is why
this is an economic preference and not a zero-export rule. `refused_value_undefined`
and `refused_no_export_price` are the honest answers where the lattice or the source
cannot price the question, and both refuse rather than granting.

### Added: Stage B may raise a charge, up to the measured surplus and no further

`decide_charge` gains the first term in its history that may *increase* a command:

    absorb_kw  = pv_surplus_kw if retention_authorised else 0.0
    applied_kw = max(applied_kw, absorb_kw)

A `max`, never a `min` -- the objective may legitimately exceed the surplus because
the objective may be grid-fed, and applying this as a `min` would cap total battery
power by a free-production figure and re-break `beta.36` in mirror image.

**It cannot buy a watt, for every input rather than for one capture:**

    delta = max(objective, surplus) - objective = max(0, surplus - objective)
          <= surplus = pv - house
    =>  desired_grid = house - pv + applied <= 0

Same row, same objective, same authorisation, on the capture's own numbers:
`applied_kw` **1.490 -> 2.500 kW** and `achievable_grid_kw` **-1.027 -> -0.017**.
The residual is the actuator's own floor-toward-zero quantisation.

**How much is not Stage A's question and it does not ask it.** Inverter power and
pack headroom are bounds this integration keeps in exactly one clamp, and Stage B
already applies both to every charge it commands -- so the published row carries a
verdict and not a kilowatt-hour. A second copy of a physical limit is a second
thing to keep in step, and the first time the two disagreed it would be the copy
that got believed.

### Added: a ceiling on how much is worth keeping, not just whether

**Found by pre-release audit, and it blocked the release.** The first
implementation of this release froze a boolean -- *keeping a kilowatt-hour beats
selling it here* -- and let the controller absorb to the physical limits. That is
broader than the economics behind it.

The comparison is made at the level the pack stands at. One quarter at full charge
power moves the pack several lattice steps, and the dual falls as the pack fills, so
the first kilowatt-hour of a row can clear the tariff comfortably while a later one
in the *same row* does not. Swept over the seven horizon shapes at their own export
prices, that state is reachable in **five of them**, worst case bucket 58 to 63 on
the Sell shape: `V` 0.21196 to 0.01823 against an export price of 0.18788, i.e.
**-0.171 EUR/kWh over as much as 2.108 kWh DC -- 0.36 EUR on one row**, which is
larger than the gain the release was built to capture.

"It is free production" is not a defence. Free production still carries the
opportunity cost of the export it forgoes, and that is exactly what the comparison
prices.

So the row now also carries `retention_until_dc_kwh`: the stored energy above which
keeping stops paying on that interval's own price. Stage B differences it against a
**live** state of charge, together with the pack's own ceiling, and bounds the
absorption branch by whichever is lower. Re-swept: **zero negative-value steps
retained, across 2,939 authorised cases in all seven shapes.**

**The first crossing, and nothing cleverer.** The curve is not concave -- swept at
full resolution it rises again in places -- so the set of passing levels is not an
interval and there is no highest-passing level to aim at. Walking up to the first
failure is the only bound that cannot over-retain; stopping early where the curve
later recovers forgoes a gain rather than taking a loss.

**The acceptance case is unchanged.** On the capture's own curve and price the
crossing sits at 20.291 kWh DC against 8.986 stored -- 11.9 kWh AC of room where one
row can take 2.5 -- so the ceiling does not bind, and `applied_kw` is still
1.490 to **2.500 kW** with `achievable_grid_kw` still **-0.017**. A bound that also
bounded the case the release exists for would have traded one defect for another.

### Fixed: the charge path had no per-tick pack-energy clamp

`headroom_kw` is `None` unless Stage A published `max_end_energy_kwh`, which it does
only when a later interval absorbs surplus -- `null` on the live capture. So a
charge was bounded in software by power and by the row's objective, never by the
pack's remaining room, and at 99.9 % state of charge the absorption branch commanded
the full inverter limit. The device's own charge cutoff (written on every arm, rest
and sustain) and the pack's management stopped it. Those are real protections and
neither is a software bound.

`retention_until_dc_kwh` carries the pack's ceiling as well as the economic one, so
the command is now bounded on every tick by what the pack can actually take -- and
differenced against a live reading, because `battery_plan.state` is rebuilt on the
economic cadence and would be a quarter of an hour stale on the cadence that
commands.

### Added: a satisfied row can go on storing free production

The third outcome, and the release exists for it. A row whose objective is met took
one of two paths before: hold at zero, or end the quarter. Both stop the battery --
and `beta.36` *measured* Mode 2 at 0 kW to be a **total** hold that suppresses
charging as well as discharging. The satisfied row is therefore precisely where
free production is guaranteed to leak.

A satisfied objective with the verdict on the row and measured surplus present now
falls through to the ordinary setpoint path. The target-reached latch stays set, so
the moment production goes the next tick takes the `beta.39` path and the row is
satisfied and held exactly as before: no new lifecycle state, and no recovery path
to invent. Absorption stops when the surplus goes, the pack fills, a clamp binds,
or the quarter ends.

Two conditions are load-bearing rather than defensive. The surplus must clear
`CONTROL_MIN_POWER_KW`, because the below-resolution hold is guarded on the latch
and would otherwise leave the tick writing a trickle the device cannot express. And
the pack's room is read **live** from the state of charge rather than from
`battery_plan`, whose state is rebuilt on the economic cadence -- a quarter of an
hour at the surplus this branch will command is long enough to fill the room a
stale figure is still reporting.

### Fixed: objective and absorbed are separate, and a campaign is judged on one

`_completion_scope` ends a campaign when its realised total reaches the target
frozen at first activation, summed from each row's *objective*. Counting free
production stored above a row's objective into that total would end a campaign that
had not finished buying. The capture's frozen target was 13.1 kWh against
12.6144 kWh of pack headroom, so the pack ceiling happens to sit half a
kilowatt-hour below the trip point -- which is why this is closed by construction
rather than left to a coincidence.

    objective = min(total, allowance)      absorbed = total - objective

Derived rather than integrated, and that is a proof rather than a shortcut:
crediting the objective first and capping it hard gives `min(T, A)` for any sequence
of increments, and an opened quarter's allowance cannot move. So there is no second
accumulator to reset, capture, restore or lose across a stop -- and the capture
tuples in the coordinator are positional. A row's shortfall is judged on the
objective too: absorbed production must not paper over a promise the row missed.

### Fixed: a clamped absorbing tick is no longer zeroed by its own guard

Found by the Gate 1 sweep rather than by reading. The overshoot guard was widened to
the absorbing branch by reading the reported clamp token -- but a physical clamp
overwrites that token, so 2.5 kW of surplus under a 1.0 kW inverter limit came out
at 1.0 kW and then at 0.0 with `tick_energy_horizon` printed beside it. The guard is
now keyed on whether the branch bound, which a clamp cannot rewrite.

### Fixed: the run's grid budget was a pace, and it throttled the plan

**The largest single finding of this release, and it is not about production at
all.** The same 2026-09-03 campaign that motivated the retention work also
under-delivered badly: **13.100 kWh planned, 5.939 kWh realised**, a 7.161 kWh
miss over 23 completed rows, with `outcome: partial`.

`_charge_limits` turned the run's remaining grid authorisation into a rate by
dividing it by the *run's* remaining time — a flat average pace — and that rate
then capped the battery through `battery_cap_kw` in every individual row. It
throttled precisely the three rows Stage A had deliberately sized at full
inverter power:

| row | needed | row authorised | flat pace | observed mean | delivered |
|---|---|---|---|---|---|
| 11:45 | 10.00 kW | 9.08 kW | 2.73 kW | 3.40 kW | 0.795 of 2.50 |
| 12:15 | 10.00 kW | 9.28 kW | 2.99 kW | 3.46 kW | 0.808 of 2.50 |
| 13:00 | 10.00 kW | 9.84 kW | 3.78 kW | 4.38 kW | 1.021 of 2.50 |

Each observed mean is predicted by `pace + measured surplus` to within
**0.5–2.8 %**, on three independent rows. Those three rows carry **4.876 kWh —
68 % — of the whole shortfall**, and the campaign finished with **5.076 kWh of
authorised grid purchase unspent**. The budget was never the binding constraint;
its pace was.

**It is the `beta.36` defect one level up.** `beta.36` stopped the *row's* grid
authorisation capping battery power. The *run's* remaining budget was still doing
it, as an average. A budget is an energy, and the honest rate it permits is the
rate that would spend it inside the row now executing — which is the shape the
other two remainders already have. Stage A's own per-row `grid_authorised_kwh`
still paces each row, tick by tick, through `progress.grid_rate_kw`.

The total stays bounded exactly: across the open row the run figure permits at
most its remaining budget, recomputed every tick from measured
`grid_charged_kwh`. **It is emphatically not catch-up** — energy missed in an
expired quarter never becomes available in a later one, because each row is
bounded by its own frozen authorisation first and that figure never moves.

### Fixed: a campaign terminal could claim an objective it never reached

The same campaign filed:

```
objective_target_kwh     13.100
objective_realized_kwh    5.939      45 % delivered
outcome                 partial      correct
reason   campaign_objective_reached  a claim about the objective, and false
```

`outcome` was never wrong — it is computed from the measurement — but the two
fields sat side by side and a reader trusting `reason` would have recorded a
45 %-delivered campaign as a success.

**A scope was standing in for a reason.** `_completion_scope` returns one
`campaign` scope for two entirely different endings: the objective was delivered,
or the last planned row closed without it. Both are legitimate and both stop the
same dispatch, so one scope is right — but both call sites then published
`campaign_objective_reached`, and only one of the two endings supports that
claim. With 23 of 23 rows closed the schedule was final, so the scope was correct
and the reason was not.

The reason is now decided by the energy, at the same tolerance the terminal
verdict and the scope test already use. **No new vocabulary**: `window_ended`
already exists, already means exactly "the last planned quarter closed", and is
already a completion reason — so the outcome mapping is untouched and a short
campaign still files `partial`, never `canceled`.

### Fixed: two plan endpoints, one name

The `beta.39` diagnostic carried three figures that could not all describe one
trajectory: a configured hard floor of **2.0 kWh**, an economic-plan
`end_energy_dc_kwh` of **1.6 kWh** *below* it, a terminal energy of **2.2 kWh**
*above* it, and `violation_kwh` of **0.00**.

They describe two different quantities, and only one is a decision.
`end_energy_dc_kwh` is the **ambient-corrected reported walk**:
`start_energy_dc_kwh` is reduced every interval by
`ambient_self_consumption_ac_kwh` — the pack feeding the house, no decision
involved — while `battery_delta_dc_kwh`, the lattice move the recursion chose,
stays put. The two live in different resolutions on purpose; 0.105 kWh of ambient
discharge against a 0.264 kWh bucket is not representable, which the reserve
block has recorded as deferred since `beta.31`.

`edge_energy_kwh` is the **decided lattice state**, and it is now proven to equal
the lattice walk's endpoint exactly in all seven horizon shapes. So 2.2 kWh was
the real planned endpoint all along, comfortably above the floor, and the
violation of 0.00 was correct — violations are evaluated on the decided state,
which never went below the reserve.

**The planner was never at fault, and that was established by sweep rather than
by argument.** Across 250 solves spanning five horizon shapes, ten starting
energies and five price/production variants, the decided trajectory **never
discharges below the configured hard floor and never below where it started**.
The deepest level that appears anywhere is the *seed* — `bucket_at_or_below`
models a measured 2.1 kWh as 2.0 kWh, one bucket down, which is the
conservative direction for an amount you have — and the plan then holds there
rather than digging deeper. The only shapes whose decided state sits under the
floor are the ones that *start* under it, at 0.3 and 1.2 kWh, and each reports a
non-zero violation honestly.

What was wrong was the diagnostic. Both endpoints are now published with their
basis named from a closed vocabulary —
`end_energy_basis: ambient_corrected_reported_walk` beside
`planned_end_energy_dc_kwh` and `planned_end_energy_basis: decided_lattice_state`
— with a rule stating that the projection is not an executable target and that
Stage B executes the quarter schedule. The counterfactual `capability` plan, where
the live 1.6 was read, carries the same distinction.

### Deliberately not changed

- **No tie-break, no objective term, no `minimum_trade_gain_eur` change.** The
  0.28 kWh rows are one lattice bucket, and in a genuinely flat window the choice
  between spreading and concentrating is a tie the enumeration order resolves
  arbitrarily. That is real, and its correct direction is *undetermined*:
  front-loading concentrates cheaply and destroys the capacity headroom free
  production needs, deferring preserves it and pays the run fee again. Shipping a
  guess would trade a proven gain for an unproven one. The envelope makes the
  smeared shape harmless, which is the right order of operations.
- **No zero-export rule.** The gate refuses whenever `eta_rt * V <= export_price`,
  and a full pack, a spent inverter or a vanished surplus each end absorption on
  their own terms. Some export on the capture's own day is unavoidable: the reserve
  layer already reports `surplus_beyond_headroom_kwh: 4.01`.
- **No new public sensor.** Diagnostics only, on the existing quarter block.
- **No `realized.py` change.** Absorbing instead of exporting *lowers*
  `in_progress_interval_eur` for the duration of a row, because
  `open_quarter_value_eur` is pure cash with no inventory term; the value returns
  through inventory revaluation at quarter close. The five terms still reconcile
  exactly and no residual is absorbed into an addend -- so the only valid measure of
  this release is `total_economic_value_today_eur`, never realised cash alone.
- **No Safety Buy change.** Only physical reachability may initiate a purchase. The
  verdict may sit on a compulsory row -- keeping free production strictly reduces
  what must be bought -- and it cannot change what is compelled, because it can
  only ever command energy nobody bought.
- **No grid-ceiling change.** `grid_authorised_kwh` bounds the grid and not the
  battery. `beta.40` is that invariant read the other way round: a ceiling on
  buying is not a ceiling on storing something nobody bought.
- **The forward-authorisation machinery is not inherited.** It bounds grid
  purchase. Applying it to a verdict over free production would let an ordinary
  replan silently revoke an open row's authority, which is the class of defect
  `beta.38` closed.

### Schema

**No schema version moves, and that is argued rather than skipped.**
`STORAGE_MINOR_VERSION` stays at **2.7** and `CLAIM_SCHEMA_VERSION` at **2**. The
verdict is two additive keys on a published quarter row: the publication is rebuilt
from the solve every refresh, and where it *is* persisted -- inside the claim
record's round-tripped `target` -- absence reads back as a refusal, which is
`beta.39` behaviour. A `beta.39` record read by `beta.40` authorises nothing new; a
`beta.40` record read by `beta.39` ignores two keys. No compatibility boundary is
crossed in either direction, and `beta.20` set the precedent for exactly this
situation: *"bumping the version would claim a compatibility boundary that was
never crossed."* `ECONOMIC_MODEL_VERSION` and `RESERVE_MODEL_VERSION` are unchanged;
no term entered the objective.

### Verified

4698 automated tests, serial and under sixteen workers with identical results
(10:22 against 4:09). Six mutation harnesses report **zero survivors and zero lost
anchors**: `beta.40` (58 mutations), `beta.39` (79), `beta.38` (44), `beta.37` (43),
`beta.36` (35), `beta.35` (19) -- 278 in total. Three `beta.36` anchors were
repaired because this release moved the lines they pointed at; neither mutation was
weakened, and both were re-anchored on the narrowest text that still identifies the
layer they attack. Two proposed `beta.40` mutations were *removed* rather than
weakened, each with the reason recorded in the table: the shortfall expression and
the satisfied row's early return are both provably equivalent to what they were
changed to, so neither described a defect. A third was removed after the corrective
for the same reason -- "a full pack absorbs nothing" is now protected by two
independent clauses, so no single-edit mutation can break it.

**One decision moved and it is named.** The seven horizon shapes and their canonical
per-interval digests -- recorded against `ff3e912` in a detached worktree under
`PYTHONHASHSEED=0` and reproduced at `508c18a` -- hold unchanged for a third
release: the optimiser chose nothing differently, and solve counts stay at
4/5/5/4/5/5/5. The published contract gains exactly two additive row keys and
changes no other byte. On a row Stage A did not authorise, `decide_charge` is
field-for-field the `beta.39` decision across 180 swept live conditions, including
the reported clamp token.

`test_beta35_stored_value.py` was amended rather than widened: through `beta.39` it
claimed the marginal value was an observation and that a release making it an input
would have changed. `beta.40` is that release, so the claim is restated and the new
reader carries its argument. The `forbidden` set that actually holds the invariant
is unmoved -- nothing in the recursion, the outcome build, the policy or the safety
evaluation reads the curve.

**Hardware validation is outstanding.** The next supervised Live day must show a
quarter with measured surplus above its row objective reporting
`battery_absorbed_extra_this_quarter_kwh > 0`; `desired_grid_kw <= 0` on **every**
tick where `dispatch_limited_by` is `free_pv_absorption`, a single positive watt
being cause to revert; a satisfied row with surplus present still charging and never
writing 0 kW, with `hold_reason` never `quarter_satisfied` while absorbing;
`objective + absorbed == realised` to three decimals on every completed row;
`retainable_now_kwh` falling as the pack fills and absorption stopping when it
reaches zero **with room still in the pack**, which is the ceiling doing its job;
`remaining_grid_authorisation_kwh` unconsumed by any absorbing tick, and a
concentrated row reaching the power its own authorisation permits rather than a
flat pace; a campaign that ends short reporting `window_ended` and never
`campaign_objective_reached`; exactly one
campaign terminal, at the frozen objective and not early; and the five euro figures
summing to the published total with `accounting_reconciliation_error_eur` at `0.0`.

## [1.0.0-beta.39] - 2026-09-02

**The lifecycle says what the battery is doing, and the day says what it earned.**
`beta.38` passed its first real Sell on the production installation -- run
`0492b715ccf76ce0`, 1.701 of 1.75 kWh at the pack and 1.437 of 1.49 kWh at the
meter, one terminal, marker released, no reopen. The opened row held its authority
through Stage-A replanning, which is the release `beta.38` was.

Two things the day exposed, and both are observability. `execution.lifecycle.state`
walked `admitted → starting → stopping` while 7.4 kW was demonstrably crossing the
meter. And the Economic Value sensor could not answer *"what has today earned, what
is still coming, and what is the honest total?"* -- while its own basis string
contradicted itself in a single sentence.

**No economic decision moves.** Stage A's chosen plan, its per-interval actions,
both counterfactual baselines, the ambient term, the published execution targets,
the Stage-B wire traffic and the solve count are byte-identical to `beta.38` across
seven horizon shapes.

### Fixed: `executing` was structurally unreachable

Not a control fault -- a publish-ordering one, in four parts. `_lifecycle_state_from`
has exactly one call site, inside the *pure* `_build_control_report`, which runs one
call frame **before** the write boundary. So the ownership it projects from is the
pre-arm reading: the 20:45 payload shows `ownership.state: "none"` beside
`power.executed: true, applied_kw: 6.9`. `arming` was tested *ahead* of
`OWNERSHIP_OWNED`. Together those meant `executing` needed a second quarter refresh
inside the same run -- which a single-row campaign does not have. And the
sixty-second tick never projected at all, so through fifteen ticks the field was
frozen.

The criterion is the one that was already there and only its timing moves:

> A run is `executing` **iff `ownership_of(evidence) == OWNED`** -- the vendor
> register reports `dispatch_active`, our persisted claim matches this run, and the
> owner marker is on.

It is emphatically **not** "the arm write landed". The live probe dates the register
going active at 20:45:49, 44.7 seconds after the claim, so on the refresh that arms
`starting` is the truthful answer and the first *observation* that satisfies
`ownership_of` records `executing`. Nothing here manufactures vendor state from a
command just sent.

Three mechanisms, and no second state machine: the `OWNED` test moves above the
`arming` test in the same projection; the sixty-second tick projects through that
same function once it has read an active dispatch; and the write boundary
re-publishes the block it already built.

**`executing` now has exactly one route.** `beta.38` had three -- `holding`,
`sustaining` or ownership -- and the first two are computed with `owned` conjoined,
so they reached no state ownership did not while leaving the predicate able to
answer `executing` for `holding=True, ownership=none` when asked directly. One
criterion is what the field is for.

### Fixed: two of the three cadences published nothing

`lifecycle.state` can only ever show the latest answer, and the lifecycle advances
at the write boundary and on the physical tick as well as on the quarter refresh --
neither of which publishes a report. A run that started and finished between two
publications therefore left **no trace of having executed at all**, which is
exactly what the incident produced.

Every transition is now appended to a bounded trail and published beside the state.
`stopped` and `cleanup_complete` are two verified events rather than one word for
both -- a distinction `_async_stop_dispatch` already made and threw away -- and
`cleanup_complete` had no writer anywhere in the package. Neither is sticky: the
projection cannot return either, so the next ordinary refresh reads `idle` and the
trail keeps the fact.

`LIFECYCLE_UPDATING` stays deliberately unused, and now says why: a setpoint
correction is not a state of the run, and `tick.reason` already names which
correction happened.

### Fixed: the payload said a started campaign had not started

`open_campaign.started` read `false` and `frozen_target_kwh` `null` on the very
refresh a campaign began, beside a `completed_campaign` whose `started_at` was that
same instant. `beta.38` moved the freeze to the correct instant -- and asserted it
on coordinator state *after* the refresh, which is why that test passed and the
payload went on lying. Same cause, same fix, one extra line.

### Added: Gerealiseerd vandaag, Nog verwacht, Totaal

On the **existing** `Economic Value` entity, whose state is unchanged, so no history
breaks. Four figures and a published total:

```
realised_today_eur
+ in_progress_interval_eur
+ remaining_expected_today_eur
+ forecast_revaluation_eur
= total_economic_value_today_eur
```

and it telescopes to something a person can state in one sentence: **the civil day's
cash, plus what the pack is worth now, less what it was worth when the day opened.**
Every intermediate term cancels, so no residual is hidden inside any addend -- and
if the four ever fail to sum, the total is withheld and the error is published.

Four things had to be proven before any of it could be published.

**One counterfactual, and it was the release's declared blocker.** Realised load
avoidance is measured against a household with *no battery*; the plan's
`avoided_import_eur` is measured against leaving the battery alone this interval,
which since `beta.31` includes the inverter serving residual load unbidden. Adding
one to the other was the single dishonest move available here. The no-battery
residual turns out to be exactly recoverable from the solved plan --
`idle_import_kwh + ambient_self_consumption_ac_kwh` -- with **zero error over 380
intervals including 55 on the ambient branch**, and no second solve.

**The day's three slices are disjoint and exhaustive by construction**, at 92, 96
and 100 intervals alike, because they are defined by the plan's own head index and
not by which intervals happen to have data. That is what closes the gap the live
captures showed: at 21:00 the realised window covered 0–83 and the plan's remaining
slice covered 85–95, and index 84 -- the Sell row itself, one quarter earlier -- was
in neither.

**The quarter in flight is its own named term**, measured from the live
integrators with its coverage beside it, and it becomes part of realised history
only when its measurement closes. A partial quarter folded into history is a figure
that can go down.

**Forecast revaluation is required, not useful.** Subtract `beta.38`'s operational
identity from the position total and what is left is exactly
`V[now](e_open) − V[open](e_open)`. Without it, forecast movement is attributed to
today's operation under a name that says operation -- and it is material: the same
12.269 kWh was worth 2.3001 € at 20:45 and 2.3659 € at 21:00, six and a half cents
of pure curve movement in one quarter on unchanged energy. It is also **not**
reconstructible from anything already persisted: the marginal value is a slope where
the position is an integral over a curve the model itself reports as kinked, and on
the same capture the product gives 2.30 € against an actual 3.0942 €.

Every figure fails honest rather than fails silent. No opening valuation, a moved
lattice, an opening energy that does not match, a day block on another basis, or a
priced horizon that does not reach local midnight each yield `None` with a named
reason. **Never a zero.**

### Added: a charge campaign can now say it has two reasons

A planned charge with `battery_target_kwh: 8.06`, `safety_buy_kwh: 0.83` and
`economic_buy_kwh: 7.22` published `purchase.classification: mixed` — correctly,
since `beta.32` — beside a run-level `purpose: safety_buy`. So the figures a reader
audits said one thing and the word a *user* reads said another: seven of the
campaign's eight kilowatt-hours were presented as compelled survival energy when
they were a deliberate trade the optimiser chose on price.

There is now a third word, `mixed_buy`, on the run's purpose and on both economic
entities:

- **Safety Buy** — reachability compelled the purchase, and nothing more was
  bought.
- **Charge** — nothing was compelled; the whole purchase is a trade.
- **Mixed Buy** — reachability compelled a component *and* the optimiser
  independently found further charging worth doing in the same window.

**It is not a third kind of purchase and it weakens neither word beside it.** The
economic component never becomes safety energy, and **only physical reachability
may initiate a compulsory purchase** — that rule is untouched and is asserted on a
horizon that buys hard on price alone and is still classified as an ordinary
charge. `safety_buy_kwh`, `economic_buy_kwh` and `purchase.classification` remain
the numerical source of truth and are unchanged.

The classification is derived strictly *after* the plan and its purchase
attribution, from the two figures they produced, and it reaches nothing that
decides: two targets built from one run and one window, differing only in the
split, are asserted identical in intent, plan id, campaign, both instants, the
battery target, the grid target, the quarter schedule, the headroom constraint and
every power figure. A mixed campaign is admitted exactly as the equivalent charge
campaign is, because admission keys on the intent and never on the purpose.

`Activity` has classified this shape as `Mixed Buy` since `beta.32` from the same
attribution pair; what it lacked was a purpose to map it to, so a mixed run
reported `economic` and the compulsory component vanished from the line a user
reads. It now reports `mixed`. `0.83 + 7.22` is `8.05` against a target of `8.06`,
and that centilitre of kilowatt-hour is the display rounding that was already
there: the energy arithmetic was **not** changed to make rounded figures add up.

### Fixed: the basis string contradicted itself

It said *"on the exact basis the optimiser minimised"* and, four words later,
*"both sides are metered cash"*. Those cannot both be true: the scalar the dynamic
programme minimises is `objective_eur`, which carries the minimum trade gain, the
grid-charge margin, the throughput cost and the terminal credit; the state carries
none of them. A `beta.37` test had asserted `state != objective_eur` since the day
the prose was written. The cash half was the true half and is what is kept.

### Deliberately not changed

- **No second economic sensor.** A family of them is how two come to disagree.
- **No new schema for Mixed Buy.** A word on a published target is not persisted
  state, and the storage minor bump below is the release's only schema movement.
- **No Dutch attribute keys.** Home Assistant does not translate attribute *names*,
  so "Gerealiseerd vandaag / Lopend kwartier / Nog verwacht / Herwaardering /
  Totaal" are Lovelace card labels over correctly-named English keys. A card
  snippet is in the release notes.
- **No FIFO, no acquisition cost, no invented purchase price** for stored energy.
  The position is priced from now forward, at the margin, exactly as it has been
  since `beta.18`.
- **`net_cash_flow_eur` is still not called profit.** Its sign convention is import
  less export, so a negative value means money arrived.
- **The reserve floor moving is not a refusal.** It moves with the load and
  production forecasts, and its effect on what the position is worth *is* forecast
  revaluation. Both floors are published beside the figure. The lattice pitch is
  different in kind and is refused.
- **`_terminal_value`'s horizon offset and `ForecastRisk.today_interval_count`**
  remain as they were. Both change economics; the live evidence implicates neither.
  They shift the value curve and therefore the *magnitude* of the revaluation, not
  its definition.

### Schema

`STORAGE_MINOR_VERSION` 2.6 → **2.7**, and it is the only movement: one optional
nested dict per civil day, holding what the energy the day opened with was worth on
the curve that existed then. Additive -- a `beta.38` document reads back with the
key absent, which is a defined state with its own published reason -- so there is no
migration and no reset. `LEDGER_BASES` gains a sixth word, `revalued`, for the same
energy valued on two different curves: neither a measurement nor a single-instant
planner figure, and calling it `planner_derived` would let a reader difference it
against one.

### Verified

4542 automated tests. Five mutation harnesses report **zero survivors and zero lost
anchors**: `beta.39` (79 mutations), `beta.38` (44), `beta.37` (43), `beta.36` (35),
`beta.35` (19).

Decision neutrality is proven **cross-commit** against `ff3e912` in a detached
worktree under `PYTHONHASHSEED=0`: seven horizon shapes, a canonical per-interval
digest over eighteen named fields, and the published execution targets plus the
Stage-B wire traffic from the same replay in both economic directions --
byte-identical, 13601 and 8687 bytes respectively. Solve counts unchanged at
4/5/5/4/5/5/5.

Two `beta.38` mutation anchors were repaired because this release moved the lines
they pointed at, and one of them had become a false pass: with a second
`_note_lifecycle` call site in the file, the harness's first-occurrence replacement
was silently disabling the *tick's* projection while the test read the report.
Neither mutation was weakened; both were re-anchored on the narrowest text that
still identifies the layer they attack.

**Hardware validation is outstanding.** The next supervised Live day must show
`lifecycle.state` reaching `executing` in the *payload* and holding it through every
tick of the row; `stopped` then `cleanup_complete` at the terminal; the four euro
figures summing to the published total with `accounting_reconciliation_error_eur` at
`0.0`; `forecast_revaluation_eur` non-zero and drifting; and, across local midnight,
yesterday's realised unchanged with no double count after a reload.

## [1.0.0-beta.38] - 2026-09-01

**An opened row is not withdrawn by absence.** On 2026-09-01 at 20:30:05, on the
supervised Live installation, a frozen two-row `net_export` run was recorded as
*ended* on the very refresh its first row opened — and the same refresh armed 9.7 kW.
A terminal was filed against a run the software then started. This release fixes the
two independent defects behind that contradiction, plus three ordering and
observability faults the trace exposed, and closes a one-line gap in the position
accounting.

Nothing about the economics moves. Stage A's chosen plan, its per-interval actions and
energies, its published execution targets and its solve count are byte-identical to
`beta.37` across four horizon shapes.

### The incident

Stage A's horizon head is `elapsed + 1` — the *next* interval, never the one in
progress. Affirmation requires a publication whose window starts at or before the
carried run's end, so **no publication issued after a row opens can describe it**, and
every run's final row is unaffirmable by construction. Withdrawal-by-absence was
therefore the normal state of every run's last quarter, and the suppression downstream
was load-bearing on every single run rather than on an edge case.

Two defects, either sufficient alone:

1. `carry_forward`'s withdrawal-by-absence was an unguarded terminal `return` with no
   way to see that the row was open. `AdmittedPlan.authority_rule` had promised the
   opposite since `beta.29` — *"withdrawal is never inferred from a horizon that cannot
   describe an open quarter"* — and the pure function never implemented it.
2. `_plan_authority_holds` demanded a persisted arm claim as proof of authority. The
   claim is written **by** an arm, at the write boundary, *after* the stop is decided
   in the same refresh. On the refresh a row opens — the first refresh that can arm
   anything — the proof it asked for cannot exist. Measured: `record_present: false`,
   `plan_authority_holds: false`, a `stage_a_hold` terminal against a 4.53 kWh Sell
   with `remaining_battery_kwh: 4.827`.

No reset followed only because `ownership_of` answers `none` while the dispatch is
still inactive. With the marker already on — the second row, or a back-to-back
campaign — the same path would have torn the campaign down.

### Fixed: an opened frozen row has execution authority

`carry_forward` takes `row_open` and keeps a run whose row has opened rather than
withdrawing it for want of an affirming publication. The flag is read from the *frozen
schedule* by the caller, never from the run's own window, so a run whose schedule has
gone is not kept alive by it. Bounded by the run's own `window_end`, the plan's
`ends_at`, a row covering this instant, the abandonment latch and the vendor dead-man
— and placed *after* the window test, so it can never outlive the work it protects.

It suppresses absence and nothing else. Safety, a lost marker, a foreign claim, a
stalled dead-man, a failed write, the user's own switch and an unknown quarter after a
restart all reach the run by other paths and are untouched.

### Fixed: authority no longer asks for proof it cannot have yet

The claim test inverts from *"this schedule has armed something"* to *"nothing has
been armed under a different authority"*. A foreign claim still refuses. A plan with
no claim can only ever *withhold* a withdrawal — `resetting` requires `owned`, which
requires `record_matches` — so an authority proven this way can never itself stop a
dispatch.

Two drafts got this wrong in the same way one refresh apart, and both are recorded at
the predicate: a first asked `_campaign_started_at is not None`, which is wrong by one
refresh because the campaign lifecycle advances at the *end* of the report; `beta.29`
replaced it with the persisted claim, which is wrong by one refresh in a worse place.

### Fixed: `execution.lifecycle.state` is no longer dead

It had zero callers anywhere in the package, so it read `idle` permanently and the
other eleven states were unreachable — including on refreshes where the battery was
executing. It is now a hazard-first projection of booleans the report already
computes, and the projection is proven **exhaustively over its whole input space**: no
combination in which anything is owned can produce `idle`.

### Fixed: the campaign start-freeze is one transition with the physical start

`open_campaign.started` read `false` and `frozen_target_kwh` `null` on the refresh that
armed the hardware, because the freeze ran one refresh later. Both are now set where
the activation write lands, idempotently, and no refresh reporting an armed dispatch
may report an unstarted campaign.

### Fixed: the 60-second tick stops an orphan instead of returning silently

It returned `skipped_no_quarter` before it looked at whether a dispatch was active, so
an armed dispatch whose plan had been nulled got no stop from the physical cadence for
up to a refresh interval. Ownership and activity are read first, and an owned active
dispatch with no authority is routed to the existing abort teardown as
`stopped_orphan_dispatch`.

### Fixed: the opening position value is no longer null

The parameter existed and the caller simply never supplied it, which was the sole
cause of both nulls. Both ends of the position are now valued on **one curve — this
refresh's** — and each at its own reported energy, so

```
realised_plus_remaining = realised_net + closing_inventory − opening_inventory
```

reconciles and carries no revaluation. Both figures are rounded like every other euro
the ledger publishes; the closing value previously escaped as a raw 15-decimal float.

### Deliberately not changed

- **A restart still stops a started run.** The frozen schedule and the quarter's
  measured progress are not persisted, so a restart cannot know how much of the row is
  already delivered and continuing would execute against an unknown remainder. No
  *"started, therefore immune"* flag was added: it would survive while the schedule it
  refers to would not.
- **No schema version moves.** Storage stays at 2/6, config entry at 2, the ownership
  claim at 2, forecast storage at 8. No new persisted field is required by any of the
  above, and that is a finding rather than a convenience.
- **Safety Buy is untouched and still price-blind.** Proven on a horizon that actually
  issues one, at 2 c/kWh and at 90 c/kWh.
- **No cross-quarter catch-up.** Keeping a run alive is not permission to make up a
  shortfall; a missed quarter stays missed.
- **No new ledger basis word, no new sensor, no forecast revaluation term.** An honest
  revaluation needs the opening value *as it was believed then* — a new persisted key
  and a new basis name. Both are additive and neither is a one-line gap; shipping them
  under time pressure from a live defect is how the wrong basis gets frozen into a
  name. Deferred.
- **`_terminal_value`'s horizon offset and `ForecastRisk.today_interval_count`** remain
  as they were. The first reaches a priced quantity and fixing it would change the DP
  objective; the live evidence implicates neither.

### Verified

4395 automated tests. Four mutation harnesses report **zero survivors and zero lost
anchors**: `beta.38` (44 mutations), `beta.37` (43), `beta.36` (35), `beta.35` (19).

Every `beta.38` scenario is replayed in **both** economic directions, because a Sell's
objective is metered export with battery discharge as a ceiling while a Buy's is
battery charge with grid import as a ceiling — the lifecycle is shared, the objectives
are not, and free production must keep paying toward a Buy.

Three `beta.35`/`beta.36` mutations stopped failing because this release added a guard
*in front of* the layer they attack. None was retired or weakened: two were re-pointed
at the layer that now decides, one at a witness that constructs the state directly.

**Hardware validation is outstanding.** The next supervised Live day must show, at the
refresh a frozen row opens: `ended_reason: null`, `plan_authority_holds: true`,
`started: true` with `frozen_target_kwh` populated on that same refresh, and
`lifecycle.state` walking `admitted → starting → executing` — never `idle` with the
dispatch armed.

## [1.0.0-beta.37] - 2026-09-01

**Economic Value observability.** `beta.36` made the execution lifecycle correct;
this release makes the optimiser's reasoning *inspectable*. One new sensor answers
the two questions a supervised Live day actually turns on — *is retaining one more
kilowatt-hour worth more than exporting it now?* and *is the selected plan better
than doing nothing, and by how much?* — and nothing about it can move a decision.

Most of the machinery already existed and was simply not on a dashboard. `beta.35`
computed the marginal value of stored energy and retained the head layer of the value
table on every plan; the plan-versus-passive comparator has existed since `beta.16`;
a bounded decision ledger since `beta.31`; a month-partitioned evidence store since
Phase 2. So this is largely a surfacing release, plus two corrections the work turned
up.

### Added: one sensor, `Economic Value`

Its **state** is the expected advantage of the selected plan over the passive
counterfactual, over the horizon currently known, in EUR:

```
state = desired.hold_cost_eur - desired.cost_eur
```

`device_class: monetary`, and **no state class** — it is a forecast over a horizon
that shortens through the day, so a long-term statistic would average a moving
definition. It is not cash profit, not the plan's cost, not `objective_eur`, not
`expected_net_value_eur`, and not realised money.

**`unknown` and `0.00` are different answers, and the distinction is load-bearing.**
`unknown` means no valid comparison could be formed — no plan, an empty horizon, no
actionable interval, or a reserve violation, which under the lexicographic objective
means no monetary alternative was ever ranked. `0.00` means a *valid* comparison that
came out equal, which is a real result. Neither is allowed to render as the other.

**Missing tomorrow prices do not make it unavailable.** Before the day-ahead auction
publishes there is still a horizon and still a comparison; `tomorrow_prices_known`
goes `false` and the tomorrow-specific figures go null, and the headline stays a
number. A sensor that went `unknown` for half of every day would be useless.

Its attributes carry the audit trail: the retention-side marginal value of stored
energy with both one-sided slopes and a kink flag beside it, the current import and
export price for context, the terminal edge value, the plan's cost decomposition with
`model_terms_are_cash: false`, the plan-level expected energies, and a per-civil-day
breakdown. One entity, because two economic sensors could disagree.

### Added: the retention-side marginal value of stored energy

`stored_energy_marginal_value_eur_kwh` is `(V(b-1) - V(b)) / bucket_kwh` — what
*keeping* the energy already in the pack is worth. The retention side, because the
alternative to holding is giving energy up; the upward difference is published beside
it as a diagnostic and is a different number at every kink. Read from the row of the
value table matching the run state Stage B reports as physically running, which
`beta.36` is what made truthful.

Absent with a reason rather than zero, in five named cases: no curve, the top bucket
whose width is clamped, an unreachable state, two buckets that disagree about reserve
feasibility, and — new in `beta.37` — the bottom bucket, which has no lower side.
Publishing `0.00 EUR/kWh` for any of them would read as "this energy is worthless",
which is a claim, and the wrong one.

### Added: a per-civil-day decomposition, on a basis that says so

`today_interval_value_eur` and `tomorrow_interval_value_eur`, plus per-day import
cost, export revenue, avoided import, switching fee and energies. Every one of those
is exactly additive, because `cost_eur` is built as a sum over the same intervals.

**They are named with `interval` in them because they are on a different basis from
the state and do not sum to it.** The state is the plan measured against one
whole-horizon ambient walk, which has no per-interval series and whose trajectory
depends on the whole horizon; these are each interval measured against its own
leave-the-battery-alone baseline. A test asserts the non-equality, so a future tidy-up
cannot silently force an identity the mathematics forbids. The terminal credit is a
boundary term and is published once, unsplit, belonging to neither day.

The civil-day boundary is the day's own length — 92, 96 or 100 — and this is the first
economic figure whose correctness depends on it, so the shape fixture stopped
hardcoding 96 and all three lengths are tested.

### Fixed: the passive comparator was priced under the wrong model

`hold_cost()` never received `ambient_self_consumption`, whose default is `False`,
while every plan it is compared against *is* solved with it on an installation whose
inverter reports that it serves house load from the battery unbidden. So the baseline
never discharged to the house while the plan modelled that it did, and the reported
advantage credited the battery for a saving the inverter would have delivered while
idle. That is the "battery power exactly zero" baseline, and it is not this product's
concept of doing nothing economically active.

Measured on the reference horizon: `hold_cost_eur` **3.7125 → 3.1941**, and the
advantage with it.

**`expected_net_value_eur` and the new sensor therefore read lower on affected
installations.** That is the correction, not a regression. `cost_eur`, the objective,
every action, both energy trajectories, the campaign boundaries and the execution
targets are unchanged — proven by solving the same horizon through a reconstructed
`beta.36` path and comparing structurally.

One residual is recorded and deliberately not fixed: `hold_cost` passes
`permitted=_ALL_ACTIONS` including `curtail`, which matches `desired` — the plan the
sensor reads — but not `capability`.

### Fixed: a publish-only bucket lookup was off by one

Both readers of the value curve converted kWh to a bucket index with a bare
`int(energy / bucket_kwh)`. `start_energy_dc_kwh` is the float product
`n * bucket_kwh`, which need not divide cleanly, so an exact multiple floors to
`n - 1` for roughly four per cent of bucket sizes in the live 0.15–0.40 band. When it
happened, the published marginal value was the slope of the neighbouring interval and
`stored_value_eur` was short by one bucket's worth. Both sites now use an
epsilon-carrying helper, and a regression pins a pair that exposes the bug.

Publish-only: neither site is read by any decision path.

### Added: thirty days of decision-time economic evidence

Two tiers, both existing architecture, no new persistence framework:

- the **hot ring** — `LearningStore.decisions`, per refresh, still bounded at 192
  records. Each record simply grows by the economic scalars, prefixed `ev_`. **No
  schema version moves**, because that record has always been a free-form dict;
- the **thirty-day evidence** — `EconomicSnapshot` in the month-partitioned
  forecast-history store, written change-triggered on the input fingerprint. That is
  what makes a month affordable: a quiet day costs one row rather than ninety-six
  near-identical ones, and Home Assistant never rewrites a monolithic document on the
  sixty-second debounce.

This is the decision-time half of a comparison a future release can complete against
measured outcomes, and it is the half that cannot be recovered afterwards: prices are
revised, forecasts are replaced, the pack moves. **Nothing learns from it, and nothing
reads it back into a decision.** Linkage to the realised ledger is by
`(day, price_fingerprint)`, both of which the record already carried.

### Unchanged, deliberately

**Zero additional dynamic-programming solves.** Every figure is read from the outcome
the refresh already produced, and `solve_count` is asserted rather than argued. No
economics moved: the minimum trade gain, the grid-charge margin, the throughput cost,
the configured minimum state of charge, the Safety Buy's meaning, the export gate, the
reserve and the terminal-value policy are exactly as they were. No user-configurable
setting was added. `realized.py` is untouched.

The entity id remains **derived from the config-entry title**, as every entity here
always has been — `sensor.alpha_ems_economic_value` on an installation titled "Alpha
EMS", `sensor.alpha_ems_manager_economic_value` on one titled "Alpha EMS Manager".
A parametrised regression pins the derivation for both, and no existing entity id
changed.

### Not implemented, on purpose

`replacement_cost_eur_kwh` is **not published.** The only candidate figure is
`edge_value_eur_per_kwh`, which exists to price the *horizon edge* and already seeds
the terminal credit into the value table — so it is inside the marginal stored-energy
value already, and publishing it as an acquisition price would both double-count it
and present a boundary parameter as something a person could go and buy at. It is
published under its own name, `terminal_edge_value_eur_kwh`. No replacement-cost
number was manufactured.

`next_refill_price_eur_kwh` is not published either: "next refill" names no quantity
in the optimiser. In its place, `next_planned_charge_price_eur_kwh` — the average
import price of the next planned charge run, or null when the plan has none.

Per-day grid-charge cost is not published: it needs a per-interval field that does not
exist, and approximating it would be a different number wearing the same name.

### Found, not fixed

Two frame confusions between an absolute interval index and a horizon position, both
recorded with file and line so the next release starts from evidence. Neither is fixed
here, because fixing either would change the dynamic programme's objective and this
release must be decision-neutral.

1. **`_terminal_value` reads a clock-matched price at the wrong offset.** It computes
   `clock = demand.index % today_interval_count` and reads `prices[clock]`, but the
   price series is positionally aligned with a horizon whose head is `elapsed + 1`, so
   it reads the price of `clock + elapsed + 1`. **This reaches a priced quantity** —
   the terminal credit — and so is a candidate economic defect for its own release.
2. **`ForecastRisk.today_interval_count` is a whole-day count compared against a
   horizon position.** Lower severity: it affects only `upper_net_demand_curve`, which
   is protection-only and documented as never entering a priced quantity.

### Verified

4320 automated tests. Three mutation harnesses break each invariant on purpose and
require a named test to notice — 43 mutations for this release, 35 for `beta.36` and
19 for `beta.35`, all killed, including two that break the test *fixture* to prove its
own vacuity gates and five that check the sensor cannot lie about missing data.

Nine of the 43 survived their first run. Every one was a vacuous test rather than a
weak mutation: comparisons made at the wrong tolerance, edge states chosen where the
two candidate answers happen to coincide, and node ids pointing at the wrong test.
All nine were fixed by strengthening the test, which is what the harness is for.

## [1.0.0-beta.36] - 2026-09-01

**The release that stopped a quarter's success from destroying its campaign.** On
two consecutive days a Live charge campaign was terminated hours before its window
ended, and on neither day was anything wrong with the economics, the plant, the
ownership claim or the dead-man timer. Both times the campaign was destroyed by its
own execution layer, and both times the trigger was an ending that was not a
failure.

**2026-08-30 — a quarter reaching its target.** At 06:59:26Z a row met its own
battery objective, which is a success, and `beta.35` routed that success through the
atomic abort helper. The campaign identity was latched into `_abandoned_campaigns`;
`campaign_identity` is a digest of the campaign's *end*, so it is byte-identical
across every republication of one live campaign, and `_refresh_executing_quarter`
therefore nulled the frozen schedule on **every refresh for the next five and a half
hours**. The charge ran on the degraded run-level fallback: no admitted quarter, no
campaign, no per-row grid ceiling, no completed-quarter record. At 12:45:06Z a
`stage_a_hold` arrived — and `_plan_authority_holds` returns `False` whenever the
plan is gone, so `beta.35`'s own withdrawal suppression was structurally unreachable
and the run was reset with **9.889 of 16.11 kWh unrealised**. The terminal reported
`0.27 / 16.74 kWh`, `quarters_admitted: 2` against three rows, and Activity rendered
`Finished — Partial`.

**2026-08-31 — a quarter resting.** Campaign `1be3a9699b41dab1` was terminated at
09:00:06Z with `reason: safety`, at the refresh where its *fourth* row opened.
Nothing was unsafe. Production was covering the house and the row's grid budget was
70–96 % spent, so `decide_charge` clamped the authorised rate to zero — a correct
clamp — `quarter_intent_for` returned nothing for a row that was open, owned and
armed, `safety.evaluate(None, …)` reported unsafe by construction, and
`unsafe_while_owned` promoted that to `EXECUTION_STOP_SAFETY`: the one member of the
abort family that may never be suppressed. Then the same latch, and a zombie loop on
top of it — the run layer minted a fresh run from a target still naming the dead
campaign every fifteen minutes while the plan layer destroyed that run's plan on the
same refresh.

**`beta.36`'s premise is that a row ending, a run ending and a campaign ending are
three different events.** Through `beta.35` they shared one teardown.

### Fixed: the grid ceiling bounds the grid, not the battery

**Found by measuring the hardware, and it is the most consequential fix in the
release.** `decide_charge` applied the grid authorisation **twice**: once correctly,
added to the production surplus to give the battery's cap, and again through the
physical clamp list as a bare bound on **battery power**. So once the grid budget was
spent the second application pulled the battery to zero however much free production
was standing there — and the function's own `desired_grid_kw` said so, in watts.

Its docstring had promised the opposite since `beta.27`:

> **Free production is still absorbed once the grid budget is spent**: the cap falls
> to the surplus alone, and the charge continues under the battery, headroom and
> reserve limits rather than pushing production to the meter.

Reproduced exactly, at the arithmetic level: an unfinished 0.56 kWh charge row with
its grid budget 98 % spent, PV 2.8 kW against a 1.5 kW house — 1.3 kW of free
surplus. `applied_kw` came out `0.000` and `desired_grid_kw` came out **−1.240**. The
controller was predicting that it would export production it had been asked to store.
The same row now commands the surplus and imports `0.060 kW` — exactly the
authorisation that remained, and not a watt more.

**The ceiling is not weakened; it is honoured in its own domain.** A charge at the
production surplus needs no grid at all, so the fix cannot buy energy the plan did not
authorise, and the accrual attributes production before grid so a PV-sourced charge
never spends authorisation it did not use. The run-level authorisation and its
downward revision are both kept, folded into the grid term where they belong. The
published clamp token is unchanged.

`decide_export` and the run-level `decide_setpoint` fallback are untouched.

### Changed: the 0 kW hold is for a satisfied row, and says why

Hardware measurement, 2026-09-01, with the helpers driven by hand: dispatch on, mode
2, command `0.0 kW`, SoC ~75 %, PV 2.8 kW, house 1.5 kW → **battery power exactly
0 W**, and the 1.3 kW surplus exported.

**Mode 2 at 0 kW is a total hold.** It suppresses battery *charging* as well as
discharging; it does not merely withhold commanded grid charging. That makes it
exactly right for a row whose frozen objective is already met — it is the only
command on this surface that cannot overshoot one, and there is no "charge from PV
only" primitive among the modes this release may command — and it would be
indefensible on an unfinished row. Asking why the controller ever wanted 0 kW on an
unfinished row is what found the domain error above.

After that correction, a sub-resolution rate implies there is genuinely under one
commandable step of production and grid authorisation combined, so the hold gives up
at most `CONTROL_MIN_POWER_KW × 60 s` — about 3 Wh, an eighth of an actuator step —
before the next tick re-evaluates. That is the case `const.py` has documented as
covered by the inverter's own behaviour since `beta.24`.

**Mode 2 is never released mid-row, and that is deliberate.** Ownership in this design
is *defined* by a running dispatch: `ownership_of` answers `none` the instant
`dispatch_active` is false, and a marker on with nothing behind it is by definition
stale and gets released. Pausing the dispatch to let the inverter fall back to its own
behaviour would mean surrendering the claim, the per-row grid ceiling and the frozen
objective, then re-acquiring them by claiming the marker again from the sixty-second
tick. Correcting the domain error keeps the battery under command for the whole row
instead — so same-row recovery needs no re-arm, and natural fallback discharge, whose
interaction with a frozen charge objective could not have been guaranteed, never
arises.

### Fixed: a row that meets its objective rests instead of ending the campaign

`_async_end_quarter` stopped the dispatch with no "does a further executable row
follow?" test, and the stop it performed was the total abort. A satisfied row now
**holds at 0 kW**: ownership, the claim, the frozen schedule and the campaign
instance all stay, and the next boundary transitions straight into the next frozen
row.

The hold had three traps and all three are closed. It bypasses `_dispatch_setpoint`,
because `_finish` substitutes the *held* value for any move smaller than
`DISPATCH_POWER_DEADBAND_KW` — two whole actuator steps — so a row satisfied while
sitting at 0.1 kW would have kept drawing 0.1 kW with `within_deadband` printed
beside it. It is **not** spelled `ACTION_HOLD`, because `_cutoff_for` gives a
non-charge action the discharge *floor*, which would write "stop at 21 %" to a pack
at 61 % — the `beta.19` inversion. And it keeps re-arming the vendor dead-man, whose
expiry raises `EXECUTION_STOP_TIMER_NOT_REFRESHED`, an abort reason: a rest that
stopped re-arming would be a stop with extra steps.

### Fixed: a rate below the actuator's resolution is a rest, not a safety abort

The 2026-08-31 path. Anything inside `CONTROL_MIN_POWER_KW` — the same two-step
figure `safety` uses for `power_below_device_minimum` and `limit_command` uses for
its floor — now rests at zero and **recovers inside its own row** the moment the
clamp lifts. Nothing about the row, the plan, the campaign or the claim is torn down
to achieve it.

### Fixed: the stop vocabulary is a partition, and the inhibit vocabulary has classes

Seven stop reasons belonged to none of the three published vocabularies, and
`_decide` sets `reset_required` for four of them — `target_reached`,
`battery_ceiling`, `grid_ceiling`, `headroom_reached` — all ordinary *successful*
endings. Every one reached the total-teardown helper and latched its campaign.
`EXECUTION_COMPLETION_STOP_REASONS` already existed and was read in exactly one
place: the outcome verdict, never the teardown path. Every `EXECUTION_STOP_*` reason
is now in exactly one of withdrawal / completion / abort, asserted structurally.

The inhibit vocabulary gains the same treatment, by closed enumeration with a
**hazard default**: withdrawal and no-command are listed, hazard is everything else,
so an inhibit added in a later release is a hazard until somebody argues otherwise
in a diff. Nothing in the hazard list is weakened — a stale sensor, a lost marker, a
contested dispatch, an out-of-range cutoff and a would-export all still abort, still
unsuppressably. A campaign terminal reporting `reason: safety` must now have a
matching hazard inhibit from the same refresh.

### Fixed: Stage A publishing no plan is a withdrawal, not a hazard

`INHIBIT_NO_PLAN` had two producers at the same ladder position and they were
indistinguishable — one meaning "Stage A published nothing", a statement about the
future, and one meaning "there is nothing to send at this instant", a statement about
now. They are now `no_plan` (the published string is unchanged, so existing
automations are unaffected) and `nothing_to_command`. The first is withheld while a
frozen plan still covers this instant, bounded exactly as every other withdrawal is;
the second is a rest.

### Fixed: the lifecycle is keyed on the attempt, not on the identity

"No campaign reopens after its terminal" was written at the level of the campaign
*identity*, and that is what barred both campaigns for a whole session. It is now
per **instance**, with an immutable `campaign_instance_id` minted exactly once when
an attempt opens and never recomputed, and the asymmetry is deliberate:

- after a genuine **abort**, a new admission of the same campaign may open a **new
  instance** — with its own frozen objective and its own zeroed accounting, because
  it genuinely is a second physical attempt, and the first attempt's measured energy
  is never touched;
- after a **completion** the economic campaign is final, and Stage A continuing to
  publish it — its horizon still contains it — may never open another instance.

What an abort latches is the **admission**, so the attempt that went wrong can never
re-arm while the intention behind it stays available. `carry_forward` reads the same
latch, so the run layer and the plan layer can no longer disagree about whether an
attempt is dead.

### Fixed: the terminal counts the quarter it closed on

`_async_end_quarter` stopped the dispatch first, and the physical stop reaches
`_close_campaign`, which nulled `_campaign_id`; only *then* was the row recorded, so
the accrual returned early on its campaign-identity guard and the quarter that
**caused** the terminal was missing from the total. `_close_campaign` also read the
realised figure after nulling the identity, so the open-quarter term it promised to
include was structurally always `0.0` — while the live `open_campaign` figure beside
it used the same helper with the campaign open and *did* include it. The two
published figures disagreed by exactly the closing quarter, provable from the public
payload alone.

The accrual now happens before the stop, guarded to fire exactly once per row
because three separate sites can record a completed row and nothing said they were
mutually exclusive. The ledger identities are asserted as **equalities**.

### Fixed: a campaign Stage A is still publishing is not over

A run reaching its `window_end`, and a withdrawal standing once the plan's authority
is genuinely spent, both left the dispatch finished and the campaign running — which
is the ordinary shape of a campaign split by a `serve_load` interval into two
published runs, and the shape the 2026-08-30 campaign had. Closing it anyway filed a
terminal mid-campaign. One predicate now owns that question and both layers read it.

### Fixed: the head run state no longer lies about the physics

`_head_run_state` read the admitted row and nothing else, so with the schedule gone
it reported `IDLE` while the inverter was demonstrably charging under a live claim —
and every Stage-A solve paid a fresh run-start fee to continue a charge it was
already running, silently reverting `beta.35`'s own stored-value correction. The
carried run is now the fallback, and it is a fact of the same kind. A genuinely
torn-down execution still seeds `IDLE`.

### Added: what a row actually attempted

The 0.56 kWh row of 2026-08-30 was admitted, derived, ticked against fifteen times
and moved nothing, and its whole published trace was
`binding_clamps: ["quarter_expired"]` — which is also exactly what a mid-row teardown
writes. No tick reason, authorisation refusal or write-boundary refusal could reach
that record. Completed rows now publish `armed`, `arm_attempts`, `write_count`,
`hold_writes` and `refusals`, kept apart from `binding_clamps` on purpose: a clamp
reduced a command that was *sent*, a refusal means none was.

**No claim is made about what happened on that row.** It is not determinable from the
capture and it is not guessed; what changed is that the next occurrence names itself.

### Added: why there is no admitted plan

`carry_plan` had eight refusal clauses and reported none of them, so for an incident
whose whole shape is "no admitted plan for five and a half hours" the payload said
only `admitted_plan: null`. A new `admission` block names the clause that refused,
the admission key, the campaign instance, and the same question one layer down for
the carried run — and it is never silent while there is no plan.

### Unchanged, deliberately

No economics moved. `minimum_trade_gain_eur`, `grid_charge_margin`, the throughput
cost, the configured minimum state of charge, the Safety Buy's meaning, the export
gate, the terminal-value policy, the forecast horizon and the completion tolerance
are all exactly as they were. Missed energy is still never carried into another
quarter. The three shortfalls of 2026-08-31 are physically explained by an exhausted
grid ceiling with production helping, which is the documented regime, and nothing was
changed to flatter them. No schema version moved.

### Verified

4251 automated tests, and two mutation harnesses that break each invariant on purpose
and require a named test to notice: 35 mutations for this release and 19 for
`beta.35`, all killed, including two that break the *fixture* to prove its own
vacuity gates and six that protect the hardware contract above. The offline economic re-solve the plan called for is **not** included:
it needs the installation's persisted price history, which is in neither diagnostics
capture, and inventing prices to report euros would be the exact defect this suite
exists to distrust. What could be proven without it — the capture's internal
contradiction, the loss arithmetic, the run-start fee distortion and the dominance
properties — is proven and labelled, and what could not is declared as not
recoverable.

**The 0 kW hold is measured, not assumed.** See the release notes for what the
measurement showed and what it changed.

## [1.0.0-beta.35] - 2026-08-29

**The release that kept a campaign alive across its own boundary.** `beta.34` put
the first real economic Sell on the reference inverter, and quarter one worked
exactly as designed: 10.05 kW battery discharge, 8.7–8.9 kW meter export, P1
genuinely negative, ownership `owned`, dead-man armed, **2.211 kWh** measured out
of the pack and **1.92 kWh** across the meter.

Quarter two did not happen, and then quarter three came back from the dead.

At 20:00:05.889489 the refresh adopted the persisted ownership claim, read it as
`stale_plan`, and reset the dispatch. Through the whole of quarter two the
controller went on *describing* the campaign — same `plan_id`, same `run_id`, the
same 2.50 kWh / 2.28 kWh targets — while its own ticks reported
`dispatch_not_active` and **≈0.001 kWh** crossed the meter against 2.28 planned.
At 20:15 the still-live frozen schedule advanced to its third row and **re-armed
the inverter**. The logbook recorded the whole thing as
`Canceled — Plan Replaced — 0.00 / 5.05 kWh`.

So the defect was never "the campaign ended early". **Lifecycle and authority
disagreed**: the run had been declared stale and its claim released, while the
frozen schedule retained enough authority to skip a quarter and then restart the
same campaign. `beta.35` makes that state unrepresentable rather than unlikely.

Beside it, the second half of the release: the optimiser now knows what the energy
it is holding is worth, and says so.

### Fixed: the ownership claim expired at the boundary it was made for

A `beta.34` regression, introduced by the `beta.34` ownership fix. A
quarter-authority arm persisted `stale_after = quarter.quarter_end` — reasoning
correctly about the *arm*, which is reissued every quarter, and wrongly about the
*claim*, which has to survive the boundary for the next refresh to adopt it and
hand over.

The arithmetic closes exactly. The refresh fires a few seconds after the row ends
against a deadline that **is** the instant it was triggered by; `carry_forward`
hits its staleness guard and the dispatch resets. Structural, not jitter: every
such claim was already expired by the time anything read it.

The claim is now bounded by `plan.ends_at` — frozen at admission, immutable
afterwards, and exactly how long that authority legitimately lasts.

### Fixed: an opened frozen row was aborted because Stage A revised the future

`carry_plan` has stated the rule since `beta.29` and states it correctly: **an
opened plan is returned unchanged** until its own end, because Stage A's horizon
head is `elapsed + 1` and no publication issued after a row opened can describe
it. `AdmittedPlan` has no staleness field at all. The stop path never honoured
that rule, so a revision of the *future* aborted a row that was already frozen and
already running.

Two named vocabularies now separate the two kinds of stop:

- **Withdrawal** — `stale_plan`, `stage_a_hold`, `plan_replaced`. Stage A has
  changed its mind about what comes next. Suppressed while an opened frozen
  schedule still covers this instant, and published as `withheld_stop_reason` so a
  reset that does not happen is still readable.
- **Abort** — safety, an ownership conflict, a lost marker, a stalled dead-man, a
  failed command, the user's own switch, and a genuinely lost measurement.
  **Never suppressed.**

The suppression is bounded three ways and cannot become indefinite execution: the
plan's own `ends_at`, the row covering this instant, and the vendor dead-man, which
is re-armed only while the sustain actually runs.

Three further disagreements between the arm, the claim and the sustain are closed
with it. The sustain compared against the carried run alone — `None` on every
ordinary quarter-authority refresh — so continuation was unreachable by the path
meant to reach it; all three now read one identity helper. Adopting a persisted
claim set `quarter_progress_unknown` unconditionally, which forces a reset with no
stop reason at all; it is now set only where continuity is genuinely absent, which
is a restart and not a boundary. And an affirming publication present in the same
refresh is read **before** the deadline is judged: the deadline detects Stage A
having gone quiet, and a publication in hand is proof it has not.

### Fixed: the abort was partial, so a terminated schedule re-armed the inverter

The post-reset cleanup cleared the record, the dead-man observation and the row,
and argued the rule correctly for the row: *its authority came from a dispatch that
is no longer running*. The same sentence is true of the schedule the row came from,
and it was never applied. `self._plan` survived every reset — which is why quarter
three came back.

There is now **one teardown**, `_abandon_execution`, and every genuine abort path
converges on it: the refresh reset, the sixty-second tick's stop, the emergency
self-stop, and — new in this release — the refresh's *own* emergency stop, which
turned the dispatch off and tore nothing down, so the next row armed it again. It
clears the record, the dead-man, the row, the carried run, the admitted plan and
the campaign; files exactly one terminal; and remembers the abandoned campaign so
no later row of that schedule may re-arm and no closed identity may reopen.

Realised history is immutable from the moment a campaign starts. Its identity, its
frozen target and its measured energy survive every replan, and a campaign closes
exactly once.

### Fixed: a campaign that moved 1.92 kWh reported 0.00 against a null target

Three independent faults compounded into one line in the logbook.

The frozen target was read from `execution_targets` — *this* refresh's solve, whose
head is `elapsed + 1`. A campaign whose remaining rows are all behind that head
appears in no published target at all, so every read returned `None` and the freeze
had nothing to freeze. The objective now comes from the **admitted schedule**,
which was frozen before any of it happened.

The freeze itself is also spelled `X if X is not None else Y` rather than
`X or Y`. That one is a latch and not a fix — today the two agree in every
reachable state — but "this campaign sells nothing" and "nobody published it" are
different answers, and the difference is one refactor away from mattering.

Run-level realised energy was accumulated charge-only, in both bases: a power
accumulator clamped at `max(0.0, power)` and a state-of-charge delta clamped at
`max(0.0, stored - opening)`. A `net_export` campaign integrates to **exactly
zero** on both — so every export campaign this project has ever run reported zero
realised energy at run level. Both bases are now signed by direction.

And `sensor.py` read `progress.get("grid_export_realized_kwh")`, a key written
nowhere in the package — one hit in the whole tree, and it was the reader. The
execution payload now publishes `objective_realized_kwh` and `objective_boundary`,
and a **structural test** walks every reader module's payload reads against a
payload the production path actually produced. That defect class has shipped three
times; it will not ship a fourth.

Finally, Activity no longer retracts a campaign that has started because a *future*
plan moved. Only the campaign's own terminal can close it, which is what makes
"exactly once" true rather than hoped for.

### Fixed: both public entities described the wrong run

`Economic Action` asked Stage A what was happening now. Stage A structurally cannot
answer: its head is the *next* interval and never the one in progress, so a real
owned 5 kW export read `idle`. It now reads the execution surface — the intent of
the admitted open row, whether it is owned, under which mode, for which campaign —
and its attributes describe the same execution its state does. In **Shadow** it
shows the intent that *would* execute, marked `owned: false`: a mode that exists to
be watched cannot read `idle` all day.

`Next Planned Action` took the first run *after* the head and therefore skipped the
run **at** the head — which has not started either, and is precisely the next
planned action. That is why it read `charge` while a Sell stood fifteen minutes
away. It now takes the nearest run at or after the head, excluding the campaign
already executing, and prints full ISO instants: a bare `19:45–20:30` is how a sale
planned for the following evening came to be read as one starting within the hour.

### Changed: the horizon's edge is priced by what the energy will actually do

Through `beta.34` the terminal credit was `v_edge × min(E, cap)` — one flat rate,
where `v_edge` was the 25th percentile of known import prices. That is a
replacement cost sampled from the wrong distribution: energy left in the pack at
the horizon's end is consumed by the household overnight and next morning, not at
the cheapest quartile of the whole day. The consequence was visible in one number
— the chosen plan ended at `end_energy_dc_kwh: 0.00`, having exported 14.22 kWh on
its last evening. The optimiser was liquidating the pack because it had been told
the pack was nearly worthless.

The replacement asks the question properly. Energy the household will consume
before the pack next refills for free is worth the import price it displaces;
whatever is left over is worth what it could be sold for. Two segments, so the
function is **concave** — the first kilowatt-hour above the floor is worth the most
and the marginal worth falls as the pack fills. That shape is what stops a fix for
liquidation becoming a licence to hoard: a flat rate high enough to prevent the one
would have justified buying a full pack at any price.

Every input is a quantity the planner already had. Post-horizon demand comes from
the reserve forecast, which already outlives the price horizon; it stops at the
first forecast production surplus — the next *free* refill, a physical fact
carrying no price — and is capped at one civil day. The price is the known series
read by clock position: today's 02:00 is the best available estimate of tomorrow's
02:00. **Nothing new is forecast**, and no price beyond the published horizon is
invented.

The new terminal value **binds**, and every applicable refresh also solves the same
horizon with the `beta.34` flat credit and publishes the difference in end energy,
export, import, cost and campaign count. The legacy solve reaches no execution
target; it is diagnostics, and it is skipped when the two rules are the same
arithmetic.

### Added: what the energy already in the pack is worth

The backward induction ends holding the optimal cost-to-go for every storage state
at the head of the horizon — the dual of the storage constraint, the exact marginal
worth of one more stored kilowatt-hour with all future load, prices, fees and the
reserve already accounted for. `beta.34` computed it on every refresh and threw it
away.

It is now kept and published: the marginal value at the current level, the curve
across the lattice, and `V(floor) − V(current)` — how much better off the plan is
for standing where it stands rather than at the floor. **This is the answer to "was
buying twenty kilowatt-hours and selling five a good trade", and it needs no
inventory model at all.** It prices the position, from now, at the margin.

Deliberately **not** implemented: FIFO layers, average purchase cost, and any rule
that refuses to sell below what the energy cost. Those price *sunk cost* —
`realized.py` has argued since `beta.18` why that is wrong — and a "never sell
below average buy price" veto would decline a profitable spike because of a price
paid yesterday.

Where the value is undefined it is published as `null` **with a reason**, never as
zero: buckets whose violation terms differ were never ranked on money, so their
difference prices nothing; an unreachable state carries a sentinel rather than a
cost; and the top bucket's energy interval is clamped short by the ceiling.
`0.00` would read as "this energy is worthless", which is a claim, and the wrong
one.

Zero solver cost, and **no decision path reads any of it** — pinned structurally.

### Added: a realised economic ledger, with every figure's provenance beside it

`realized.py` gains grid-charge and PV-charge attribution, battery-to-grid and
battery-to-house energy, avoided import value, a conversion-loss estimate, opening
and closing stored energy and value, realised net value, and realised-plus-remaining
value. It still imports no Home Assistant, is read by no decision path, and
`trade_profit_eur` is still `None`.

Every figure carries one of five bases, published beside it: `measured` from a
meter, `attributed` where measured energy is split by a stated per-interval rule,
`estimated` from a model constant, `planner_derived` from the optimiser's value
function, and `model_term` for the objective's hurdle rates and wear proxy —
**which are not money anybody paid and appear in no cash total.**

The attributed split is `min(import, charge)` and `min(export, discharge)` per
interval — a bound, never a claim that particular energy took a particular path,
because a battery has no physical ordering that would make one true. Both sides of
each minimum are AC: the series are state-of-charge deltas, and comparing DC
against a meter reading overstates the grid's share by the whole charging loss.

The ledger is also unbound from the civil day. A pack charged overnight and sold
the next evening is one economic position, and `realized_window(days=N)` describes
it. **No new storage**: every input is already persisted — `DayRecord` keeps the
measured series for 365 days and `PriceSnapshot` keeps the prices — so it rebuilds
itself after a restart with nothing else to remember.

### Changed: Stage B tells Stage A what is physically running

The recursion charges the minimum trade gain on every transition out of idle, and
every solve began at idle — so an export physically in flight was priced as a
**fresh run start** on every refresh, once a quarter, for a fee already paid when
the campaign began. That is the economic half of the same boundary failure: at
20:00 the plan moved the export to 21:00.

The head is now seeded with what is actually running, read from the admitted open
row and the persisted claim and from nothing else. **Stage B invents no economics
here**: it reports a physical fact — which direction the inverter is being driven
in — and Stage A remains the only thing that decides anything. Only the head is
seeded, so starting anything genuinely new still pays.

### Not changed

- **No new setting, and none removed.** `control_horizon_minutes` stays withdrawn
  and inert; the 20/25 dead-man alternation and the five-minute cleanup duration
  stay internal.
- **No storage migration.** `CONFIG_ENTRY_VERSION`, `STORAGE_VERSION` and
  `CLAIM_SCHEMA_VERSION` all stay at 2. The value written into `stale_after`
  changed; its shape did not, so a `beta.34` record still parses — it simply
  expires earlier, which is the safe direction. On the first refresh after an
  upgrade an old row-bounded claim is stopped once, and the teardown is total, so
  nothing survives for a later row to arm from.
- **The reserve stays price-blind.** No protection quantity enters the violation
  term.
- **Energy balance stays an observation.** The three tolerance constants are
  unchanged and it is still never a control gate.
- **All eight `beta.34` economic findings are preserved**, including the absence
  of a non-negativity invariant on the export gate cost — which is not forced
  positive, because it is genuinely negative in cases the sweep contains.
- **The head value curve is not asserted to be pointwise concave**, because it is
  not: a fixed switching fee inside a minimisation breaks concavity of the
  cost-to-go, and that is a property of the model rather than a defect in it. What
  is asserted is what is true — finite, non-negative, and worth materially less at
  the top of the pack than just above the floor.

### Hardware validation

**Not yet performed.** Everything above is proved against the measured 2026-08-29
trace replayed through the production refresh path, and against the full suite and
the mutation harness. The multi-quarter Sell has not been re-run on the reference
inverter under `beta.35`, and until it has, the campaign-continuity fix is
software-proved and hardware-unproved.

## [1.0.0-beta.34] - 2026-08-29

**The release that read its own diagnostics.** `beta.33` ran a full supervised
*Live* day on the example installation, and two diagnostics captures from that
day — 13:55:46 and 14:01:55 — are the evidence for everything below. The campaign
machinery worked on hardware. Eleven distinct defects surfaced across four layers,
one of them a control-safety defect and one an economic frame error that produced
an **impossible export floor**. None was visible from the test suite, because in
every case a test existed that pinned the behaviour under a condition production
cannot produce.

The pack was never in danger and no energy was lost. What was wrong is that the
integration could not describe what it had done, and in one case could not stop
what it had started.

### Fixed: the export protection used an index where an offset was expected

`survival_window_end()` returned `campaign.start_index` — a **civil-day index**,
0–95 today and 96–191 tomorrow. `survival_curves()` consumes that value as a
**relative position** into a curve indexed from the head of the horizon. The two
branches of one function were returning quantities in different frames, and the
other branch — `actionable_intervals` — was correctly a count.

Invisible for three releases because every test horizon starts at index zero,
where an index and an offset are the same number. On the live two-day horizon at
14:00 the head was interval 57 and the next refill was interval 132: the correct
offset is 75, the published figure was **132**. A 33-hour protection window
instead of a 19-hour one.

The floor that window produces was then never clamped to the battery's capacity.
The live installation published **`export_floor_dc_kwh: 10.7` on a 10.0 kWh
pack**, and the solver applies that as a hard test against `energies[move.target]`
whose maximum *is* the ceiling. Every caused export was forbidden at every
interval for every reachable bucket. `export_free` read `[false] × 12`: not a
protection, a prohibition. The same fixture used by the minimum-SoC tests produces
a raw requirement of **32.755 kWh**, 52 % above capacity, and had been green
throughout.

Three changes, and they are deliberately separate:

- The window is **converted at the boundary**: the horizon head is passed in and
  the campaign's absolute index becomes an offset, clamped at both ends.
- The published floor is **clamped to usable capacity**, and the raw requirement
  is published beside it as `export_floor_raw_dc_kwh` so an absurd number stays
  visible as evidence without acting as a veto.
- Where the requirement genuinely cannot be met, the energy test has stopped
  discriminating — it is true for every reachable state — and the decision falls
  back to the **price** comparison alone. This cannot loosen any case where the
  floor is reachable, which the existing 48-shape sweep pins.

With the frame fixed, a two-day horizon selects **two complete cycles** — buy,
sell, buy, sell — and extending the horizon no longer changes what the plan does
today. Both are asserted.

### Fixed: a dispatch was armed that ownership could never prove was ours

At 13:30:07 on 2026-08-29 the integration armed a full Mode 2 dispatch — marker
on, mode 2, −5 kW, duration 20 — and wrote **no causal claim**. Every
sixty-second tick from 13:31 to 13:44 then read `ownership_not_owned` and declined
to write, correctly: an unproven dispatch must never be touched. The pack charged
3.14 kWh nobody had authorised and the vendor dead-man ended it at 13:50:28.

The arm path and the claim path disagreed about what an authority is. The command
was built from the **admitted plan's open row**, which is exactly what `beta.29`
designed — Stage A's head is `elapsed + 1`, so the publication made at 19:45
structurally cannot affirm the 19:45 run, the run ends and the row stays open. The
claim path required the carried run, which by then was gone.

The claim now follows whichever authority produced the command, and the admitted
plan keeps the publication it was admitted from so the claim is a full round trip.
Where there is no authority at all the sequence is **refused before anything is
written** — not even stage one — and publishes `arm_refused_reason`. Nothing about
ownership is weakened: a claim is still only a claim, and ownership still requires
the later `dispatch_start` readback to match.

Found on the way: `target_as_published()` dropped `campaign_id`, so the round trip
its own docstring asserts was false for the two fields the campaign lifecycle is
keyed on. A restart mid-campaign adopted a run whose campaign was gone.

### Fixed: a successful charge was recorded as a failure

The example installation performed a Safety Buy that delivered **1.063 kWh
against 1.11 planned** — 4.3 % short, quarter expired normally — and Home
Assistant recorded:

> Failed Plan ID: 9d3c04 — Measurement Unavailable

Three faults stacked to produce that sentence.

**The freeze was structurally one refresh late.** `_note_campaign_progress` runs
before `_async_dispatch` sets `_activation_confirmed`, so the freeze can only fire
on the *next* refresh — by which time the published targets come from a solve
whose head cannot contain the quarter just executed. A one-quarter campaign froze
`None`. A multi-quarter one escaped, which is why 18.33 kWh froze correctly on the
same day and 1.11 did not. The objective is now captured when the campaign opens
and refreshed until it starts.

**"No target was published" was filed under "the measurement is not
trustworthy."** Those are different failures with different readers. A campaign
whose target never got published is now **Partial** with an explicit
`target_unavailable` reason, and *Measurement Unavailable* is reachable only from
a genuinely untrustworthy measurement.

**The completion tolerance was the actuator resolution.** 0.025 kWh — the smallest
command that can be issued — used to decide whether an objective was met. The
tolerance is now built from what the hardware cannot do better than (one actuator
step per quarter, plus the pack's own 1 % state-of-charge reporting resolution)
and **capped** by a proportional term, so a large campaign cannot miss materially
and still claim success. On the reference pack a one-quarter 1.11 kWh campaign
gets 0.056 kWh and a 22-quarter 18.33 kWh campaign gets 0.766 — 4.2 %, not 5 %.

And `window_ended`, the ordinary terminal of a campaign that runs to the end of
its window, was truthy and not in the failed set, so it fell through to
**Canceled**. It is now a completion.

A campaign can no longer stay open past its own end: an hour's grace after
`campaign_end` closes it even if a stale quarter is still carried.

### Fixed: the public entities described the wrong tense

**Economic Action** published `current_run or next_run` with no bound on how far
`next_run` may be. At 14:00, when tomorrow's prices arrived and the horizon grew
from 40 intervals to 135, it announced `export` for a sale planned at 20:30 the
**following** evening — and its `window` attribute renders `HH:MM–HH:MM` with no
date, so nothing in the reading revealed it. It now reports the present interval
only, and `idle` when no run occupies it. `idle` is not a synonym for `hold`:
`hold` is a verdict on the prices, `idle` is an observation about now.

**A new entity, `sensor.alpha_ems_next_planned_action`**, carries the plan that
used to be hidden inside the other one — with full ISO instants, because the run
it describes is routinely on another day, plus the energy, the price, the purpose
and the campaign it belongs to.

**Control State** was set to `executed` by the generic "the staged write did not
raise" branch, which every successful write reaches — including a stale ownership
marker release whose entire command list is one `input_boolean.turn_off`. The
English label for that value is *Executing*. So at 14:00, with the dispatch off,
the timer inactive and one boolean written, the dashboard read **Executing**. It
now publishes `executing` only while a command that moves the battery is on the
wire, and a stop or a marker release reads `idle`. `executed` keeps its place in
the enum so no dashboard loses a value, and moves to
`control.execution.result.command_result` where "did the last write succeed" is
exactly the question being asked.

`execution.power` published `applied_kw: 0.9, executed: true` on that same
refresh. It is now written only when a power step was actually on the wire.

### Fixed: the export gate reported a benefit where it cost the most

`export_gate_cost_eur` was `desired.objective_eur − ungated.objective_eur`, and
`objective_eur` subtracts the terminal edge credit. A gated plan cannot sell, so
it ends holding more energy and earns a larger credit — and the figure came out
**negative**, in contradiction of the invariant its own docstring asserted. The
live installation published −0.1338 and −1.3259. Decomposed on a reconstruction:
the gated plan spent **€1.46 more cash** and kept **7.93 kWh more**, credited
€1.74, for a published −0.28.

It is now measured on the cash the household actually moves, with the retained and
withheld energy published beside it rather than netted into it. **And it is no
longer claimed to be non-negative**: two shapes where it is negative are pinned as
tests, because a universal claim proved over a sample that happens to contain no
counterexample is not a proof.

### Added: the evidence needed to replay a decision

The 13:00 collapse of 2026-08-29 — five runs to none, €0.55 of value to −€0.54 —
could be *seen* in the decision records and not explained by them, because the
export gate's intermediate quantities lived only for the length of one refresh.
Decision records now carry a whole-horizon price fingerprint, the first two hours
of the priced series, and the survival window, floor, protection price and
per-interval permission that the gate reached its verdict from.

Alongside it, each campaign now publishes its buy cost, export revenue, avoided
import, PV-versus-grid charge split and start and end state of charge; and the
campaigns the export permission **withheld** are named, with `rejected_because`,
rather than simply being absent.

#### What the 13:00 collapse turned out to be

Reproduced on the production solver and isolated to a single variable: the
survival window has two branches, and it falls through from "protect until the
next refill" to "protect until the end of the horizon" the moment the plan stops
intending a refill. That is what happened when the morning's buy campaign
completed with tomorrow's prices not yet published, and the floor jumps from
2.0 kWh to 7.2.

**The flip is not what cost the money.** At the live stored energy the protection
withheld 0.56 kWh and cost **€0.136**. The remaining ~€0.78 is the cheap-buy
opportunity itself passing out of the horizon — an economic fact about the day,
not an artefact. The collapse was, in the main, correct, and `beta.34` does not
make the sale reappear.

### Added: energy-balance failures are attributed, not excused

The residuals are two distinct populations and neither is a fault: samples caught
mid-ramp while the setpoint moves by kilowatts in seconds, and a proportional
DC/AC boundary term that grows with power (≈41 W of excess per failed sample in
the 500–2000 W band against ≈412 W in the 2000–5000 W band). Reported as one
number they look like one problem with a slightly tight tolerance.

Each sample now carries `seconds_since_dispatch_write`,
`setpoint_delta_kw_since_previous` and a derived `regime`, and the monitor
publishes `failed_samples_by_regime` and `pass_rate_steady_state` beside the
unchanged overall rate. **The three tolerance constants are unchanged and asserted
so**, no verdict is altered, and balance remains an observation rather than a
control gate.

### Changed: the Activity vocabulary

A Stage-A withdrawal rendered as *No Longer Economically Valid*, which reads as a
verdict on the plan's worth; an ordinary re-solve is one plan replacing another,
and it now reads **Plan Superseded**. A safety or ownership stop is filed as
`stopped` rather than `cancelled`, so an ownership incident stops looking like a
change of mind in a history view — the kind has been declared since `beta.19` and
emitted by nothing.

Every Activity event now carries a **structured payload** beside the sentence:
`kind`, `outcome`, `purpose`, `campaign_id`, `run_id`, `plan_id`, `planned_kwh`,
`realised_kwh`, `started_at`, `ended_at` and `reason`. The message text is
unchanged, so automations that match on it keep working.

Five event kinds that no production path ever constructed are retired: `changed`,
`ended`, `refused`, `would_start` and `would_stop`. The last two had already been
withdrawn in behaviour — Shadow shows planning and stops there — and the constants
outlived the decision. A vocabulary a consumer subscribes to must not contain
words nothing says.

### Not changed

The reserve stays price-blind, and no protection quantity enters the violation
term. Run and campaign lifecycles stay decoupled — which is why 7.019 kWh of
realised progress survived the 13:00 withdrawal. The admitted plan still outlives
the carried run, because that is what makes a quarter boundary a lookup rather
than a hand-off. Stage B still recomputes power every quarter. Safety Buy
behaviour, the 20/25 dead-man and its re-arm cadence, `CONFIG_ENTRY_VERSION`, the
storage versions and every shipped default are exactly as `beta.33` left them. No
new setting was added; one new entity was, which needs no migration.

---

## Not yet validated on hardware

Everything in this section is proven in software and has never been watched on a
real inverter.

- **A same-day economic Sell has never executed on hardware.** Charging was
  validated in `beta.26`; every export to date has been a plan, not a meter
  reading. This is the release's primary hardware question.
- **The clamped export floor and the priced fallback have never been exercised
  live.** The over-capacity requirement that motivated them was observed on
  hardware; the fix for it was not.
- **The two-cycle two-day plan is software-only.** Four campaigns across thirty
  hours has been selected by the solver and never executed.
- **The quarter-authority ownership claim has never been written on hardware.**
  The condition that needs it — an open row whose parent run has ended — occurred
  live on 2026-08-29 and produced no claim at all, which is the defect. The fix
  runs for the first time on this release.
- **An arm refused for want of any authority has never been observed**, and as the
  pipeline currently stands cannot be: it is a guard against the two paths
  disagreeing again, and its test says so plainly rather than implying otherwise.
- **A campaign terminal with a frozen target on a one-quarter campaign** is
  software-proven only. The live example is exactly the case that failed.
- Carried forward and still outstanding: a multi-quarter export across a
  `serve_load` gap; a configured minimum state of charge at or above 50 % on a
  real pack; and the 20/25 dead-man alternation watched across four or more
  consecutive sustains with the vendor timer observed advancing each time.

## [1.0.0-beta.33] - 2026-08-29

**The release that connects what beta.32 built.** `beta.32` shipped a complete
campaign layer — the accumulator, the frozen objective, the immutability rule and
the single terminal — and shipped it **unwired**. Every published execution target
carried `campaign_id: null`, so no campaign ever opened and none of that machinery
ever ran. It was found in a live 00:02 diagnostics download, not by a test: the
campaign tests all constructed their own identities by hand and stayed green.

Alongside it, a full audit of all thirty user-configurable settings. Two were
broken in ways only certain configurations could reach, one was reachable only by
hand-editing storage, and one governed nothing at all while claiming to control the
battery. All four are resolved here.

Nothing in the optimiser's economics changed. An installation on the shipped
defaults plans exactly as `beta.32` did.

### Fixed: the campaign lifecycle was published but never connected

`execution_target()` accepted `campaign_id` and `campaign_end` from `beta.32`
onward, and `_execution_targets()` never passed them. The consequence was total
rather than partial: `_note_campaign_progress` returned early on every refresh,
no campaign was ever opened, the realised accumulator never advanced, the objective
was never frozen and no campaign terminal was ever filed.

`beta.33` resolves each run to the campaign that contains it and passes both fields
through. The identity is **derived, never minted** — `sha256(direction|campaign
end)`, truncated — and it is anchored on the campaign's **end** rather than its
start, because the head of the horizon advances every refresh while the end does
not. A restart recomputes the same identity from the same plan, so recovery needs
no stored state.

Everything the machinery was written to do now happens:

- **A multi-segment Sell is one campaign.** The reference shape from the live
  install is `net_export → serve_load → net_export`: a small export, a quarter
  where the house eats everything the pack gives it, then the large export. Three
  targets and three intents, one identity, one lifecycle held open across the gap.
- **The realised accumulator advances across the gap** instead of resetting at each
  segment boundary.
- **The objective is frozen at the first confirmed activation**, so a campaign that
  promised 2.65 kWh and delivered 1.80 because Stage A changed its mind is filed as
  Partial rather than as a retroactively successful 1.80 of 1.80.
- **A replacement plan may not shrink the frozen objective or reset progress.**
- **Exactly one terminal is filed per campaign.**

The test suite that proves this may not construct a campaign identity by hand.
Every identity is read back from the production builder running over a real solved
plan, and seven of the eight campaign tests fail against released `beta.32`.

### Fixed: a minimum state of charge at or above 50 % produced no plan at all

`build_physics_table` calibrated the charge and discharge ratios by probing the
pack at a hardcoded 50 % state of charge. On the example installation that is a
fine probe. With a configured floor at or above 50 % the probe state *is* the
floor, the clamp reduces the discharge reading to zero, and the function returns
`None` — taking the entire optimiser with it, silently, with no diagnostics reason.
Measured: a 49 % floor built a table and a 50 % floor did not.

The probe now sits at the midpoint of floor and ceiling, which is the only point
unclamped for every legal configuration, and its power is scaled to the width of
the window so a narrow one still reads cleanly. The ratios are pure efficiency
constants and therefore magnitude-independent — verified identical at every floor
from 0 % to 99.5 % — so the scaling costs no accuracy. A floor at or above the
ceiling is now a named early return rather than a case reached by accident.

### Removed: "Command duration", because it did not control anything

`control_horizon_minutes` was offered in the Control settings as *Command duration*
/ *Duur van een opdracht*, 20 to 60 minutes. It never reached the Live Dispatch
duration register. Every writer of that register is the internal dead-man, which
alternates 20 and 25 minutes — the vendor automation triggers on the helper
*changing state*, so writing the same duration twice re-arms nothing and the run
would expire silently mid-charge. The setting only ever sized the advisory
helper-family command and a range gate.

A setting that cannot change what the battery does is worse than no setting, so it
was withdrawn rather than relabelled. The dead-man is **not** offered in its place
under any name: its value and its re-arm cadence are safety mechanics, not
preferences, and they remain automatic and unchanged.

For anyone upgrading:

- **A stored value stays where it is.** Nothing rewrites or deletes it, and saving
  the Control page carries it forward untouched.
- **A stored value is inert.** The runtime field was deleted rather than hidden, so
  an old 60 cannot be quietly honoured; an entry storing 60 and an entry that never
  had the key produce identical control intents.
- **`CONFIG_ENTRY_VERSION` does not move.** It stays at 2. The migration is a
  deliberate refusal rather than a converter, so a bump would make every existing
  entry fail to load — and withdrawing a field changes no key any entry depends on.

### Fixed: the duration diagnostics reported a setting instead of a value

Both duration fields in the download published the configured "Command duration",
which never reached the device — so a reader comparing them against the inverter
saw two numbers that could not agree. That misreading is what sent an earlier audit
down a false trail and produced a high-severity finding that did not exist.

They now report what this refresh will actually write and what the device currently
holds, side by side, with the rule stated in the payload: `deadman_duration_minutes`,
`deadman_duration_basis`, `deadman_alternation_minutes`, `deadman_rule`,
`commanded_duration_minutes` and `readback_duration_minutes`. Between runs the
readback rests at the helper's own five-minute minimum; that reading is correct and
is not a stale dead-man.

### Fixed: three published fields that stated something other than the truth

None of these changed what the battery did. All three are what a user reads when
they are trying to find out.

- **`not_executable: null` on a `serve_load` quarter row.** In this contract that
  is a positive claim — *Stage B may arm this row* — and Stage B never could:
  `serve_load` unlocks no action and admission refuses it on intent long before it
  reads a row. Those rows now name `intent_not_executable`. Rows of an intent that
  *does* have an actuator are still judged on the energy they ask for, so
  `below_actuator_resolution` is unaffected.
- **`execution_blocked_reason: "execution_unavailable"`** in the diagnostics payload
  and in every stored evidence snapshot. That is a release-level claim that no
  command reaches the battery, which stopped being true in `beta.24`. Three
  surfaces published this field and two of them hardcoded it, so they could
  disagree about the same instant. There is now one implementation, on the
  coordinator, and it reports the deepest real barrier first: the release, then the
  user's own enable, then the mode, then the action.
- **`execution_available: false`** in the capability block, one line away from it
  and equally untrue.

The package docstring made the same claim and has been corrected. It said "no
command reaches the battery", which was written when that was so and stayed
unchanged through `beta.24` and `beta.27`. What actually holds is stated instead:
three independent gates and a vendor dead-man that expires on its own.

### Added: battery wear cost per kWh, at last reachable

`battery_throughput_cost_eur_per_kwh` has been wired into every solve pass, the
diagnostics and the settings fingerprint since `beta.18`, and had no field — the
only way to set it was to hand-edit `.storage`. Its declared bounds went unenforced
for the same reason. Both are now used.

It is the only one of the three economic terms whose basis is throughput: the
minimum gain per trade is charged once per run, and the grid-charge margin only on
energy a charge actually causes to be bought. Set above zero, a plan has to earn
more than the cycling it asks for, which suppresses long shallow round trips that
clear every other test on volume alone. It is charged linearly, which under-prices
deep cycling and over-prices shallow cycling — real degradation is convex in depth
— so it is a lever, not a wear model. The default stays 0.00, so upgrading changes
nothing until it is set.

### Added: how old each source reading is

The control path refuses a source older than its window, and the diagnostics
download published each source's value without its timestamp — so `INHIBIT_SOC_STALE`
named a family without saying which member had gone quiet. Every source now carries
`last_updated`, `last_changed`, `age_seconds` and `unchanged_for_seconds`.

### Changed: internal

- The "allow sending commands" field now defaults from `DEFAULT_CONTROL_EXECUTION_ENABLED`
  rather than a literal beside it. Both read `False`; the desync would only have
  appeared the day the constant changed.
- A structural test now walks every published execution target and fails if any
  contract field is null outside a short, argued allow-list — including a test that
  fails if an allow-listed field turns out to be populated after all. This is the
  guard that would have caught the campaign wiring before it shipped.
- `_campaign_objective_kwh` counted `serve_load` battery targets into a sale's
  objective. Found only because the wiring now works: a 2.64 kWh objective was
  reported as 5.39.

### Not changed

No economics were redesigned. The objective, the reserve architecture, the
ownership model, the dead-man values and their re-arm cadence, the storage versions
and `CONFIG_ENTRY_VERSION` are all exactly as `beta.32` shipped them.

### Not yet validated on hardware

Everything below is proven in software and has never been watched on a real
inverter. This list is the honest state of the release, not a disclaimer.

- **The campaign lifecycle has never executed on hardware, and could not have.**
  It was inert in `beta.32` — no campaign ever opened — so every accumulator
  advance, every frozen objective, every immutability refusal and every campaign
  terminal runs for the first time on this release.
- **A multi-quarter export across a `serve_load` gap is not hardware-validated.**
  Live `net_export` itself has been performed on the example installation; a sale
  held open as one campaign across a quarter where the house takes everything the
  pack gives it has been tested and not yet observed.
- **A minimum state of charge at or above 50 % is software-tested only.** The
  calibration fix is proven across every floor from 0 % to 99 %, on the model. No
  pack has been run at such a floor.
- **The 20 / 25 dead-man alternation still needs observation across real
  sustains.** The write sequence is pinned in tests and the vendor automation's
  response to it — the reason the alternation exists at all — has not been watched
  across several consecutive re-arms on the inverter.

If you run this release in *Live*, watch the grid meter through the first long
planned export, and check that the campaign files exactly one terminal when it
ends.

## [1.0.0-beta.32] - 2026-08-28

**The calm optimiser.** `beta.31` shipped the right economic architecture. `beta.32`
fixes what sits *around* it — the surfaces that describe the plan, the layer that
groups it, and the one thing standing between a discretionary export and the 20 %
floor. Every root cause was found by reading the code against a live diagnostic, and
four of the design's own formulas were wrong and were corrected by working the
numbers.

The objective is unchanged in every case where measured evidence is absent. An
installation with no rolling forecast window plans exactly as `beta.31` did.

### Fixed: a discretionary export could sell the household into a compelled purchase

The only protection between a sale and the hard floor was the **uncertainty margin**,
and on this installation that is a constant 0.42 kWh on a reachability curve that is
a flat line at `floor + margin` on every refresh. Its statistical half was
`mae × √n` with `n ≡ 0`, because `grid_credit_allowed` is `position < actionable` and
actionable is at least 1 whenever prices exist — so the term was structurally inert.

Measured: a quiet forecast exported 3.950 kWh at 0.29 €/kWh and took the pack to
**22.0 %**; reality arrived at 3.4× the forecast load and the next refresh was
compelled to buy **0.833 kWh** at whatever the market asked.

`beta.32` prices the export instead of raising the floor. An export delta that
crosses the meter beyond what the site would have spilled anyway is refused when its
price does not beat the **demand-weighted mean import price** across the window to
the refill the plan itself expects to use — and only when the pack would land below
what it needs to reach that refill. On the invariant scenario the compelled purchase
goes **0.833 → 0.000 kWh** while the minimum state of charge stays at **25.6 %**: the
pack is still spent on the house, which is the half a raised floor would have broken
(it stranded the pack at 35.4 % and cost €0.547, against €0.031 for the price).

The window is **the plan's own charge campaign**, not the first tolerable price. Every
price-only rule fails the same counter-example: with `[0.30 now, 0.24 tonight,
0.35 × n, 0.12 tomorrow]` a relative test picks tonight's mediocre 0.24, and the
household would be far better off surviving to 0.12. The circularity is cut by two
fixed passes, and the difference between them is published as
`export_gate_cost_eur` — so a protection that ever costs real money says so.

### Fixed: an export run could report success before delivering anything

**The highest-severity defect in the set.** `demand_for` compared the **battery**
remainder against `TARGET_TOLERANCE_KWH` for every intent. An export run whose
battery ceiling was at or below 0.25 kWh therefore satisfied
`remaining <= tolerance` on its *first* evaluation — before a single kilowatt-hour
crossed the meter — and reported `target_reached`, stopped and reset. Reachable on any
mid-quarter refresh while owned: a reload, a restart, a user action. The observed
run's ceiling was exactly 0.25.

The objective is at the meter; the controller's progress is battery-side, so it
cannot judge completion for an export at all. The battery figure is a **ceiling**, and
a ceiling is never a completion test.

### Fixed: three lines per label slice, for one decision

`runs_from` splits on the action *label*, and the label flips between `discharge` and
`export` whenever house load crosses the smallest representable discharge. Measured on
a realistic today+tomorrow horizon: the objective flagged **three** run-state
transitions and charged three switching fees, while the published plan carried
**fifteen** runs — with `charged_switching_fee` false on every artefact split, because
the objective never saw them.

`beta.32` adds the **campaign**: a maximal contiguous stretch of one objective run
state, which reproduces exactly the transitions the fee was charged against. Fifteen
label slices become three campaigns, and `len(campaigns) == direction_changes` by
construction — the proof that this layer changed no decision. The label slices are
still published; what changed is what gets *announced*.

Inside a campaign, three further layers are now named rather than conflated:
`segments` (contiguous same-intent, which is what the controller can be handed),
the per-quarter frozen objective, and the campaign's own meter objective. On the live
discharge campaign that means 8.750 kWh of battery, 2.648 kWh sold at the meter and
**6.102 kWh AC fed to the house** — the largest quantity in the campaign, and
previously invisible.

### Fixed: a finished export terminated in silence

Since `beta.29` the hardware is armed from the admitted quarter and stopped from the
60-second tick. **`Decision` stopped being the executor two releases ago, and the
Activity surface was still wired to it** — so the ending happened on a tick that wipes
the carriers and publishes no coordinator data, the next refresh had no intent, and
the view returned nothing. The measured 17:30–17:45 export therefore ended with no
line at all, its `Planned` announcement left standing as though still true.

The campaign outcome is now computed **where the energy was measured**, latched before
anything can be wiped, and rendered by a surface that decides nothing. Consequences:

- `Finished — Partial` exists. `beta.31` had only Success and Cancelled, so a campaign
  that delivered most of what it promised was filed as a cancellation.
- `Failed Plan ID:` replaces `Finished … — Error`, which was self-contradictory in
  four words. The event **kind** is unchanged, so nothing a consumer subscribes to
  moved.
- The observed 0.096 / 0.11 kWh export is a **Success**. The shortfall was 0.56 of one
  actuator step; no command could have closed it, and the completion tolerance has
  left the presentation layer entirely.
- Success outranks Cancelled deliberately: *the money made outranks the reason the
  plan then changed*. Failed outranks Success, as the honesty guard.
- The target is **frozen at the first confirmed activation** and may never shrink. A
  vanishing later segment yields `Partial` against what was promised, not a
  retroactively satisfied smaller number.
- Four reasons the controller has always produced — safety, marker lost, progress
  unknown after a restart, and a failed command — reached the surface as
  "Canceled — Plan Replaced", which was false in each case. All four are now named,
  and `execution_error` is read for the first time since it was written.
- Two reasons the surface named and nothing could produce (`reserve_limit`,
  `no_charge_ceiling`) are deleted. A new test forbids the next one.

### Fixed: `export` claimed to have no actuator

`CONTROL_EXECUTABLE_ACTIONS_BY_INTENT` has authorised an admitted `net_export` since
`beta.27`, `CONTROL_LIVE_DISPATCH_INTENTS` contains it, and the hardware has performed
one — while `IMPLEMENTED_ACTIONS` said no actuator existed. Not a label: it bounded the
**capability solve**, so every export day reported euros the plant supposedly could not
capture, and it put an `Advisory` marker on Live export lines a command was about to be
sent for.

`export` is now in the set. Export remains gated by your `allow_battery_export`
setting at every decision — an actuator existing and a user permitting its use are
different questions.

### Fixed: an idle interval was charged full import price

`docs/ARCHITECTURE.md` has asserted since Phase 2 that baseline self-consumption is
real in the default configuration, and nothing checked: the only measurement in the
codebase detects the **charge** direction. `beta.32` adds the missing detection,
mirroring the surplus-absorption detector's shape exactly — wrapped, never raises, and
**unknown means not modelled**, because the optimistic error would be a plan that
believes the house is fed for free.

It matters beyond reporting. `unavoidable_import` feeds `grid_charge_kwh`, which is the
basis for the grid-charge margin, so an overstated unavoidable import *understates* the
margin and biases the plan toward charging too readily. And an idle interval whose real
import is near zero was being priced as a full purchase, which biased the objective
toward paying a switching fee to start a discharge that idling already achieves.

With ambient self-consumption unmodelled, every published euro figure is byte-identical
to `beta.31`. The state *transition* is deliberately not corrected, and the reason is
recorded: 0.105 kWh DC of ambient discharge against a 0.264 kWh lattice bucket is not
representable.

### Fixed: four formulas in the design, corrected by arithmetic

Each of these was wrong in a reviewed draft and was caught by working the numbers.

- **The exportable surplus double-counted the hard floor.** `reserve.py` computes
  `required = floor + deficit`, and production calls it twice — a probe at the bare
  floor to size the margin, then the real projection at `floor + margin` — so
  `reachability_now` already contains both. On the live figures the surplus is
  `14.77 − 5.13 = 9.64` kWh DC, not 5.32.
- **The hold-versus-export comparison had one conversion too many.** One DC kWh held
  to serve the house avoids `p_import × η_d`; the same kWh exported earns
  `p_export × η_d`. Same energy, same single conversion — **it cancels**, and the
  comparison is prices directly. Dividing by the round trip made the gate ~11 % too
  strict, enough to refuse genuinely good trades.
- **The anti-churn buffer's decay was inverted**, so it was largest when the refill
  was *closest*. There is no decay constant now: the distance lives in the quantity.
- **The export-gate audit was measured on the wrong objective.** `cost_eur` is the
  metered cash flow alone; the recursion also charges the switching fee, the
  grid-charge margin and the throughput cost. On the live horizon `cost_eur` fell
  €0.022 while the fee rose €0.20, so the audit published **−0.022** for a protection
  that had cost €0.178. `EconomicPlan.objective_eur` now names the scalar the
  recursion minimises, and comparisons use it.

### Added: the forecast quality that was measured and read by nobody

Every input is an existing computed quantity. No price forecasting, no new user
setting, no learning redesign.

- **`error_persistence`** — new in `metrics.py`, and it answers a question no
  assumption could settle. An allowance for cumulative error over `n` intervals grows
  as `mae × √n` if the errors are independent and as `mae × n` if they are perfectly
  persistent; neither is defensible, and `beta.31`'s implicit `√n` is why its
  statistical term was inert. The window's own rows hold the answer:
  `|predicted − actual| / Σ|error|`, per day, averaged. **Measured, with no free
  statistical constant.**
- **The signed bias, one-sided.** `bias_kwh` is positive when the model
  over-predicts, so only a measured *under*-prediction widens the allowance: only that
  direction can strand the pack.
- **Today's adaptation, protection only and capped at 1.5.** Today's measured
  consumption is the best evidence about today's remaining consumption, so it is used
  — for protection, never for the cost objective, and never for tomorrow. A structural
  test asserts the adapted estimate reaches no priced quantity.
- **Sparse history yields *more* protection, never zero.** A missing persistence ratio
  means `rho = 1`, the conservative end. An earlier draft would have removed all
  protection at 11 learned days, which is exactly when it is most needed.

### Added: the anti-churn extension, and why it is not a reserve

A compelled Safety Buy that buys the bare minimum is compelled again on the next
refresh. So while a bridge exists, the enforced requirement at the **head interval
only** is raised by one lattice bucket plus the smaller of the expected load and the
measured error over the window to the refill.

Four properties make it structurally incapable of becoming a second autonomy reserve:
it is gated on a condition its own action destroys, so it cannot survive two
consecutive refreshes after being satisfied; it touches interval 0 and nothing else;
it never raises the physical curve, so the compulsory/discretionary split stays
measured against pure physics; and **it cannot initiate a purchase** — no bridge, no
bump.

Purchase attribution is therefore three-way, not two: the physical requirement, the
triggered extension, and ordinary discretionary energy. Each publishes **two**
booleans, because initiating a purchase and enlarging an already-triggered one are
different powers, and only physical reachability carries the first.

### Unchanged, deliberately

- **The 20 % physical floor** remains the only hard inventory bound.
- **`reserve.py` is still price-blind.** A draft proposed narrowing its grid credit to
  economically attractive intervals via a boolean mask; it was **withdrawn**, because
  even as a boolean a price-derived mask makes the lexicographic physical reserve
  depend on economics. The physical curve therefore stays flat at `floor + margin` on
  this installation, and that is correct physics — with a 5 kW connection the grid
  genuinely can refill the pack next quarter. The defect was never the flatness; it
  was using that flat line as the only protection for a discretionary export.
- **Self-consumption is never gated**, so the pack can always reach its floor feeding
  the house. The export permission refuses a caused-export delta and nothing else.
- **With `allow_battery_export` off, nothing broadens permitted export** — and the
  battery is nonetheless usable again at low load. A draft proposed permitting a
  bounded spill so that a house load below one discharge bucket could still be served
  from the pack; implementation measured the production lattice and found the assumed
  bound wrong by an order of magnitude. The smallest non-zero discharge is
  **0.250 kWh AC**, not the 0.025 kWh actuator step, so serving a 0.19 kWh load would
  spill 0.060 kWh every quarter — approaching several kWh a day of metered export
  against an explicit instruction. That proposal was withdrawn.

  The fault it was trying to fix was real, and severe: with export disabled, every
  representable discharge overshot a sub-bucket load, tripped `caused_export` and was
  refused, so **the pack sat idle while the house imported**. Measured at
  0.19 kWh/quarter in a dear 0.35 window: 0.000 kWh discharged, 4.560 kWh imported,
  **€2.143** for a day the battery could have covered outright.

  It is fixed by the idle-counterfactual correction instead, and no export is
  involved. When the inverter is known to serve residual load from the battery
  unbidden, an idle interval is *modelled as* doing so — continuously, outside the
  bucket grid, clamped at the floor and at discharge power — so the plan stops
  believing it must choose between a 0.250 kWh dispatch and a full-price import.
  Measured after the fix, at 0.05 / 0.10 / 0.19 / 0.22 / 0.24 kWh per quarter: the
  house is served in full with **zero export and zero import**, and the cost is zero.
  Nothing about the no-export instruction was weakened — the spill is not permitted;
  it is no longer necessary.
- **Stage-B safety is untouched.** The fail-closed gates, the ownership protection, the
  dead-man failsafe, the foreign-dispatch protection and the non-executable
  `serve_load` intent are all unchanged.
- **No published `quarter_expired`-family value strings change.** Five strings are
  shared across four vocabularies; renaming them would break a user automation for
  tidiness. Disambiguation is *added* — every published ending carries
  `reason_vocabulary` — and a new test allows exactly those five collisions and fails
  the build on a sixth.

### Changed: figures and text a reader may notice

- `shortfall_percent` can now be **null**. It published `140 %` against a 0.01 kWh
  objective — arithmetically correct and useless, since a percentage of a figure
  smaller than one actuator step is noise. A signed
  `objective_tracking_error_kwh` is published instead, which is the figure that can
  distinguish meter-side tracking lag from noise.
- `economic_value_forgone_eur` drops to ~0 on export days, because the plant can now
  do what the plan wants.
- `capability_gap_reason` no longer returns `no_primitive` for an export; curtailment
  is the only action left without an actuator.
- `execution_blocked_reason` can now say `none`. It returned a blocking reason
  unconditionally, including on a Live charge this release does send.
- Activity message text changes: `Partial`, `Failed Plan ID:`, and no `Advisory`
  marker on a Live sale. A filter on the literal `"Error"` stops matching.
- Execution plan ids change, because identity is now anchored on the campaign. Run
  ownership is unaffected — it keys on the minted `run_id` — and `execution_revision`
  restarts at 1 once. A pre-`beta.32` in-flight claim that cannot be matched **fails
  closed**.
- `campaign_id` is optional with a `None` default everywhere it appears; absent means
  fall back to run-level behaviour, never an error.
- No entity id, unique id or state value changes. `STORAGE_MINOR_VERSION` unchanged.

### Verification

4020 tests pass, 1 skipped. `ruff check`, `ruff format --check` and
`git diff --check` clean. New suites: the export permission and its measured evidence,
the campaign lifecycle, multi-quarter export execution (the release's real new risk
surface, which nothing covered before), the published diagnostics and their
arithmetic, the four-quantity architectural gate, and the vocabulary guard.

Live `net_export` has been executed on this hardware, and the multi-quarter export
campaign this release creates has **not** — it is new behaviour, tested but not yet
observed on the inverter across a boundary. `objective_tracking_error_kwh` is
published so a week of real export quarters can settle whether the observed 13 %
shortfall was meter-side lag or noise.

## [1.0.0-beta.31] - 2026-08-28

**The economic correctness release.** `beta.30` fixed the controller's hands;
`beta.31` fixes what it is told to do. The planner had been spending real money to
maintain a reserve that was conceptually wrong for an economic battery, and its own
code measured the bill.

Stage B is unchanged. `execution.py`, `safety.py`, `dispatch.py`, `control.py`,
`quarter.py`, `alphaess_device.py` and `alphaess_adapter.py` are **not touched at
all** since `v1.0.0-beta.30`.

### Fixed: the reserve assumed the grid would never be used again

The dynamic reserve was a **price-blind, no-grid-ever-again autonomy requirement over
a 36-hour horizon**, imposed as a hard lexicographic floor inside a 12-hour priced
window. `build_reserve(limits, floor_energy_kwh, demands)` took three arguments: no
price, no charge term. Future *sun* was credited 7.3 kWh of replenishment; the future
*grid* was not representable at all — and the grid is the more reliable and more
controllable of the two.

Measured on the live installation at 12:00 on 2026-08-28: `required_reserve_kwh` 7.31
(**73.1 % SoC**) against a 2.0 kWh floor, `margin_to_reserve_kwh` 0.17 out of 8.0
kWh usable — **97.9 % of the discretionary pack immobilised**. The curve peaked at
8.2 kWh at 16:45, above the 7.48 kWh actually stored, so a violation was
unavoidable; violations outrank cost lexicographically, so the solver had to buy at
any price. It bought 1.94 kWh at 0.244–0.258 €/kWh and exported the surplus at
0.158–0.212 €/kWh in the same twelve hours. The relaxed re-solve the code already
runs every refresh measured the cost of that constraint at **€1.3185** for one
afternoon.

The constraint also **self-disabled exactly when the risk was real**: the
whole-horizon bridge runs 33–61 kWh in winter against a 22 kWh pack, so every winter
horizon violates, the first lexicographic term ties, and economics resumes. Its grip
was tightest in the summer shoulder where the danger was lowest.

### Added: reachability hard, edge priced

One extra term in the existing recursion, and one in the objective. No second physics
— every conversion still goes through `apply_request`.

```
R_reach[n] = F
R_reach[i] = max(F, R_reach[i+1] + discharge(i) - pv_credit(i) - grid_credit(i))
```

`grid_credit(i)` is what a full-power grid charge could add in interval `i`, through
the same clamp `_credit()` already uses for production — so headroom-limited,
power-limited and efficiency-correct. It is **zero for every interval beyond the
priced horizon**, and that single clause is the whole design: inside the window the
optimiser can see, price and choose a refill; beyond it, it cannot, and assuming one
would be assuming away the one thing it does not know.

This stays a hard lexicographic constraint, and now deserves to be, because it
encodes only physics. The 20 % floor is its unconditional terminal condition.

The unpriced tail becomes a **value** rather than a bound: `- v_edge x E(N)` in the
cost term, where `v_edge = clamp(eta_discharge x Q25(known import), 0,
eta_discharge x max known import)`. A kWh still in the pack when prices run out is
worth what the cheapest refill actually visible would cost. Bounded by construction,
so it can never produce "pay anything"; self-consistent, so the solver is indifferent
between holding a kWh to the edge and buying one at that price — which removes the
hoarding incentive and the dumping incentive with one parameter. The credited edge
energy is capped by the room forecast production still needs.

A bounded uncertainty margin is the **only** place forecast error enters:
`u = min(U_MAX, max(u_blind, u_statistical))`, with `u_blind` four quarters of demand
at zero credit — a structural control-failure buffer — and `u_statistical` the
forecast MAE scaled by the square root of the intervals to the next refill. `U_MAX`
is 5 % of usable capacity, so 27 % WAPE can never become "keep the pack full".

### Added: every discretionary purchase passes the economic gates

Reserve-protection charging used to bypass `minimum_trade_gain_eur` entirely — the
lexicographic term laundered a purchase past the economic gate. Reachability is now
the only exemption, and a reachability purchase is unavoidable by construction.

Three disjoint bases, none overlapping: `minimum_trade_gain_eur` per run,
`grid_charge_margin_eur_per_kwh` per grid-caused charge kWh, and a new
`battery_throughput_cost_eur_per_kwh` on `charge_ac + discharge_ac`. The last one
exists because `beta.31` makes micro-cycling cheap for the first time, and adding
freedom without the cost of using it is how a newly-freed optimiser finds a way to
lose money the constrained one never could.

`grid_charge_margin_eur_per_kwh` was accepted by `solve` and read into the runtime
config, and the executor call between them was the gap. It is now plumbed through and
**published** — in the planning diagnostics, the decision record and the settings
fingerprint — so the number a user reads is the number their money was spent under.
The resolution order is unchanged: `entry.options`, then `entry.data`, then the
default. **No migration touches an explicitly configured value.**

### Added: economic attribution, so a purchase can answer for itself

Every grid charge now answers *why now*, *why this much* and *why not wait*, with a
named classification: `reachability_bridge`, `uncertainty_margin`,
`economic_arbitrage`, `strategic_future_self_use`, `mixed` or `unknown`.

Two corrections came out of writing the tests, and both were real defects.

The compulsory share is what the **reserve-relaxed counterfactual declines to buy**,
not the deficit at the horizon head. The requirement is a *curve* and it usually peaks
ahead of the head: on a winter shape the head asked 9.59 kWh while the curve peaked at
10.855 four quarters later, so a pack at 10.80 had a head bridge of **zero** and
0.56 kWh it could not decline. Reporting that as discretionary would have been the
mirror of the fault this release exists to fix.

And `economic_arbitrage` no longer requires the charging window to pay for itself. It
asked whether the run's own marginal cost was negative, which for a purchase measured
against its own idle counterfactual is essentially never true — so the label was close
to unreachable and the strategic bucket absorbed everything. It is now a *concrete*
future interval inside the priced horizon whose import price beats the purchase after
the outbound conversion, published together with the price it was measured against.
Buying at 0.10 to displace a 0.38 import tonight is arbitrage.

### Added: winter chained replenishment, proven

A pack at 45 % facing two 16-quarter stretches at 0.75 €/kWh that draw 0.70 kWh a
quarter against a 2 kW charge path delivering 0.5. Solved on the production lattice:
**zero violation**, minimum SoC 24.2 %, end 32.9 %, and a chain rather than a state
machine — 2.00 kWh at 0.28, 4.00 kWh at 0.04, 2.00 kWh at 0.09, **nothing** bought
during either expensive stretch, and 9.45 kWh of import avoided.

The first window buys exactly what its four quarters can physically deliver. The
cheap main window lies on the far side of 11.20 kWh of demand that 5.400 kWh of usable
inventory cannot cover, so each of those 2.00 kWh displaces a kWh that would cost
0.75 — €0.94 saved. All three runs are entirely discretionary; nothing bypassed the
gate.

### Added: economic auditability

No economic claim about this system was auditable before. `MAX_COMPLETED_QUARTERS_REPORTED`
held three hours, there was no historical price series, and the pack energy at decision
time was recorded nowhere — so the night campaigns could not be costed even in
principle.

A bounded, append-only **decision record** now persists what each refresh solved:
start energy, the demand and price series, the floor, the limits and the settings
fingerprint. A replay harness runs the **production** solver over it and compares four
architectures — the old autonomy floor, the new reachability plan, floor-relaxed, and a
cheapest-feasible no-export baseline. The quarter ring holds a full day.

In Shadow only, a fourth solve publishes `beta.30`'s plan beside `beta.31`'s on
identical inputs, so the change of architecture can be *watched* rather than trusted.
It is off in Live, off by default, flagged temporary, and no decision reads it.

### Changed: Activity is a plan lifecycle, not a refresh log

An export of the real Activity history held 79 messages, roughly **47 of them churn**
about plans that had not changed. One charge campaign ending at 16:15 announced itself
planned and then *"has finished the planned window"* **six times** while its start slid
08:45 → 12:15 and its energy shrank 13.33 → 11.11 kWh. Both halves of each pair were
false: nothing new had been planned, and nothing had finished — the announcement had
been superseded.

Identity was `(direction, start_utc)`, and the horizon head is
`elapsed_intervals + 1`, so a running campaign's start advances every refresh. Its end
does not. The lifecycle is now anchored on `(category, end_utc)` with a one-interval
tolerance, and a **plan id** is a six-character digest of that identity — stable across
a reload, and reproducible from a diagnostic.

One plan, at most three lines. `Planned` once, `Started` at most once, then exactly one
terminal — `Success`, `Canceled` or `Error`. Structural rather than filtered: the
record carries what has been said and a terminated id is closed, so there is no path
from a refresh to a second line.

```
Plan ID: 9175fa — Safety Buy Planned — 15:15-16:15 — 2.22 kWh
Plan ID: 9175fa — Buy Started — Tracking 2.22 kWh
Finished Plan ID: 9175fa — Success — Target Reached — 2.22 / 2.22 kWh
Canceled Plan ID: 9175fa — Plan Replaced — 1.40 / 2.22 kWh
Finished Plan ID: 9175fa — Error — Command Failed
```

Activity **cannot** print a figure it should not, because `RunContent` carries only a
category, an energy, a window and an instant. No power, no price, no expected value, no
charge-source prose, no reserve arithmetic — all of it stays in diagnostics, where it
was verified rather than assumed to remain. The repeated *"Advisory only: no command is
sent for this action."* becomes one word, `— Shadow` or `— Advisory`; a disclaimer a
reader learns to skip is worse than a short one they read. Shadow now emits no start,
success or error **at all**, which is a stronger guarantee than any wording.

Two defects were found while building it. A start with no lifecycle to attach to was
adopting one before the plan had had its turn to announce, so one physical dispatch
produced two `Started` lines under two plan ids. And a cancelled campaign took its
denominator from Stage B's *current* target, which the replacing refresh has already
revised — putting two plans in one fraction.

The event name is now **`Alpha EMS`**. It was `Economic plan`, which was accurate when
the surface carried nothing but Stage-A advice and stopped being accurate the moment it
reported real dispatches.

### Changed: professional Control State labels, with no breaking rename

Every existing state value is unchanged and still means what it meant, so an automation
matching `executed` still matches `executed`. Home Assistant renders an `ENUM` sensor's
state through the translation layer, exactly as `select.control_mode` has since
Phase 4:

| internal | English | Dutch |
|---|---|---|
| `off` | Off | Uit |
| `inhibited` | Inhibited | Geblokkeerd |
| `eligible` | Planned | Gepland |
| `idle` | Idle | Rust |
| `executed` | Executing | Actief |
| `error` | Error | Fout |

`error` is **added**, and additive is not breaking. A failed write previously published
whatever eligibility had computed *before* the write was attempted, so a reader could
not tell a refresh that sent nothing from one whose command failed. It is set inside
`_mark_execution_error` so a future error path cannot forget it; the execution
*barrier* is explicitly not a failure.

`Starting`, `Updating`, `Completed` and `Canceled` were **declined**. There is no
refresh between deciding to write and the write landing; a setpoint correction happens
on the sixty-second tick, so `Updating` would flip the entity every minute of a
campaign; and plan terminals belong to the Activity lifecycle, where a plan id ties
them to what they terminated. `battery_recommendation` and `economic_action` were
labelled too, because they appear in the same history view.

### Not changed

Verified by AST against `v1.0.0-beta.30`: `decide`, `carry_forward`, `carry_plan`,
`ownership_of`, `withdrawal_basis`, `rolling_power_kw`, `demand_for`,
`quarter_intent_for`, `evaluate`, `absorbing_capacity_kw`, `safe_discharge_power_kw`,
`direction_permitted`, `authorize_start`, `authorize_export`, `authorize_reset`,
`permitted_sign`, `tick_energy_cap_kw`, `write_refusal` and
`steps_outside_capability` — nineteen primitives, all byte-identical. Seven Stage-B
modules are untouched entirely.

`CONTROL_EXECUTABLE_ACTIONS` is still `{charge}` for the unconditional set;
`serve_load` remains unexecutable; the Force Charging and Force Discharging helper
families are written for neither Live intent; `TARGET_TOLERANCE_KWH` is still `0.25`;
the dead-man remains a failsafe, foreign Dispatch is still never touched, and the 20 %
physical floor is unconditional.

The whole-horizon autonomy figure is **kept and renamed** `autonomy_requirement_kwh`,
published with `credits: ["pv"]` and consumed by nothing. A pinned test asserts it
reaches no solver input.

**Physical PV curtailment is still not executed.** Its fail-safe direction is *restore
generation* — the inverse of every other actuator here — and it needs its own reviewed
actuator design.

### Beta status

**`net_export` has still never executed on real hardware.** Live grid charging was
validated on the live installation in `beta.26` and repaired structurally in
`beta.30`; exporting has been proven only in tests. If an economically valid export
plan occurs on this release it will execute, under all of `beta.30`'s fail-closed
safety — watch your grid meter during the first planned export quarter.

`beta.31` materially changes Stage-A economic planning and will now be evaluated in
**supervised Live operation** on the real installation. Phase 8 is not
hardware-complete.

### Upgrading

Nothing to migrate. `STORAGE_MINOR_VERSION` is unchanged and the decision record loads
additively — an installation upgrading from `beta.30` simply starts recording. Your
configured `minimum_trade_gain_eur`, `grid_charge_margin_eur_per_kwh`, minimum SoC,
battery power limits and control mode are all preserved exactly as saved.

## [1.0.0-beta.30] - 2026-08-28

**The structural execution fix.** A full-night hardware run of `beta.29` produced
enough evidence to stop patching one defect per release and repair the architecture
instead. Four defects, three of them structural, and one systemic lesson about how
they stayed hidden.

Anyone on any earlier release should upgrade. Before `beta.30` the controller could
*start* a Live charge and then neither correct it, stop it, nor clean up after it.

### Fixed: ownership could never be proven on the real inverter

Every provenance path since `beta.24` required the vendor's dispatch-start register.
`_dispatch_start_instant` invents a calendar for it — the register is a bare number,
and the code assumed "seconds since local midnight" — and the settle path then
subtracts a real wall-clock `written_at` from that synthetic instant. If the register
is in UTC-midnight seconds, that is out by two hours against a 180-second window; if
it is a Unix epoch, by decades. And because the `exact` path needs a stamp only the
settle path can write, one unvalidated assumption disabled **both** factors
permanently.

Measured on the installation: sixteen consecutive ticks reporting
`ownership_not_owned`, `last_successful_write` still sitting at the arm thirty
minutes later, the EMS classifying **its own dispatch** as untouchable at the next
boundary, and the hardware dead-man stopping the run.

Ownership now rests on three factors Alpha EMS controls: **the marker**, **a claim
written before the writes**, and **a readback of the helpers it wrote itself** — mode
and the sign the intent permits. The register is corroborating-only: it may upgrade
provenance to `exact` or `settling`, and it can no longer withhold ownership. That is
what makes this release safe to run before the register is measured, and it is
asserted directly: no reading of it — zero, an epoch, a two-hour offset, a moving
counter — can take ownership away.

**Three candidate factors were tried and rejected during implementation**, each for
the same reason: a factor may not judge a value we deliberately vary.

- the **dead-man duration** alternates 20/25 minutes so the vendor automation fires
  at all, so it is judged against the permitted set rather than against the claim;
- the **quarter** — a dispatch session spans every row of its plan, and binding the
  claim to the row broke ownership at the first boundary (claim `08:15`, row `08:30`,
  same dispatch);
- the **commanded power** — the sixty-second controller rewrites it by design (claim
  4.3 kW, live −5.5 kW one minute later), so it is reported and never judged.

### Fixed: every second quarter of a multi-quarter run was skipped

One slot cannot hold both "the quarter that is open" and "the quarter admitted next".
While a quarter was open the slot was occupied, so nothing was admitted for the
boundary after it — and when the slot freed, the selection rule looked strictly
forward and picked the quarter *after* the one that had just opened. Visible in the
hardware ring: the executing quarter jumped from `22:15Z` to `22:45Z` and the quarter
between them never ran.

`AdmittedPlan` freezes the **whole schedule** at admission and the executing row is
**derived** from it, so a boundary is a lookup rather than a hand-off. There is no
slot to occupy and no race to lose. Immutability is stronger than before: the entire
schedule is frozen, so no later publication can alter any row, and withdrawal is
still never inferred from a horizon that structurally cannot describe an open row.

A row that stops being current has *ended*: it is closed and its shortfall recorded,
and the dispatch stops only when nothing follows it.

### Fixed: an ended run's progress reached a fresh publication

The hardware reported `remaining_battery_kwh: 0` and `target_reached` against a
1.11 kWh target while the battery was physically charging at 5.7 kW — the previous
run's 2.531 kWh being compared against a publication it never executed. Quarter
progress now keys on `(claim_id, quarter_start)`, so neither a new arm nor a new row
can inherit the other's measurements.

### Fixed: planned rows below the actuator's resolution

The Dispatch power helper quantises to 0.1 kW, so the smallest energy a quarter can
deliver is **0.025 kWh**. `beta.29` published export rows of 0.01 and 0.02 kWh, which
the actuator can only answer with 0.025 — a 150 % overshoot — or with nothing. Stage A
now marks such a row non-executable with a named reason; it stays fully visible in the
economics, and Stage B refuses it as its own backstop.

### New: the dispatch-start register probe (P0), read-only

Because the register's meaning has never been established, `beta.30` measures it. On
the cadences that already read the device — no new timer, no extra I/O — it records
the raw state and its attributes, the entity's `last_changed` (which is the readback
lag, measured rather than assumed), six candidate interpretations and each one's
delta to the claim's `written_at`, the change since the previous sample, and a phase
derived from observable transitions.

**It chooses nothing.** Candidates are published side by side; the interpretation is a
hardware measurement, not a code assumption. No decision path reads the ring.

### Why the tests did not catch any of this

`LiveSurface` set the register to *"the same reconstruction the ownership layer
performs, from the same instant"*. **A double defined as the inverse of the function
under test cannot fail** — roughly two hundred ownership assertions passed while Live
execution was impossible in the field. `beta.30` adds an anti-tautology guard that
fails if this test module ever derives a fixture value from the production code it
then checks.

### Not changed

Verified byte-for-byte against `v1.0.0-beta.29`: `evaluate`, `absorbing_capacity_kw`,
`safe_discharge_power_kw`, `limit_command`, `action_refusal`, `dispatch_refusal`,
`demand_for`, `carry_forward`, `control_intent_for` and `ownership_of`. The run-level
`TARGET_TOLERANCE_KWH` is still `0.25`.

Stage A's economics are untouched: the optimiser still decides when to charge, when to
export, the quarter targets, the reserve, headroom, prices, forecasts and switching
cost. Stage B still only executes an already-authorised quarter. `serve_load` remains
blocked, the reserve-guard discharge still cannot export, and the Force Charging and
Force Discharging helper families are written for neither Live intent.

**Physical PV curtailment is still not executed.** Stage A continues to model it for
negative export prices; there is no actuator, and adding one needs a fail-safe that
*restores* generation — the opposite of every other actuator here.

### Upgrading

A claim written before `beta.30` records no plan and no claim id, so it cannot be
checked against what is running. Such a claim **fails closed**: the dispatch is left
to the device dead-man rather than adopted under rules this release no longer applies.
`STORAGE_MINOR_VERSION` is unchanged; there is nothing to migrate.

## [1.0.0-beta.29] - 2026-08-27

**The open quarter becomes the execution authority, for both intents.** `beta.28`
got further on real hardware and stopped again: at the **19:45–20:00 export
quarter** the controller computed the correct physics, built the correct Mode 2
START sequence, and the device stayed inactive.

Tracing that one symptom found **five** defects. Four share a root — `beta.27`
declared `CarriedQuarter` the execution envelope and left several gates still asking
run-era questions. Stage A's economics are untouched, and so is every safety
function.

Anyone on `beta.27` or `beta.28` should upgrade.

### Fixed: an export could never start

`authorize_export` required provable ownership unconditionally. Before the first
write there is no dispatch to own and no causal record to match, so the export path
refused **every** START, deterministically, forever — computing the right power,
building the right sequence, and reporting `ownership_not_provable`.

The rule is now the one `evaluate` has used since Phase 4: **inactive, or owned.**

* **starting**, nothing running — ownership and causation are not required, because
  neither exists yet. What protects the site is the foreign-dispatch check, which is
  reachable only when something *is* active;
* **continuing**, a dispatch running — ownership and causation are hard requirements
  again, unchanged and unrelaxed.

The relaxation is confined to `dispatch_active is False`. A running export is gated
exactly as strictly as before.

### Fixed: an open charge quarter whose run had ended produced no command

`beta.27` made the quarter the execution envelope and then asked it only for
`net_export`. A charge still went through the run-level path, which needs a carried
run with an actionable window — so an open **charge** quarter whose parent run had
ended commanded nothing at all. That is the `beta.26` skipped-quarter fault, still
live in every release since, and masked only because charge runs usually span
several quarters and get affirmed by the next publication.

`export_intent_for` is generalised into `quarter_intent_for`, keyed on the quarter's
frozen intent: `net_export` discharges, `grid_charge` charges, everything else
returns nothing. `control_intent_for` keeps its charge-only guarantee untouched and
remains the path for a publication with no quarter schedule.

**A parent run ending, rolling or being absent no longer prevents an already-open
quarter from executing** — for either intent. The exposure stays bounded exactly as
before: one quarter, fifteen minutes, and the energy admitted before it opened.

### Fixed: an export could not start on the first refresh after any stop

Found while implementing the above, and release-blocking on its own. The
control-grade coherence verdict is produced only by the sixty-second tick and set to
`None` by every stop — and the tick cannot run before a START, because it requires
an active dispatch. So an export was refused `sensor_incoherence` on the first
refresh after any stop, **including the previous quarter's own expiry**, with the
next opportunity a full quarter away.

Absence of a verdict is not evidence of incoherence. With no verdict yet, the
question asked is the one `control_coherence` seeds itself from: are the sources
readable at all. A verdict that exists and says unusable still refuses.

Deliberately **not** fixed by advancing the coherence state on the refresh cadence
too: its grace is counted in *ticks*, so a second cadence feeding it would have
shortened a documented 180-second safety bound to something nobody chose.

### Fixed: `refresh_decision` reported the wrong question

It was recorded at the write boundary, *before* authorization ran, so it could not
see the decision even in principle and fell back to Stage B's run-level
`stop_reason`. On the hardware that published `target_reached` for a refresh which
had planned a correct START and been refused — while the quarter diagnostics beside
it correctly showed the target *not* reached. The one fact a reader needed was
absent and a fact about a different question was in its place.

It is now recorded after authorization, in precedence order: the write-boundary
refusal, then the authorization refusal including which condition, then
`stop_reason` **only while actually stopping**, then whether a command was planned.
`wrote` now means permitted rather than merely planned.

### Not changed, and asserted so

The run-level `TARGET_TOLERANCE_KWH` is still `0.25`. It *was* implicated: the
19:45 run's battery target was 0.25 kWh with zero progress, so `demand_for`
declared the target met on the first refresh, which is where the phantom
`target_reached` came from. Under quarter authority the command no longer comes from
that path, so it cannot block execution — and a named regression proves exactly that
at the boundary value, for both intents, rather than assuming it.

Also unchanged, verified byte-for-byte against the published `beta.28`: `evaluate`,
`absorbing_capacity_kw`, `safe_discharge_power_kw`, `limit_command`, `demand_for`,
`carry_forward`, `carry_quarter` and `control_intent_for`. A reserve-guard discharge
still cannot export, `INHIBIT_WOULD_EXPORT` still fires, `serve_load` stays blocked,
and the Force Charging and Force Discharging helpers remain unwritten for Live.

`carry_forward` and `carry_quarter` were deliberately left alone. The 19:45 run
ending is **expected**: Stage A's horizon head is `elapsed_intervals + 1`, so a
19:45 refresh publishes from 20:00 and the 19:45 run cannot affirm itself. That is
the fact `CarriedQuarter` exists for, and fighting it would have been the wrong fix.

### One semantic expectation changed

`test_stage_a_withdrawal_stops_the_charge` — Sequence D, "a reset with no current
charge intent anywhere" — now closes the open quarter as well as withdrawing the
publications. "Anywhere" includes the quarter, because an open quarter is itself an
intent source; that is the point of the fix, and the continuation behaviour has its
own test rather than being conflated with the reset-path test.

### Upgrading

Nothing to do, and no migration: `STORAGE_MINOR_VERSION` is unchanged.

## [1.0.0-beta.28] - 2026-08-27

**The beta.27 hardware hotfix.** `beta.27` was installed on the live installation
and neither of its two headline features worked. Both causes were the same shape: a
new mechanism was added correctly, and the older gate that *selects* it was left
answering the older question. Four omissions, no redesign, and Stage A's economics
untouched.

Anyone running `beta.27` should upgrade. It cannot execute a `net_export` run at
all, and its quarter envelope never opens.

### Fixed: `quarter_schedule` was empty on every run

The hardware reported `"quarter_schedule": []` for every published run, even after a
full quarter refresh — so Stage B admitted no quarter, reported
`quarter_start = null` and `intent = null`, and every sixty-second tick recorded
`no_admitted_quarter`.

`execution_target` took the schedule as an **optional prebuilt list**, and the
production call site never passed it. The rule string describing the list was
published unconditionally beside it, which is exactly why the diagnostics looked
almost right: the schema was there and only the rows were missing.

The rows are now the **input** rather than the result. `execution_target` takes the
solved interval rows and builds the schedule itself, where the intent it depends on
has already been derived — so a caller can no longer assemble it wrongly, or forget
it. A new `quarter_schedule_source` field says whether rows were supplied at all, so
an empty schedule and an unwired call site are never again the same observation in a
download.

### Fixed: `would_export` blocked every intentional export

The hardware reported `inhibit_reason = would_export` and `authorized = false` on a
planned export. **The inhibition itself was correct** — `evaluate` was refusing a
genuine Phase-3 reserve-guard discharge into the house. What was wrong is that the
reserve guard was asked for a command at all on a refresh where Stage A wanted to
export.

Three causes, in a chain:

- `carry_forward` kept its **charge-only default**, so a `net_export` run was never
  carried. It now receives both executable intents.
- With nothing carried, the guard that suppresses the reserve-guard fallback while
  Stage B holds a run was false — so the fallback took the wheel, and it only ever
  discharges. Fixing the first cause fixes this one.
- Both authorisation gates tested the action against an **unconditionally
  charge-only** set, so an export would have been refused `live_charge_only` even
  once it reached them. Worse, `authorize_reset` used the same test — so an export
  could have been started and then never stopped, stranding a running dispatch on
  the device dead-man.

The action gates are now **intent-aware**, through one new function.
`CONTROL_EXECUTABLE_ACTIONS` stays charge-only and unconditional; a second
intent-keyed map unlocks the discharge direction for `net_export` and for nothing
else. That split is the point: widening the unconditional set would have authorised
every discharge, the reserve guard's included.

**No existing safety function changed.** `evaluate`, `absorbing_capacity_kw`,
`safe_discharge_power_kw` and `limit_command` are untouched, `INHIBIT_WOULD_EXPORT`
still refuses a reserve-guard discharge above the measured absorbing capacity, and
`serve_load` is still blocked — now asserted from both directions in tests.

### Diagnostic strings that had gone stale

Four published strings still told a reader that only a grid charge could execute, on
a release that also exports — which made a hardware download ambiguous about whether
a refused export was a defect or the documented design. The scope strings now name
both executable intents and, explicitly, what remains blocked: `serve_load`, the
reserve guard's discharge (which still cannot export), PV curtailment, panel
shutdown and Dispatch modes 6 and 7. Two refusal reasons were renamed from
`live_charge_only` to say what they actually refuse.

### One semantic expectation changed, deliberately

A `beta.25` test asserted that the battery setpoint eases back when production
collapses. Under the quarter objective it does not: a charge aims at the **battery**
figure, and production changes what the charge *costs* rather than what it *is*. That
assertion described the `beta.26` meter-targeting behaviour the asymmetric design
replaced on purpose — and it had continued to pass in `beta.27` only because the
quarter was never admitted. It has been re-aimed at what the release guarantees, and
the grid-consequence direction it used to cover is now asserted separately.

Two other tests were adjusted for the same reason: with the schedule actually
published, the shared fixture's quarter is planned at the full inverter limit, so
its setpoint saturates and could not discriminate. The quarter is given explicit
headroom rather than the assertions being loosened.

## [1.0.0-beta.27] - 2026-08-27

**Quarter-accurate execution, and Live net export.** Everything in `beta.26` plus
two changes: every 15-minute Stage-A interval becomes an explicit execution
envelope with its own energy target, and selling energy back to the grid becomes
executable on the same validated Dispatch surface.

`beta.26` was validated on the real installation: production moved, the controller
recomputed `-3.17 kW` and moved the applied setpoint from `-2.7` to `-3.1`. Two
things did not work, and both are fixed here from the code rather than from a
guess.

### The skipped quarter, and the repeated "no owned run"

A planned 15:00–15:15 charge never physically executed, and every sixty-second
tick through it reported `no_owned_run`. One shared cause, and it is structural
rather than a race.

`carry_forward` has **one** carried slot, and the only way to fill an empty one is
a target whose window *contains* the current instant. But Stage A's horizon head is
`elapsed_intervals + 1`, so **every fresh publication opens at the next boundary**.
At any boundary where the carried run ends, the fresh publication therefore cannot
be admitted until the *following* boundary — and a whole quarter has no carrier at
all. Nothing is armed, because arming needs a command, which needs an intent, which
needed a carried run.

So **any quarter in which a run ends was skippable**, on every installation.

`CarriedQuarter` fixes it by being carried in its own right, admitted one refresh
ahead exactly as runs are, and by being authority enough for the tick on its own.
The 15:00 quarter now survives the 15:00 refresh.

### The progress objective is asymmetric, and the contract already said so

A quarter's target is realised by measuring progress inside it and correcting every
sixty seconds. **Which figure is the objective depends on the intent**, and the
publication contract has always distinguished the two: `battery_target_kwh` is
*"Battery side. Authoritative for a charge"*, and `grid_target_kwh` is *"Meter side.
Present only when the meter is what the plan is aiming at"* — `None` for a charge.

| intent | objective | ceiling |
|---|---|---|
| `grid_charge` | the **battery** figure | the marginal grid import authorised |
| `net_export` | the **actual meter export** | the battery discharge authorised |

A single formula for both would treat a charge's grid authorisation as an amount to
**consume**. On a quarter with a 2.0 kWh battery target, 1.2 kWh of authorisation
and production outperforming its forecast at 8 kW, the asymmetric design meets the
target from production alone and buys **nothing**; the single formula would have
imported 4.8 kW throughout and bought about **1.2 kWh that was not needed**. That
counterexample is now a test timeline rather than an argument.

Four consequences, each one a requirement:

- **production substitutes for planned grid energy** — more sun, same battery
  target, less buying;
- **missing production cannot unlock extra buying** — the ceiling comes from the
  authorisation, never from the battery deficit;
- **falling behind still speeds up**, bounded by production plus the authorisation;
- **free production is still absorbed once the grid budget is spent** — a spent
  *ceiling* is not a reached *objective*.

### A multi-quarter run no longer follows its first quarter's rate

`desired_grid_kw` was published as a run's **first interval** rate while its window
spanned every interval it covered, so quarters two onward of a multi-quarter run
were executed against quarter one's target. Stage A now publishes the per-quarter
schedule it had already solved — no new solve, and **no economics changed**.

### Live net export

`net_export` executes on the same Dispatch surface, in mode 2, with a **positive**
power. The meter is the target: house consumption is supplied *in addition* to the
export and production reduces the discharge required, through the canonical
identity `dispatch = house − pv + export`. Commanding the planned export magnitude
as battery power would under-export by exactly the house load.

The export objective is the **actual** meter export, not the marginal figure. On a
site whose production is already exporting, following the marginal figure would
under-export by precisely the amount the sun was sending anyway.

**No existing safety gate was widened to make this work.** `INHIBIT_WOULD_EXPORT`
refuses any discharge above the measured absorbing capacity, and
`absorbing_capacity_kw` returns zero for a site that is already exporting — both
correct for the reserve-guard discharge they were written for, where energy reaching
the meter is an accident. Rather than thread a condition through them, beta.27 adds a
**separate** authorisation function with its own twenty-one-condition checklist,
reachable only for an admitted `net_export` quarter. `evaluate`,
`safe_discharge_power_kw`, `absorbing_capacity_kw` and `limit_command` are unchanged,
and tests assert they never learned the words *quarter*, *net_export* or *intent*.

An authorised export then continues through the same machinery a Live charge uses:
ownership, the execution lock, the Dispatch Mode 2 builders, the write boundary,
readback verification, the dead-man and the stop sequence. **The Force Charging and
Force Discharging helpers are never written for it.**

`serve_load` stays blocked. It has no published meter target, so there is no
quantity a quarter could measure it against. So do modes 6 and 7, production
curtailment, and every unverified direction — all of them by having no entry in the
intent-to-sign map rather than by being enumerated anywhere.

### Stopping, and what is never carried forward

**Reaching the target stops the dispatch immediately.** The 20/25-minute device
duration is a dead-man *lease*, never an execution entitlement: a dispatch left
armed because a countdown has not expired is how a target gets exceeded.

**A quarter that expires short records the shortfall and carries nothing.** Stage A
decides each quarter independently; letting Stage B accumulate a deficit would be it
claiming an entitlement no economic layer authorised.

Before every write the requested power is additionally bounded by what one control
interval could deliver against the energy actually left, on a **90-second** horizon —
longer than the 60-second tick it guards, because the tick is approximate, a readback
lands after the write, and a tick can be skipped for lock contention. Near a quarter
boundary that can finish a few watt-hours short. **That is the intended direction of
error**: overshooting spends energy the plan never authorised, and falling marginally
short does not. The shortfall is recorded with the binding clamp named.

### An open quarter is economically immutable

Once a quarter starts, its economic authority is frozen for at most fifteen minutes.
Exactly three things end it: the objective is reached, `quarter_end` arrives, or a
safety condition invalidates execution. A parent run ending or rolling forward has
**no effect** on it.

**Withdrawal is never inferred**, and the reason is structural rather than cautious:
Stage A's horizon head is `elapsed_intervals + 1`, so no publication issued after a
quarter starts can ever contain it. Reading its absence as a cancellation would treat
a certainty as evidence — and would cancel every quarter, always. There is no
explicit cancellation signal in the contract today; adding one is a deliberate
non-goal for this release, and a future phase that needs it needs a real contract
field, not a sharper inference.

Stage B keeps full freedom to throttle or stop for physical safety throughout, so
"immutable" bounds the *authorisation* and never the safety response. The exposure is
bounded by construction: one quarter, fifteen minutes, and the energy admitted before
it opened.

### A restart over a running dispatch stops it

The quarter envelope is deliberately **not persisted**, and its measured progress
lives only in memory — so after a restart the energy already delivered inside the
open quarter is unknown. Continuing would risk delivering the quarter twice, and
leaving the inverter running while sending nothing means relying on the vendor
dead-man. So a provably owned active dispatch is **stopped**, reported as
`quarter_progress_unknown`, and the next admitted quarter is awaited. At most the
remainder of one quarter is lost, and Stage A re-plans at the next boundary.

A dispatch whose provenance **cannot** be established still gets **zero writes**.
That rule is unchanged.

### Diagnostics

`_last_tick_reason` was a single mutable string written by the sixty-second tick and
then published beside figures computed during the *quarter refresh* — so a stale
refusal sat next to a freshly successful write with nothing saying the two described
different events. It is replaced by a typed record that carries its own cadence and
is written once, at the end of the evaluation. `controller.last_tick` and
`controller.refresh_decision` are now separate.

`no_owned_run` covered three different situations — *nothing admitted*, *nothing
armed*, and *we cannot prove this is ours* — needing three different responses. It is
now three reasons.

New with every tick: the open quarter's bounds, elapsed and remaining time, and
planned against realised against remaining energy in both domains. New per finished
quarter, bounded to the last twelve: planned and realised figures, the shortfall in
kWh and per cent, how it ended, peak and mean power, whether production helped, which
clamps bound it, and when the target was reached if it was early.

### Upgrading

Nothing to do, and no migration: `STORAGE_MINOR_VERSION` is unchanged.

A publication or persisted record written before beta.27 carries no quarter schedule,
admits no quarter, and the sixty-second tick **degrades to the run** — executing the
same arithmetic that was proven on the hardware. Refusing to correct a run for want
of a quarter would have taken the working charge path away on upgrade.

### Fixed

- `net_export` mapping to `ACTION_DISCHARGE` — needed so a stop can name what it
  stops — would have made an export command fall into the advisory branch and be
  armed on the **Force Discharging helper family**, silently making a helper family
  the physical actuator for the new capability. The branch now keys on whether the
  intent is a validated Live Dispatch intent. An intent carries a surface; an action
  carries only a direction, and two intents can share one.
- With an export quarter's meter target already met, the canonical identity gives
  `house − pv`, which is the power that holds the meter at zero by supplying the
  house from the battery. That is `serve_load`, which this release does not execute.
  The sixty-second tick would have discharged the battery every time an export
  finished early in its quarter.
- The completed-quarter record read the live quarter field, which both callers reach
  after it has already moved on — recording nothing on the stop path, and the *next*
  quarter's targets against the previous one's measured progress on the refresh path.
- A refusal's flight-recorder entry carried only a timestamp and a reason, which is
  the entry a reader most needs explained.
- The restart flag was cleared on two stop paths but not on the one a restart
  actually takes, so it would have stopped the next admitted quarter the moment it
  armed.

## [1.0.0-beta.26] - 2026-08-26

**The Dispatch runtime.** Everything in `beta.25` plus the complete migration of
Live charging onto the real Hillview Dispatch surface. The ownership hotfix ships
separately as `beta.25` so it can be installed and validated on hardware without
also taking this migration.

**The Live actuator family has changed, and the cutover is atomic.** A Live
charge now executes on the real Hillview Dispatch surface in mode 2 with a
negative power. Arm, sustain, stop and the new sixty-second correction all moved
together: there is no state in which a start uses one surface and a stop the
other, because that state cannot be reasoned about.

The Force Charging and Force Discharging helpers are still *read* -- they are two
of the six conflicting families the vendor automation would silently switch off --
and the reserve-guard discharge is still *planned* for shadow reporting. Neither
is a Live path: no release executes a discharge, and it stays refused at both
boundaries.

### Added -- the Dispatch surface, built and gated

- **The real writable Hillview Dispatch entities**, read from the published
  package rather than guessed, with the register each one drives recorded because
  the encoding is what constrains the design. Power is honoured in modes 1, 2, 3
  and 5 only; outside those the package writes the register as a bare `32000`,
  which is zero watts -- so **modes 6 and 7 are not controllable kW primitives at
  all**. That corrects the assumption that mode 7 is a throttled consumption mode.

- **`dispatch.py`, one canonical identity and every sign derived from it**:
  `grid = house - pv - dispatch`, so
  `required_dispatch_kw = house_load_kw - pv_kw - desired_grid_kw`. Deliberately
  the opposite convention from the helper families, which take a positive
  magnitude and carry direction in *which family* was written -- the two never
  meet in one expression.

- **A 0.2 kW deadband with zero-crossing hysteresis.** Quantise first, then
  compare, so -2.00 to -2.04 writes nothing while -2.0 to -2.3 does. The deadband
  alone would still permit chatter around zero, so reversing a sign has to clear
  the band on the far side of it: noise cannot flip the sign, a real reversal can.

- **The clamp hierarchy, with clamp four as the grid-energy authorisation** rather
  than the remaining battery target. `battery_target_kwh` is
  `expected_pv_to_battery_kwh + expected_grid_to_battery_kwh`, a forecast
  composite, so bounding a grid-power controller with it stops absorption the
  moment production runs ahead of forecast and pushes free photovoltaic energy out
  to the meter at an export price the optimizer had already judged worse than
  storing it. The pack stays bounded by headroom and the reserve, which are
  different questions and are asked separately.

- **A two-part interlock, because one part cannot express it.** Direction on this
  surface is a signed *value*, not a choice of entity, so the entity subset test
  that keeps a discharge off the helper families cannot see a wrong-way dispatch.
  `dispatch_refusal` is the check that can: positive power refused, any mode
  outside the executable set refused by exact label. Zero is permitted, and that
  is not a loophole -- it is what the direction gate produces when the grid target
  would require a discharge, and what the cleanup writes.

- **All six conflicting Hillview families** are now declared, not four. The vendor
  automation turns off force charging, force discharging, force import, force
  export, excess export and peak shaving before arming, and a feature Alpha EMS
  does not know about is one it would have silently destroyed.

- `PERMITTED_SERVICES` grows by exactly one, `input_select.select_option`, because
  the mode is an `input_select` whose label the package parses a number out of.
  `input_button.press` is **not** added: turning the enable boolean off already
  triggers the package's own reset.

### Added -- the Stage-A to Stage-B contract

- **`desired_grid_kw`**, signed, per quarter, read off the solved plan's own
  per-interval grid energies. Positive is intended net import. Kept separate from
  `grid_target_kwh`, which is an export *energy* published only for a net-export
  intent -- merging them is precisely the confusion that field's own comment
  guards against.

- **`safety_buy_kwh` and `economic_buy_kwh`**, from the reserve-relaxed
  counterfactual the plan already solves. The difference used to be computed,
  compared against one bucket and discarded. The documented limitation travels
  with the figures: quantities within this run window, not a globally exact
  decomposition, because the relaxed solve may move economic charging elsewhere.

### Added -- the runtime

- **A sixty-second physical controller on the existing safety cadence.** No new
  timer and no faster loop. It reads the frozen `desired_grid_kw` for the quarter
  it is in and moves the setpoint toward it; it never re-runs prices, admits a
  run, re-ranks a window or re-arms the dead-man. Every refusal is recorded, since
  a controller that did nothing and said nothing is indistinguishable from one
  that is not running.

- **One execution lock over every actuator sequence** -- start, live update,
  emergency self-stop, normal stop and the quarter-boundary writes. Until now
  there was a single write path so nothing needed serialising; a Home Assistant
  timer callback is not serialised against a coordinator refresh, and without the
  lock a correction could land between the mode and the enable and arm a dispatch
  against half-written values. The tick acquires non-blocking and **skips rather
  than queues**: a correction computed while a sequence was running describes a
  world that no longer exists by the time the lock frees.

- **Ownership gained a `degraded` state, and it is never called owned.** Marker
  off still means not owned. What the state adds is that causation may still be
  provable, which authorises exactly one write -- `Dispatch enable -> OFF` --
  through a fourth entitlement of its own. `authorize_reset` requires the
  ownership this state has lost, and the start question would refuse for the wrong
  reason.

- **Two fragilities the migration exposed, both real.** The causal record was
  rewritten on every non-stopping refresh, which cleared its `dispatch_start`
  stamp each time; that was survivable only because the old sustain re-issued the
  activation boolean, so the device restamped its own start instant to match.
  beta.25's sustain deliberately leaves the enable alone, so without the fix
  ownership fell to `unproven` on the second refresh and a charge became
  unstoppable while still running. And the dead-man observation was keyed on
  activation for the same reason, so it was taken once at the arm and never again.

### Added -- three safety layers

- **Control-grade sensor coherence**, on its own threshold.
  `BALANCE_MAX_SOURCE_AGE_SECONDS` is 300 and was calibrated for comparing
  accumulated energy; reused as an actuator threshold it accepts a five-minute-old
  reading as the basis for a live setpoint. 90 seconds is derived from measured
  behaviour -- the installation reports source ages of five and twelve seconds
  against a worst skew of nineteen -- so it cannot fire on ordinary jitter.

  The grace period is counted in **physical ticks, never economic refreshes**. Two
  refreshes is about thirty minutes, longer than the twenty-minute dead-man it is
  supposed to sit inside. Three ticks is 180 seconds, and the dead-man is never
  re-armed while incoherent.

- **An emergency self-stop authority that is not ownership.** Marker off still
  means not owned, and the degraded state is never called owned. What the
  authority adds is one write -- Dispatch enable off -- granted only while
  causation survives the marker, and it refuses any widening: each other write
  touches a dispatch that may still be running, and one of them restarts the
  vendor timer. Retries are bounded at three, then the device dead-man finishes.

- **An admitted run can now be revised downward.** Its energy figures were
  immutable, so a Safety Buy admitted conservatively while tomorrow's prices were
  unknown kept delivering after cheaper prices arrived. Two caps on separate
  domains, never one comparison across origins: a fresh publication reports
  remaining energy from the *next boundary* while the frozen remainder is measured
  from the *admitted window start*, and a single `min` across them trims a healthy
  6.0 kWh run to about 4.5. Strictly subtractive -- carry-forward can reduce a run
  or leave it alone, never grow one.

### Testing

3534 passed, 1 skipped. Dispatch runtime: 185. Ownership hotfix: 21. beta.24: 83.
beta.23: 47. Stage-B gate family: 200. Mutation suites: 238, 0 survivors.

None of it is hardware evidence. See *Known and outstanding*.

### Preserved

Stage-A economics are **unchanged**, and that is a finding rather than an
omission: fifteen counterfactuals were written first and all fifteen pass. The
Safety Buy waits for the cheapest feasible quarter and buys early only as far as
feasibility forces, with the dearest quarter carrying the least. A kilowatt-hour
is retained for a 0.40 avoided import over a 0.30 export, and exported when export
really is worth more. The battery is not exhausted in the first sell window when a
better one follows. No export price unlocks a reserve violation, and energy above
the reserve stays discretionary. Negative prices are ordinary numbers in the same
objective, and no module selects an actuator mode from a price sign.

The foreign-dispatch invariant, restart adoption, the claim window, the four-layer
charge-only interlock, G.1/G.2 sustain, headroom, the grid budget, Activity,
`authorize_reset` and `authorize_marker_release` are all unchanged.

### Known and outstanding

- **Not one line of this is hardware-proven.** Every claim above is from the
  automated suite. The staged hardware validation in the release notes exists
  because a controller that writes every sixty seconds has more ways to be wrong
  on a real inverter than a controller that wrote once a quarter.
- **Not hardware-proven.** The ownership fix should be validated first, and the
  first thing to confirm is that the capability refuses while the helper is
  absent.
- Modes 6 and 7, mode-2 positive power, export, and photovoltaic curtailment are
  modelled and tested and remain gated at both boundaries.
- **R2 remains open**: withdrawal is inferred from the absence of an affirming
  publication.
- beta.22's capped-charge observation is still outstanding.

## [1.0.0-beta.25] - 2026-08-26

**A charge could be armed that Alpha EMS could provably never own, sustain or
stop.** Ownership safety only; nothing else changed -- the previous execution
architecture is deliberately untouched, so this release can be installed and
validated on hardware on its own.

Planned as `beta.24.1`. A four-part version is not a shape this project's version
pattern accepts, and the pattern was not going to be widened to accommodate a
name.

### Fixed -- ownership safety

- **The owner marker was not a required entity.** `discover` walks
  `REQUIRED_ENTITIES` and nothing else, and the marker was absent from it, so an
  installation that had never created `input_boolean.alpha_ems_dispatch_owner`
  reported a complete control surface. The arm wrote `turn_on` to a non-existent
  entity, the write reported success, the causal record could never match, and
  every later refresh read `foreign`. The fifteen-minute alternation in the event
  log was the whole cycle: arm at :00, inhibited at :15, device dead-man at :20,
  arm again at :30. A missing or unavailable marker now makes the capability
  unready and Live refuses before anything is planned, naming the entity.

- **The arm is staged, so the activation is no longer in the same stage as the
  claim.** "Activation last" was already true and was not enough: last in a list
  that runs unconditionally is still reached when the first step did nothing. The
  claim is now sent alone and read back, and only a verified claim reaches the
  parameters and the activation. A claim that cannot be read back arms nothing,
  withdraws the causal record and reports `marker_not_verified`. This is a second,
  independent guarantee -- it holds where a capability snapshot cannot help,
  because a service call that succeeds is not a state that changed.

- **The stop is staged the same way.** The deactivation is sent alone and read
  back before anything else is written. Writing the duration helper restarts the
  vendor timer, so a cleanup issued against a dispatch that did not actually stop
  would extend the run it was ending. A stop that cannot be confirmed withholds
  the cleanup, keeps the marker and the record, reports `stop_not_verified`, and
  retries later -- it never publishes a clean or unowned state.

- **The marker is reported as four distinct facts** -- absent, unavailable, off,
  on -- plus `unverified` for a write whose readback disagreed.

### Testing

3343 passed, 1 skipped. Ownership hotfix: 21. beta.24: 83. beta.23: 47.
Mutation suites: 238, 0 survivors.

None of it is hardware evidence.

### Known and outstanding

- **Not hardware-proven.** The first thing to confirm on the installation is that
  the capability refuses while `input_boolean.alpha_ems_dispatch_owner` is absent,
  and only then that a verified claim precedes any parameter write.

## [1.0.0-beta.24] - 2026-08-25

**The first release that can charge your battery -- and stop.** Live execution is
enabled for exactly one action: a Stage-B `grid_charge`. Discharging, exporting and
curtailing remain advisory and are refused at three independent boundaries.

**Charging does nothing until you ask for it twice**: Control Mode set to *Live*,
and command sending enabled in the options. A fresh installation is `off` and an
upgrade changes neither.

### Added

- **Live charge execution, gated by a set rather than a flag.** The release barrier
  is now `CONTROL_EXECUTABLE_ACTIONS`, a frozen set containing one action, with the
  old boolean derived from it. Tracing what flipping that boolean would actually
  permit is what forced this shape: the command source falls back to the Phase-3
  reserve guard whenever Stage B has no charge to make, `authorize` had no direction
  check, and the device-level check only compared a command against its *own*
  family. A single `True` would have authorised reserve-guard **discharges** on the
  first refresh with nothing to buy.

  Charge-only is enforced four times over: Stage B can only express a charge; the
  reserve-guard fallback is suppressed while Stage B holds a run; authorisation
  refuses an action outside the set; and the send site refuses any step naming an
  entity outside the charge family and the owner marker. The last of those is a
  subset test on entity ids -- it reads no action field and trusts no caller, so it
  survives a defect upstream.

- **Ownership becomes provable.** The causal record is completed from the device's
  own dispatch readback rather than guessed at write time, so a charge Alpha EMS
  arms is a charge it can later stop. A restart adopts the run a live dispatch
  belongs to instead of minting a competing one -- and where the persisted evidence
  cannot prove which run is running, it writes **nothing at all** and lets the
  device dead-man end the dispatch, which is the conservative direction and the
  invariant this project has held since Phase 4.

- **The device dead-man is refreshed unconditionally.** Every refresh of an owned,
  active run rewrites the duration and re-issues activation, whether or not the
  requested power moved. An earlier design gated that on a power change, which would
  mean a charge holding steady at 3.0 kW never re-arms, its dead-man is never
  refreshed, and the dispatch expires mid-run while the controller believes it is
  still going. Constant power is the *common* case.

  The power helper itself is written only when the quantised power has actually
  moved, because writing a helper a value it already holds is a service call that
  buys nothing.

- **Whether the timer actually refreshed is measured, not assumed.** Re-activating
  an already-active dispatch is the one physical behaviour that could not be
  verified in advance, so the helper timer's `finishes_at` is read every refresh and
  compared. If it does not advance, the run is stopped and said so -- there is
  deliberately no deactivate-and-reactivate fallback, because the moment to
  improvise an unobserved write pattern is not the moment the controller has just
  discovered its assumption was wrong.

- **Concise Activity for a Live run.** One line when a charge is planned, one when
  it physically starts, one when it ends, each at most once per run:

  ```
  Charge planned - 8.06 kWh - 2.3 kW - 13:00-16:30
  Grid charge started - 8.06 kWh - 2.3 kW
  Charge complete - 8.06 kWh
  ```

  "Started" means an activation write succeeded. Deriving it from the controller
  state would announce a start for an *armed* decision -- computed, sent nothing --
  which on a release that writes is the one claim that must not be wrong. A
  sustaining refresh, a power change, a republication and a revision bump all
  produce silence.

### Fixed

- **A stop was authorised through the machinery built for a start, so no stop could
  reach the inverter.** Found by executing rather than by reading: it lived in the
  gap between "the controller decided to stop" and "the stop reached the wire", and
  every release before this one was correct to have no wire. Measured on every stop
  path -- target reached, withdrawal, safety, dead-man, Live to Shadow, Live to
  Off -- as zero service calls with Force Charging still on.

  Three faults compounded. The reset was planned with the action of *this refresh's*
  command, which is absent on any stopping refresh, so it planned a lone marker
  release -- it would have **released ownership of a live dispatch**. The safety gate
  returns unsafe whenever there is no intent, and a stop has none. And the mode
  check refused a reset after the user had selected Shadow, which is circular: that
  selection *is* the stop request.

  Stops now have their own entitlement. It requires proof of ownership, the action
  from the record of what was armed, and a real stop reason -- and deliberately not
  an intent, a safety verdict, the active mode, the opt-in or the cooldown. A rate
  limit may delay a start; it may never delay a stop. The rule is that a reset may
  be more reachable than a start, but only for a dispatch Alpha EMS can prove it
  owns; foreign and unproven dispatches stay untouchable.

  Selecting *Shadow* or *Off* now stops a charge we own, releases the marker last,
  and clears the causal record only once the stop has actually landed.

- **The reset list was built after the authorisation that permitted it**, so the
  thing authorised was not the thing sent. The operation is now decided first, then
  built, validated and authorised.

- **A safety condition can no longer prevent a stop.** "Do not start this" and "do
  not stop what is already running" look alike and are opposites. An unsafe verdict
  while we own an active dispatch is now itself a stop condition, and the reset
  authorisation never reads the verdict -- so an unsafe world cannot block the
  response to itself.

- **A headroom stop reports as one.** It reported `target_reached`, which told a
  reader the plan had been met when in fact the pack had run out of room. On a sunny
  capped run those are different outcomes and now read differently.

### Preserved

No Stage-A allocation change, no reserve economics change, no optimizer change, no
carry-forward or supersession semantic change, no R2 change, no grid-budget or
headroom arithmetic change, no new permitted service and no `timer.cancel`.
`economic.py`, `reserve.py`, `policy.py`, `battery.py`, `simulation.py`,
`realized.py`, `storage.py` and `control.py` are byte-identical to beta.23, and the
carry-forward, ownership, command-planning and gate functions were compared body by
body against it.

### Known and outstanding

- **Whether re-activation refreshes the device dead-man is unproven on hardware.**
  The software detects failure and stops rather than assuming success. This is the
  first thing to watch on a real Live run.
- **R2 remains open.** Withdrawal is inferred from the absence of an affirming
  publication, so a transient absence would still discard a carried run.
- **beta.22's capped-charge observation is still outstanding**: a naturally
  occurring charge run with a non-null `max_end_energy_kwh`.
- A restart whose persisted evidence cannot prove ownership leaves one charge to the
  device dead-man. Bounded by `control_horizon_minutes`, and deliberate.

## [1.0.0-beta.23] - 2026-08-25

**A carried run ended correctly and could not say why.** Reporting only. The
lifecycle, the economics and the carry-forward rules are unchanged.

**LIVE EXECUTION REMAINS DISABLED.** `CONTROL_EXECUTION_AVAILABLE` is still
`False`. beta.23 is published for continued Phase-2 Shadow observation.

### Fixed

- **Shadow could not report why a run stopped, for any reason at all.** Every
  branch of the controller read `stop_reason=<reason> if owned else None`. Shadow
  never acquires ownership by design, and with the release barrier closed no mode
  can reach it -- so the field was always absent in practice, and the one fallback
  phrase was the only wording the Activity log could ever produce, for all eight
  reasons the controller computes.

  The sharpest form of it was a single decision contradicting itself: the correct
  reason was computed one line above and discarded by the ternary, while the
  target on the adjacent line was kept. That is why a real log line carried the
  8.06 kWh figure and no reason beside it.

  The reason is now reported regardless of ownership. It authorises nothing -- it
  has two readers, the wording layer and the diagnostics payload, and a structural
  test pins that. The physical stop is driven by `reset_required`, which keeps its
  ownership gate and its call-site check.

- **The end reason survived exactly one refresh.** `carried.ended_reason` is set
  only on the refresh a run ends, so a diagnostics download taken later carried
  nothing about it and the answer had to be reconstructed from two snapshots and
  the event ring. `execution.carried.last_ended` now retains the last ended run --
  reason, identity, intent, window, target, realized, remaining and the basis the
  lifecycle machine observed.

  Session-local and deliberately **not** persisted: it records what this session
  saw, and a restart forgets it rather than restating a stale claim as a fact. It
  is written only when a run actually ends, never on an affirmation or an ordinary
  refresh.

- **An unrelated publication could hide the end reason.** The machine reaches the
  withdrawal reason only through the branch it takes when nothing is selectable.
  The Stage-B target list carries every run the plan contains, an `export`
  recommendation included, so on the refresh a charge campaign was withdrawn
  another publication could be actionable, another branch was taken, and the
  verdict the carry machine had *watched* was dropped. Filled in once now, in a
  shell around the state machine, so a branch added later cannot forget it. It
  adds a reason and moves no other field.

- **Lifecycle Activity lines were a paragraph, or an identifier.** The wording was
  one line: the reason or a fallback. In Shadow it printed the fallback inside a
  three-clause sentence; in Live it would have interpolated the raw constant, as
  in "Dispatch stopped: grid_energy_ceiling." Each of the thirteen declared
  reasons now has its own plain phrase, and the line is one short clause -- what
  the battery was doing, why it stopped, and how far it got.

  A Shadow line still states that no command was sent. On a release whose whole
  claim is that it executes nothing, that is the one clause it cannot lose.

### Added

- **The real 8.06 kWh incident as a regression sequence.** On 2026-08-25 a carried
  `grid_charge` run for 8.06 kWh, admitted 12:50 with a window of 13:00-16:30,
  ended at the 15:00 refresh with ninety minutes left and 6.30 kWh outstanding,
  reporting only "Shadow run finished: plan ended." while the Economic Action
  became `export`.

  Nothing was wrong with the decision. The pack had filled 3.43 kWh from
  production, headroom became binding, and the remaining 6.30 kWh no longer
  fitted; Stage A stopped publishing the campaign and the run was withdrawn. The
  export recommendation neither affirmed nor superseded anything -- an export is
  not an executable Stage-B intent, so it was never a candidate. The two events
  were consequences of one cause, not cause and effect.

  The whole sequence is now replayed as a test, through the real controller and
  again through the real coordinator report, and every reason the controller can
  assign is asserted at ownership `none` -- the mode the release actually runs in,
  and the arm the previous stop-reason tests never exercised.

### Preserved

No Stage-A allocation change, no reserve economics change, no grid-budget change,
no ownership change, no carry-forward or supersession semantic change, no actuator
mapping change, no new permitted service, and no storage migration. `const.py`,
`economic.py`, `reserve.py`, `policy.py`, `battery.py`, `simulation.py`,
`realized.py`, `safety.py`, `storage.py`, `alphaess_device.py` and
`alphaess_adapter.py` are byte-identical to beta.22.

### Phase-2 status

**R2 is not solved and is not addressed here.** Withdrawal is still *inferred*
from the absence of an affirming publication, because the Stage-A contract carries
no tombstone. A transient absence -- one refresh without a publication, then the
campaign returns -- would still discard the run identity and reset its progress
and grid budget. Changing that needs its own evidence and its own approval; no
hysteresis, grace period or delayed withdrawal was added.

Still outstanding from beta.22: **a naturally occurring capped charge run with a
non-null `max_end_energy_kwh`**. The corrected headroom cap has never been
exercised on real hardware. Do not manufacture that run by adjusting Stage A.

## [1.0.0-beta.22] - 2026-08-25

**A real Shadow diagnostics download, and the four things it caught.** No new
behaviour, no allocation change, and nothing that brings Live any closer.

**LIVE EXECUTION REMAINS DISABLED.** `CONTROL_EXECUTION_AVAILABLE` is still
`False`. beta.22 is published for continued Phase-2 Shadow observation.

### Fixed

- **`projected_end_energy_kwh` counted expected production twice, and mixed AC
  with DC.** A snapshot published **31.946 kWh for a 22 kWh pack**. The formula
  was `stored + expected_pv + remaining`, and the production term was already
  *inside* the remaining delivery: `battery_target_kwh` is the sum of
  `expected_pv_to_battery_kwh` and `expected_grid_to_battery_kwh`, both built from
  the same run charge, so the production share is a component of the target rather
  than an addition to it. The snapshot reconciled the error to 0.002 kWh.

  It now reads stored energy plus the energy still to deliver, converted from AC
  to DC exactly once using the pack's own efficiency. Where the conversion cannot
  be made the field publishes `null` rather than a figure — mixing the two
  boundaries unannounced is what produced the impossible number. The result is
  **not** clamped to capacity: a projection above the pack ceiling says the plan's
  remaining target does not fit, which is information a reader needs rather than a
  fault to hide.

  Diagnostics-only. The field had one reader and it was the payload.

- **The Stage-B headroom cap subtracted expected production twice**, and this one
  did affect what would be charged. `max_end_energy_kwh` is the optimizer's *own*
  projected stored energy at the end of the run —
  `start_energy_dc_kwh + battery_delta_dc_kwh` off the chosen trajectory — so it
  already contains every kilowatt-hour the run charges. Subtracting the production
  still expected inside the window removed the same energy a second time, and the
  pack finished short by exactly the production the plan meant to store.

  On a 22 kWh pack holding 10 with a landing figure of 18 and five kilowatt-hours
  of production expected in the window, the old cap allowed 0.75 kW and finished at
  **12.85 kWh**; the corrected cap allows 2.108 kW and reaches **18.00 kWh**. The
  error was fail-safe — it could only under-charge — which is why it survived: on a
  sunny capped run it quietly declined most of an approved plan.

  The allowance is a DC stored-energy figure and the cap is compared against an AC
  power, so that crossing is now made once as well. The invariant is asserted
  rather than described: holding the cap lands the pack on `max_end_energy_kwh`
  exactly, from any starting state. Stage B still only ever reduces or stops, and
  an absent ceiling still means unconstrained.

- **The per-quarter reserve requirement was read off the wrong axis.**
  `planning_reserve_kwh` is positioned by horizon offset and beta.21 indexed it
  with the interval's own index, so on a horizon starting at interval 44 every
  published requirement belonged forty-four intervals later and everything past
  the horizon length read `null`. The snapshot showed interval 44 carrying
  12.39 kWh where its requirement was 5.67.

  This one was introduced by beta.21's own observability feature, and the suite
  could not see it: every synthetic horizon starts at interval 0 with a flat
  reserve, so the two axes coincide. The regression now builds a horizon starting
  at 44 with a varying reserve, and it was verified to fail with the bug
  reintroduced. Diagnostics only — the solver always read the array correctly.

- **Two revisions in one payload, both correct, neither labelled.** A snapshot
  showed `execution.revision` of 13 beside `carried.run.revision` of 2. The first
  is the Stage-A publication Stage B admitted, *frozen at admission* — a carried
  run holds that publication by reference for its whole life, so the whole group
  around it is frozen too, `stale_after` included. The second counts material
  changes since admission.

  It reached 13 legitimately: `plan_id` is `sha256(intent | window_start)` over an
  absolute instant, so while a campaign still sits ahead of the horizon front its
  identity is stable and Stage A's revision climbs as the forecast firms. No key
  was renamed and the payload was not reshaped; an `admitted_publication_rule`
  beside them names the frozen group and points at `carried.publication` and
  `carried.run` for the live figures.

### Added

- **Regression coverage for the charge-setpoint tracking question.** A measured
  helper test charged about 1.135 kW against a 1.0 kW setpoint, which raised
  whether the corrected cap — now targeting `max_end_energy_kwh` exactly — needs a
  margin. It does not, and no margin was added.

  The excess is 135 W against the 177 W residual this project's own energy-balance
  model already allows at those power levels, and a whole quarter-hour of it is
  38 % of one step of the state-of-charge sensor, so one sample cannot establish a
  ratio. More importantly the cap is recomputed every refresh from *measured*
  stored energy, so an interval that charges above its setpoint arrives next
  refresh as a fuller pack and the allowance closes by exactly that much. Only the
  final interval is uncorrected, and that exposure is a quarter of one state-space
  bucket for a run on schedule — inside the quantisation margin Stage A already
  publishes as irreducible.

  Two tests pin the reasoning rather than the numbers: that the cap stays
  closed-loop on measured stored energy, and that one interval of tracking error
  stays bounded against the installation's own lattice margin. If the cap ever
  became open-loop, the first fails.

### Preserved

No Stage-A allocation change, no reserve economics change, no grid-budget change,
no ownership change, no carry-forward semantic change, no actuator mapping change,
no new permitted service. `reserve.py`, `policy.py`, `battery.py`,
`simulation.py`, `realized.py`, `safety.py`, `storage.py`, `alphaess_device.py`
and `alphaess_adapter.py` are byte-identical to beta.21, and the dynamic
program's recursion is untouched.

### Phase-2 status

beta.22 is published for continued Phase-2 Shadow observation. The next required
real-world evidence is **a naturally occurring capped charge run with a non-null
`max_end_energy_kwh`** — the corrected cap has never been exercised on real
hardware, because no snapshot so far has carried one. Two or three diagnostics
snapshots taken during the same such run would settle it.

Do not manufacture that run by adjusting Stage A.

## [1.0.0-beta.21] - 2026-08-25

**A configured setting that did nothing, and a reported figure that misled.**
Two narrow fixes, no change to how energy is allocated and no change to Stage B.

**LIVE EXECUTION REMAINS DISABLED.** `CONTROL_EXECUTION_AVAILABLE` is still
`False`. Phase-2 shadow observation of a complete real `grid_charge` window is
still required before any Live commissioning is considered.

### Fixed

- **`grid_charge_margin_eur_per_kwh` never reached the solver.** The option was
  configurable, `solve` accepted it and used it, `build_outcome` forwarded it, and
  the executor function between the coordinator and the solve had no such
  parameter — so the value was dropped and every solve ran at the `0.0` default.
  A user who set a margin got no effect on planning.

  Stock installs were unaffected, because the default *is* zero. That is also why
  it survived a full test suite: every existing margin test calls `solve`
  directly, so all of them passed while the setting did nothing in production.
  The new tests go through the executor path instead, which is the layer that
  dropped it.

  `async_add_executor_job` passes **positionally**, so a missing parameter is a
  silent no-op and a misplaced one is worse — it would have applied the fixed
  trade gain as a per-kWh margin. There is now a structural test that the call
  passes exactly as many arguments as the function declares, and a mutation test
  for each failure separately.

  **Zero remains exactly inert**, asserted across four price spreads on the whole
  interval trajectory and the plan cost rather than on a summary. A positive
  margin now raises the advantage a marginal grid-caused kilowatt-hour must earn
  before it is bought: measured, a twelve-cent gross spread is taken at margin
  `0.00` and refused at `0.10`, while a sixty-cent spread is still taken at
  `0.25`. Export allocation is unaffected — the margin is charged on marginal
  grid-caused *charging*, and selling is not charging.

### Added

- **A bounded per-quarter allocation breakdown for each published run**, in
  diagnostics. Per quarter: the interval index, the action, both prices, battery
  power as an unsigned magnitude with direction carried by the action, battery
  charge and discharge energy, opening stored energy, site grid flows, the
  marginal grid import and export the interval actually caused, its marginal cost
  against doing nothing, that interval's reserve requirement, and — the field
  that resolves the ambiguity — whether the quarter was **absorbing** production.

  This exists because a window and a total cannot distinguish "the campaign spans
  thirteen quarters" from "energy is spread across thirteen quarters", and those
  are different plans. On a real shape the answer was two quarters buying at
  5 kW inside eleven quarters of free production absorption, reported as one
  campaign averaging 3.50 kW.

  Bounded to a shared budget of forty-eight rows across at most eight runs — a
  quarter of the full trajectory, longer than any real campaign — allocated in run
  order so the runs a reader sees first are complete, with any shortfall stated
  rather than silently trimmed. The full 192-row trajectory is still not
  serialised.

- **`peak_power_kw` on each published run**, a maximum over the same intervals
  the run already sums.

### Changed

- **Activity no longer offers a campaign mean as the dispatch intensity.** Where
  the peak differs materially from the mean it now says both — *"peak 8.00 kW,
  campaign average 4.46 kW"* — and where they agree it still says one figure, so
  the line is no noisier than before. Per-quarter detail stays in diagnostics.

### Notes

- **No allocation changed.** The dynamic program's recursion is byte-identical:
  no objective change, no post-processing, no reallocation, no window shortening,
  no change to reserve protection, switching-fee semantics or battery limits. A
  separate investigation established that the optimizer already concentrates
  buying and selling in the best feasible quarters, and that long windows are the
  reserve trajectory and production absorption rather than dilution.
- `execution.py`, `alphaess_device.py`, `alphaess_adapter.py`, `reserve.py`,
  `policy.py`, `battery.py`, `simulation.py`, `realized.py`, `safety.py` and
  `storage.py` are byte-identical to beta.20.
- The permitted service set remains closed at **three**, with no timer service.

## [1.0.0-beta.20] - 2026-08-24

**Phase 1 complete. Phase 2 shadow validation build.** The whole Stage-B command
path now exists, end to end, and is exercised on every refresh: a Stage-A
`grid_charge` target becomes a carried execution run, becomes actionable when its
window actually opens, becomes a charge intent, becomes a complete six-step
AlphaESS command with a positive unsigned magnitude and an upper state-of-charge
cutoff -- and is then refused, whole, at the final barrier.

**LIVE EXECUTION REMAINS DISABLED.** `CONTROL_EXECUTION_AVAILABLE` is still
`False`. No command can reach the inverter, by a constant in the source rather
than by a setting. `applied_kw` is zero, `executed` is false, the owner marker is
never written and ownership is never acquired.

beta.20 is published for one reason: so at least one complete real `grid_charge`
window can be observed in shadow, on real hardware, before any Live commissioning
is considered.

### The defect this release exists to fix

beta.19 shipped a controller that was correct and connected to nothing.
`request_kw` was computed, published, and read by no one -- the command was built
from the Phase-3 reserve-guard plan, which never charges. Flipping the barrier
would have armed a **discharge** while the economic plan asked to buy.

Fixing the wire exposed a second problem that only measurement could find. Ten
consecutive real refreshes showed the controller stuck in `prepared` for ever,
because activation is strictly inside the window -- correctly, since arming this
hardware delivers energy immediately -- while every refresh rebuilds the economic
horizon from the *next* interval boundary. A freshly published target therefore
always opens fifteen minutes from now, and can never open its own window.

The run whose window opens is the one accepted a refresh earlier. So Stage B now
carries it.

### Added

- **Carried execution runs.** Stage B mints its own `run_id`, stable for the life
  of a run, and Stage A is unchanged. Progress, the cumulative grid attribution
  and the ownership record all key on it rather than on the publication -- which
  matters, because Stage A's `plan_id` is `sha256(intent | window_start)` and so
  churns every fifteen minutes as the horizon rolls. Keying on it would have reset
  every one of those figures every quarter.

  Each refresh the carried run is *affirmed* if the fresh publication holds a run
  of the same intent whose window overlaps the accepted one. Rolling movement
  always overlaps; a campaign Stage A has moved to tonight does not, and the
  carried run is withdrawn. The accepted window is never moved by a later
  publication -- that is precisely what makes activation reachable.

  Four bounds keep a carried run short: withdrawal on the first non-affirming
  refresh, a freshness deadline re-anchored on each affirmation, its own window
  end, and the grid ceiling. A restart discards the carried run and keeps the
  ownership record, because those are different questions.

- **A cumulative grid-energy ceiling.** `expected_grid_to_battery_kwh` was parsed
  and compared against nothing. It is now a hard ceiling, enforced in the terms
  Stage A published it in: an attribution estimate that credits production first
  and the grid second, monotonic by construction, accruing nothing across a
  measurement gap, and attributing more to the grid where readings disagree so the
  cap binds earlier rather than later.

  Headroom does not cover this. The headroom cap bounds stored energy at window
  end, not how much of it was bought -- if production disappoints, the ceiling
  correctly *rises* and the controller would fill it from the grid.

- **A commissioning grid-charge budget** on the Control page, and the
  execution-enable consent beside it. The budget is a tightener only: zero means
  the tightener is **off**, never a ban on charging, and it can only ever bind
  earlier than Stage A's own ceiling.

- **Diagnostics a first Live day can actually be read from.** The Stage-A
  publication and the carried run are published side by side under different
  names, because conflating them was the whole bug. Plus the cumulative grid
  estimate with its cap and remainder, the quantised physical power, and the
  device's own dispatch readback -- there was previously nothing in that block to
  compare a request against.

### Fixed

- **Stage B is the command source for a grid charge.** Evaluated before the
  command is built, so the reserve guard cannot already hold the pending command
  when the window opens. Everything else keeps the Phase-3 behaviour byte for
  byte: Stage B returns an intent only for `grid_charge`, and the reserve guard
  never emits a charge, so the two can never compete for the same action.

- **No activation before the window opens.** Selection still looks one interval
  ahead -- it must, or nothing is ever selected -- but activation is strictly
  inside the window, and they are now separate questions asked by separate
  methods. The pre-window power is no longer diluted across window-plus-lead.

- **The charge cutoff is an upper bound.** It was the configured discharge floor,
  for both directions: roughly 21 % written as a charge cutoff while the pack sat
  at 61 %. A charge now takes the applicable ceiling, truncating downward because
  for an upper bound that is the conservative direction, and a charge with no
  establishable ceiling is **refused** rather than given a substituted default.

- **Progress accumulates across quarter boundaries.** `QuarterAccumulator` zeroes
  at every boundary, so reading its open quarter as run progress sawtoothed -- and
  near a window's end, with a small denominator, asked for about 35 kW. Closed
  quarters are now accumulated into a run total, and a revision bump no longer
  re-baselines delivery already made.

- **Ownership can be established, and a run can be stopped.** The ownership
  evidence was hardcoded to `None`, so `owned` was unreachable and the causal
  record was never written; `plan_reset` and `plan_release_marker` were defined,
  tested and never called, so nothing could stop a run or release the marker that
  arming sets. All of it is wired now: the record is persisted *before* the
  writes, the marker is released as the *last* step of a stop, and the claim is
  cleared only once the stop has actually landed -- so an interrupted stop leaves
  enough evidence to retry rather than dropping to `unproven`, which is never
  touched again.

- **The write boundary cannot send the wrong direction.** A third interlock
  validates the planned entity list itself rather than the intention that built
  it, and refuses a malformed command in full -- there are no partial writes. The
  cooldown gate is direction-aware; comparing raw kW made a 3 kW charge followed
  by a 2 kW discharge read as a decrease.

- **A command can no longer name a power the inverter cannot hold.** With no
  headroom cap in force, a run late in its window asks for
  `remaining / remaining_hours`, which grows without bound; a real campaign
  reached 5.2 kW against a 5 kW register. Unclamped, the safety gate refused
  the command outright -- so a late charge did not run at the maximum, it did not
  run at all.

- **The export-absorption limit governs a discharge only.** It is the capacity the
  house can absorb, and its purpose is to stop discharged energy reaching the
  grid. A charge cannot export, so clamping one against it would have silently
  under-delivered an approved plan for a reason that does not apply to it.

- **The coordinator survives a failed write.** The send site dereferenced a block
  that is `None` in every reachable state, and sat outside the safe wrapper -- so
  the first authorized send would have taken down the whole refresh. `applied_kw`
  now comes from the power actually written rather than from the request, and a
  failed write costs the write rather than the refresh loop that would retry it.

- **The dead-man is bounded by the remaining window** as well as by the configured
  horizon, so a command armed in a window's last quarter no longer carries a
  timeout that outlives it.

- **Activity no longer says an actuator is missing when one exists.** The
  capability comparison was computed once, plan-wide, and stamped onto every run,
  with the sentence *"No actuator in this release can do that"* hard-coded. It is
  now per run and keyed on the reason that actually fired.

### Honest limits

- **Withdrawal is inferred, not signalled.** Stage A publishes no withdrawal
  tombstone: a run it has dropped and a run it has rolled forward are both simply
  absent from the next publication. The overlap test is an inference from
  instants -- a good one, and deliberately not described as more than that. No
  prices, no ranking and no second solver were added to Stage B to compensate.

- **The real measured grid attribution has not been observed yet.** Its arithmetic
  is unit-tested and its monotonicity holds under hostile inputs, but in shadow no
  energy moves, so its behaviour on real measured production and battery power is
  a Phase-2 observation rather than something this release proves.

- **A supersession costs one interval.** The old run ends and resets on the
  refresh that fails to affirm it, and a new one is admitted no earlier than the
  refresh after -- so a reset always lands before a new claim. That ordering was
  chosen over admitting and ending together.

### Notes

- Stage A economics are untouched. `economic.py`, `reserve.py`, `policy.py`,
  `battery.py`, `simulation.py`, `realized.py` and `safety.py` are byte-identical
  to beta.19.
- The permitted service set remains closed at **three**. No timer service was
  added: hardware testing established that deactivating the dispatch stops the
  action and clears the vendor timer on both control surfaces.
- The storage version deliberately does not move. beta.19 defined the causal
  record but never wrote one, so no stored document contains the older shape.

## [1.0.0-beta.19] - 2026-08-24

**Stage B, the physical execution controller — built, wired in, and executing
nothing.** It reads a Stage-A target, measures what has actually been delivered,
works out the power that would finish the job inside the window Stage A chose, and
stops there. `CONTROL_EXECUTION_AVAILABLE` remains `False`, so no command can reach
the inverter and no actuator is reachable from the controller's path.

That split is deliberate. This release introduces the controller; a separately
approved beta.20 will change the one constant that lets it act. The alternative —
shipping the actuator and removing the barrier together — would have meant the
release that introduces the write is also the release that removes the thing
preventing it, and a defect in either would be harder to isolate.

### Added

- **`execution.py`** — the controller, and **pure**: no Home Assistant import, no
  price module, no economics. It is handed every economic quantity as data.

  The rule it exists to hold is worth stating precisely, because two things that
  look like one rule are not:

  - the **rolling controller may raise power**. Being behind schedule on an
    already-approved target inside its own window is exactly what it is for, and
    refusing to catch up would quietly under-deliver a plan Stage A chose. It
    raises the *rate*, never the *amount*;
  - the **PV/headroom cap may only lower** what the rolling controller asked for.
    It is applied afterwards and can reach zero, which means stop.

  Progress is **measured**, never `setpoint × elapsed`: a clamp, a limit, a cloud
  or a full pack each make what arrived differ from what was asked for, and a
  controller trusting the request compounds its own error every refresh. Two bases
  are published rather than reconciled — an integral of measured battery power
  within the quarter, and a state-of-charge difference that survives a restart.
  Where they disagree the disagreement is the information.

- **Two-factor ownership.** Stage B may modify or stop only a dispatch it can prove
  is its own, and the AlphaESS surface cannot prove that: every arming path is
  driven by helper *values*, so a dashboard-armed dispatch and a service-armed one
  leave byte-identical state. The project's own position has been that matching
  parameters is *worse* than no evidence, because the person watching Shadow is
  exactly the person who would set those same figures by hand.

  So ownership rests on two things outside that surface, and **both** are required:
  an owner marker (`input_boolean.alpha_ems_dispatch_owner`, turned on as the first
  step of arming and off as the last step of resetting) and a persisted causal
  record tying the claim to the dispatch the inverter reports. A marker alone is
  `unproven`; a record alone is `foreign`; neither is `owned`.

  | dispatch | marker | record | verdict |
  |---|---|---|---|
  | running | on | matches | **owned** — controllable |
  | running | off | — | **foreign** — never modified, never reset |
  | running | on | missing or contradictory | **unproven** — also never touched, but reported as a fault |
  | not running | on | — | stale marker, cleared safely |

  The marker costs **no new permitted service**: `turn_on` and `turn_off` were
  already in the closed set of three. `OWNERSHIP_PROVABLE` stays `False`, because
  what changed is not that the vendor surface became provable — it is that Alpha
  EMS stopped depending on it.

- **An explicit stop path**, `plan_reset()`, separate from arming rather than a
  branch inside it. The two run in opposite orders for opposite reasons: arming
  settles its parameters before switching on, and resetting switches off first, so
  an interrupted reset leaves the dispatch *off*. **Setting power to zero is not a
  stop** — a dispatch left armed at zero still holds a duration, a cutoff and a
  timer, and the next run would inherit them, so a short run following a long one
  would silently acquire the long one's dead-man.

- **An `execution` diagnostics block**, and it is the surface this release is meant
  to be validated from. Every Stage-A expectation sits beside what actually
  happened — expected production against measured, expected house load against
  measured, expected grid contribution against measured — so a deviation is
  readable rather than something a reader has to compute. `applied_kw` is `0.0` and
  `executed` is `false` on every path.

- **A START/STOP Activity lifecycle**, and nothing else. A six-hour run produces
  two lines, not twenty-four: routine quarter-by-quarter corrections are silent by
  construction, because the dedup compares the *intent* rather than the run's start
  instant. Shadow gets its own event kinds (`would_start`, `would_stop`) on the
  *advice* side of the vocabulary, so a Shadow line cannot be filed as execution
  even by mistake — `started` and `stopped` remain execution kinds and remain
  refused while the barrier stands.

### Changed — the Stage-A contract, additively

Four fixes, all published figures, none of which changes a plan. Every one is an
aggregate or projection of something the solve had already computed for the plan it
had already chosen, and a suite proves inertness: same objective, same runs, same
reserve behaviour, same terminal behaviour, and still **three solves**.

- **Freshness is anchored to the issue instant, not to the window.** beta.18
  derived `stale_after` from `window_start`, which made it useless for the one job
  its name describes: a run eighteen hours out carried a freshness deadline
  eighteen and a half hours out, so a target could be stale by any ordinary meaning
  of the word and still be inside it. `issued_at` is now published beside it, the
  window remains a separate fact, and **`stale_after` is enforced** — a stale target
  may not start, and an owned run whose target goes stale is stopped.

- **`first_power_kw` is published**, because `initial_average_power_kw` is the run's
  *mean* and always was, despite the name. The old field keeps its name and its
  value; the honest figure sits beside it rather than quietly replacing it.

- **The charge-window balance.** For every `grid_charge` target Stage A publishes
  expected production, expected house load, expected production *reaching the
  battery*, the expected grid contribution as a **maximum**, and `charge_source`.

  The middle one is the point: **expected production is not production available to
  the battery.** The house consumes throughout the window and its share is taken
  first, so a fifteen-kilowatt-hour afternoon with five kilowatt-hours of load
  offers substantially less than fifteen to the pack. Publishing the gross figure
  would have invited Stage B to preserve headroom against energy the house was
  always going to eat.

- **The headroom constraint** — `required_headroom_kwh`, `max_end_energy_kwh` and
  `headroom_until`, and this is what keeps economics out of Stage B entirely.

  The problem: an old cheap-grid charge target is still live while substantial
  production is forecast before a later window. Charging the pack full early
  displaces production the plan meant to absorb. Deciding *how much* headroom is
  worth keeping is an economic question — so Stage A answers it, publishes the
  answer, and Stage B does arithmetic against it. Stage B never reads a price,
  never identifies an export window, and never computes a headroom of its own. If
  honouring the constraint would need a *different economic decision* rather than
  merely less execution, it reduces or stops and waits for a fresh revision.

  **`null` means unconstrained, never zero** — zero would forbid the pack from
  filling at all, and reading absence as zero is a one-character mistake with the
  opposite effect.

- **An owned dispatch no longer inhibits Alpha EMS.** Strictly additive: the gate
  is handed an ownership *verdict* rather than the evidence, `dispatch_owned`
  defaults to `false` so every existing path keeps beta.18's behaviour, and a
  foreign dispatch still stops everything exactly as before. This was the second of
  the two blockers named in `CONTROL_EXECUTION_AVAILABLE`'s own documentation —
  until now Alpha EMS would have inhibited itself the moment it armed anything.

- **The control mode reads "Live" instead of "Active"**, while the stored value
  stays `active`. The integration had no `entity` translation block at all, so
  every enum state rendered as its raw value; there is one now, in English and
  Dutch. The value does not move, because a restored entity and every stored
  document already use it.

- **`STORAGE_MINOR_VERSION` 4 → 5**, additive. The learning document gained an
  optional `execution` key holding the published revision of each target and the
  causal ownership record. Both must survive a restart: a revision that reset to
  one on every reboot would tell Stage B that every target it had been tracking for
  hours was brand new, and a causal record that did not survive would make an owned
  dispatch indistinguishable from a stranger's. Absent on every earlier document,
  and read as "nothing was running" rather than as a claim. **Progress is
  deliberately not persisted** — it is re-measured from evidence, because a restart
  must never replay a target from the beginning.

### Not in this release

**No Live execution.** `CONTROL_EXECUTION_AVAILABLE` is `False`, `PERMITTED_SERVICES`
is 3, and a runtime proof registers real handlers for every service the integration
may call, runs the whole controller across a simulated day in the most permissive
mode this release can reach, and records **zero** writes — including zero
acquisitions of the owner marker.

**No export or curtailment actuation.** `serve_load` and `net_export` are computed
and diagnosed only. Their physics is pinned — 1.3 kW of net export against 0.9 kW of
house load needs 2.2 kW of battery — but nothing drives them, and `export` still has
no primitive in the capability layer. That contradiction is named rather than
papered over, and is future work. PV curtailment remains absent entirely: no
negative-price rule, no hidden heuristic.

### Two gates that must close before Live

Neither is solved here, and neither is a defect in beta.19 — it sends nothing. Both
are conditions on the release that *would* send something.

**The vendor timer.** The reset sequence assumes the AlphaESS package's own
automation clears the dispatch timer when the activation boolean goes off. That
cannot be established from source, and `timer.cancel` is not a permitted service.
Before beta.20, on the real installation: `activate` off must stop the dispatch,
leave the vendor timer inactive, leave no stale timer behind, and let the next
dispatch start clean. If it does not, beta.20 stays blocked — widening the service
set needs its own review rather than a quiet addition.

**One-interval-ahead arming, and this one is measured rather than merely
unverified.** The economic horizon begins at the *next* interval boundary, so the
controller treats a window opening within one planning interval as actionable —
without that it selects nothing, ever. Measured on the current implementation:
fifteen minutes before a window opens, the controller reaches `armed` and computes a
real request.

Arming an AlphaESS dispatch starts it immediately. So **as it stands, flipping the
barrier would begin delivering battery energy before the Stage-A window opens.** In
Shadow that is harmless and invisible; in Live it would be a plan executed early.

Preparing a command before a window and delivering energy inside one are different
things, and beta.19 does not yet distinguish them. **beta.20 is blocked until it
does**, and the correction belongs there rather than here — it changes when energy
physically moves, which is exactly what this release is not permitted to decide.

### Two defects found during implementation

Both were found by walking a simulated day rather than by a unit test, and both are
now pinned.

- **The controller was acting on the previous refresh's plan.** The execution
  targets were built *after* the control report, so Stage B read a target one
  quarter stale — with a `plan_id` and `revision` describing a plan it was not
  executing. Nothing failed loudly; the figures were simply wrong.
- **Strict window containment selected nothing, ever.** The economic horizon begins
  at the *next* interval boundary, so a run planned at 09:00 opens at 09:15 — and a
  controller asking "does this window contain now?" sat idle beside a perfectly
  good target through an entire simulated day. A dispatch armed now runs through the
  coming interval, so imminence within one planning interval is the correct reading,
  and it is the same gate the Activity surface already used.

### Verification

Tests **2940 → 3073**, 1 skipped, 0 failed. Mutation suites extended with 21 Stage-B
mutations, zero survivors. Ruff clean, format clean, `git diff --check` clean. Entity
count **13**, `Economic Action` at exactly **8** attributes, `PERMITTED_SERVICES` **3**,
`reserve.py` unchanged, both storage majors unchanged, no learning reset.

## [1.0.0-beta.18] - 2026-08-22

**Stage A completion.** The economic planner gains the one thing it was missing
before physical execution could be built on top of it: a target a controller can
act on without guessing which side of the meter a number refers to. Plus a per-kWh
requirement on bought energy, and realised figures beside the forecast ones.

**Nothing is executed.** `CONTROL_EXECUTION_AVAILABLE` remains False, there is no
Stage B, and no actuator exists for any of this.

**A serious pre-existing defect was found in this pass and is fixed in it.** The
terminal condition refused the dearest quarters of the day whenever they were the
last ones it could see. See *Removed* below.

### Added

- **`grid_charge_margin_eur_per_kwh`** — an additional economic requirement, in
  euros per kilowatt-hour, on energy a charge actually causes to be bought.
  **Default 0.0, which is exactly the previous behaviour**, so upgrading changes
  nothing until it is deliberately set.

  It exists because the existing `minimum_trade_gain_eur` is a *fixed* amount and
  does not scale. Measured on the released beta.17 optimizer: once a trade cleared
  the fixed gain, the volume behind it was unconstrained, and a **14.230 kWh**
  round trip was planned while earning **0.0371 EUR per grid-caused kWh**. The two
  settings are different quantities and both remain — a fixed amount a run must
  earn to be worth starting, and a per-kWh requirement on the energy it buys.

  Charged on **marginal grid-caused charging**, which is what makes four exemptions
  structural rather than written:

  | not charged | why |
  |---|---|
  | ambient production absorption | causes no import beyond the idle baseline, so the basis is zero |
  | the sun's share of a mixed quarter | only the grid share is the basis |
  | discharging to supply the house | not charging at all |
  | charging to protect the reserve | the objective compares `(violation, cost)` lexicographically, so no cost can outrank keeping the house supplied — proven at margins up to 10 000 EUR/kWh |

  **It is not a degradation model.** The boundary is strict: a trade is taken while
  its net benefit per kWh *exceeds* the margin, and one exactly equal to it is
  indifferent and not taken. On the measured shape the flip is at
  **0.037129 EUR/kWh**.

- **`execution_target`** in the diagnostics economic block — one entry per planned
  run, and the contract a future Stage B will be written against. **Consumed by
  nothing.** Three properties are the point, and each was a defect waiting to
  happen:

  - **Two boundaries, two fields.** `battery_target_kwh` is at the battery;
    `grid_target_kwh` is at the meter and is present only for a net export. The
    existing per-run `energy_kwh` changes meaning with the action, and on the live
    installation 1.3 kW of intended export needs **2.2 kW** of battery against
    0.9 kW of house load — a consumer handed one generic figure would command 1.3
    and deliver 0.4.
  - **Absolute instants.** `window_start` / `window_end` / `stale_after`, never
    horizon indices. An index moves every quarter, which is exactly what made the
    beta.16 Activity log repeat itself.
  - **Identity that survives replanning.** `plan_id` is `(intent, start instant)`,
    so a run keeps its identity as its remaining energy shrinks; `revision`
    increments only when the target moves beyond one state-space bucket, so
    floating-point drift cannot cause control jitter.

  `intent` is `grid_charge`, `serve_load`, `net_export` or `hold` — separating a
  load-serving discharge from a net export, which the action label only half does.
  There is deliberately **no `curtail_pv` intent**: no actuator can decline
  production, and offering one would advertise a capability that does not exist.

- **`realized`** in the same block — what today actually cost, from measured flows
  at the prices recorded for the same intervals. Import cost, export revenue, net
  cash flow, both grid energies, battery movement, and load avoidance.

  **No new storage.** The evidence was already being recorded per interval and per
  day: house baseline, production, state of charge, and grid import and export.
  This is a multiplication over data already on disk, so the storage version is
  **unchanged**.

  **Deliberately not published: `trade_profit_eur`.** Attributing a discharged
  kilowatt-hour to a particular earlier charge needs an inventory convention —
  weighted average, first-in-first-out — and a battery has no physical ordering
  that makes either true rather than conventional. Beside figures that are
  measured, such a number would borrow a precision it has not got.

  Energy already in the pack is **opening inventory of unknown provenance** and is
  never priced. There is no cost basis anywhere, and a structural test proves the
  optimizer cannot import the module at all — "never sell below what this cost" is
  economically wrong, because energy that cost 0.20 is a sunk cost and selling it
  at 0.18 is correct when it makes room for something cheaper.

### Removed

- **The hold-end terminal floor.** The dynamic battery reserve is now the only
  physical floor the economic optimizer is given.

  The old rule ended the horizon no lower than doing nothing would have. That
  reads like a rule against dumping the battery, and it is not one. With no
  surplus production ahead, "doing nothing" is a *flat* line, so the requirement
  became **"never end lower than you are now"** — a prohibition on net discharge.
  When the most valuable quarters of the day are the last ones visible, selling
  into them ends lower, so it did not sell.

  It also **ratcheted**. The floor was recomputed from the current state of charge
  at every refresh, so a charge raised it, the next refresh inherited the raised
  value, and the pack was locked out of late value for the rest of the day. Rolled
  forward across an evening the enforced floor climbed **19.5 → 20.5 → 21.5 →
  22.0 kWh** and stayed there.

  Measured on a 19-quarter horizon ending in four quarters at 1.20 EUR/kWh from
  19.5 kWh:

  | | cost | sold into the peak |
  |---|---|---|
  | the old floor | **+0.87 EUR** | 1.17 kWh |
  | the reserve alone | **−5.52 EUR** | 8.29 kWh |

  Rolled forward over fourteen quarters of an evening peak, the old floor sold
  **0.000 kWh** into the dearest quarters and *bought* 0.450 kWh inside them; the
  reserve alone sells **6.665 kWh** and buys nothing.

  **What replaces it: nothing.** No continuation value, no salvage term, no
  boundary bridge, no second floor. The requirement it was standing in for already
  existed and is authoritative — the pointwise dynamic reserve, enforced at
  **every** interval rather than only at the end. The reason that is sufficient is
  a fact about the forecasts rather than a hope: the reserve's own demand forecast
  legitimately outlives the price horizon, because production is forecast for
  today *and tomorrow* while prices are only priced as far as they have published.
  On the live installation that is **143 reserve intervals against 47 priced
  ones**, so the requirement is at its most substantial exactly where the prices
  stop — 15.7 kWh in summer and 19.4 kWh in winter, against a 4.25 kWh configured
  floor. Energy above the requirement is discretionary by construction, and the
  objective is now free to trade it.

  An earlier investigation reached the opposite conclusion, and the mistake is
  worth recording because it is easy to repeat: its harness passed a **constant**
  reserve. A flat floor has nothing holding the tail of the horizon up, so removing
  the terminal bound appeared to empty the pack — dumping that the real pointwise
  profile prevents. Both the sweep and a mutation test now use the real recursion
  over demands that extend past the prices.

  **Safety: no new violations.** Across 200 seeded adversarial worlds — randomised
  price levels, production, load, publication time and forecast error, rolled
  forward with the optimizer and the scorer on separate information sets — the
  total reserve shortfall is **identical** to the old rule's, to the kilowatt-hour.
  Every remaining shortfall belongs to a world that starts *below* a saturated
  requirement, where no terminal rule can help and all candidates behave alike.
  Economically the same sweep gives the old rule **+39.694 EUR** of total regret
  against an oracle and the reserve alone **−19.629 EUR**; they choose identically
  on 175 of 200 worlds, and on the three where the old rule comes out ahead it does
  so by at most **0.4542 EUR**.

  **Where it loses, stated plainly.** The old floor is not worse everywhere. On a
  summer evening peak *with tomorrow's prices already published*, it finishes
  **0.63 EUR ahead** over fourteen quarters — it sells 3.843 kWh into the dear
  quarters against 4.318 kWh, and the extra it holds turns out to be worth more
  than the sale. Being able to see past the peak is exactly the case where "hold
  something back" is sound advice, and the sweep agrees: the old rule wins 3 of 200
  worlds. What it cannot do is tell that case apart from the one where the peak is
  the last thing it can see, and there — tomorrow unpublished, the ordinary
  situation every evening before publication — it pays **+3.7701 EUR against
  −4.0894**, having sold **nothing** into the peak and bought 6.835 kWh inside it.
  A rule that is right when it can see ahead and badly wrong when it cannot is not
  a rule worth keeping over one that is close to right in both.

  A boundary bridge — a floor at the reserve's own requirement at the price
  boundary — was tested as a candidate and is **bit-identical** to having no
  terminal floor at all, on every case tried. It is not adopted, because a second
  constraint that restates an existing one is a second place to keep correct.

### Changed

- **The terminal instrumentation is absent rather than zero.**
  `terminal_plan_cost_eur`, `terminal_plan_import_kwh`,
  `terminal_near_field_cost_eur` and `terminal_first_run_changed` are now `null`.

  They priced the removed constraint by re-solving with it relaxed. With no
  constraint the relaxed solve *is* the desired solve, so the difference would be
  identically zero — and publishing a zero would say the constraint is free, which
  is a different claim from there being no constraint. The fields are kept so that
  documents written by beta.16 and beta.17 still read back with the values they
  recorded; nothing is migrated to make old and new look continuous.

  A **fourth solve is no longer performed**, which is where the release's solve
  time comes back from.

### Unchanged, and re-verified

Import valuation still uses the source's all-in purchase price; export still uses
the reconstructed return price with the configured feed-in adjustment and VAT only
when enabled. Production opportunity cost is still priced through forgone export
revenue — the crossover is measurable at 0.18 EUR/kWh — and **no explicit term was
added**, because that would double-count. Remaining production is still read per
quarter. Today-plus-tomorrow semantics, the reserve model, Safety Buy, the bucket
selector, the beta.15 clamp and mode refresh, and the beta.16 Activity behaviour
are all untouched.

**13 entities, `Economic Action` at exactly 8 attributes.** Everything added is
diagnostics or one option.

Also pinned this release: both live physics cases. 3.7 kW of battery charging
against 1.1 kW of house and 0.63 kW of production draws **4.170 kW** at the meter;
2.2 kW of battery discharge against 0.9 kW of house delivers **1.300 kW** of export
while 1.3 kW of discharge delivers only 0.400.

### Verification

Tests **2817 → 2940**. Mutations **147 → 167** across four suites, zero
survivors.

**Three solves per refresh instead of four**, and that is measurably cheaper rather
than notionally so. Measured on one machine against the fourth solve reproduced
exactly as beta.17 performed it: **307 ms → 224 ms**, so 83 ms and 27 % of the
solve work per refresh goes away. Table build 13.1 ms; the realised layer 0.100 ms
per day. No new state dimension, no history replay.

The terminal removal carries its own evidence: seven regressions on a horizon whose
reserve outlives its prices, nine mutations including restoring the old floor and
flattening the reserve to a constant, a seven-scenario deterministic campaign, and
the 200-seed adversarial sweep above.

## [1.0.0-beta.17] - 2026-08-22

**beta.16's first live day produced four things that looked like defects in the
optimizer. Measured properly, three were defects in what beta.16 said about
itself, and the fourth was a number beta.16 had documented incorrectly.** The
objective is unchanged, the terminal condition is unchanged, and no rule was added
to any decision the search already makes.

One thing does change what the optimizer decides: it can now use the whole
inverter.

### Changed

- **The battery can reach its configured power.** A quarter-hour at 5 kW is
  1.1859 kWh at the pack, which is 4.744 of beta.16's 0.25 kWh state-space
  buckets — so four buckets were reachable, five needed 5.27 kW, and **the top
  5.13 % of the inverter was unusable in both directions**. It is now reachable
  exactly: 5.0000 kW charging and discharging.

  The fix is a *rounding* of the bucket rather than a refinement of it — divide a
  maximum-power quarter into a whole number of buckets — and that distinction is
  why it is affordable. beta.16 costed the refinement (0.25 → 0.10 kWh: reaches
  only 4.64 kW and takes 461 ms instead of 80 ms) and rejected it correctly, then
  drew the wrong conclusion. Rounding costs nothing: the example installation
  now solves on **34 states instead of 40**, slightly faster, and because the
  bucket is still constant within a solve every surviving move is still exactly
  linear — the invariant the whole pricing table rests on is untouched.

  **Nobody's installation gets worse.** The bucket is chosen by a search under
  three hard constraints: neither direction may lose representable power, the
  bucket must stay between 0.15 and 0.40 kWh so energy resolution cannot collapse,
  and the state count may grow by at most a tenth. Across fourteen
  configurations — 10 to 50 kWh, 3 to 20 kW, 85 % to 95 % efficiency, symmetric
  and asymmetric power — **twelve improve and two keep the beta.16 lattice
  unchanged.** A 22 kWh / 5 kW pack is one of the two: the obvious alignment would
  take its charge side to exactly 5 kW while pushing its discharge side from
  5.1 % short to 10.0 % short, and that trade is refused rather than taken. Which
  rule produced the lattice is published, because two installations can now
  legitimately differ.

  Worth €0.08–0.33 on a short expensive window, measured.

  **Expect a small discontinuity in your history across this upgrade.** Where the
  lattice changed, economic energies and euro figures are quantised on a slightly
  different grid, so a plan from before and a plan from after can differ by up to
  one bucket — about 0.30 kWh on the example installation — for no reason other
  than the grid. Stored documents are **not** rewritten to hide it: the bucket has
  always been recorded, and beta.17 records the rule and both directional peaks
  beside it, so a figure can be interpreted in the terms it was computed under.
  Making old and new values look continuous would be a fabrication.

- **An Activity line says which boundary each figure belongs to.** The live line
  read:

  ```
  export to the grid 0.95 kW, 0.27 kWh during 18:30-19:30
  ```

  Every number in it was true and the sentence was still misleading: 0.95 kW was
  the **battery** in the first interval, 0.27 kWh was what reached the **meter**
  across the whole run, and the remainder covered the house. A reader who
  multiplies gets nonsense; a reader who does not still cannot tell which is
  which. It now reads:

  > plans to export to the grid during 18:30-19:30: 0.95 kW average (0.95 kWh
  > from the battery), of which 0.27 kWh reaches the grid and the rest covers the
  > house.

  The mean power is used rather than the first interval's, so the arithmetic
  closes. Every beta.16 anti-spam property is unchanged: one announcement per run
  within a quarter-hour of its start, no repetition, no back-dating, at most one
  entry per refresh, advisory wording throughout.

- **The terminal condition's cost is no longer reported as money.**
  `terminal_protection_cost_eur` is now `terminal_plan_cost_eur`, and it says in
  the payload what it is: a *whole-horizon plan* difference, not realised cost.

  The rename is the fix for a real reporting defect. The live installation
  reported about €3.9 and it read as €3.9 lost. But a plan is rebuilt every
  quarter-hour and only its **first interval** is ever executed, so a difference
  in the tail is discarded before it can happen. Rolling the horizon forward —
  re-plan each quarter, execute one interval, roll the state through the same
  physics — the released rule and every alternative to it land within **€0.10 per
  day** of each other. The figure overstated by roughly fortyfold.

  Two honest figures replace it: **`first_run_changed`**, which is whether the
  bound altered the interval about to be executed, and `near_field_cost_eur` over
  the first hour. On one synthetic shape the bound does reach the next interval
  with a single day of prices and does not with two — and the whole-horizon figure
  is identical either way, which is exactly why it could not answer the question.

### Added

- **`horizon.tomorrow_prices`, `horizon.reserve_basis` and
  `horizon.bridge_requirement_kwh`** — the pre-publication regime, made
  measurable and consumed by nothing.

  `tomorrow_prices` comes from what the source has published. There is no
  publication time anywhere in this integration and there must not be: whether
  tomorrow is visible is a fact about the data, and answering it from the hour of
  the day would break on the first day the source is late.

  `reserve_basis` is Phase 7's own verdict on its tail, and it is the reason a
  terminal condition exists at all. The reserve's recursion starts from zero
  deficit at its last interval, so **its requirement decays to the configured
  floor plus one interval's demand at whatever point the forecast stops** — 4.72
  against a 4.40 kWh floor, in summer and winter alike — and it reports
  `truncated` to say so. A reserve that asks for almost nothing at midnight cannot
  protect the night after it.

  `bridge_requirement_kwh` asks the same recursion what tonight's end would need
  if the forecast ran a day longer. It is published to be read rather than obeyed,
  because the answer rules itself out as a constraint: **15.7 kWh in summer, 33 to
  61 kWh in winter, against a 22 kWh pack.** A bound larger than the battery is
  not a bound.

- **`solver.max_representable_charge_kw` and `..._discharge_kw`**, beside the
  configured limits and the rule that chose the lattice. beta.16 published only
  the larger of the two, which on a 15 kWh / 7.5 kW pack read 7.4620 kW — half a
  per cent short of nameplate and entirely reassuring — while concealing a
  discharge side that reached 6.5666 kW. The asymmetry reaches **29.7 %** on a
  3 kW installation, so beta.16's "roughly five per cent, in both directions" was
  this installation's number and not a general one.

- **`pv.remaining_today`** — the sum of the remaining quarter forecasts the plan
  was actually built on, with a tolerance. Published to be compared against the
  production source's own remaining-today figure: a difference beyond tolerance
  points at the site selection or the interval mapping rather than at either
  forecast. The quarter-level series stays authoritative, because an aggregate
  cannot say *when* production arrives and when is most of what the optimizer
  needs.

### Fixed

- **A flexible-load entity missing at startup no longer warns.** Home Assistant
  brings integrations up in an arbitrary order, so the configured EV sensor is
  routinely absent for the first refresh or two after a restart, and the warning
  described the startup sequence rather than the configuration. It now logs at
  debug for the first three refreshes, and warns immediately if the entity was
  readable and then disappeared.

  **The safety rule is untouched:** a missing reading is `None` and never zero,
  baseline learning pauses from the very first absence, and the rejection reason
  and the invalid-interval count are unchanged. Only the log line moved.

### Unchanged, and verified as such

The four behaviours that were in doubt are now regressions rather than arguments.
Each was suspected of being a defect on the live installation; each is the cost
objective doing its job:

- **Sale timing is jointly optimal over quantity, power, quarter and household
  avoidance.** Given four dear quarters that can absorb the energy, all four run
  at the largest representable power. Given only *one*, an earlier sale into a
  moderate window becomes rational — a single quarter can only carry one
  quarter-hour of power. Given only 2 kWh, it serves the house rather than
  exporting, because 0.25 avoided beats 0.20 earned. With import at 0.50 and
  export at 0.08, less than a third of what the battery gives up reaches the grid.
- **A losing round trip is refused.** Buy at 0.20, sell at 0.15, rebuy at 0.25:
  no trade. Replace the middle with a genuine 0.60 peak and it trades hard. Import
  is an all-in price and export is a compensation, and every euro in the payload
  reconciles against that asymmetric pair per interval.
- **A reserve-driven buy stops at the requirement.** At requirements of 8, 12,
  15.5 and 19 kWh from a 5 kWh start, peak state of charge lands on the
  requirement with an overshoot of **+0.00 kWh** every time — never the 22 kWh
  ceiling. "Safety buy" remains a *label*, attributed by re-solving with the
  reserve relaxed; there is no separate mechanism, and none is needed because
  reserve feasibility already outranks cost lexicographically.
- **The reserve is obeyed at every interval.** A requirement spiking to 18 kWh in
  mid-horizon is met exactly while the surrounding intervals sit far lower. A plan
  checking only its endpoint would sail through it.

Also unchanged: **the terminal condition**, on the evidence above. **Phase 7** — no
change to `reserve.py`; the bridge figure is a caller-side measurement using the
existing three-argument entry point. **13 entities**, 12 sensors and 1 select, with
`Economic Action` still carrying exactly 8 attributes. **Zero actuation** —
`CONTROL_EXECUTION_AVAILABLE` remains False, `PERMITTED_SERVICES` is still three,
the service callers are unchanged, and there is still no export, curtail, Force
Export, Force Import or PV Switch primitive. The **beta.15 clamp** and its
immediate mode refresh. Every **beta.16** reporting and Activity property.

No season flag, no publication clock, no maximum-power rule, no
one-trade-per-day rule, and no headroom rule was added. Each would be a weaker
restatement of something the search already proves exactly, and a weaker
restatement can only disagree with the optimum.

### Storage

`FORECAST_STORAGE_MINOR_VERSION` **1.6 → 1.7**, additive with two renames:
`tpc`/`tpi` become `tplc`/`tpli`, and `tfrc` is new. **The reader accepts both
spellings**, so a beta.16 document loads with every figure intact, and a beta.15
document still loads with the newer fields absent rather than invented. No
config-entry migration, no option change, no learning-history reset.

### Verification

Tests **2715 → 2817**. Three new files: the lattice guarantee, the rolling-horizon
harness and the behaviour proofs. Mutations **139 → 147** across four suites, zero
survivors.

The rolling harness is the one that matters, and it is the slowest thing in the
suite by design — it is the only test that can tell a plan-level artefact from
realised money, which is the distinction beta.16 got wrong.

## [1.0.0-beta.16] - 2026-08-22

**The optimizer's decisions were right; the numbers it published about them were
not.** A full-horizon diagnostics download made four things read as defects that
were not defects at all — and hid two that were. beta.16 makes the reporting true
and stops the Activity log repeating the same plan every quarter of an hour.

The optimizer's objective is unchanged. **The terminal condition is deliberately
unchanged**; what it costs is now measured and published instead.

### Changed

- **A charge run now says where its energy came from.** "charged 4.48 kWh" read as
  "bought 4.48 kWh". It was not: most of it was the sun, and the
  `grid_import_kwh` printed beside it was **site** import including house load —
  a third quantity again. Every run now also reports
  `marginal_grid_import_kwh`, `marginal_grid_export_kwh` and a `charge_source` of
  `production`, `mixed` or `grid`.

  Exact, not apportioned: the optimizer already computes each interval's idle
  counterfactual, so what a run *caused* is a difference rather than an estimate.
  The boundary for "production" is one state-space bucket, below which a grid
  contribution is unrepresentable and claiming one would be over-claiming.

- **`expected_value_eur` per run is now `net_cash_flow_eur`, and there is a real
  economic figure beside it.** The old field was a negated cash flow with no
  counterfactual, so every charge run was negative *by construction* — and a
  discharge that exactly covered house load read `0.00` while avoiding the entire
  import bill. `marginal_cost_eur` is what the run cost against leaving the
  battery alone through the same intervals. **Negative means it saved money.**

- **The hold baseline prices the same physical world the plan does.** It used to
  freeze the battery, so the baseline *sold* the surplus production the plan was
  held to *bank* by the terminal bound, and stored energy carries no price. The
  published gain was understated by roughly the export value of everything
  absorbed. Both are now priced on one ambient trajectory — the same walk the
  terminal bound already used, so there is a single definition of "doing nothing".

  The objective never read this figure, so no plan changes; only what is reported
  about it.

- **Run count and switch count are now both visible.** Seven runs read as seven
  trades; the switching fee had been charged three times. One physical discharge
  carries both the `discharge` and `export` labels as house load rises and falls
  beneath it — the label flips, the direction does not. Each run now reports its
  `direction` and whether it `charged_switching_fee`, and each plan reports
  `direction_changes`.

- **Solar absorption no longer splits one paid charging campaign.** A sunny
  quarter inside a charging window draws nothing extra from the grid, so it is
  ambient — but it used to count as plain idle, which **broke the run**, and the
  next purchasing quarter paid `minimum_trade_gain_eur` again. On a partly-sunny
  cheap afternoon a single campaign could pay several fees.

  Absorption is now transparent to a charge campaign, and to nothing else: it *is*
  a charge, so it cannot continue a discharge run, and a **true** idle interval
  still breaks a run exactly as before.

  This one does change the chosen plan, and it is the only change in this release
  that does.

- **Activity announces a run once, when it is about to happen.** This was the
  worst of it. The live log showed:

  ```
  11:45 -> charge 11:45-15:00
  12:00 -> charge 12:00-15:00
  12:15 -> charge 12:15-15:30
  ```

  Technically honest and unreadable. Three causes, all fixed: the run's identity
  was keyed on a horizon index that advances every refresh while a run is under
  way; midnight rebased every index by a whole day with no change in meaning; and
  the figures were bucketed and hashed, so a hundredth of a kilowatt across a
  boundary spoke while a fifth inside one stayed silent.

  A run is now identified by `(direction, start instant)` — immune to horizon
  shifting, to midnight, and to a label flipping mid-discharge. It is announced on
  the first refresh within **one planning interval** of starting, and then stays
  silent. Content is compared against the announced value with deadbands taken
  from existing constants rather than invented percentages: one state-space bucket
  of energy, the smallest power the device accepts, one planning interval of time.

  A run that materially changes gets one `changed`; one dropped before its window
  opens gets one `cancelled`; one whose window elapses gets one `ended`. A run
  whose window has already closed is **never** announced retrospectively. At most
  one entry per refresh, and a run already under way after a reload gets exactly
  one line.

- **`cancelled` is now an advice event rather than an execution event.** beta.14
  classified it as execution, on the reading that cancelling is something done to
  a command in flight. Withdrawing *advice* that never began is plainly advice, and
  the one-message-per-run design has to be able to retract an announcement or
  leave it standing as a lie. `started` remains the sole execution kind and is
  still refused outright.

### Added

- **`terminal_protection_cost_eur` and `terminal_protection_import_kwh`.** The
  terminal condition — end the horizon no lower than doing nothing would have —
  stops the optimizer emptying the pack in the last priced interval merely because
  nothing after it is priced. It does that job. It is also not free: on a
  synthetic two-day shape it cost €1.77 and forced 9.49 kWh of grid import that a
  plan seeing one more day would not have bought, and its signature is a
  maximum-power purchase in the final quarters.

  A fourth solve with the bound relaxed to the configured floor now prices it,
  exactly as the reserve's own protection cost has been priced since beta.14.
  **The bound itself is unchanged and the published plan is the bounded one** — the
  figure exists so a decision about it can rest on live evidence rather than on a
  synthetic shape.

- **`max_representable_power_kw` in the solver diagnostics.** Roughly five per cent
  of nameplate peak power is unreachable in both directions: a 5 kW charge for a
  quarter is 1.1859 kWh DC, which is 4.744 state-space buckets. Four buckets need
  4.216 kW and are reachable; five need 5.27 kW, which the clamp reduces, so the
  move is correctly discarded.

  Quantisation, not a clamp fault and not a configured limit. Published so it is
  visible and cannot silently worsen. **Not fixed in this release, deliberately:**
  refining the grid costs solve time as the inverse square of the bucket, and the
  targeted alternative breaks the linearity invariant the per-delta pricing table
  rests on — for a few per cent of peak power in the rare case where power binds.

- **`marginal_*` figures on every interval**, from which every run figure sums. No
  apportioning anywhere.

### Unchanged, and verified as such

- **The optimizer's objective and its decisions.** Two behaviours that were in
  doubt are now regression-tested rather than argued:
  - with 20 kWh of forecast production arriving and 7 kWh of headroom, the plan
    buys **nothing** from the grid at 0.10 EUR/kWh — and forbidding grid charging
    changes the answer by **€0.0000**. Remove the production and it immediately
    buys at 7.4 kW. No "reserve room for the sun" rule was added, because the cost
    objective already expresses it exactly;
  - given eight candidate cheap quarters of which only two are cheapest, it
    exports first to *make* headroom and then buys at the largest representable
    power in **exactly those two quarters**. Energy, power and quarter selection
    are jointly optimal; no maximum-power rule, no single-window rule, no
    one-trade-per-day rule, and no season rule.
- **The terminal condition**, as above.
- **Phase 7.** The dynamic reserve is consumed exactly as before.
- **The beta.15 safe-discharge clamp** and the beta.15 immediate mode refresh.
- **13 entities**, `Economic Action` with exactly 8 attributes, no new sensor and
  no new setting.
- **Zero actuation.** `CONTROL_EXECUTION_AVAILABLE` remains **False**,
  `PERMITTED_SERVICES` is still three, the service callers are unchanged, and
  there is still no export primitive, no PV Switch, no Force Export and no Force
  Import.
- **No publication-gap hedge was added.** No clock rule, no Frank-specific timer.
  A horizon holding only today's prices already ends at the hold endpoint, so the
  terminal condition is the hedge — now with its cost visible.
- **Raw quarter prices remain the only economic input.** No derived zone or
  optimal-period entity exists to consume, let alone is consumed.

### Storage

`FORECAST_STORAGE_MINOR_VERSION` **1.5 → 1.6**, additive: economic snapshots gain
`tpc`, `tpi` and `dc`. A beta.15 document reads back with every other field intact
and the new ones absent rather than invented. No config-entry migration, no
learning history reset.

### Verification

Tests **2628 → 2715**. Two new files: the reporting corrections and the
announcement policy. Fourteen new mutation tests, 139 across all four suites, zero
survivors.

Zero actuation is proved at runtime as well as structurally: eight consecutive
quarter-hours with both opt-ins on, in `active` mode, with real registered
handlers for all three permitted services — the plan available, Activity lines
filed, no line repeated, and not one service call. A test that proved silence
while the plan was unavailable would prove nothing, so the positive half is
asserted first.

The announcement policy is exercised against fixed instants — the module reads no
clock of its own, and a structural test enforces that — so every case including the
ten-refreshes-during-a-running-charge regression is deterministic.

One implementation defect was found and fixed during the work, by an existing
test: the first version of the absorption change let a sunny quarter continue a
*discharge* run, which would have suppressed the fee a genuine reversal owes.

## [1.0.0-beta.15] - 2026-08-22

**A discharge that is too big for the house is now made smaller instead of
refused.** Before this release, a recommendation to discharge 1.1 kW into a house
absorbing 0.99 kW produced `inhibited` / `would_export` and no discharge at all.
It now produces a 0.8 kW command — the largest the meter says can be absorbed
without pushing energy onto the grid.

Nothing about export safety was weakened, and nothing became executable.
`CONTROL_EXECUTION_AVAILABLE` remains **False**.

### Changed

- **`would_export` clamps a non-exporting discharge instead of refusing it
  whole.** The order is fixed and each step matters: measure the absorbing
  capacity at the meter, take the configured margin off the **capacity**, clamp
  the requested command to what remains, quantise **downwards** to a helper step,
  then recompute the commanded energy. On the live case that is
  `0.99 → 0.891 → 0.8 kW`; the 0.9 kW step is rejected because it would exceed
  the margined bound.

  The clamp lives *upstream* of the gate rather than inside it. The gate still
  never scales a command — it is handed one that is already safe, and passes it.
  That keeps the one rule this layer has had since Phase 4: the safety layer may
  only ever **subtract**.

- **`would_export` still refuses, and refuses exactly as it did.** When no
  representable command survives the clamp, the *original unreduced request* is
  passed to the gate, which refuses it whole with the same reason and the same
  figures as beta.14. Reducing it to zero inside the clamp would have moved the
  refusal into the wrong module and reported the wrong cause.

  Nothing representable survives when the site has no absorption, when it is
  already exporting, when the safe power falls below the device's two-step
  minimum, when the meter is missing or stale, or when any other gate condition
  refuses first.

- **`eligible` now means "a safe command remains", not "the requested command was
  safe".** A safely reduced command is `eligible`, not `inhibited`. That is the
  semantic change, and it is the one worth reading twice: the state answers
  *would something safe happen*, and the diagnostics say how much it was reduced.

- **The safety bound has exactly one definition.** `safe_discharge_power_kw` is
  what the clamp reduces to *and* what the gate checks, so the number a command
  was reduced to and the number it is judged against cannot drift apart. Two
  expressions of one safety bound is one too many — the same reasoning that made
  `split_grid_energy` the sole grid-residual authority in Phase 8.

- **The commanded energy is recomputed from the reduced power**, over the same
  duration. `allowed_energy_ac_kwh` is untouched, so the energy given up appears
  in `undelivered_energy_ac_kwh` — 0.075 kWh on the live case. The duration is
  **not** extended to compensate: it is a dead-man margin rather than a delivery
  window, and stretching it would outlive the planning interval the next refresh
  supersedes it in. The cutoff, the action and the energy-limit flag are all
  untouched: this is a reduction, never a substitution.

- **The export-check diagnostics report every stage.** `requested_power_kw`,
  `absorbing_capacity_kw`, `safety_margin_percent`, `safe_capacity_kw`,
  `safety_limited`, `limited_power_kw`, `final_command_power_kw`, the three meter
  readings the bound came from, the `inhibit_reason`, and the ordering rule
  spelled out. Three powers rather than one, because a single
  `commanded_power_kw` could not distinguish a command that was never limited
  from one reduced to exactly the bound. `DeviceCommand` gains
  `requested_power_kw` and `safety_limited` beside it.

### Fixed

- **A Phase-4 safety *policy* that was deliberately conservative, not a beta.14
  defect.** The wholesale refusal has been the behaviour since Phase 4 shipped in
  beta.8. Phase 8 made its practical cost visible: a `make_headroom`
  recommendation — sell or discharge now to leave room for forecast production —
  was repeatedly refused outright whenever household load was modest, which with
  low load could persist for hours.

  Two of the three real diagnostics samples recorded in `test_export_capacity.py`
  now yield a safe reduced command (0.3 kW and 0.6 kW) where beta.14 refused them
  outright. The third, taken while the site was already exporting a kilowatt of
  sunshine, is still refused. That change of historical behaviour is intentional
  and is pinned in that file rather than left to be discovered: each surviving
  command sits strictly below the *measured* absorbing capacity, which is the
  property that made the refusal safe and keeps the reduction safe.

- **The export-check diagnostics block had no test at all.** A pre-existing gap,
  and the reason a rename inside it could have shipped silently. Its key set is
  now pinned.

- **Changing the control mode is re-evaluated immediately again.** Selecting a
  mode used the *debounced* refresh, which carries a ten-second cooldown. Once
  that timer was armed — by a quarter-hour tick, say — a mode change applied the
  mode but deferred the re-evaluation to the end of the cooldown, so the published
  Control State could sit up to ten seconds behind the control the user had just
  operated.

  Now the undebounced `async_refresh`, for exactly the reason
  `AlphaEmsCoordinator._handle_started` already gave for the startup path: a user
  pressing a control is the last thing that should be rate-limited against a
  background timer. The mode was never lost — only its re-evaluation was late.

  This surfaced as an intermittent test failure rather than a report, because the
  symptom depends on whether the cooldown happened to be armed. The regression
  now arms it deliberately, so it fails every time against the debounced form
  instead of once in a while: verified 10/10 failing before the fix and 100/100
  passing after.

### Unchanged

- **The Phase-8 optimizer.** The desired plan, the capability plan, the reason,
  the capability gap and every euro figure are byte-identical across two refreshes
  whose absorbing capacity differs by more than a kilowatt. The safety layer may
  subtract capability; it does not reach backwards into the planner.
- **The Phase-8 `export` action is still advisory and still has no actuator.**
  The clamp exists so grid export does *not* occur, so it cannot be the vehicle
  for an action that wants it. `gap_reason` still reports `no_primitive`, and
  `economic_value_forgone_eur` still reflects the missing export primitive
  honestly. No Force Export, no Force Import, no PV Switch, no new service caller
  — `PERMITTED_SERVICES` is still exactly three and the two callers are unchanged.
- **The reserve and the floor.** The configured minimum state of charge, the
  cutoff, `allowed_energy_ac_kwh` and every Phase-4 device constraint bound a
  clamped command exactly as they bound an unclamped one. `would_export` is the
  last condition evaluated, so every higher-priority refusal still wins.
- **The 10 % export margin**, its default, and its absence from the options form.
  No new setting. The margin was audited and found to be applied in the right
  place — to the capacity, before any rounding.
- **Entity count: 13.** No new entity, no new attribute, no new Activity line.
  Activity remains about economic-plan changes and reads nothing from the safety
  layer.
- **Both storage versions.** `DeviceCommand` is diagnostics-only; nothing here is
  persisted, and no migration is involved.

### Verification

- Tests **2479 → 2628**. One new file, `test_safe_discharge_clamp.py`, with 113
  tests: the bound's single definition, the live case and its companion, the
  only-ever-subtract invariants swept over a grid of capacities and requests, the
  energy bookkeeping, every surviving refusal, the low-load ladder, meter-noise
  stability, and the whole pipeline driven through the real coordinator.

- **Sixteen new mutation tests**, all killed. Removing the margin, applying it to
  the command instead of the capacity, rounding the safe command up, rounding it
  to nearest, skipping the clamp, clamping above the request, raising a
  sub-minimum command to the device minimum, keeping the stale commanded energy,
  extending the duration to compensate, clamping on an absent meter, deleting
  `would_export`, bounding the clamp by forecast house load, bounding it by a
  planned residual, treating the desired export as executable, letting the clamp
  reach back into the planner, and flipping the release barrier.

- **The sign question was asked directly** rather than reasoned about: the same
  magnitude presented as export never yields a larger bound than as import, and a
  *charging* battery is never credited as absorption.

- **Cost: 2.3 microseconds per refresh** — 0.16 µs for the bound and 2.2 µs for
  the clamp, against a 185 ms Phase-8 solve. No second solve, no I/O, no
  event-loop work. The control context is now assembled once and the single
  changed field replaced, so the bound and the gate provably describe the same
  instant.

- **No hysteresis mechanism was added, and the measurements say none is needed.**
  ±150 W of noise around the live working point moves the command between four
  adjacent steps, every one of them below the bound. The `eligible`/`inhibited`
  boundary sits at 222 W of absorption — 768 W below that working point — so
  flipping across it takes a load switching off, not meter noise. And the existing
  write cooldown already rate-limits any restart to one planning interval while
  exempting every reduction.

## [1.0.0-beta.14] - 2026-08-21

**Alpha EMS now works out what it would do with your battery to save money, and
still does nothing.** A new sensor reports the action it wants, the action
implemented actuators could produce, and the reason nothing is sent. Every figure
beta.13 published for the same inputs is unchanged.

If your battery recommendation, planned power, usable energy, dynamic reserve or
control state changes after this upgrade, that is a bug. Phase 8 Stage A decides;
executing a decision is Stage B, and none of it is in this release.

### Added

- **Economic Action**, one new sensor. Its state is the **desired** action —
  `hold`, `charge`, `discharge`, `export`, `curtail_pv` or `safety_buy` — and
  `capability_action` beside it is what actuators that actually exist could
  produce. Both, always: a state reading `export` with no way to tell whether
  anything could happen would be worse than no state at all.
  `execution_blocked_reason` is the third fact, and while the release barrier
  stands it is the only value it can take.

  Sensor count goes from eleven to twelve; entity count from twelve to thirteen.
  Nothing else moved.

- **A finite-horizon optimizer**, solved by backward induction over
  `(interval, energy bucket, run state)`. The objective is the pair
  `(reserve violation, economic cost)` compared **lexicographically**, so reserve
  feasibility dominates economics without a second mechanism and without a mode
  switch: when no violation is avoidable the first term ties and the order becomes
  pure cost. There is no fallback, and that is the point — an earlier draft
  degraded to a profit solve once the reserve was unreachable, which meant a
  deficit made the optimizer *freer* rather than more careful.

- **Two solves, not one solve and a downgrade.** `desired` optimises over every
  action the physics allows, including export and photovoltaic curtailment, for
  which no actuator exists at all. `capability` is a separately computed plan over
  the actions that do have a primitive. Keeping them apart is what lets the
  optimum stay undistorted by which actuators happen to exist, and what makes
  `economic_value_forgone_eur` — the euro cost of the missing primitives —
  meaningful rather than tautological.

- **Safety buy is a label, not a mechanism.** A third solve, with the reserve
  relaxed to the configured floor, is compared against the desired plan: the
  charging that disappears is the charging the reserve was responsible for. No
  price threshold could make that distinction, because a cheap interval and a
  reserve deadline coincide constantly.

- **A terminal condition that forecasts nothing.** `E(n) >= E_hold(n)`, where
  `E_hold` is the Phase-3 hold trajectory — the plan may not leave the battery
  worse off than doing nothing would have. Stored energy is assigned **no price**,
  so no claim is made about prices after the horizon; the bound exists only to
  stop the optimizer emptying the pack into the last priced interval because the
  data ran out. It is a bound rather than a prohibition: the action space is
  continuous in buckets, so the evening sale still happens and only its final
  depth is limited.

- **A precomputed physics table, measured from the clamp.** Every reachable
  transition is built once per refresh by asking `battery.apply_request`, so the
  optimizer performs **no efficiency arithmetic at all** and no hardware limit is
  ever compared against a second time. The two conversion ratios are *measured*
  from a calibration probe rather than derived from
  `round_trip_efficiency_percent`, which is why they agree with the simulator to
  fourteen decimal places instead of to within a modelling assumption.

- **Every euro figure comes from grid AC energy, without exception.**
  `import_price × grid_import_kwh − export_price × grid_export_kwh`, with the
  residual split supplied by `battery.split_grid_energy` and by nothing else. Each
  interval and each run carries all six energies separately — one DC, two
  battery-side AC, two grid-side AC and the curtailment — because a euro figure is
  only meaningful against the boundary it was measured at.

- **`minimum_trade_gain_eur`, the single economic knob.** Charged once per
  discretionary battery-action *run* inside the objective, which is why the run
  state is a dimension of the search. It suppresses the micro-cycle a per-kWh cost
  cannot — a tenth of a kilowatt-hour at a wide margin still earns only a few
  cents — and it is emphatically **not** a degradation model. Reserve-protection
  charging still happens below it, with no exemption rule, because reserve
  feasibility already has priority.

- **Two explicit opt-ins, both default off**: charging from the grid, and selling
  from the battery. Unlike the execution enable, both are offered in the options
  form, and the difference is that both change the *published plan*: turning grid
  charging on moves the action, the value forgone and every per-run figure, in a
  release that sends nothing.

- **An `economics` options page**, the fourth. Three fields, flat keys, and the
  same merge-from-existing-options rule as its three siblings, so editing a
  threshold never disturbs a source selection.

- **An `economic_plan` diagnostics section**, the twentieth. A dict key rather
  than a list entry, so the sixteen-entry ceiling every list in the payload is
  held to is untouched. At most eight planned runs, each with all five energy
  boundaries; never the per-interval trajectory, which would be a hundred and
  ninety-two rows and which, truncated, would read as a short horizon rather than
  as a clipped payload.

- **Grid limits, stated as unknown.** The integration has no way to learn a
  connection or contractual limit, so the advisory peaks in provenance are bounded
  by the inverter and the battery only, and the payload says out loud that a
  reported peak may exceed what the connection can carry. Executing nothing is
  what makes that safe.

- **An Activity surface**, one logbook line per material change. Filed against the
  entity as well as the domain, so it appears on the sensor's own history.
  Change-triggered on a *coarse* fingerprint — the action, the window, and the
  power and energy rounded to material thresholds — so ninety-six refreshes
  against an unchanged answer produce one line and a plan that shifts by a watt
  produces none. It is **write-only**: nothing in the integration subscribes, no
  figure is derived from it, and an installation without the recorder produces
  identical numbers.

  The four kinds it can emit all describe *advice*: `planned`, `changed`, `ended`
  and `refused`. The two that describe execution, `started` and `cancelled`, are
  refused outright while the barrier stands — a line reading "charge started" on a
  release that sends no command would be a lie about the hardware, and that is the
  one failure mode this surface must not have.

- **Economic evidence**, a fifth change-fingerprinted snapshot family. Scalars
  only, and it exists for one reason: prices, load, production and the reserve are
  already persisted, so the arithmetic is reproducible — but a threshold the user
  changed, or an opt-in they turned on, lives in the config entry, which keeps no
  history. Turning grid charging off would otherwise make every earlier plan
  unverifiable.

- **Measured grid import and export are now recorded per interval** in the
  learning store, alongside load, production and state of charge. Read by nothing
  in this release. Phase 9 needs measured grid flows to score a plan against what
  actually happened, and a scoring pass cannot be built retroactively over history
  that was never kept.

### Changed

- **`charge` means buying from the grid.** The economic action `charge` and the
  `allow_grid_charging` opt-in refer specifically to Alpha EMS *choosing to
  purchase* energy. They are not about energy moving into the pack.

  **Physical battery charging from ambient production is not an economic charge
  action.** A charge whose grid import does not exceed the idle baseline draws
  nothing from the meter — it is the same ambient behaviour the Phase-5 simulator
  models as `absorb_surplus` — so when production naturally enters the battery
  while Alpha EMS takes no economic action, `Economic Action` reads **`hold`**. It
  creates no economic action run, pays no `minimum_trade_gain_eur` switching cost,
  needs no opt-in, remains part of the physical trajectory, and can still create
  future economic value through the energy it stored.

  The permission is now measured against the idle baseline in **both** directions,
  exactly as the export side already was. This is a ratified refinement of the
  approved Phase-8 contract, not a preference: see *Fixed* below, where the
  direction-only reading made the release non-functional in its default
  configuration.

- **The terminal bound is reproduced on the solver's own state space.** HoldPolicy
  remains the conceptual counterfactual, but the enforced bound is the
  idle-with-absorption endpoint expressed on the same bucketed grid and physical
  model the optimizer searches over, and reachable by construction. What is
  published is what is enforced, and `terminal_basis` reads
  `hold_trajectory_end_on_bucket_grid` so the continuous reference value can never
  be silently confused with the bucketed constraint.

  A ratified refinement of the approved Phase-8 contract, which specified the
  continuous `plan.reference.end_energy_kwh` literally. A terminal requirement the
  solver's state space cannot represent makes an otherwise valid sunny horizon
  artificially infeasible; the regression proving both halves of that is retained.
  The user's configured floor is unmodified either way.

- **The reserve requirement is quantised *up* to a 0.25 kWh bucket** for planning,
  and capped at the pack. Up, because protecting at most one bucket too much is
  the safe error while ignoring up to one bucket of shortfall is not — and because
  a requirement on a bucket boundary, with every state also on one, makes a
  sub-bucket violation **unrepresentable** rather than merely ignored. The
  measured state of charge snaps *down*, and the user's configured floor is
  quantised **not at all**: it is enforced by the clamp, and moving it is exactly
  what Phase 7 exists to refuse. `quantisation_margin_kwh` publishes the bound.

- **Forecast-history storage minor version 1.4 → 1.5**, additive. Partitions gain
  `eco` and index rows gain `ecofp`. **Learning-store minor version 2.3 → 2.4**,
  additive: day records gain `gi` and `gx`. A document written by any earlier
  release reads unchanged, and an installation without battery planning writes
  neither.

### Fixed

- **Two defects found by this release's own test suite, both of which made the
  default configuration non-functional on any sunny day.** They are two halves of
  one mistake: the optimizer's "do nothing" and the simulator's "do nothing" were
  not the same trajectory.

  The charge permission was measured on *direction* alone, so absorbing production
  the house could not use required the grid-charging opt-in — off by default. With
  it off the model believed the pack never absorbs anything. The terminal bound,
  meanwhile, came from the continuous hold trajectory, which does absorb. On a
  four-interval sunny horizon the bound therefore sat above every reachable state,
  every state was infeasible, and the whole plan reported `available: false` — under
  the reason `economic_horizon_empty`, about a horizon that was four intervals
  long. A wrong reason is worse than an unused one, so
  `economic_terminal_unreachable` now exists as a named guard even though the clamp
  makes it structurally unreachable.

- **The export permission leaked into the capability plan.** Measured on direction
  alone, unavoidable photovoltaic spill made every sunny state illegal, which
  silently collapsed the desired plan onto the capability plan and reported a value
  forgone of zero. Battery-caused export is now measured against the idle
  baseline. On the eight-interval fixture the two plans separate correctly
  afterwards: €2.0897 desired against €0.2741 achievable, €1.8156 forgone.

- **`capability_gap_reason` reported a spurious `forecast_infeasible`** whenever
  the desired action was labelled `safety_buy` and the capability action was a
  plain `charge` — the same charge, in the same intervals, for the same reason.
  The two are now compared on the underlying *direction*.

- **A 670 ms solve.** `split_grid_energy` was called once per state transition,
  roughly nine hundred thousand times for one refresh. The AC energies for a given
  change in stored energy are identical from every bucket, because the clamp
  rejects any move it had to reduce — so the per-interval outcomes are now
  precomputed by bucket delta, thirty-four thousand calls instead. All three
  solves over a full ninety-six-interval day now take about 185 ms, on top of a
  14 ms table build, in the executor.

### Verification

- Tests **2256 → 2479**. Six new files: the model and its hand-computed
  arithmetic, the action vocabulary, the published surface, the evidence layer, the
  phase boundaries and the mutations.

- **Every euro figure in the load-bearing tests is recomputed by hand.** The
  eight-interval fixture is sized so the arithmetic can be done on paper: four
  cheap intervals then four expensive ones, one kilowatt of house load, no
  production. Doing nothing costs €0.50 exactly; buying and load-shifting costs
  €0.2259; buying and selling earns €1.5897 — each asserted against a sum computed
  from the per-interval grid energies rather than against the plan's own total.

- **Thirty-four mutation tests**, each a plausible refactor rather than an
  absurdity. Five of them were real mistakes made and caught while building this
  phase: the charge permission on direction alone, the terminal bound left
  unclamped, the export permission on direction alone, the reserve falling back to
  a profit solve, and the capability gap compared on the raw action.

- **The safety ordering is proved to be lexicographic rather than steep.** Avoiding
  a one-bucket shortfall is made to cost over a thousand euros and is still
  chosen, so no finite weight a reviewer might write can reproduce the behaviour.

- **The boundary contract has a test that a plausible total cannot pass.** Changing
  the round trip from 90 % to 80 % moves the DC movement behind a commanded AC
  discharge and leaves the priced grid quantity alone; if the two were ever
  confused, that test fails at 80 % while passing at 90 %.

- **Stage A's zero-actuation promise is enforced statically**, in the same style as
  the Phase-3, Phase-4 and Phase-7 boundary tests: neither Phase-8 module imports
  Home Assistant, a source, a store or the control layer; neither calls a service;
  neither names an inverter helper, a flash-backed register or a grid-rate
  actuator; the permitted-service set is still exactly three; and
  `next_activity`'s signature is pinned to three arguments so an execution event
  cannot be logged without a visible decision.

- **Performance is guarded.** A ninety-six-interval solve is asserted to complete
  well inside the refresh budget, so the 670 ms regression cannot come back
  silently.

## [1.0.0-beta.13] - 2026-08-21

**Alpha EMS now works out how much energy the battery ought to be holding, and
still does nothing differently because of it.** A new sensor reports the
requirement; the recommendation, the planned power, the usable energy and the
control state are exactly what beta.12 published for the same inputs.

If your battery recommendation changes after this upgrade, that is a bug. Phase 7
identifies need. Deciding what to do about it — buying at a cheap hour, holding,
selling, or a safety buy — is Phase 8, and none of it is in this release.

### Added

- **Dynamic Battery Reserve**, one new sensor, in **kWh**. It answers a single
  physical question: how much stored energy must be present so the battery never
  runs short of the net demand it can physically serve, over the forecast horizon.
  The state of charge that implies travels as an attribute, because energy is the
  quantity the model conserves and a percentage is a reading of it.

  Entity count goes from eleven to twelve. Nothing else moved.

- **A backward recursion with the configured minimum as its base case.**
  `R[n] = floor`, then `R[i] = max(floor, R[i+1] + demand(i) − credit(i))`. Both
  terms are read as the energy difference `battery.apply_request` produced, so the
  module performs **no efficiency arithmetic at all** — the AC-to-DC direction is
  not merely tested but unrepresentable, and the discharge power limit is applied
  by the clamp rather than copied.

  Demand above what the inverter could deliver in a quarter-hour raises no
  requirement, because it is grid demand whatever the state of charge. It is
  reported separately instead.

- **The requirement is not monotone, and it is not the peak.** It is low while
  replenishment is imminent and high once it has passed. At midday on a sunny day
  the answer is the floor and the *peak* is the coming night — publishing the peak
  would reserve energy the sun is about to supply, and at a cheap overnight hour it
  would tell a later phase to buy kilowatt-hours it does not need.
  `peak_required_reserve_kwh` is kept as a diagnostic and is never the reserve.

- **Two counterfactuals, published every refresh**, so the one assumption this
  phase makes is measured rather than argued:
  `required_same_interval_only_kwh` (the requirement if forecast surplus cannot
  replenish the battery across intervals) and `required_pv_blind_kwh` (no
  production at all). `replenishment_dependency_kwh` is the difference between the
  first and the authoritative figure — on a sunny midday it is large, and that is
  the signal the figure beside it is optimistic.

- **A `reserve` diagnostics section**, the nineteenth. A dict key rather than a
  list entry, so the sixteen-entry ceiling every list in the payload is held to is
  untouched. No per-interval array appears anywhere: a hundred and ninety-two
  requirements truncated to sixteen would read as a short horizon rather than as a
  clipped payload.

- **Reserve evidence**, a fourth change-fingerprinted snapshot family. Scalars
  only. It exists for one reason: both forecasts are already persisted, so the
  arithmetic is reproducible — but capacity, the floor, the power limits and the
  efficiency live in the config entry, which keeps no history. Raising a minimum
  state of charge would otherwise make every earlier belief unverifiable.

### Changed

- **The "same-interval PV netting only" decision is superseded.** Forecast surplus
  may now offset accumulated deficit across intervals, capped by the inverter's
  charge power, converted at the charge boundary, floored so it can never exceed
  the deficit it repays, and flagged when capacity would have prevented it.

  This is arithmetically equivalent to assuming forecast surplus becomes usable
  future battery energy, and it is a **forecast rather than an observation** — it
  does not prove the real inverter will store that surplus. It is documented as
  superseded rather than quietly replaced, because without it the requirement
  degenerates to *all* remaining net demand to the end of the forecast: a figure
  that grows when the forecast horizon lengthens, and therefore a property of the
  forecast rather than of the battery. On the example installation that
  degenerate figure is 21.3 kWh against a 22 kWh pack, on a sunny August day with
  30 kWh of production forecast.

  `pv_absorption.modelled` is recorded beside the requirement and read by nothing.
  On the example installation it flipped from true to false inside fifteen
  minutes because a dispatch began, while both forecasts stood still — so a
  requirement that consulted it would have jumped for no physical reason, and an
  earlier belief would not be reproducible.

- **Forecast-history storage minor version 1.3 → 1.4**, additive. Partitions gain
  `rsv` and index rows gain `rsvfp`. A document written by any earlier release
  reads unchanged, and an installation without battery planning writes neither.

### Fixed

- **A pre-existing test defect, not a product one.**
  `test_solcast_capability_recovery` read diagnostics on the real clock after
  driving a refresh on a frozen one, so `pv.forecast_today` was looked up by a date
  the driven refresh had never produced a forecast for. The two agreed only while
  the real date happened to be the driven one: the file passed on the day it was
  written and began failing two days later. Both clocks are now pinned to one
  instant. No assertion was weakened.

### Verification

- Tests **2087 → 2256**. Five new files: the reserve model and its oracle, the
  published surface, the evidence layer, the mutations and the phase boundaries.

- **The definition is proved against an independent oracle rather than restated.**
  For six horizon shapes, starting at the requirement is handed to the Phase-3
  simulator — which applies every limit through the clamp and imports nothing from
  the reserve — and the pack touches its floor without crossing it while the only
  grid import is the demand the inverter could never have delivered in time. One
  step below the requirement, import strictly increases. Those tests pass only
  with surplus absorption modelled, and needing that flag *is* the proof of what
  the figure assumes.

- **Twenty-three mutation tests**, each a plausible refactor rather than an
  absurdity. Three of them were real mistakes made and caught while building this
  phase: publishing the peak as the requirement, measuring the capacity bound as a
  cumulative excursion (which labelled a correct answer a lower bound), and
  fingerprinting the answer instead of the inputs (which stored a document every
  quarter-hour and broke the rule that an unchanged refresh costs no I/O).

- **The blindness contract is enforced in three layers**: the signature of
  `build_reserve` is pinned to limits, a floor and demands; no identifier naming a
  price, a control mode, a dispatch state, absorption, Excess Export or Peak
  Shaving appears anywhere in the calculation; and `reserve` is now on the
  price-neutrality module list, a guard that existed before this module did.

### Unchanged

- `CONTROL_EXECUTION_AVAILABLE` is still `False`. Zero new service callers, and a
  reserve shortfall in `active` mode still issues no command at all.

- **`battery.py` is not modified.** The tripwire asserting that `dynamic_reserve`
  does not exist is still green, so this phase is structurally incapable of raising
  the floor the policy obeys. `build_plan` still calls `static_reserve`, and
  `effective_min_soc_percent` still equals the user's configured minimum.

- No config-entry version change, so nothing to migrate. No new configuration
  option: the existing minimum state of charge remains the one hard floor.

- The learning store is untouched at schema 2.3.

### Known limitations

- **The requirement is a point estimate with no margin for forecast error.**
  `ForecastUncertainty` exists and stays deliberately unread — widening a plan by
  measured error is Phase 9. On the example installation the measured load bias
  is currently *negative*, meaning the model under-predicts, so the requirement may
  be biased low. The figure and the diagnostics both say so.

- **On a persistently non-absorbing installation** — Excess Export or Peak Shaving
  left enabled — the authoritative figure is indefinitely optimistic, because
  forecast surplus structurally never reaches the battery.
  `required_same_interval_only_kwh` is the applicable figure there. Phase 7 never
  substitutes it automatically: doing so would make the requirement depend on a
  live control flag and stop it being reproducible.

- **Winter behaviour is designed and labelled but unobserved.** With no surplus to
  credit the requirement is the whole horizon's net demand, `horizon_basis` reads
  `truncated`, and the figure is a lower bound. That is honest and it cannot be
  confirmed against a real December before December.

- The forecast and the measured production still sit on different, undeclared
  electrical boundaries. The requirement inherits that ambiguity; it is recorded,
  not corrected.

- Unrelated and retained rather than fixed here: the `pv.mapping` block reports
  `rows_received 96`, `rows_mapped 48` and `rows_out_of_range 96`, which looks like
  a merged per-day counter double-counting across two days. It is a report rather
  than a calculation, affects no value, and belongs to Phase 5.

## [1.0.0-beta.12] - 2026-08-20

**Alpha EMS now knows what electricity costs, and does nothing differently
because of it.** Prices are read, normalised, cross-checked, reported and stored
as evidence. No price value reaches a battery decision, a policy, a simulation or
a command — and that is enforced structurally rather than by comparing behaviour.

If your battery recommendation changes after this upgrade, that is a bug. It
should read exactly as it did before prices arrived.

### Added

- **Quarter-hour import, wholesale and export prices**, read from a Frank Quarter
  Prices integration you have already installed and selected. Both published days
  are re-read every refresh and mapped onto the same chronological interval
  identity load and generation already use, so 92-, 96- and 100-quarter days are
  handled by measurement rather than assumption.

- **Three prices, and only one of them is a measurement of the same kind.** The
  source publishes a wholesale price and an all-in purchase price per interval. It
  publishes **no export price at all** — the upstream endpoint has no such field —
  so the export figure is *reconstructed* from the wholesale price plus the
  adjustment configured on the source's own entry, and every interval carries a
  label saying which rule produced it.

  The asymmetry is load-bearing rather than pedantic. Sourcing markup plus energy
  tax is a fixed **0.129 EUR/kWh floor** on the import side and absent from the
  export side, so on a negative wholesale interval **importing still costs money
  while exporting earns a negative amount**. Import and export are not two signs
  of one number, and no single price field can answer both questions.

- **A price block in diagnostics** — eighteen sections now. Counts, coverage,
  edges, both cross-checks, the horizon, the capability probed now *and* as
  recorded at the last refresh, and the reason the next day is absent. Never the
  price series itself: ninety-six values truncated to the payload's sixteen-item
  ceiling would read as a short day rather than as a clipped payload.

- **Price evidence in the existing forecast store**, change-triggered by content
  fingerprint. Four floats an interval — wholesale, its tax, the all-in import
  price and the reconstructed export price — plus the two fixed components once
  per day with a flag if they ever vary within one.

  There is deliberately no outcome half. A price has no "what actually happened"
  to be scored against; it *was* the price. What cannot be recovered afterwards is
  **which future prices were visible when a plan was made** — they get revised and
  republished, so a later phase reading today's series has no way to tell what
  nine o'clock knew. That hindsight bias can only be avoided in advance.

- **An economic price horizon**, defined now so a later phase inherits one
  definition rather than inventing its own: the end of the last interval in the
  *contiguous* run of known prices. Contiguity is deliberate — knowing prices on
  both sides of a hole is not knowing them continuously — and intervals beyond a
  gap stay visible in their own count rather than disappearing.

### Changed

- **`_entry_loaded` is deleted**, along with the `ConfigEntryState` import that
  existed only to serve it. That probe asked whether a consumed integration's
  config entry was `LOADED`, and it was the cause of the beta.9 defect: an
  integration's usability has nothing to do with which phase of setup its entry
  happens to be in when you look. A test now asserts the symbol appears nowhere in
  the package, so reintroducing the pattern means reintroducing the import.

  `frank_available` is established from facts instead — an entry selected, that
  entry present, the price entities resolvable through the registry by unique id,
  their state readable.

- **Entities are resolved by unique id, never by name.** The source builds every
  unique id as `{entry_id}_{key}` and documents that as a stable contract, so
  resolving through the registry isolates the selected entry *by construction* —
  a Dutch and a Belgian entry can never be combined — and survives you renaming
  the entity. No entity id is hard-coded anywhere.

- Forecast-history minor version `1.2` → `1.3`, a backward-compatible addition.
  Every earlier document reads unchanged and nothing is migrated or discarded.

- The economics guard is widened from two decision modules to four. With a real
  normalised price series in the build, the interesting claim is no longer "no
  optimiser has been written" but "the data exists and still cannot reach a
  decision".

### The publication gap is normal operation

Between market midnight and the next day's publication — normally around 13:00 to
14:00 market time — a healthy installation reports **today complete and tomorrow
absent**. That is the source working exactly as designed, and it is reported with
its own reason rather than as a fault. Treating it as one would mark every
installation degraded for a good part of every day.

Three outcomes stay distinguishable, and only the source's own availability
signal separates them:

| Signal | Next-day entity | Meaning |
|---|---|---|
| `off` | unavailable | **normal** — not published yet |
| `on` | unavailable | abnormal — the source claims a day it is not carrying |
| `on` | available, empty | abnormal — claimed and empty |

Alpha EMS draws **no** conclusion from the clock, in either direction:
publication can be late, and if the source already reports the day before 13:00 it
is consumed. Market timezone is recorded as context and decides nothing.

The midnight rollover is the source's to perform. There is no copy operation on
this side, no retained stale day, and no synthesised day-after-next.

### Verification

Tests **1940 → 2087**.

The primary fixture is a **captured live contract** from a running installation,
headed with the source version, commit and capture date. It keeps the fields Alpha
EMS deliberately does not read — `duration_minutes` and `per_unit` — and tests
assert they stay unread, because a fixture holding only what the parser wants
cannot catch a parser reading the wrong thing. That is exactly how the beta.10
defect shipped.

What that fixture proves is stated precisely and not overstated: it proves Alpha
EMS reads *the shape that was observed*. It does **not** prove Alpha EMS reads the
source — CI cannot see that repository. Only the runtime cross-check, comparing the
current interval against the two figures the source publishes, can fail when the
*source* changes, and that is the check that runs on your installation.

Nineteen mutation tests, each a plausible refactor rather than an absurdity. The
one worth naming: on the captured installation `feed_in_adjustment` and
`sourcing_markup_price` are **the same number**, so reaching for the wrong one
reconstructs the export price correctly and passes every check including the live
cross-check. Only synthetic fixtures that keep the three components distinct can
catch it, so every synthetic block does.

Everything the live capture could not reach is covered synthetically and labelled
as such, never upgraded to live-verified: the unpublished next-day shape, an hourly
source, 92- and 100-quarter days, Home Assistant running outside the market
timezone, an explicit upstream feed-in field, and two-country isolation.

### Unchanged

No new entities. No new configuration options — the two feed-in settings are read
from the source's own entry rather than duplicated here, because the return-price
figure on your dashboard is derived from them and a second copy would drift. No
config-entry version change, so nothing to migrate.

Obtaining prices calls **no service at all** — not "no forbidden service", none.
Both days come from published entity state, so the permitted service-caller set is
untouched and there is no call site through which Alpha EMS could make the source
fetch. That is structural, not a promise.

Execution remains structurally unavailable: `CONTROL_EXECUTION_AVAILABLE` is
still `False`, ownership is still unproven, `SHADOW` writes nothing and `ACTIVE`
cannot execute. A fully healthy price source driven through `ACTIVE` is asserted
to produce zero service calls. The meter-based export rule is still the sole
export basis.

Both known findings stand: the small energy-balance boundary residual is still a
limitation with no tolerance widened, and the +1394 W gross-fault sample is still
recorded and still not a control input.

### Known limitations

- **Coverage below 1.0 is normal for some installations, not a fault.** The source
  publishes a *market* day — midnight to midnight in the market's own zone — while
  Alpha EMS plans a Home Assistant civil day. If you run Home Assistant outside
  the market timezone those are different spans, so part of your local day is
  priced by a market day that may not be published yet. It is reported, never
  repaired by extrapolation.

- **Freshness is observed, not reported.** The source does not publish its own
  last-update instant on any entity, so what Alpha EMS records is when the state
  machine last wrote. A different fact, and labelled as the different fact it is.

- The source refreshes at second 3 of each quarter and Alpha EMS reads at second
  5. A two-second margin against a network fetch, so a slow refresh means reading
  the previous quarter's series. Harmless here — mapping is by instant, so a stale
  read is an older series rather than a misaligned one — and recorded in
  provenance so a later phase does not assume the current quarter is present.

## [1.0.0-beta.11] - 2026-08-20

**Hotfix: Solcast site discovery found nothing on an account with two sites.**
beta.10 fixed the capability check, and this fixes the layer immediately behind
it. Diagnostics reported the source usable *and* discoverable while showing
`site_count: 0` and `no_solcast_sites_discovered`, so the site selector never
appeared and planning stayed PV-blind.

### Fixed

- **The diagnostic response was read at the wrong nesting level.** Both Solcast
  actions wrap their result: `query_forecast_data` returns a list under `data` and
  `diagnostic` returns a mapping under it. beta.10 unwrapped the first and read the
  second at the top level, so every field came back absent at once — no sites, no
  estimate key, no version, no API figures. That "everything empty simultaneously"
  pattern is the signature of looking in the wrong place rather than of a source
  with nothing to say, and it is now recorded as a named `response_shape` so a
  future change of convention cannot present the same way.

  The flat shape is still accepted. It costs one branch and it means a future
  convention change degrades rather than silently losing PV entirely.

- **Why the tests missed it.** The Solcast fake was written from a human-readable
  transcription of a diagnostics download rather than from the raw action response,
  so it reproduced the parser's own assumption and could only ever confirm it. The
  fake now returns the wrapped shape with the full live field set — including
  fields Alpha EMS deliberately does not read — so the whole suite exercises the
  real response.

### Verification

Tests 1897 → **1940**. New coverage for the response shape itself, and for the
site-identity rules that have to survive it: one site through nine, two sites
sharing a display name, unicode and blank names, source ordering, renames, and
capacity changes. Plus mutations for the wrong nesting level, unwrapping a list as
a payload, treating empty discovery as success, storing display names as identity,
and mislabelling the aggregate versus per-site query mode.

End-to-end: sites discovered → selection resolved and persisted → rows mapped →
the battery simulation receiving production, with `intervals_pv_aware > 0` and
`forecast_pv_kwh > 0`. beta.10's live diagnostics showed both at zero, which was
correct given zero sites and is what this asserts is no longer the case. The
PV-blind path is asserted unchanged for installations without a forecast.

### Unchanged

No new entities, no new configuration options, no storage or config-entry version
change. Execution remains structurally unavailable — `SHADOW` writes nothing,
`ACTIVE` cannot execute, and that is re-asserted with a fully recovered source and
PV-aware planning in place. The export check remains the meter-based rule alone.
Both known findings stand: the small energy-balance boundary residual, and the
+1394 W gross-fault sample.

## [1.0.0-beta.10] - 2026-08-20

**Hotfix for a live beta.9 defect: the PV forecast never started.** On a real
installation, after a full Home Assistant restart, Alpha EMS refused to read a
Solcast source that was demonstrably working — the site selector never appeared in
the options form and planning stayed PV-blind. Every restart reproduced it.

### Fixed

- **Solcast capability was decided from something unprovable.** beta.9 required
  the Solcast config entry to be in state `LOADED`. Solcast registers its actions
  at component level, so they are visible while its config entry is still setting
  up — and Alpha EMS takes its first refresh during its own setup, which can win
  that race. One diagnostics download therefore reported both actions registered
  *and* the entry not loaded, captured in a single call.

  That state was never load-bearing. Calling a registered action is safe by
  definition, and a failure was already caught and reported as a failed call
  rather than guessed at in advance. So `entry_loaded` is **removed** rather than
  forced true, and capability now comes from facts that can be demonstrated: an
  entry is selected, the stored id names an entry that exists, and the two
  read-only actions are registered.

  `solcast_entry_not_loaded` is replaced by `solcast_entry_not_found`, which is
  provable — Solcast removed, or removed and re-added under a new id. A missing
  *diagnostic* action is now named separately from a missing *query* action,
  because one costs the site list and the other costs the forecast.
- **A reading taken during setup could stand for a quarter of an hour.** Refreshes
  are driven by the quarter-hour tick rather than an interval, so anything read
  before the sources had published held until the next boundary. A refresh now
  also runs once Home Assistant reports itself started, after every integration
  has had its chance to load.

  This is also why the battery plan reported `missing_soc` beside a live state of
  charge of 96 %. The refusal itself was right — with no state of charge there is
  nothing to apply the model to — but it should not have been unrevisitable.
- **The one-time site-membership write reloaded the entry from inside a refresh.**
  Writing the options fires this entry's own update listener, and doing that
  inline tore the coordinator down halfway through the refresh that had just
  resolved the answer. The write is deferred and re-checks before writing, so a
  user answering the question themselves is never overwritten by a default
  resolved from discovery.
- **Diagnostics could contradict itself, and now cannot.** `solcast_available`
  asked whether the entry was loaded and answered at download time, while the `pv`
  block carried a capability from the last refresh — two definitions and two
  instants, printed as though they described the same thing. There is one
  definition now, the capability block is probed live, the last refresh's snapshot
  is kept beside it under its own name, and the refresh instant is published. An
  invariant test asserts the pair the user saw is unrepresentable.

### Not a defect

`pv.actual_today.intervals_recorded: 0` immediately after a restart is expected: no
complete quarter had elapsed, and a partly observed quarter cannot be recorded
without inventing the unobserved remainder. Both cases now have tests, so which is
which is asserted rather than argued.

### Unchanged

No new entities, no new configuration options, no storage or config-entry version
change. Execution remains structurally unavailable, `SHADOW` still writes nothing,
and `ACTIVE` still cannot execute — asserted again from the recovery path, driving
a recovered source through active mode and confirming zero service calls. No
mutating Solcast action exists anywhere in the package. The two known findings
stand: the small energy-balance boundary residual is still a limitation with no
tolerance widened, and the +1394 W gross-fault sample is still recorded and still
not a control input.

### Verification

Tests 1844 → **1897**. Every new test fails on beta.9 behaviour, and the beta.9
probe is reproduced verbatim beside the new one so the disagreement is visible
rather than asserted. Twenty-one mutations shaped like the original mistake —
reinstating the state check, inferring from runtime data, dropping the existence
check, assuming the actions exist, caching the refusal — plus a structural guard
that forbids reading *any* config-entry internals to decide capability, since
inferring it from someone else's setup state is the category error this defect was.

CI green on the release SHA: Lint, Tests, Hassfest, HACS validation.

## [1.0.0-beta.9] - 2026-08-20

**Phase 5: Solcast PV Forecast Integration.** Alpha EMS was completely blind to
the sun. It read your PV sensor for the energy-balance check and nothing else,
which had a visible consequence: on a sunny afternoon it recommended discharging
the battery to cover a load the panels were already covering.

It now reads a forecast from the Solcast integration you already have and nets
expected production against predicted load *before* the battery is asked for
anything. No new policy and no new objective: the existing rule is simply shown
the right number.

**Nothing is polled, and no API allowance is consumed.** Two read-only Solcast
actions, both served from that integration's own cache. Every mutating one appears
nowhere in the source, and a test proves it.

**Execution is still unavailable.** Phase 4's barrier is untouched: no command
reaches your inverter, `active` still cannot execute, and an active-mode refresh
with a forecast in hand still makes exactly zero service calls.

### Added

- **A PV forecast on the existing quarter-hour identity.** Half-hourly source
  periods are split piecewise-constant, so the quarters sum to exactly the period
  energy and no intra-period shape is invented. The period length is *measured*
  from consecutive timestamps rather than assumed — every row this project has
  seen was thirty minutes, which is precisely why assuming it would be untestable.
  Daylight saving needs no special case, because mapping is by instant: the
  repeated autumn hour produces two distinct intervals and the spring gap has no
  rows.
- **One new setting: which Solcast sites are yours.** A Solcast account can hold
  sites that have nothing to do with this system, and folding those into your plan
  would be silently wrong. **Options → Sources** now lists your sites by name and
  asks you to tick the ones that feed this AlphaESS system. On upgrade every site
  found is selected and written down once; a site added later is reported as
  available but never joins your plan on its own. Stable identifiers are stored,
  so renaming a site changes nothing.

  You are never asked which site is AC- or DC-coupled, or which feeds the hybrid.
  Most people cannot answer that reliably, and a guessed answer recorded as fact
  would be worse than the honest unknown stored instead.
- **Measured production, recorded per quarter-hour**, on the same machinery as
  house load and subject to the same coverage rule. A missing interval is missing,
  never zero.
- **Forecast-versus-actual evidence**, with both sides kept raw. Every interval
  carries a code saying why it could or could not be compared — no forecast, no
  reading, night, one declared site quiet, not yet elapsed — because a single
  residual that folds those together is not evidence of anything.
- **Tenth and ninetieth percentile bands at interval resolution.** They cost
  nothing to fetch and cannot be recovered once a day has passed.
- **A `pv` diagnostics section**, and a `pv_aware` attribute on `Battery
  Recommendation` — the one fact needed to read the recommendation that cannot
  live in prose, because prose cannot be automated against.

### Fixed

- **The export safety check was under-protective, and live data caught it.** It
  compared a proposed discharge against your house load alone, which is wrong
  whenever the panels are already covering that load. Three real shadow-mode
  samples show it: at 15:33 the house drew 2071 W against 3132 W of PV, so the
  site was exporting a kilowatt and the absorbing capacity was the 22 W of import
  actually recorded — and the check read 2071 W and passed.

  Capacity is now measured where export is defined: `grid import − grid export +
  battery discharge`. A forced discharge first displaces import and only spills
  onto the grid once import reaches zero, so that expression is the bound, derived
  rather than tuned. Subtracting PV from house load would also have caught all
  three, but the meter needs no PV term at all — no assumption about how your
  arrays are wired, no exposure to the vendor's filter on the PV signal, and no
  daylight rule for a sensor that legitimately reads zero all night. It also
  bounds loads your house-load sensor cannot see, which on this installation is
  about 1.4 kW.

  The check still refuses whole commands and still never scales one. Two
  conditions were *added* rather than replaced — an unreadable meter and a stale
  one both refuse — so it is strictly tighter than before.
- **PV finally has the sanitisers the other sources always had.** It had a bare
  non-negative check and no plausibility ceiling, so a spike to a million watts
  was accepted and inflated the energy-balance allowance — making the check most
  permissive exactly when the entity was most obviously wrong — while half a watt
  of noise below zero was thrown away as unreadable. Both are now the right way
  round.
- **Stale interface wording.** The PV source is no longer described as "recorded
  for the energy-balance check only", and the forecast option no longer says it
  merely validates that the source is reachable.

### Changed

- **The projected state of charge is realistic where your inverter is storing
  surplus, and says so where it is not.** With **Excess Export** on, that feature
  deliberately sends production to the grid rather than the battery — so the
  projection reports itself as a lower bound instead of overstating your battery.
  The same applies while Peak Shaving is on or a dispatch is running. The PV-blind
  disclaimer was made conditional rather than deleted: it exists because a visibly
  wrong figure costs more trust than it buys, and a partly covered horizon is
  still partly wrong.
- **Storage: learning history 2.2 → 2.3, forecast history 1.2 → 1.3.** Both minor.
  Every earlier document is read unchanged and simply written back in the newer
  form; nothing migrates and nothing is discarded. The config entry stays at
  version 2, so no reinstall is needed and no history is lost.

### Not in this release

No prices, no cheap-hour buying, no reserve sized for tomorrow's weather, no
overnight carry-over, no arbitrage, and no self-learning correction of any kind.
Expected production is an input to the plan, never a reason to buy or sell. A
forecast that turned out badly cannot change the next one — asserted both
behaviourally and structurally.

### Verification

Tests 1545 → 1844, including sixteen new mutations that break a Phase-5 invariant
and prove a test notices. Writing them found three real defects, each fixed here:
a hole in the source series silently stretched every row across the gap and
fabricated generation; the selection origin reported a user decision on the very
refresh that had resolved it automatically; and an unreadable Excess Export
boolean was indistinguishable from one switched off, which is the unsafe direction
for the surplus question. A fourth was caught by an existing test the moment the
device read was added — it could take down a whole refresh.

Phases 1 to 4 are asserted unchanged rather than assumed: the whole integration is
driven twice at the same instant, once with a forecast and once without, and every
Phase-1 and Phase-2 figure is compared along with the stored baselines themselves.
`test_pv_independence.py` and `test_stale_zero_pv.py` pass unmodified.

## [1.0.0-beta.8] - 2026-08-20

**Phase 4: AlphaESS Actions & Control.** The integration now builds the complete
path from a battery decision to a real inverter command — translation, every
safety check, the exact helper values in the exact order — and then cannot walk
it.

**No command reaches your inverter in this release.** That is enforced by a
build-time constant, not by a setting: the executor refuses on its own, and a
whole-integration test drives every mode against a healthy control surface and
asserts the count of service calls is exactly zero.

Phases 1, 2 and 3 are behaviourally unchanged, asserted rather than assumed: the
nine existing entities are driven twice at the same instant, once with control
running and once with it off, and compared figure for figure.

### Added

- **Two entities, and only two.** `Control Mode` (`off` / `shadow` / `active`,
  starting at `off`) and `Control State` (`inhibited`, `eligible`, `idle`,
  `off`). Everything the pipeline computes — which parts of your control surface
  were found, what the inverter is doing, the intent, the quantised command, the
  ordered command list, the event trail — is in eight flat attributes and in
  diagnostics. A safety gate with twenty-five ways to refuse must not become
  twenty-five rows on a dashboard.
- **Shadow mode, which runs the real pipeline.** The same translation, the same
  safety gate and the same command planner `active` uses, with nothing written.
  Its verdict is the real verdict, so its diagnostics answer "would this have
  been safe, and what exactly would it have sent". `inhibited` and `eligible` are
  deliberately distinct states: the first means a safety check refused, the
  second that none did and only the release barrier stopped a command.
- **Safety eligibility separated from permission to execute.** Twenty-five
  conditions, none of which reads the control mode — so shadow and active return
  identical verdicts, proven over the full condition table. Authorization is a
  second, narrower stage that can only ever subtract.
- **The gate refuses; it never reduces.** A command that would push energy onto
  the grid is refused whole rather than trimmed to fit the house load. There is
  no magnitude on the verdict at all, so nothing downstream could mistake it for
  a smaller command. A gate that trimmed a request would have made a decision,
  and deciding belongs to Phase 3.
- **Two control settings**, under Options → Control: the command duration (a
  dead-man timeout, not a delivery window) and an export safety margin.
- **Energy-balance instrumentation**, all diagnostics-only: the sign of each
  failure, the mean signed residual, failures and accumulated overshoot per
  power band, and a windowed failure count that can see an alternating fault the
  consecutive counter cannot.
- **A state-of-charge coherence instrument**, also diagnostics-only: over a
  closed interval, did the stored energy move the way the measured battery power
  said it would? It measures what your sensor can actually resolve rather than
  assuming it.

### Honest about what it cannot do

- **It cannot execute, and enabling that later is not a formality.** Nothing in
  the AlphaESS control surface records *who* armed a dispatch — a dispatch set
  from a dashboard and one set by a service call leave byte-identical helper
  values, registers, timers and read-backs. So Alpha EMS cannot prove a running
  dispatch is its own, and matching power, cutoff or duration is not proof: the
  person most likely to have armed exactly the figures Alpha EMS would have sent
  is you, watching the shadow recommendation. That blocks stopping a command
  *and* continuing one beyond a single interval.
- **There is no stop path, deliberately.** A stop whose authorisation cannot be
  established is worse than none, because the next person to read it inherits an
  open safety question dressed as working code.
- **`off` means Alpha EMS attempts no control.** It does not mean your inverter
  reverts. In this release the distinction cannot arise, because nothing here can
  start a dispatch — but it is stated rather than glossed, because a later release
  will have to choose.
- **Nothing today is worth executing anyway.** The shipped recommendation is the
  discharge that covers your predicted load, which a self-consumption inverter
  already does — and does better, because it tracks load continuously while a
  fixed-power command cannot. The pipeline exists so it can be watched for months
  before anything depends on it.

### Changed

- **The energy-balance residual is no longer a candidate control interlock.** An
  earlier design would have blocked control on a gross-fault verdict. Live data
  disproved it: where the house-load figure comes from the inverter's own grid
  register and the balance check reads a separate meter, the residual reduces to
  the difference between those two meters — the battery term cancels identically
  and the state of charge never appears. Two real samples showed it: **+1394 W**
  (12.35× its allowance, an unmetered load) and **−10149 W** (during a 10.18 kW
  charge ramp). Neither is a broken sensor; both would have blocked control.
  **No tolerance was widened and no threshold tuned** — the allowance produces
  exactly the figures it always did, both samples are still labelled gross faults,
  and both still warn. Control simply does not consult them.

### Notes for anyone upgrading

- Nothing is required, and nothing changes until you ask it to. There is no
  migration, no new required setting, and the control mode starts at `off`.
- To watch it: **Settings → Devices & Services → Alpha EMS Manager**, set
  **Control Mode** to `shadow`, and read **Control State** plus the `control`
  block in diagnostics.
- Alpha EMS uses the AlphaESS package's own helpers and its own tested write
  sequence; it never writes a Modbus register directly, and it never writes any
  setting the inverter keeps in flash memory.
- Tests: 1303 → 1545. Nineteen mutation tests deliberately break a control
  invariant and prove a test notices — which is how two gaps in this suite were
  found and closed.

## [1.0.0-beta.7] - 2026-08-20

**Phase 3: Battery Decision & Simulation.** The integration now works out what
the battery *should* do and simulates the consequence.

**It still controls nothing.** No command is sent to the battery, no service is
called, and nothing executes the plan. The recommendation is published so it can
be watched for weeks before any later phase is allowed to act on it, and that is
enforced rather than intended: a test reads the real sources and asserts no
Phase-3 module imports a network client or calls a service.

Phase 1 and Phase 2 are behaviourally unchanged. The learning-history schema
gains one optional array and its *minor* version moves 2.1 → 2.2; the major
version, the forecast-history schema and the config-entry schema are all
untouched, so learned days, forecast evidence, entity IDs and unique IDs survive
the upgrade with no migration and no remove-and-re-add.

### Added

- **Three entities, and only three.** `Battery Recommendation` (`hold`, `charge`
  or `discharge`, with its reason in the attributes, and `unknown` when a battery
  figure is missing); `Planned Battery Power` in kW, positive for charging, and
  labelled as the interval *average* it is rather than an inverter setpoint; and
  `Usable Battery Energy`, the energy genuinely available above the minimum state
  of charge. Everything else the layer computes — the simulated trajectory, where
  the floor would bite, the per-band split, the comparison against leaving the
  battery alone, the projected state of charge — is diagnostics-only. A
  ninety-six-interval plan has no business in an entity attribute.
- **Battery planning settings, in their own Options page.** Usable capacity,
  minimum state of charge, maximum charge and discharge power, and round-trip
  efficiency. A second page rather than five more fields on a form that already
  had thirteen. Every label states which side of the inverter it refers to,
  because entering a manufacturer's AC "usable energy" figure where a DC capacity
  belongs is a five-per-cent error that nothing downstream can detect.
- **Minimum state of charge is a hard floor.** No recommendation and no simulated
  interval ever crosses it. It is kept deliberately distinct from the *policy*
  reserve — identical in this release — so that a later phase can raise the
  reserve dynamically without ever being able to lower the floor the user chose.
- **A recorded state of charge, once per quarter-hour.** The one physical
  observation a battery plan depends on that cannot be reconstructed from
  anything else: a prediction can be recomputed from the stored forecast and the
  stored settings, but where the battery actually was last Tuesday cannot. It is
  additive evidence for a later phase and never a learning input — adding,
  removing or corrupting it cannot move learned days, confidence, the baseline,
  the forecast or any forecast-error figure, and a dedicated test file holds that
  down. Absent on every day recorded by an earlier release, and read as absent
  rather than as zero.
- **A what-if comparison.** Every refresh simulates two futures — the battery left
  alone, and the recommendation followed — and reports the difference. That is
  the shape a later phase will put prices against.

### Honest about what it cannot see

- **The simulation has no solar production term.** Forecasting production is a
  later phase, and inventing one would be exactly the fabrication this project
  avoids. So the simulation answers a narrow question — given the predicted
  household load and no other generation, what happens to the battery — and every
  figure derived from it is labelled a battery-only counterfactual. On a sunny day
  the real state of charge will be higher than the projection and the simulated
  grid import well above reality. **That is why the projected state of charge is
  not published as an entity**; a visibly wrong entity costs more trust than it
  buys. `Usable Battery Energy` and `Battery Recommendation` do not depend on
  production and are unaffected.
- **`Usable Battery Energy` is an upper bound.** A single efficiency figure
  flatters a real inverter at low power, and the inverter's own standby draw is
  not modelled. Both biases point the same way. Neither is guessed at.
- **Nothing here charges the battery.** Every reason to would need information
  this release does not have — surplus production, a price, a storm warning, an
  arbitrage spread — and the inverter already absorbs solar surplus by itself. The
  charge path is fully built, constrained and simulated so later phases have
  somewhere to land, and a test asserts that no policy shipped today uses it.
- **A missing battery figure is reported, never guessed.** Capacity and the two
  power limits have no default, because nothing can derive them. Without them the
  three battery entities read `unknown` and name the figure that is missing;
  learning and forecasting are untouched.

### Fixed

- **`ForecastUncertainty.mae_by_band` was mutable.** The public interface promises
  that everything it returns is frozen and copied, but this was a plain
  dictionary on a frozen dataclass: the reference could not be swapped, while a
  caller could edit a band average in place and pass the altered object on. It is
  now a read-only mapping.
- **A test that could not fail.** `test_the_public_interface_exposes_only_what_it_promises`
  compared a *subset*, so a new public name — or a decision accidentally exposed
  on the interface — would have passed a test whose name says it would not. It now
  compares an exact set over the names the module actually defines.

### Notes for anyone upgrading

- Nothing is required. The integration loads, learns and forecasts exactly as
  before; only the three new entities read `unknown` until the battery figures are
  entered.
- To enable the battery planning: **Settings → Devices & Services → Alpha EMS
  Manager → Configure → Battery planning**. Enter the usable capacity, the two
  power limits, and adjust the minimum state of charge if 20 % is not what you
  want. The entities become live on the next quarter-hour without a restart.
- Tests: 1026 → 1303. Every safety invariant was demonstrated to fail against a
  deliberately broken implementation before being accepted as evidence.

## [1.0.0-beta.6] - 2026-08-20

Closes Phase 2. `beta.5` shipped the forecast evidence layer; its first real
midnight rollover exposed four defects in it, and this release fixes all four,
repairs the record the first one damaged, and proves the whole scoring pipeline
end to end at exact values instead of at tolerances.

Nothing about the forecast itself changes. No threshold, tolerance, weighting or
learning rule was touched, and the four Phase-1 sensors publish identical
numbers. The config-entry schema stays at v2 and the learning-history schema at
v2, so learned days, source selections, entity IDs and unique IDs all survive.
The forecast-history schema stays at major v1 — its *minor* version moves from 1
to 2 for one added optional field — so every prediction and every matched actual
`beta.5` wrote is read back unchanged. No remove-and-re-add, and no battery is
controlled.

### Fixed

- **A missing quarter was read as the meaning of "baseline" changing, and it
  excluded the whole day from every statistic — permanently.** This is why the
  19 August rollover advanced the learning side correctly while
  `Forecast Error Yesterday` stayed `unknown`: the day was matched, then flagged
  `definition_changed`, and a flagged day is never scored.

  The flag is meant to catch a real change of quantity — a flexible-load source
  selected or removed part-way through a day, which makes the morning's baseline
  and the afternoon's two different things that no single prediction can be
  scored against. It was judged from the per-interval flexible-load expectation
  recorded on the day. But that expectation is only written for quarters that
  were actually *accepted*: a quarter that never reached coverage, or that fell
  inside a Home Assistant restart, is never recorded at all and keeps the "no
  flexible load" default it was padded with. On any installation with a charger
  configured, one such quarter therefore looked exactly like the charger being
  switched on mid-day — and a restart is guaranteed to produce one, including the
  restart that installs an update.

  A gap is a gap. The per-interval status codes already describe it precisely,
  and it says nothing whatever about what "baseline" meant. The judgement is now
  made over the intervals that were actually observed, so a day with a data gap
  is scored on the intervals it has, while a genuine mid-day change of
  configuration is still excluded. A day with no observation at all now makes no
  claim either way: it has no comparable interval regardless, and asserting a
  definition change on top of that invents the one reason a maintainer would go
  and investigate.

- **A corrected matching rule now reaches the days already matched.** Matching
  only ever looked at days that had never been matched, so the day the defect
  above damaged would have carried its wrong verdict for as long as the record
  survived. Matching is a pure recomputation from a stored prediction and a
  retained learning record, so a day whose match predates the current rules is
  re-derived — while both of those inputs are still on disk, and never
  otherwise. The predictions themselves are never touched: they are the
  evidence, and only the reading of them is restated. On upgrade this repairs
  19 August in place rather than merely sparing the days after it.

- **A host whose clock ran years ahead deleted every stored prediction array.**
  Retention is measured against a reference clamped to one day past the newest
  recorded day, precisely so a Pi without a real-time clock cannot define "now"
  and take the history with it. The clamp was inert: forecasts were recorded
  before retention ran, so the bogus future day was already inside the set the
  clamp measures against. One refresh under a five-year excursion reduced the
  entire history to daily summaries. The same ordering defect was found and fixed
  in the learning history in `beta.4`; the test that was supposed to cover it
  here exercised the retention function directly and so never touched the path a
  refresh actually takes.

- **`Forecast Error 7 Days` published energy it had not measured.** Until the
  window holds about two full days, the error *rate* is withheld — below that it
  is whichever handful of intervals happened to resolve, and a new
  installation's noise would read as forecast quality. But the two energy totals
  were being dropped to zero along with it, so the sensor advertised
  `predicted_kwh: 0.0` and `actual_kwh: 0.0` beside an `intervals_compared` of
  ninety-six: a claim that the house consumed nothing, from the one sensor whose
  entire purpose is to refuse that substitution. The sample size and both
  energies are facts about the window and are now always reported; only the rate
  waits. A window with genuinely nothing in it reports no energy at all rather
  than zero.

- **Non-finite numbers are refused wherever a document is read.** Nothing this
  integration writes can produce a `NaN` or an infinity, but a hand-edited or
  externally damaged file can, and one would travel through every mean, total and
  forecast into a sensor state — comparing false against every guard that might
  have caught it. Measured energies, predictions, matched actuals and summary
  rows now all reject them as missing data. One damaged summary row no longer
  voids the sound rows beside it.

### Changed

- **Diagnostics explains an excluded day instead of counting it.** A flag count
  says a day was dropped, not why. Each excluded day is now reported with the
  facts that excluded it — its interval count, how much of it carried a valid
  measurement, the timezone its record was written in, its flexible-load total,
  and the baseline definition, shape and timezone of each prediction made for it.
  The list is newest-first and capped; the counts beside it stay complete.
- **Diagnostics and the two sensors can no longer appear to disagree.** The
  rolling statistics in a download are deliberately ungated — a maintainer wants
  the figure whatever its sample size — which meant a payload could show a WAPE
  of 25 % next to an entity reading `unknown` with nothing explaining which was
  wrong. Neither was. The payload now also carries what the entities actually
  publish and the threshold that separates the two.
- **The matching rules carry their own version,** separate from the model
  version, recorded on every daily summary. Two comparisons produced under
  different rules must never be pooled into one error series, and a later phase
  reading the history has to be able to tell.

### Notes for anyone upgrading

- `Forecast Error Yesterday` becomes a real number as soon as one prior day has
  been validated. `Forecast Error 7 Days` waits for about two full days of
  compared intervals, by design, and reports its sample size honestly while it
  waits.
- On the first refresh after the update, a day excluded by the old rule is
  re-matched if its prediction and its learning record are both still retained.
  Diagnostics reports it under `matching.restated_last_refresh`. A day that
  *stays* excluded was excluded correctly.
- Tests: 964 → 1026. Every new regression test was demonstrated to fail against
  the `beta.5` behaviour before the fix and to pass after it.

## [1.0.0-beta.5] - 2026-08-19

The first Phase-2 release: **Load Forecasting & Forecast-Error Logging**.

Phase 1 learned what the house uses and predicted what it will use. Until now
those predictions vanished the moment a newer one replaced them, so the obvious
question -- *was it right?* -- had no answer anywhere. This release keeps the
evidence.

Nothing about the forecast itself changes. No threshold, tolerance, weighting or
learning rule was touched, and the numbers the four existing sensors publish are
identical to `beta.4`. The storage schema stays at v2 and the config-entry schema
at v2, so upgrading preserves learned history, source selections, entity ids and
unique ids. No remove-and-re-add is required, and no battery is controlled.

### Added

- **Immutable forecast records.** Every forecast the model issues is kept
  exactly as it stood at the moment it was made -- the per-quarter prediction,
  which intervals were genuinely modelled and which were extrapolated from a
  neighbour, how many learned days stood behind it, the weekday/weekend
  decision, the confidence at the time, and the version and parameter
  fingerprint of the model that produced it. A record is never overwritten by a
  later one: a prediction that turned out to be wrong is evidence, not a mistake
  to be tidied away.
- **Records are written when the forecast changes, not on every refresh.** The
  Phase-1 model is a pure function of history that cannot change between one
  midnight and the next, so a per-refresh policy would have written ninety-six
  identical copies a day. A content fingerprint reduces that to the two
  predictions that genuinely differ: the one made the day before, and the one
  made on the day itself. Volatile context -- the issuance time, the confidence
  percentage, the energy-balance score -- is recorded on the record but excluded
  from the fingerprint, because the balance score is resampled every minute and
  would otherwise defeat the whole policy. Withheld forecasts are recorded too,
  with the reason: a model that never spoke must not later look like a model
  that was never wrong.
- **Matching against what actually happened.** Once a day can no longer gain
  intervals, the measured **baseline** -- household load minus any configured
  flexible load, the same quantity the model predicts -- is matched to the
  prediction interval by interval. Comparing against raw measured load instead
  would charge the model for energy an EV drew, which is precisely the load the
  baseline exists to exclude. A quarter that was never measured stays missing;
  it is never read as zero consumption, and a day is only ever scored on the
  intervals where a prediction and a trustworthy measurement both exist.
- **Two new sensors, and only two.** `Forecast Error Yesterday` in kWh, signed
  so that positive means the model predicted more than the house used; and
  `Forecast Error 7 Days` as a rolling weighted percentage,
  `sum(|error|) / sum(actual)`. Both read `unknown` until there is something
  honest to report, and neither is an "accuracy" score -- `100 - error` goes
  negative on a bad week and invites comparison with unrelated systems. The
  integration now publishes six entities. Everything else -- the record
  inventory, error broken down by look-ahead, by time of day and by
  modelled-versus-extrapolated interval, the matching health and the storage
  health -- is diagnostics only.
- **Per-interval fill provenance on the forecast.** `filled_intervals` said how
  many intervals were extrapolated from a neighbour but never which, and the
  filling step overwrites the values in place, so the information was destroyed
  at the moment it was created. A per-interval mask now travels with the
  forecast. It changes no predicted value; it exists because comparing error on
  modelled versus extrapolated intervals cannot be reconstructed after the fact
  and would otherwise have to be recovered by running a second copy of the model
  elsewhere.
- **A separate, partitioned, versioned store for the evidence.** A small
  always-loaded index plus one document per calendar month of predicted days.
  Home Assistant rewrites a whole document on every save, so a single year-long
  file would put roughly a megabyte through the disk on each write and would
  lose the entire history to one corrupt byte. Writes are atomic, and the common
  case -- a refresh reproducing the forecast it produced fifteen minutes ago --
  performs no disk access at all. Around 3.5 kB per day, so about 1.3 MB at the
  365-day steady state.
- **Retention aligned with the learning history.** Raw quarter-level evidence is
  kept for 365 days, the same window as the learning data it can be correlated
  with; past that point the inputs behind a forecast are gone, so the raw arrays
  could no longer explain *why* it was wrong. Reduced daily summaries -- about
  200 bytes each, and enough to rebuild the rolling figures -- are kept for
  years.
- **A stable interface for later phases.** `api.py` exposes the current
  forecast, any historical prediction as it was issued, and measured forecast
  uncertainty, as frozen and copied structures. Nothing outside it may reach
  into the storage internals, and a test enforces that statically over the real
  source files.

### Fixed

- **A day-ahead and a day-of prediction could collapse into one record.** The
  fingerprint covered content but not look-ahead, so on a settled household --
  where the model often says the same thing on both days -- only one record
  survived. That left the day-of side of any look-ahead comparison
  systematically empty of exactly the days the model found easy. Look-ahead is
  now part of the fingerprint. It costs nothing in churn, because it is constant
  for a whole civil day.

### Safety

- **Matching is suspended while the learning history cannot be read.** An
  unreadable learning document degrades to an empty history so that setup can
  continue, which is right for availability -- but every interval then reads as
  missing. Matching against that would write immutable records permanently
  asserting that nothing was measured, for days whose measurements are almost
  certainly intact on disk. This is the `beta.4` write-after-failed-read defect
  one layer up, and worse, because these records are final by design. Nothing is
  lost by waiting: matching is a pure recomputation from persisted data, so the
  days simply resolve after a restart that reads the history successfully.
- **Nothing in the evidence layer can fail a refresh.** Learning and both
  forecasts do not read any of it, so a storage failure degrades the evidence
  and leaves the four Phase-1 sensors alone.
- **The clock-excursion and failed-read rules are reproduced, not re-learned.**
  Pruning clamps its reference against known history, so a host without a
  real-time clock cannot define "now" and delete the retention window behind it;
  and a store that could not be read refuses to write for the rest of the
  session.
- **Days whose two sides are not comparable are kept but never scored.** A
  changed timezone, a changed day length, a flexible-load source added or
  removed, or a day with no record at all: the prediction and the measurement
  are both true facts, and only their comparability is void. Index-matching two
  different day shapes would line an 18:00 prediction up against a 17:00
  measurement and look entirely plausible doing it.

### Changed

- The entity contract now documents **six** sensors rather than four. Existing
  entity ids and unique ids are unchanged.

## [1.0.0-beta.4] - 2026-08-19

The final Phase-1 hardening release. Three defects reported from live `beta.3`
operation are fixed, and a full audit of the learning and data foundation found
a further eleven -- including one that could destroy a year of learned history.
**No tolerance, learning threshold or forecast threshold was changed.** Every fix
corrects logic that was already wrong, rather than widening a limit that was
catching something real.

The storage schema stays at v2 and the config-entry schema at v2, so upgrading
preserves learned history, source selections, entity ids and unique ids. No
remove-and-re-add is required.

### Fixed

- **A PV sensor resting at 0 W overnight blocked the energy-balance check for
  the whole night.** The AlphaESS PV template stops republishing while
  generation is zero, so its report age reached three hours and every sample was
  skipped as `stale_source` -- 185 of 189 skips on the example installation,
  while the identity being blocked closed to within 1 W. A PV source whose
  current value is *exactly* zero now takes no part in the timing comparison,
  because the term it contributes to the identity is exactly zero however old
  the reading is. Nothing else is relaxed: a stale positive PV, an unreadable
  PV, and a stale battery, grid or house-load source are all judged as before,
  and there is deliberately no tolerance band around zero. The exemption is
  self-terminating -- a sensor that starts generating publishes a new value by
  definition -- and it can only ever produce a *failure* at sunrise, never a
  spurious pass. Exemptions are counted per entity in diagnostics.
- **Coverage counted intervals that had not happened yet.** Diagnostics divided
  valid intervals by the full civil length of every retained day, including the
  day in progress, so a perfectly healthy installation reported 25 % coverage at
  06:00 and recovered by itself at midnight. Coverage is now measured against
  intervals that have actually elapsed, with finalised days still measured
  against their whole 92/96/100-interval length. The confidence score was never
  affected -- it is computed over learned days only, which are by definition
  finalised -- and it does not move.
- **A retained day with no usable data could distort the weekday/weekend
  split.** A day contributing zero valid baseline intervals still counted toward
  `MIN_DAYS_FOR_DAY_TYPE`, so it could engage the day-type split on the strength
  of contributing nothing, narrow the model to that one day type, and lower
  `model_days` below what the same history pooled would support. Unusable days
  now take part in no decision at all.
- **A forecast could be withheld while reporting no reason for it.** Once two
  days of a type existed the split engaged, but `model_days` counted only
  *learned* days of that type -- so two partial weekend days produced
  `model_days: 0`, an unavailable Saturday forecast, and `unavailable_reason:
  null`, alongside a diagnostics payload claiming 96 of 96 modelled intervals.
  It was also non-monotonic in data: deleting one of the two partial days
  restored the forecast, so acquiring history removed one. The split now engages
  on learned days of the type, matching what `MIN_DAYS_FOR_DAY_TYPE` has always
  been documented to mean, and an unavailable forecast always carries a reason.
- **A single future-dated day deleted the entire retention window.** The
  clock-excursion guard in `prune()` clamps against the newest stored day, but
  `get_or_create` inserted the new day *before* pruning -- so the clamp measured
  itself against a set that already contained the future date and could never
  fire. A host without a real-time clock, or one whose clock is stepped before
  NTP corrects it, therefore dropped every learned day, and the debounced save
  wrote the empty document to disk within the minute. Pruning now happens before
  insertion, and the reference is clamped to one day past known history.
- **A failed read could overwrite an intact learning document.** An unreadable
  store degrades to an empty history so setup can continue, but that empty
  history was then written straight back to disk on the next unload or shutdown,
  turning one transient I/O error into permanent loss. Writes are suspended for
  the session after a failed load, and diagnostics report
  `storage.writes_suspended`.
- **A timezone change split the write path across two calendars.** Both
  accumulators capture the zone at setup while the storage layer creates records
  in whatever zone is current, and Home Assistant does not reload config entries
  when its timezone changes -- so until the next restart, quarters were filed
  hours away from where they belonged, into days that still looked complete. The
  entry now reloads on a timezone change, and intervals are indexed in the zone
  their day was recorded in.
- **A quarter could report itself as finalised while storing nothing.**
  `record_interval` silently dropped an out-of-range index. It now reports the
  drop, which is counted and named as `interval_outside_stored_day`.
- **A large forward clock step blocked the event loop.** A host starting in 1970
  and stepped to the present asked the accumulator to close roughly two million
  quarter-hour buckets in one synchronous loop -- about twelve seconds of
  blocked event loop and several hundred megabytes of results that were all
  going to be rejected anyway, since every quarter in a gap that long already
  fails the sample-gap test. Accumulation now restarts beyond a day.
- **A house-load source stuck at exactly 0 W raised the confidence score while
  degrading the forecast.** Such a day is fully covered and fully valid, so it
  counted as learned and lifted both maturity and coverage, while dragging every
  slot mean toward zero -- and `_stability`, the one component whose job is to
  notice that daily totals disagree, filtered zero totals out. It no longer
  does.
- **`modelled_intervals` claimed neighbour-filled intervals had been modelled.**
  It was overwritten with the day length on every published forecast, making it
  a constant and hiding exactly what it was added to show. It now reports what
  was really blended, alongside a new `filled_intervals`.
- **Tomorrow's sensor published model metadata for a forecast it was
  withholding.** Today's attributes were gated on availability; tomorrow's were
  not, so a template saw all five look-back windows and a day-type decision
  behind a sensor reading `unknown`.
- **A stale Solcast selection made the options form reject every submission.**
  The dropdown validates against the live entry list, so once Solcast was
  removed -- or removed and re-added under a new id -- the stored value was no
  longer selectable and the form failed schema validation before any field error
  could be produced. The user could not change any unrelated setting. The Frank
  dropdown already guarded against this; Solcast now does too.
- **The flexible-load sensor could be set to the house-load sensor.** Since
  `baseline = max(measured - flexible, 0)`, that makes the baseline exactly zero
  for every interval of every day -- valid, complete, counted as learned, and a
  confident 0 kWh forecast that nothing downstream could distinguish from a
  house using no energy. It is refused at selection time in both flows.
- **An implausible house-load reading widened the energy-balance allowance.**
  The learning path rejected a reading above `MAX_PLAUSIBLE_LOAD_W`, but the
  balance path accepted it into `ac_power`, making the check most permissive
  exactly when the house-load entity was most obviously wrong. Both paths now
  apply the same rule.
- **A dead battery, PV or grid entity failed silently.** Those three are read
  through `_read_power`, which logs nothing -- unlike house load, which is on
  the learning path and reports its own problems. An unreadable one therefore
  left the balance check with no verdict to give, forever, and the only symptom
  was `unavailable_samples` climbing without naming which of four sources was
  missing. Unreadable sources are now counted per entity in
  `unavailable_source_counts` and warned about once, with the warning stating
  plainly that learning is unaffected.
- **`open_quarter_coverage` on the Learning Days sensor could only ever read
  about 0.0.** Attributes are captured when the coordinator writes state, and it
  writes at the quarter tick plus five seconds -- so the open quarter was always
  five seconds old when the figure was taken. The number was true and useless,
  and read as a fault. It is gone from the entity and kept in diagnostics, where
  the payload is built on demand and the figure means something.

### Added

- **Rejected-quarter attribution.** Every route to a rejected quarter ends in
  "coverage too low", so the bare count could not distinguish a normal restart
  from an entity that had been publishing kWh instead of W since the day it was
  selected -- and learning could stall with nothing in the log to explain it.
  Diagnostics now carry `rejected_quarters_by_reason`, `last_rejected_quarter`
  and `last_rejected_reason`, and the flexible load carries
  `intervals_without_valid_data_by_reason`. Reasons distinguish a missing
  entity, an unavailable state, a non-numeric state, a missing unit, a non-power
  unit, an implausible value, an out-of-range interval, and genuinely thin
  coverage. A source fault warns at most once per reason per throttle window;
  thin coverage with a healthy source logs at debug, because a message that
  fires after every restart teaches the user to ignore the channel.
- **Coverage populations reported separately** -- `learning.completed_days` for
  finalised days, `learning.current_day` for the day in progress,
  `learning.occurred_intervals` as the shared denominator, and a
  `coverage_basis` note -- so `learning.baseline_coverage` and
  `confidence.coverage` can no longer be read as the same figure.
- **A day-total cross-check in diagnostics.** `daily_validation` compares this
  integration's integrated measurement against the vendor's own daily counter,
  with the difference in kWh and per cent and the coverage caveat alongside. It
  is diagnostic only and structurally incapable of being anything else: nothing
  in the learning path reads the validation entity. It reports factual states
  rather than a pass/fail verdict, because no defensible tolerance separates
  "agrees" from "disagrees" between two different measurement methods.
- **`storage.reset_by_schema_migration`**, so a discarded pre-v2 document is
  distinguishable from a fresh install. The flag existed but was never set or
  read, leaving only a log line that has usually rotated away by the time anyone
  asks.

### Changed

- **Both forecasts share one prepared view of the history.** The observation
  bucketing depends only on the records and the reference day, so building it
  once per target repeated the most expensive part of every refresh -- around
  90 ms at a year of history, twice, on the event loop every quarter of an hour,
  and several times that on a Raspberry Pi. Results are unchanged.
- Days older than the longest look-back window are no longer counted as model
  inputs. `_mean` already ignored them, so reporting them overstated the history
  behind a forecast.
- Removed `QuarterAccumulator.mark_unavailable`, `poll` and `open_slot_start`,
  and `PowerFlows.has_house_load`, none of which were called from anywhere.

### Testing

610 tests at `beta.3`, 762 at `beta.4`. Every fix above has a regression test
that fails against `beta.3` and passes here, across
`tests/test_stale_zero_pv.py`, `tests/test_coverage_semantics.py`,
`tests/test_empty_day_isolation.py`, `tests/test_rejection_visibility.py`,
`tests/test_beta4_audit_regressions.py`,
`tests/test_source_availability_visibility.py` and
`tests/test_midnight_finalization.py`.

## [1.0.0-beta.3] - 2026-08-18

A Phase-1 bugfix beta, from an investigation of energy-balance failures observed
during live Home Assistant testing of `1.0.0-beta.2`. **No tolerance was changed,
no learning threshold was changed, and no forecast threshold was changed.** The
balance failures under investigation turned out to be legitimate detections; what
was wrong was how they were *reported*.

### Fixed

- **A gross-fault warning could be discarded permanently, leaving only the
  reassuring wording for a genuinely broken configuration.** Both energy-balance
  messages shared one throttle key. A moderate residual warned, a passing sample
  re-armed the sustained-failure debounce, and the gross fault that followed
  inside the one-hour throttle window was dropped — and could never be re-raised,
  because only a passing coherent sample re-arms the one-shot flag and a real
  fault never produces one. The user was left reading "Learning is unaffected"
  while the log never mentioned checking source entities or sign conventions. The
  two wordings now throttle independently.
- **`energy_balance.last_warning` reported warnings that were never logged.** The
  timestamp was stamped before the throttled log call, so a suppressed message
  still advanced it. Anyone reading diagnostics then searched the log for an entry
  that did not exist — which is exactly how the live evidence for this
  investigation became ambiguous. `_ThrottledLogger.warning()` now reports whether
  it emitted, and the timestamp is only stamped when it did.
- **`learning.learned_days` in diagnostics disagreed with the Learning Days
  sensor.** It was recomputed with `store.learned_days()` and no `before`
  argument, so it counted the in-progress day from the moment its baseline
  coverage crossed `MIN_DAY_COMPLETENESS` — around 19:15 on a clean day. A
  download taken that evening reported one more learned day than the entity
  showed. Diagnostics now reads the value the coordinator publishes, so the two
  cannot diverge. `coordinator.learned_day_dates()` carried the same unfiltered
  form and was corrected with it.
- **`energy_balance.active_balance_mode` could assert an operating mode for a
  snapshot that produced no verdict.** It re-read the state machine instead of
  reading the last sample as its own documentation claimed, so a partial snapshot
  — which `evaluate_balance` deliberately refuses to judge — was still given a
  mode label. It is now lifted from the last sample and is `null` when there is
  none.

### Added

- **Energy-balance failure attribution in diagnostics**, so a minority of
  failures on an otherwise healthy system can be diagnosed from recorded data
  instead of argument: `passed_samples_by_mode`, `failed_samples_by_mode`,
  `skipped_due_to_skew`, `skipped_due_to_stale_source`,
  `least_recently_reported_source_counts`, `worst_skew_seconds`,
  `worst_residual_w`, `worst_relative_error`, `worst_excess_sample` and
  `last_failed_sample`.

  Failures confined to *converting* modes point at the inverter's DC/AC boundary;
  failures confined to *low-power* modes point at a roughly constant offset
  between two instruments; failures spread across every mode point at a real
  configuration error. The three call for completely different action and were
  previously indistinguishable.
- Skipped samples now record **which** gate fired and **which entity** reported
  least recently. A high incoherent-skip rate previously said only that the
  sources disagreed about when they were describing, without naming the source
  holding the comparison back.
- `worst_excess_sample` retains the largest overshoot of an allowance rather than
  the largest residual, because a residual is only meaningful against the
  allowance it broke: 300 W is healthy at 5 kW and a fault at 300 W.

### Unchanged, and intentional

- **The energy-balance tolerance model is untouched.** All ten operating modes a
  real installation enters — grid to house, grid to house and battery, PV to
  house, PV to house and battery, PV and grid to house and battery, battery to
  house, battery to house and grid, PV export, battery export and near-zero
  crossings — pass with realistic residuals, so the observed failures are not the
  model being too strict. The allowance is deliberately near-absolute at low power
  (46 W at 200 W of load, 58 W at 600 W) and grows with conversion (~580 W when PV
  and a battery are both active), so a roughly constant boundary offset above
  about 60 W fails overnight and passes all afternoon. Widening it to absorb that
  would blind the check at every power level in order to explain one regime.
- **Energy balance still cannot reject a learning interval or a learned day.** It
  feeds diagnostics and the confidence score and nothing else; `_ingest()`,
  `record_interval()`, `DayRecord.is_learned` and `build_forecast()` reference it
  nowhere. A balance failure has no effect on day qualification.
- **`modelled_intervals` does not increase during the active day.** Only days
  strictly before the reference are model inputs, so the figure is fixed for the
  whole civil day. A behavioural slot needs two observations, so with two prior
  days the modelled set is their intersection — which is why a partial install
  evening plus one complete day yields exactly the count of that evening's slots.
- **`model_days: 1` alongside an available forecast is honest reporting, not a
  fault.** A partial install day pairs its slots with the following complete day,
  so a forecast can publish before a second day is fully learned.
- Baseline remains `max(measured - flexible, 0)`, and an interval with a
  configured but unreadable flexible load still has no valid baseline.

### Compatibility

No config-entry migration, no storage-schema change, no entity-ID or unique-ID
change. Storage schema stays at version 2 and the config-entry schema at
version 2. Learned history, retained intervals, learning-day count, confidence
state and every source selection are preserved across the update. The
energy-balance attribution counters are session-scoped and deliberately not
persisted, so they start empty after the update and after any restart.

## [1.0.0-beta.2] - 2026-08-18

A Phase-1 bugfix beta, from a defect found during live Home Assistant testing of
`1.0.0-beta.1`. No new functionality, no behaviour change to learning, storage or
the forecast model itself.

### Fixed

- **Diagnostics could report a house-load forecast that the entity had
  deliberately withheld.** On a live installation two days after install, the
  Today entity correctly read `unknown` with `model_days: 0` while diagnostics
  for the same refresh reported `today_total_kwh: 4.546`. The withholding was
  correct — a single learned day and two partial days cannot model a full day —
  but `DayForecast.remaining_kwh()` summed whatever intervals happened to blend
  without consulting the availability rule the entity uses. Same-day adaptation
  called it unconditionally, so an unpublishable baseline still produced a
  confident-looking day total for anything reading it directly.
- Forecast publication and diagnostics now apply one availability rule, so the
  two can no longer disagree about whether a forecast exists.
- Same-day adaptation is no longer reported as applied when there is no
  publishable baseline to adapt against.

### Added

- Diagnostics now explain **why** a forecast is unavailable, under
  `forecast.forecast_today` and `forecast.forecast_tomorrow`:
  `available`, `unavailable_reason`, `total_kwh`, `model_days`, `usable_days`,
  `modelled_intervals`, `interval_count`, `day_type`, `day_type_pooled` and
  `windows_used_days`. Reasons are `no_history`, `insufficient_model_days`,
  `insufficient_baseline_coverage` and `forecast_not_built`.
  This bug was only visible because two numbers disagreed; a withheld forecast
  is normally healthy, and `unknown` alone could not be told apart from a fault.
- `forecast.today_remaining_kwh` and `forecast.today_available`.

### Unchanged, and intentional

- **Expected House Load Tomorrow remains unavailable until enough usable
  historical model data exists.** This is deliberate and is not a defect. A
  behavioural slot needs at least two observations before any look-back window
  will use it, so a single prior day can never produce a forecast, and a
  whole-day figure is only published once most of the day can actually be
  modelled. The alternative is a fabricated prediction.
- `model_days` is deliberately distinct from the Learning Days sensor. Learning
  Days counts every day complete enough to learn from; `model_days` counts the
  days actually backing a *published* forecast, and is therefore 0 while a
  forecast is withheld.

### Compatibility

No configuration, storage-schema, entity-id or unique-id changes. Learned history
is preserved; no remove and re-add is required. HACS Custom Repository users can
update from `1.0.0-beta.1` normally.

## [1.0.0-beta.1] - 2026-08-17

**First public beta.** This is the Phase 1 foundation: the integration observes,
learns and forecasts household demand. It issues no commands to the battery and
makes no charge, discharge or trading decisions.

This is a **beta**, not a stable release. The learning and forecast model has not
yet completed enough real-world full-day validation to be called stable — see
[Known limitations](#known-limitations-1) below.

The learning foundation was rebuilt around measured household power; the advisory
battery/trading layer of 0.1.0 was removed and will be redesigned on top of this
foundation in a later phase.

### Added

- Time-weighted integration of an instantaneous house-load **power** sensor into
  quarter-hour intervals, replacing delta-sampling of a cumulative daily counter.
- Flexible-load separation. An optional EV charger power entity is integrated
  independently, and the learned demand curve is the **baseline**
  (`max(measured - flexible, 0)`) rather than raw measured load. Measured energy
  is always retained as ground truth.
- Daylight-saving-safe persistence. Intervals are keyed by chronological index
  from local midnight, so a civil day stores 92, 96 or 100 real intervals and
  the repeated fall-back hour is kept twice instead of overwriting itself.
- Multi-window forecast model (7/30/90/180/365 days) with weight
  renormalisation, weekday/weekend separation and damped same-day adaptation.
- Learning-confidence score derived from maturity, baseline coverage, recency,
  stability and optional energy balance.
- Configurable battery and grid **sign conventions**, normalised to one internal
  convention.
- Optional energy-balance sanity check, surfaced through diagnostics. Coherence
  gating skips samples whose sources are more than 90 s apart in time, and a
  warning requires three consecutive coherent failures, so asynchronous source
  updates no longer produce false alarms.
- Energy-balance tolerance derived from physics rather than a flat percentage:
  a fixed allowance for inverter auxiliary draw and rounding, plus a
  conversion-loss term scaling with DC-side power, plus a metering term scaling
  with AC-side power. Tighter than a flat 15 % above roughly 700 W, and correctly
  more forgiving in low-power battery conversion.
- Diagnostics record the operating mode, the full normalised flow breakdown, the
  allowed residual and which tolerance term dominated, so a reported imbalance
  can be diagnosed without reproducing it.
- Dutch translations alongside English.
- A test suite (511 tests) covering measurement, DST, flexible loads,
  persistence, config flows, translations, the energy-balance tolerance model and
  external-API isolation.
- Config-entry version 2 with a migration guard that refuses to load a 0.1.0
  entry rather than starting up with no usable sources.
- Continuous integration: Ruff lint and format checks, the full test suite,
  Home Assistant `hassfest` validation and HACS validation on every push and
  pull request.
- `docs/ARCHITECTURE.md`, a developer reference for the learning, persistence
  and energy-balance layers.
- Issue and pull-request templates, and an explicit `ruff.toml` so a Ruff
  upgrade cannot silently change which rules apply.

### Changed

- Minimum supported Home Assistant is now **2025.1.0**. The rewrite uses
  `entry.runtime_data`, generic `ConfigEntry` typing and coordinator
  `config_entry` support, none of which exist in 2024.1.
- Entity set reduced from 55 to 4.
- Storage moved from a single global key to one document per config entry, and
  the schema is now versioned at 2.

### Removed

- The advisory battery and trading layer: `recommendation`, `reserve_satisfied`,
  the trade engine, reserve model, PV forecast correction and safety-buy logic.
  These remain in Git history and are deferred to a later optimisation phase,
  which will be rebuilt on the corrected learning foundation.

### Fixed

- Interval identity no longer keyed on the wall-clock slot (`hour * 4 + minute //
  15`). On a daylight-saving fall-back day the repeated hour overwrote itself, so
  the stored day total no longer matched the sum of its intervals. Intervals are
  now keyed by chronological index and both occurrences of the repeated hour are
  retained.
- Elapsed-interval counting uses a monotonic chronological index. A wall-clock
  index moved backwards through the fall-back fold and re-counted energy that had
  already been consumed.
- A missing flexible-load (EV) reading invalidates the baseline for that interval
  instead of being read as "no charging". Assuming zero folded a charging session
  into the learned baseline, which is precisely what the split exists to prevent.
- An unavailable or non-numeric source reading normalises to "no data" rather
  than to zero, so an outage is recorded as missing coverage instead of teaching
  the model that the house consumed nothing.
- Energy-balance warnings no longer fire on asynchronous source updates. The
  previously reported `supply 9 W vs demand 1197 W` alarms were entirely a
  timing artefact of sources that do not share a clock.
- `hacs.json` declared Home Assistant 2024.1.0 while the code used APIs
  introduced well after it, so an install on that core would have failed
  immediately.

The following were found and fixed during the pre-release audit of this beta:

- **The forecast could publish a fabricated day.** Intervals never observed were
  filled with the mean of those that were, so on a fresh install where only the
  evening had been seen twice the evening rate was painted across all 96
  intervals — 38 kWh reported against a real 14 kWh, presented as available. A
  forecast is now published only once most of the day has genuinely been
  observed, and the few remaining holes are filled from the nearest observed
  interval rather than the whole-day mean.
- `model_days` counted days that were never learned, so it disagreed with the
  Learning Days sensor.
- Today's forecast sensor published `forecast_total_kwh: 0.0` as an attribute
  while its state was correctly `unknown`, so a template reading the attribute
  received a plausible-looking zero-kWh prediction.
- The options flow became permanently unsubmittable if Frank Quarter Prices was
  removed and re-added: the stored entry id was no longer a valid choice, so no
  setting could be changed and the only escape was deleting the entry and losing
  all learned history. It now aborts with an explanation.
- Entity pickers filtered on `device_class`, but validation deliberately accepts
  an entity on its unit. A template sensor with `unit_of_measurement: W` and no
  `device_class` — exactly the AlphaESS Modbus source this integration targets —
  was accepted by the validator yet invisible in the dropdown.
- Downloading diagnostics for an entry that was not loaded raised
  `AttributeError` and returned HTTP 500. That included the migration-error state
  this release's guard produces, which is precisely when diagnostics are needed.
- Removing a config entry orphaned its learning history in `.storage` forever.
  The document is now deleted with the entry, and the migration message no longer
  implies history carries over to a replacement entry.
- A stored timezone that no longer resolves raised out of the forecast builder on
  every refresh, leaving all four sensors permanently unavailable with no
  recovery path.
- A damaged stored day with a missing or zero interval count was reinterpreted as
  a short but fully covered day, inflating the learned-day count and the
  confidence score instead of being discarded. An implausibly large count is also
  rejected rather than allocated.
- A single forward clock excursion could delete the entire learning history,
  because retention pruned against whatever date was handed in.
- A negative reading from an inverted PV or house-load sensor produced a negative
  energy-balance allowance, reporting a snapshot whose identity closed exactly as
  a failure. Such a reading is now treated as unusable rather than as a quantity.
- An unrecognised sign-convention value selected the *inverse* of the shipped
  default rather than the default itself.
- A source flapping between a value and `unavailable` defeated the log throttle
  entirely, producing one warning per read indefinitely.
- Diagnostics reported a flexible-load source as available while simultaneously
  reporting its power as null and counting its intervals as invalid.

### Known limitations

- **This is a beta.** Real-world learning and forecast validation is still
  ongoing. The model has not yet been observed across enough complete days —
  including a daylight-saving transition and a full seasonal spread — to justify
  a stable release.
- **Forecast entities may read `unknown` for some time after installation, and
  this is correct.** The model needs enough valid learned history before it will
  predict anything, and it deliberately does not fabricate a value to avoid an
  empty state. Learning confidence rises slowly by design: about 30 days of
  history is roughly 63 % maturity.
- A day only counts as learned at 80 % *baseline* coverage. An EV sensor that
  reports `unavailable` while idle, rather than a numeric `0`, will invalidate the
  baseline for every idle interval and prevent days from being learned. Prefer a
  sensor that reports zero, or leave the EV field empty.
- One sustained, coherent energy-balance residual on the maintainer's own system
  remains unexplained (roughly 154 W on 740 W of supply). It is under
  investigation, is reported as a moderate measurement-boundary effect rather
  than a configuration error, and cannot affect learning — the balance check is a
  quality signal only and can never reject an interval. It does slightly reduce
  the reported confidence score.
- Solcast PV forecast data is validated and surfaced in diagnostics but does not
  yet influence the load model.
- A 0.1.0 config entry cannot be migrated automatically: the two configuration
  models share no keys. Remove the integration and add it again. The old
  `.storage` file (`alpha_ems_manager_learning`) is left untouched and can be
  deleted by hand.
- Learning history written during Phase-1 development under storage schema v1 is
  discarded on load with a warning; it cannot represent a fall-back day.
- Still prediction only. No write commands are issued to AlphaESS.

## [0.1.0] - 2026-06-14

### Added

- Initial scaffold of the Alpha EMS Manager integration.
- Config flow to select all source entities (house load, PV, Frank prices,
  battery), including optional east/west PV and battery SoC sensors.
- `DataUpdateCoordinator` that reads source sensors on a 1-minute interval.
- Self-learning household load profile per 15-minute interval, bucketed by
  season and weekday/weekend, using an exponential moving average.
- Persistent storage of the learned profile across restarts.
- Scaffold reserve calculation combining learned load and PV forecast.
- Sensors: predicted daily load, predicted remaining load, required reserve,
  PV forecast today/tomorrow, battery current energy, recommendation.
- Binary sensor: reserve satisfied.
- Diagnostics support.
- HACS compatibility.

### Notes

- AlphaESS write commands are intentionally **not** implemented in this release.

[Unreleased]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.39...HEAD
[1.0.0-beta.39]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.38...v1.0.0-beta.39
[1.0.0-beta.38]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.37...v1.0.0-beta.38
[1.0.0-beta.37]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.36...v1.0.0-beta.37
[1.0.0-beta.36]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.35...v1.0.0-beta.36
[1.0.0-beta.35]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.34...v1.0.0-beta.35
[1.0.0-beta.34]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.33...v1.0.0-beta.34
[1.0.0-beta.33]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.32...v1.0.0-beta.33
[1.0.0-beta.32]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.31...v1.0.0-beta.32
[1.0.0-beta.31]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.30...v1.0.0-beta.31
[1.0.0-beta.30]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.29...v1.0.0-beta.30
[1.0.0-beta.29]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.28...v1.0.0-beta.29
[1.0.0-beta.28]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.27...v1.0.0-beta.28
[1.0.0-beta.27]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.26...v1.0.0-beta.27
[1.0.0-beta.11]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.10...v1.0.0-beta.11
[1.0.0-beta.10]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.9...v1.0.0-beta.10
[1.0.0-beta.9]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.8...v1.0.0-beta.9
[1.0.0-beta.8]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.7...v1.0.0-beta.8
[1.0.0-beta.7]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.6...v1.0.0-beta.7
[1.0.0-beta.6]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.5...v1.0.0-beta.6
[1.0.0-beta.5]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.4...v1.0.0-beta.5
[1.0.0-beta.4]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.3...v1.0.0-beta.4
[1.0.0-beta.3]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.2...v1.0.0-beta.3
[1.0.0-beta.2]: https://github.com/Bennie-JC/ha-alpha-ems-manager/compare/v1.0.0-beta.1...v1.0.0-beta.2
[1.0.0-beta.1]: https://github.com/Bennie-JC/ha-alpha-ems-manager/releases/tag/v1.0.0-beta.1
[0.1.0]: https://github.com/Bennie-JC/ha-alpha-ems-manager/releases/tag/v0.1.0
