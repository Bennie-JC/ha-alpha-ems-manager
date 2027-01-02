# EMS Next Generation

**EMS Next Generation** is the planning and control engine of the Alpha EMS
Manager integration. It ships in `1.0.0-beta.130`, a public beta-named release that you
install through HACS like any other version of this repository. The work
landed through pull requests labelled `programma:ems-ng`.

Architecture and rollout rules: [`docs/EMS_NG_ARCHITECTURE.md`](../EMS_NG_ARCHITECTURE.md).

## Release state

- Everything that writes is **off by default**: control execution is off, and
  EV, boiler, airco, weather-driven load and the 96 h horizon are off. Two
  things are on by design: the LP is the only optimizer (the dynamic-programming optimizer
  is removed, the inverter's own mode is the fallback) and the own price engine
  leads the price path.
- Install or update: [`INSTALLATION.md`](INSTALLATION.md).
- Releases are full GitHub releases with beta version names; no HACS setting is needed.
- Choose a weather source and turn steering and control on step by step:
  [`CONFIGURATION.md`](CONFIGURATION.md).
- Go back to beta.58: [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).
- Release notes for this version: [`RELEASE_NOTES_1.0.0-beta.130.md`](RELEASE_NOTES_1.0.0-beta.130.md). Previous: [`RELEASE_NOTES_1.0.0-beta.129.md`](RELEASE_NOTES_1.0.0-beta.129.md), [`RELEASE_NOTES_1.0.0-beta.128.md`](RELEASE_NOTES_1.0.0-beta.128.md), [`RELEASE_NOTES_1.0.0-beta.127.md`](RELEASE_NOTES_1.0.0-beta.127.md), [`RELEASE_NOTES_1.0.0-beta.126.md`](RELEASE_NOTES_1.0.0-beta.126.md), [`RELEASE_NOTES_1.0.0-beta.125.md`](RELEASE_NOTES_1.0.0-beta.125.md), [`RELEASE_NOTES_1.0.0-beta.124.md`](RELEASE_NOTES_1.0.0-beta.124.md), [`RELEASE_NOTES_1.0.0-beta.123.md`](RELEASE_NOTES_1.0.0-beta.123.md), [`RELEASE_NOTES_1.0.0-beta.122.md`](RELEASE_NOTES_1.0.0-beta.122.md), [`RELEASE_NOTES_1.0.0-beta.121.md`](RELEASE_NOTES_1.0.0-beta.121.md), [`RELEASE_NOTES_1.0.0-beta.120.md`](RELEASE_NOTES_1.0.0-beta.120.md), [`RELEASE_NOTES_1.0.0-beta.119.md`](RELEASE_NOTES_1.0.0-beta.119.md), [`RELEASE_NOTES_1.0.0-beta.118.md`](RELEASE_NOTES_1.0.0-beta.118.md), [`RELEASE_NOTES_1.0.0-beta.117.md`](RELEASE_NOTES_1.0.0-beta.117.md), [`RELEASE_NOTES_1.0.0-beta.116.md`](RELEASE_NOTES_1.0.0-beta.116.md) (never published), [`RELEASE_NOTES_1.0.0-beta.115.md`](RELEASE_NOTES_1.0.0-beta.115.md), [`RELEASE_NOTES_1.0.0-beta.114.md`](RELEASE_NOTES_1.0.0-beta.114.md), [`RELEASE_NOTES_1.0.0-beta.112.md`](RELEASE_NOTES_1.0.0-beta.112.md), [`RELEASE_NOTES_1.0.0-beta.111.md`](RELEASE_NOTES_1.0.0-beta.111.md), [`RELEASE_NOTES_1.0.0-beta.110.md`](RELEASE_NOTES_1.0.0-beta.110.md), [`RELEASE_NOTES_1.0.0-beta.109.md`](RELEASE_NOTES_1.0.0-beta.109.md), [`RELEASE_NOTES_1.0.0-beta.108.md`](RELEASE_NOTES_1.0.0-beta.108.md), [`RELEASE_NOTES_1.0.0-beta.107.md`](RELEASE_NOTES_1.0.0-beta.107.md), [`RELEASE_NOTES_1.0.0-beta.106.md`](RELEASE_NOTES_1.0.0-beta.106.md), [`RELEASE_NOTES_1.0.0-beta.105.md`](RELEASE_NOTES_1.0.0-beta.105.md), [`RELEASE_NOTES_1.0.0-beta.104.md`](RELEASE_NOTES_1.0.0-beta.104.md), [`RELEASE_NOTES_1.0.0-beta.103.md`](RELEASE_NOTES_1.0.0-beta.103.md), [`RELEASE_NOTES_1.0.0-beta.102.md`](RELEASE_NOTES_1.0.0-beta.102.md), [`RELEASE_NOTES_1.0.0-beta.101.md`](RELEASE_NOTES_1.0.0-beta.101.md), [`RELEASE_NOTES_1.0.0-beta.100.md`](RELEASE_NOTES_1.0.0-beta.100.md), [`RELEASE_NOTES_1.0.0-beta.99.md`](RELEASE_NOTES_1.0.0-beta.99.md), [`RELEASE_NOTES_1.0.0-beta.98.md`](RELEASE_NOTES_1.0.0-beta.98.md), [`RELEASE_NOTES_1.0.0-beta.97.md`](RELEASE_NOTES_1.0.0-beta.97.md), [`RELEASE_NOTES_1.0.0-beta.96.md`](RELEASE_NOTES_1.0.0-beta.96.md), [`RELEASE_NOTES_1.0.0-beta.95.md`](RELEASE_NOTES_1.0.0-beta.95.md), [`RELEASE_NOTES_1.0.0-beta.94.1.md`](RELEASE_NOTES_1.0.0-beta.94.1.md), [`RELEASE_NOTES_1.0.0-beta.94.md`](RELEASE_NOTES_1.0.0-beta.94.md), [`RELEASE_NOTES_1.0.0-beta.93.md`](RELEASE_NOTES_1.0.0-beta.93.md), [`RELEASE_NOTES_1.0.0-beta.92.md`](RELEASE_NOTES_1.0.0-beta.92.md), [`RELEASE_NOTES_1.0.0-beta.91.md`](RELEASE_NOTES_1.0.0-beta.91.md), [`RELEASE_NOTES_1.0.0-beta.90.md`](RELEASE_NOTES_1.0.0-beta.90.md), [`RELEASE_NOTES_1.0.0-beta.89.md`](RELEASE_NOTES_1.0.0-beta.89.md), [`RELEASE_NOTES_1.0.0-beta.88.md`](RELEASE_NOTES_1.0.0-beta.88.md), [`RELEASE_NOTES_1.0.0-beta.87.md`](RELEASE_NOTES_1.0.0-beta.87.md), [`RELEASE_NOTES_1.0.0-beta.86.md`](RELEASE_NOTES_1.0.0-beta.86.md), [`RELEASE_NOTES_1.0.0-beta.85.md`](RELEASE_NOTES_1.0.0-beta.85.md), [`RELEASE_NOTES_1.0.0-beta.84.md`](RELEASE_NOTES_1.0.0-beta.84.md), [`RELEASE_NOTES_1.0.0-beta.83.md`](RELEASE_NOTES_1.0.0-beta.83.md), [`RELEASE_NOTES_1.0.0-beta.82.md`](RELEASE_NOTES_1.0.0-beta.82.md), [`RELEASE_NOTES_1.0.0-beta.81.2.md`](RELEASE_NOTES_1.0.0-beta.81.2.md), [`RELEASE_NOTES_1.0.0-beta.81.1.md`](RELEASE_NOTES_1.0.0-beta.81.1.md), [`RELEASE_NOTES_1.0.0-beta.81.md`](RELEASE_NOTES_1.0.0-beta.81.md).

Write sites and the release gate: [`SAFETY_CHECKLIST.md`](SAFETY_CHECKLIST.md).
Read-only checks after install and restart: [`VERIFICATION_PLAN.md`](VERIFICATION_PLAN.md).

Gates before the default steering may change: [`RELEASE_READINESS.md`](RELEASE_READINESS.md).

Financial checks every release completes: [`FINANCIAL_RELEASE_VALIDATION.md`](FINANCIAL_RELEASE_VALIDATION.md).

Fixed benchmark, run once per release candidate: [`BENCHMARK.md`](BENCHMARK.md).

Who controls the battery (owner states, `take_over` / `release`, campaign event fields): [`BATTERY_OWNER.md`](BATTERY_OWNER.md).

Backup and rollback: [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).

Offline check for other controllers writing the EMS entities: [`CONFLICT_CHECK.md`](CONFLICT_CHECK.md).

## Digital twin

The digital twin lives in `experiments/twin/`: the privacy guard, east-west PV,
the AC limit, the DP profiles and the cost breakdown. See
[`experiments/twin/README.md`](../../experiments/twin/README.md).

## No personal data in the repository

This repository is public. Personal installation data and measurements never
go into it, whether raw or derived:

- Calibration is kept outside git and read at runtime from a file given by
  `--calibration <path>` or `TWIN_CALIBRATION`.
- Only generic example files and schemas are committed.
- Results that are committed contain aggregates only.

## EV planning

With `ev_planning_enabled` on, each planning cycle reads the configured
charger entity and adds one EV charger to the shared LP when the car is
connected. The result is kept as `ev_reason` on the shadow runner: `disabled`,
`state_unknown`, `not_connected`, `capped` or none.

- Unknown or unavailable charger state means no EV load (never zero
  consumption); the plan is then identical to the plan without an EV.
- The departure time is the next occurrence of the local time, also across a
  DST change.
- The car's state of charge is not available to the integration, so the
  required energy is a user-supplied option. A value that is too high is
  capped at the energy reachable before departure (`capped`); the plan
  replans every quarter.
- Nothing is written to the charger: the shadow runner only reads its state.

## No-battery baselines

Two no-battery baselines exist. `baseline_step` (`ems/insight/accounting.py`)
curtails export at a negative export price, and so does the realized ledger
(`realized_window`). Where the sell price is missing and the interval would spill,
`realized_window` leaves that interval out of the whole no-battery reference
(import, export, cost, revenue and gross load value) and only increments
`counterfactual_intervals_missing_sell_price`, so the headline totals stay like for
like. Days sealed before this rule keep their old figures (write-once rows). The
behaviour is pinned in `tests/test_beta53_energy_value.py`.
