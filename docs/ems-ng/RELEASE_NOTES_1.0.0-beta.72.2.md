# Release notes 1.0.0-beta.72.2

Hotfix on 1.0.0-beta.72.1. It changes one thing: the emergency reserve takes the target of the active level as a floor (PR #2726, Closes #2723). The change list is in [`CHANGELOG.md`](../../CHANGELOG.md). The release evidence of beta.72 is in [`RELEASE_GATE_BETA72.md`](RELEASE_GATE_BETA72.md).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The hotfix changes no gate behaviour; the evidence is the one of beta.72.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Release type

Publish as a full release: `release.yml` is dispatched with the input `prerelease=false`. The workflow itself is unchanged.

## Symptom

In winter the active emergency reserve was 18 % with `percent_basis` load, while the target of the winter level is 40 %.

## Cause

The sizing used `min(target, needed)`: when the expected load needed less than the level target, the load lowered the reserve below the target.

## Fix

- The reserve is `max(target, needed)`: the level target is a floor, and expected load may only raise the reserve, never lower it.
- Targets (the option values): winter 40 %, normal 30 %, elevated 60 %, storm 80 %, announced 100 %.
- The learned suggestion stays load-only.
- The EN and NL docs are updated.

## Tests

In `tests/ems/test_emergency_reserve_sizing.py`:

- `test_basis_load_clamped_to_max_soc_is_cap`
- `test_basis_target_when_the_load_need_is_below_the_target`
- `test_basis_load_when_the_load_needs_more_than_the_target`
- `test_low_load_gives_the_level_target`
- `test_risk_window_low_load_gives_the_level_target`
- `test_load_above_the_target_raises_it`
- `test_custom_option_value_is_respected`
- `test_never_below_the_physical_floor`

In `tests/test_floor_hold_reserve_floor.py`:

- `test_winter_low_load_reserve_plan_and_hold_agree`

Existing reserve tests were adjusted to the new rule.

## Advice for the installer

After the installation Home Assistant restarts. Do not change any option. The reserve rises to the level target, and the first rounds may top up the reserve.
