# Release notes 1.0.0-beta.81

Fix release on 1.0.0-beta.80. Every point below is proven by synthetic tests only. None of it is yet proven on a live installation.

Points: (a) the EMS's own floor hold in dispatch mode 1 no longer blocks a planned charge quarter, (b) a new unavailable reason for the savings-versus-self-consumption sensor, (c) the first `no_forecast` skip after a Home Assistant start logs at INFO, (d) no reserve/floor HOLD under a guard inverter, (e) `hold_value_eur` per LP hold row (information only), (f) no financial HOLD and no HOLD in dispatch mode 1.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; this release adds an unavailable reason only and does not change the savings figures)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## What was wrong

- In dispatch mode 1 the EMS did not recognise its own floor hold as its own. A planned charge quarter was refused with `ownership_unproven` and the hold was released instead of the charge starting.
- While only days sealed before the comparison existed were saved, the savings-versus-self-consumption sensor gave no specific reason why it was unavailable.
- The first plan round skipped with `no_forecast` right after a Home Assistant start logged a WARNING, although the forecast is normally not there yet at that moment.
- Under a guard inverter the EMS could still write or renew a reserve/floor HOLD, also for explicit LP hold rows.
- In dispatch mode 1 emergency power is unproven, so a HOLD there could not be shown to be safe.

## What changed

- The EMS's own floor hold in dispatch mode 1 is recognised as `own_hold`, so a planned charge quarter can start over it. (#3065, #3066)
- New unavailable reason `legacy_baseline_pending` for `savings_vs_self_consumption`, shown when only days sealed before the comparison existed are saved. (#3067, #3069)
- The first plan round skipped with `no_forecast` after a Home Assistant start, before any round has succeeded, is logged at INFO instead of WARNING. Later or repeated skips stay WARNING. (#3068, #3070)
- Under a guard inverter the EMS writes and renews no reserve/floor HOLD, also not for explicit LP hold rows. (#3071, #3075)
- The LP computes `hold_value_eur` per plain hold row and publishes it (`current_row_hold_value_eur`, `HOLD_MIN_VALUE_EUR`). Information only. (#3072, #3074)
- No financial HOLD and no HOLD in dispatch mode 1, because emergency power in that mode is unproven. (#3076, #3079)
- No change to which registers are written: 0x0850 only by the managed writer, never 0x0712 or 0x084F. The inverter's own 10 % cutoff and the learned data are unchanged.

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

4. Holds are no longer written for financial reasons or in dispatch mode 1. The inverter's own emergency-power switch has priority over any EMS hold. Outage release and the inverter's own 10 % protection are unchanged.

## Upgrade notes

- Stored options, the reserves and the learned data stay as they are.

## Known limitations / next release

- Next release: #3077 (no charge/discharge run without a confirmed short dead-man; mode 2 only) and #3078 (per-dispatch diagnostics: mode, eps_safe, dead-man).

- All proof is synthetic until the post-install check; the physical behaviour on a real installation is still to be proven.
