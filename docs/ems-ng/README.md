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
