# Release notes 1.0.0-beta.81.1

Hotfix on 1.0.0-beta.81 for the financial backup reserve raise. The proof is synthetic only.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green in the full CI of release PR #3155 (head
bc19de3f185e31d2c1d58292071f5e38f258e0ad, 26/26 checks green); it is synthetic
proof, not live proof. Practice validation on the installation follows after
installation.

- Gate 7: evidence carried over from 1.0.0-beta.81 ([`RELEASE_NOTES_1.0.0-beta.81.md`](RELEASE_NOTES_1.0.0-beta.81.md), FINANCIAL_RELEASE_VALIDATION.md); this hotfix does not change the finance or tariff code (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py and the new tests/test_reserve_return_to_emergency.py, green in the CI of PR #3155)
- Gate 9: evidence carried over from 1.0.0-beta.81 ([`RELEASE_NOTES_1.0.0-beta.81.md`](RELEASE_NOTES_1.0.0-beta.81.md)); no sensor change in this hotfix, tests/test_expectation_sensors.py green in the CI of PR #3155
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py, green in the CI of PR #3155)
- Gate 11: evidence carried over from 1.0.0-beta.81 ([`RELEASE_NOTES_1.0.0-beta.81.md`](RELEASE_NOTES_1.0.0-beta.81.md), scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md); no restart-cycle run for this hotfix yet (pass or fail is set by the release step only)

## What changed

- After a financial raise of the inverter backup reserve, the integration returns to the resolved emergency reserve (season, weather, outage risk). Before, it kept its own written raised level as the floor and so stayed too high. The floor stays the inverter's fixed 10 % protection. (#3083; PR #3153)
- The financial raise end is capped at 12 h from the start of a continuous raise. Before, it rolled forward every planning round.
- New tests: `tests/test_reserve_return_to_emergency.py`.

## How to verify after installation

Open the diagnostics and look at the backup reserve block:

- `emergency_level` equals `resolved_level`.
- After the hold ends, the read-back returns to the emergency level.
- `financial_until` no longer moves every round.

## Safety

- Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer.
- The owner's 10 % inverter cutoff is not changed, lowered or overridden.

## Upgrade notes

No settings or stored data change. Make a backup first: see [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).
