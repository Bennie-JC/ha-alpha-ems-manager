# Release notes 1.0.0-beta.66

P0 hotfix release and the first full (non-pre) GitHub release.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- Steering recovery and floor-hold safety: the hold never goes below the read-back inverter cutoff, the confirmed prefix of the horizon is steered when only a later tariff step is unconfirmed, and the restart marker survives a release change.
- Options: the grid and solar steps open again, and the economics step keeps and can clear its fields.
- Device-function repair issues are no longer raised and stale ones are removed.
- Entity fixes: battery efficiency, export price basis, savings versus self-consumption, orphaned registry entries.
- Price sources: Nord Pool and Energy-Charts answers that mean "not published" are no longer health failures, and a primary outage is covered by a fallback for a complete day.
- Diagnostics: new `entry` block with version, minor version and redacted options and data.
- House-load forecast: blend re-weighted towards recent data (model version 2).
- Releases are full GitHub releases, so HACS shows the installed version as the latest.

## Correction

Earlier text claimed that the EMS's own restart floor hold is recognised as its own. That was wrong: #2087 only added a test that pinned the blocking behaviour, and no production fix shipped in this release. The fix ships in 1.0.0-beta.66.1.

## Upgrade notes

- No manual action is needed.
- Stale device-function repair notices are removed automatically.
- The forecast model version changes, so the forecast error statistics restart.

## Gate evidence

- The upgrade from beta.65 needs no migration; the earlier upgrade gates still hold:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- The release PR runs the full CI; the programme gate check runs on the release tip.
