# Release notes 1.0.0-beta.81.2

Hotfix on 1.0.0-beta.81.1 for the release of the financial backup reserve raise. The proof is synthetic only.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The full CI follows on the release PR, so the gates that this
hotfix touches are listed as evidence with a test reference, not as pass.
Practice validation on the installation follows after installation.

- Gate 7: evidence carried over from 1.0.0-beta.81 and 1.0.0-beta.81.1 ([`RELEASE_NOTES_1.0.0-beta.81.md`](RELEASE_NOTES_1.0.0-beta.81.md), FINANCIAL_RELEASE_VALIDATION.md); this hotfix does not change the finance or tariff code (pass or fail is set by the release step only)
- Gate 8: evidence (reserve protection: tests/test_reserve_release_level.py, tests/test_reserve_return_to_emergency.py and tests/test_backup_reserve_writer.py; the full CI on the release PR decides pass)
- Gate 9: evidence carried over from 1.0.0-beta.81 and 1.0.0-beta.81.1 ([`RELEASE_NOTES_1.0.0-beta.81.md`](RELEASE_NOTES_1.0.0-beta.81.md)); no sensor change in this hotfix
- Gate 10: evidence (practice regression: tests/test_release_regressions.py and tests/test_reserve_release_level.py; the full CI on the release PR decides pass)
- Gate 11: evidence carried over from 1.0.0-beta.81 and 1.0.0-beta.81.1 ([`RELEASE_NOTES_1.0.0-beta.81.md`](RELEASE_NOTES_1.0.0-beta.81.md), scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md); no restart-cycle run for this hotfix yet (pass or fail is set by the release step only)

## What changed

- When a financial raise of the backup reserve is released and no emergency level is resolved at that moment (unload of the integration, a stored raise at startup, a failing resolver or handover), the reserve returns to the last resolved emergency level. That level is persisted. Otherwise it returns to the season default (winter 40, otherwise 30). It never returns to the 10 % protection floor. (#3083; PR #3157)
- The financial raise target is rounded down to the current SoC, never above it, so the inverter never charges from the grid to reach the reserve.
- New tests: `tests/test_reserve_release_level.py`.

## How to verify after installation

Open the diagnostics and look at the backup reserve block:

- After an unload or restart during a raise, the read-back equals the emergency level (40 in winter), never 10.
- The financial target is at most floor(SoC).

## Safety

- Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer.
- The owner's 10 % inverter cutoff is not changed, lowered or overridden.

## Upgrade notes

No settings or stored data change. Make a backup first: see [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).
