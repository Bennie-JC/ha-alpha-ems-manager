# Release notes 1.0.0-beta.81

Release on 1.0.0-beta.80 with emergency power safety, a financial backup reserve layer with fail-safe, the complete removal of HOLD via dispatch, execution and finance fixes and new diagnostics. Every point below is proven by synthetic tests only. None of it is yet proven on a live installation.

Items marked as not merged yet (#3103 in PR #3113) will be merged before the release.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; this release changes which days are sealed and gates default tariffs, see Finance)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## What changed

### Safety

- Emergency power safety: a charge or discharge run is started only in dispatch mode 2 with a dead-man of at most 180 s. No run starts when the inverter fallback is 5 or 10 min (reason `deadman_not_short`), and a running run is stopped at once if that condition is lost. Runs are renewed without interruption. (#3077, #3078; PR #3094, #3095)
- Fail-safe for a financially raised backup reserve: the raise has a bounded end time, is persisted, is enforced again on startup and is released on unload. When the EMS or Home Assistant fails while the reserve is raised, it returns to the emergency level. A failing financial handover never blocks the emergency reserve write. (#3083; PR #3106, #3110)
- No HOLD via dispatch is written any more: the coordinator callers, timers, dispatch situations, helper modules and the stored `floor_hold` record are removed, with a tolerant read of old data. (#3086, #3088, #3089; PR #3112)

### Reserve control

- New backup reserve layer: the effective reserve is the maximum of the emergency reserve and the financial target. The target never exceeds the current SoC, uses hysteresis and a minimum duration, and writes are counted per day. The write limit never blocks a return to the emergency level. (#3081; PR #3096)
- The planner computes the financial reserve target and its end time. (#3085)

### Execution

- A resumed own charge run is not withdrawn by the first quarter refresh after a Home Assistant restart. (#3082; PR #3097)
- A planned charge row starts at once after a campaign ends; no `quarter_expired` stop follows seconds after a start, and every non-start has a reason. (#3084; PR #3111)
- The register read probe stops re-reading blocks the inverter does not answer. (#3101; PR #3104)
- The own floor hold in dispatch mode 1 is recognised as `own_hold`, so a planned charge quarter can start over it. (#3065)
- Under a guard inverter the EMS writes and renews no reserve/floor HOLD, also not for explicit LP hold rows; no financial HOLD and no HOLD in dispatch mode 1. (#3071, #3076)

### Finance

- Post-netting quarters are gated by the tariff gate when no supplier profile is resolved, so no silent default tariff is used. (#3098; PR #3099)
- Days with a bounded number of gap quarters are sealed. Gap quarters are excluded from every benefit term and the coverage is published in diagnostics. (#3100, #3103; the helper is merged as PR #3105, the sealing wiring is in PR #3113 and not merged yet, it will be before the release)
- The LP computes `hold_value_eur` per plain hold row and publishes it. Information only. (#3072)
- Added the unavailable reason `legacy_baseline_pending` for `savings_vs_self_consumption`. (#3067)

### Diagnostics and UI

- Diagnostics for the financial reserve layer: writer snapshot keys, the unarmed fallback shape, and the new `eps_safe` (false until proven) and `eps_safe_state` (`unproven`) fields. Per-dispatch diagnostics show mode, `eps_safe` and the dead-man applied. (#3087; PR #3112, #3095)
- The `lp_plan_series` quarter series is computed once per plan revision instead of on every state write, and is recomputed when the reserve or the plan changes. (#3102; PR #3108)
- The plan series shows the reserve-covered current quarter as hold and carries the modelled SoC shift into the following rows. (#3107; PR #3109)

### Fixes

- Dashboard syncs are serialised across an entry reload, so diagnostics never show a false `user_modified`. (#3090; PR #3092)
- The options form sanitises stale stored numeric values before pre-filling, so a save never fails validation. (#3091; PR #3093)
- The first `no_forecast` skip after a Home Assistant start is logged at INFO instead of WARNING. (#3068)

## Tests

- tests/test_floor_hold_ownership.py
- tests/test_realised_savings.py
- tests/test_ems_skip_retry.py
- tests/test_translation_keys_finance.py
- tests/test_no_hold_write_in_mode_1.py
- tests/ems/optimizer/test_hold_value.py
- tests/test_hold_execution_diagnostics.py

## Safety (release gate conditions)

Proof level: synthetic test only.

1. Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer (`backup_reserve.py`), and only when `managed_backup_reserve` is on.
2. The owner's 10 % inverter cutoff is not changed, lowered or overridden by the EMS; the reserve is never below the fixed 10 % protection.
3. The protection floor of 10 % is unchanged.

4. No HOLD via dispatch exists any more; the backup reserve is the only financial hold mechanism and never goes below the emergency level. Runs need mode 2 and a dead-man of at most 180 s.

## Upgrade notes

- The backup reserve is now the only financial hold mechanism. HOLD via dispatch no longer exists.
- The stored `floor_hold` record is discarded on first load. Other stored options, the reserves and the learned data stay as they are.
- The diagnostics report `eps_safe` false (`eps_safe_state` unproven) until emergency power is proven.

## Known limitations

- #3103 (PR #3113) is not merged yet; it will be before the release.
- All proof is synthetic until the post-install check; the physical behaviour on a real installation is still to be proven.
