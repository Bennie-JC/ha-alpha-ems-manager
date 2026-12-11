# EMS Next Generation

This branch (`agent/ems-next-generation`) is the development branch of
**EMS Next Generation**, a new version of the Alpha EMS Manager integration.
The work lands here through pull requests labelled `programma:ems-ng`.

Architecture and rollout rules: [`docs/EMS_NG_ARCHITECTURE.md`](../EMS_NG_ARCHITECTURE.md).

## Main is not touched

`main` stays untouched. Nothing on this branch is merged into `main` as part
of the day-to-day development; `main` is only merged *into* this branch to
keep it current.

Write sites and the release gate: [`SAFETY_CHECKLIST.md`](SAFETY_CHECKLIST.md).

Gates before the default steering may change: [`RELEASE_READINESS.md`](RELEASE_READINESS.md).

Who controls the battery (owner states, `take_over` / `release`, campaign event fields): [`BATTERY_OWNER.md`](BATTERY_OWNER.md).

Backup and rollback: BACKUP_AND_ROLLBACK.md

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
