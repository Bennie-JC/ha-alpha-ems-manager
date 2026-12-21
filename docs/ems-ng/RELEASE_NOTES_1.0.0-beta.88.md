# Release notes 1.0.0-beta.88

Release on 1.0.0-beta.87 that adds a dashboard rebuild with a backup, an options step and a fixable repair notice; fixes the plan series when the SoC sits at the floor; seals each day with its wear inputs and audits wear against its own reference; keeps the measured house load when the EV sample is missing; learns device demand per role; records the inputs of each plan; and splits the restart cycle over a matrix of jobs.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. Nothing in this release is proven on the installation yet. The
gates are listed as evidence, not as pass. This release changes workflow files,
so Nightly and Restart cycle cannot be dispatched on the programme line. The
route is: the full CI run of the release PR to main, then Nightly and Restart
cycle dispatched on main right after the merge. `release.yml` is dispatched only
when both are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the wear inputs sealed per day, the own-reference audit and the wear parity test; tests/test_wear_input_parity.py and the daily performance tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no change to the backup reserve writer in this release; tests/test_backup_reserve_writer.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (sensor values: the house load sensor with the measured total kept and the unsplit_ev_intervals diagnostics field, the plan series and the plan_inputs diagnostics; tests/test_diagnostics.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the tests listed under gates 7 to 9 and the full test shards), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed

### Dashboard

- Dashboard rebuild: the live dashboard is backed up first, then regenerated. It is offered as an options step and also shown in diagnostics. (#3298, #3313)
- A fixable `dashboard_outdated` repair notice replaces the unfixable one: confirming rebuilds the dashboard after a backup. (#3299, #3315)
- The EV view is shown only when EV planning is on, and the start-advice reference only when it exists. (#3297, #3306)

### Plan

- Fix the plan series: the SoC no longer stays pinned at the floor while the battery still discharges. (#3300, #3311)

### Wear

- The cycles-per-year estimate logs and exposes why it is missing (the wear factor then falls back to 1.0). (#3301, #3312)
- Each finished day is sealed with its wear inputs; days sealed with an unknown cycles-per-year estimate are marked. (#3302, #3314)
- The applied-now mismatch audit compares a sealed day with that day's own reference; the wear cost base value is fixed. (#3303, #3316)
- A parity test pins that planner wear equals settlement and diagnostics wear for the same state. (#3304, #3317)

### House load and device demand

- House load keeps the measured total when the EV sample is missing, so the day can seal and the sensor counts every measured quarter. (#3307, #3310)
- Diagnostics publish `unsplit_ev_intervals`: measured quarters whose EV sample is missing. (#3308, #3310)
- Device-demand learning computes its confidence per role from the role's first sampled day. (#3295, #3309)
- Diagnostics name the load-forecast fallback instead of reporting no_boiler. (#3296, #3305)

### Plan-input records

- A pure function builds a compact plan-input record from the problem and the plan result. (#3318, #3322)
- The evidence store keeps plan inputs per section for 28 days with a per-day record cap. (#3319, #3323)
- A record is written after each successful solve (hourly, plus on a price set or season change). (#3320, #3324)
- Diagnostics show a bounded plan_inputs summary and a corrected decision_records rule text. (#3321, #3327)

### CI

- The restart cycle scenarios run as a matrix of jobs. (#3294)
- Lint and the HiGHS smoke impact and gate jobs run on the light runner tier. (#3258, #3325)
- A flaky Solcast capability recovery test is repaired. (#3326, #3328)

## Upgrade / after install

1. Rebuild the dashboard of the integration. Open **Settings > Devices & services > Alpha EMS Manager > Configure**, choose **Advanced**, then **Advanced: rebuild dashboard**, tick **Yes, rebuild the dashboard** and submit. Your current dashboard is saved as a backup first; only the last backup is kept, and your options are not changed. The step needs the automatic dashboard option to be on. Alternatively, if a "Your Alpha EMS dashboard is out of date" repair notice is shown, open it under **Settings > Repairs** and confirm the rebuild.
2. Recommended: set **Minimum net benefit for holding per kWh** (option `battery_hold_threshold_eur_per_kwh`) to 0.015 after this release. Open **Settings > Devices & services > Alpha EMS Manager > Configure**, choose **Advanced**, then **Advanced: learned and overrides**, set the field to 0.015 and submit. The previous default is 0.02; set it back to 0.02 to roll back. The release does not change the stored value or the default itself.
