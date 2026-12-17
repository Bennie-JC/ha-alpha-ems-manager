# Release notes 1.0.0-beta.72.1

Hotfix on 1.0.0-beta.72. It changes one thing: the reserve gate deadlock after a restart (PR #2720, Refs #2508). The change list is in [`CHANGELOG.md`](../../CHANGELOG.md). The release evidence of beta.72 is in [`RELEASE_GATE_BETA72.md`](RELEASE_GATE_BETA72.md).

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

After the installation or a restart with the emergency reserve on, there was no plan and the EMS stayed in its fallback (`plan_missing`).

## Cause

The reserve gate stayed closed after the restart. Without a plan the runner did not know the SoC, so the reserve attempt (`async_prepare`) never ran, and without that attempt no plan was ever built.

## Fix

- The bridge falls back to the measured SoC while the plan is missing, so the reserve attempt runs, the gate opens and a plan is built.
- `emergency_reserve.enabled` in the diagnostics follows the option (reason `gate_closed` or `no_decision`, never `reserve_disabled`).
- Logging: a skipped plan round logs a WARNING, and an ERROR with the reason from the third round in a row. An isolated exception while building the plan logs an ERROR with a stack trace from the third refresh in a row.
- No Home Assistant repair or notification is added.

## Tests

In `tests/test_reserve_gate_deadlock.py`:

- `test_restart_with_reserve_on_opens_the_gate_and_builds_a_plan`
- `test_real_runner_and_bridge_use_the_measured_soc_without_a_plan`
- `test_real_runner_attempts_the_reserve_while_the_gate_is_closed`
- `test_skipped_rounds_log_warning_then_error`
- `test_isolated_plan_exception_logs_error_with_trace_when_it_persists`

## Advice for the installer

After the installation Home Assistant restarts. Do not change any option.
