# Release notes 1.0.0-beta.117

Includes the unpublished 1.0.0-beta.116 hotfix on top of 1.0.0-beta.115 (beta.116 was never published). On beta.115 a correct campaign stop was followed by a false dead-man verdict on a dispatch that had already stopped, and the 5/10 minute fallback then refused every battery start for an hour (`deadman_not_short`). This release turns the existing guard on by default.

1.0.0-beta.117 is a full release (Latest, prerelease false).

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options that are on by default

An absent key resolves to on; an explicit stored `false` stays off.

- `deadman_review_after_stop_guard` (#4862, P0 fix): the dead-man review discards a pending short write without a verdict once a rest-value write followed it or the dispatch is no longer active. A short dead-man that is really not applied on an active dispatch still sets the fallback. Proven by a replay of the 29-12 sequence (`tests/test_deadman_review_replay_20261229.py`).
- Everything set on by default in beta.115 stays on.

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new records are covered by their tests)
- Gate 10: evidence full CI run of the release PR to main (regression: the dead-man guard tests and the option-default tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## What changed for you

- **Fix (#4862):** the dead-man review-after-stop guard is on by default.
- **Records and diagnostics, record only or default off:** measured battery DC round-trip loss per quarter, per day and in the diagnostics register (#4860); shadow planner variants behind a default-off option (#4849); bounded plan publication log module (#4840).
- **Since beta.116, record only or default off:** P1 import/export deltas, SoC-to-reserve margin and a hold peak tracker in the insight records (#4883, #4887); net return sensors for this week and this year (#4882); finance shows the open month/year and days with data (#4878); plan publications and readback mismatches in diagnostics (#4868, #4867); shadow variants (#4865, #4866, #4869); the open quarter's schedule row follows the current plan view behind a default-off option (#4877).
- **Fix:** payback battery falls back to closed finance day rows when the net-return ledger has no sealed days (#4891).
- **Wording and tests:** the hold explanation says holding saves the amount (#4855); regression tests for the write budget (#4861), net-return failure (#4841) and export rows after a grid-charge takeover (#4851); CI guard fixes (#4850, #4857).

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.
- Do not update during the night charge window (02:15-05:00 UTC).
