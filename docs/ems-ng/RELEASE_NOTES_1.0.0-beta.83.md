# Release notes 1.0.0-beta.83

Fix release on 1.0.0-beta.82, all in the backup reserve. The proof is synthetic only.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The full CI follows on the release PR, so the gates are listed
as evidence with a test reference, not as pass. Practice validation on the
installation follows after installation.

- Gate 7: evidence carried over from 1.0.0-beta.82 ([`RELEASE_NOTES_1.0.0-beta.82.md`](RELEASE_NOTES_1.0.0-beta.82.md)); no finance or holding code changed in this release
- Gate 8: evidence (reserve protection: tests/test_backup_reserve_startup_path.py, tests/test_backup_reserve_writer.py, tests/test_financial_reserve_handover.py and tests/test_diagnostics_backup_reserve_eps.py; the full CI on the release PR decides pass; practice validation follows after the installation)
- Gate 9: evidence (diagnostics: tests/test_diagnostics_backup_reserve_eps.py; the full CI on the release PR decides pass; practice validation follows after the installation)
- Gate 10: evidence (regression: tests/test_backup_reserve_startup_path.py and tests/test_release_regressions.py; the full CI on the release PR decides pass)
- Gate 11: evidence carried over from 1.0.0-beta.81.2 ([`RELEASE_NOTES_1.0.0-beta.81.2.md`](RELEASE_NOTES_1.0.0-beta.81.2.md), scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md); no restart-cycle run for this release yet (pass or fail is set by the release step only)

## What changed

### Backup reserve

- A raise to the level of the raise just released, inside that raise's end (a restart or install cycle), is counted on its own capped counter (2 per day), inside the 6 raises per day bound. (#3170)
- A restored financial anchor is kept through empty or gated rounds right after startup. (#3171)
- A failed or timed-out financial release on unload is logged, persisted and shown in diagnostics as `release_failed` and `release_failed_at` until the next successful step. (#3172)
- Diagnostics also show `writes_today_financial_reassert`.

## How to verify after installation

- Diagnostics show `writes_today_financial_reassert` and `release_failed` in the backup reserve section.

## Safety

- Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer.
- The owner's 10 % inverter cutoff is not changed, lowered or overridden.

## Upgrade notes

No settings change. Stored data gains optional backup reserve fields that older data does not need. Make a backup first: see [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).
