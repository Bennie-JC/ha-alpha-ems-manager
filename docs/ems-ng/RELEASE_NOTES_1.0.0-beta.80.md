# Release notes 1.0.0-beta.80

Feature release on 1.0.0-beta.79.2. Every point below is proven by synthetic tests only. None of it is yet proven on a live installation.

Points: (a) the reserve hold is cleaned up to one guard, (b) the legacy Force Charging helpers stay quiet after a reload, (c) the savings and report figures value the end-of-day battery on both sides, (d) wear as marginal cost behind the `wear_basis` option (default unchanged), (e) tariff catalogue updates, (f) planned-power sensor and plan-row consistency, (g) dispatch-time register naming and docs.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; this release changes the savings and report figures, see "What changed")
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## What was wrong

- Two reserve guards left duplicate hold diagnostics, loose hold attributes, extra restore paths and hold-only dead-man parts next to the inverter guard.
- After a reload or a restart in a rest row, the legacy Force Charging helpers could still be written.
- The savings and report figures valued the end-of-day battery on one side only, so `trading_gain` and the missed-value baseline were not comparable. The wear rate of a sealed day was not stored, so sums over days could not be made consistent.
- The planned battery power sensor showed the modelled self-consume power instead of the executed decision, and plan-series rows could differ after the self-consume overlay and dwell smoothing.
- The tariff catalogue lacked the Eerste Kamer adoption of the 2027 statutory entry and the Tibber 2027 sales fee, and the diagnostics did not say why a conditional bonus is unconfirmed.

## What changed

- Reserve-hold cleanup to one guard (D-0381; #3012-#3020). Exactly one guard protects the reserve: the inverter when the 0x0850 read-back is fresh and matching, otherwise the EMS hold as fallback. Diagnostics now carry one guard block (the duplicate enforcement and floor_hold blocks are gone); the loose hold attributes are removed from the reserve-reason sensor and the dashboard card (it shows `reserve_guard`); the extra restore paths of the hold are cleaned up (tolerant read of the stored `floor_hold`, no save when the record is unchanged, learned data and options kept); the dispatch dead-man is one simple financial timer; regression tests cover an outage and a read-back mismatch with both guards; helper scripts, the fake inverter and the restart-cycle and dashboard-seed checks follow the guard block; the docs (en and nl) are rewritten for the single guard. (#3013, #3014, #3016, #3017, #3019, #3020, #3029, #3030, #3039, #3047, #3048, #3054, #3055)
- The legacy Force Charging helpers are no longer written after a reload or a restart in a rest row, and a new outage reload and restart test (with a control case) covers it. (#3026, #3027, #3028)
- Savings and report fix. The end-of-day battery value is now counted on both sides: `trading_gain` and the missed-value baseline value the end state of charge with one price, a baseline total (cash plus end-SoC value) is sealed per day for self-consumption, and the stale docs wording is fixed. The wear rate is recorded per sealed day and sums over days are consistent (a `sealed_wear_rate_range` helper and attributes on the savings sensors and the net-return sensor). (#3031, #3033, #3034, #3036, #3041, #3043, #3046)
- Wear as marginal cost. A pure marginal wear cost function over expected throughput; a new option `wear_basis` with `current`, `marginal` or `throughput-bound`. The default is `current`, so the default wear value is unchanged. The legacy warranty-cycles option is relabelled as expected technical life (label and description only, no migration, stored values stay). A wear scenario matrix tool (wear basis by annual throughput, on the replay harness) is added. (#3032, #3035, #3037, #3038, #3040, #3042, #3044, #3045)
- Tariff catalogue updates. The statutory 2027 entry records the adoption of the Belastingplan 2027 by the Eerste Kamer (status stays announced). The next-year diagnostics explain why a conditional feed-in bonus (Zonneplan 10 %) shows as unconfirmed (`reason` per field status, `condition_pending_kinds`). Tibber feed-in records the sales fee of 0.0180 EUR/kWh as an assumed 2027 value and the profiles are consistent. (#3049, #3050, #3051, #3052, #3056, #3060)
- Planned battery power sensor and plan rows. The planned battery power sensor shows the power of the executed decision; the modelled self-consume power moves to an estimate attribute. Plan-series rows stay consistent after the self-consume overlay and dwell smoothing. Diagnostics `hold_execution` shows the running hold record's reason. (#3057, #3058, #3059, #3061, #3062, #3063)
- Dispatch-time register naming and docs. `DISPATCH_TIME_REGISTER` is verified: 0x0887 is the one used duration register and the 0x0888 low word is documented as unconfirmed, in the code comment and the docs. (#3018, #3053)
- No change to which registers are written: 0x0850 only by the managed writer, never 0x0712 or 0x084F. The inverter's own 10 % cutoff and the learned data are unchanged. The default wear value is unchanged.

## Tests

- tests/test_wear_scenario_matrix.py (new)
- tests/test_translations.py
- Regression tests for outage and read-back mismatch with both guards, the Force Charging restart test, the wear basis, the end-SoC valuation, sealed-day wear rate, the tariff entries, the planned power sensor and plan-row golden test.

## Safety (release gate conditions)

Proof level: synthetic test only.

1. Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer (`backup_reserve.py`), and only when `managed_backup_reserve` is on.
2. The owner's 10 % inverter cutoff is not changed, lowered or overridden by the EMS; the reserve is never below the fixed 10 % protection.
3. The default wear value is unchanged: `wear_basis` defaults to `current`.

## Upgrade notes

- Stored options, the reserves and the learned data stay as they are. The expected-life option keeps its stored value; only its label changed.
- Savings and net-return figures can differ from beta.79.2 because the end-of-day battery value is counted on both sides.

## Known limitations

- All proof is synthetic until the post-install check; the physical behaviour on a real installation is still to be proven.
- The 0x0888 low word of the dispatch duration is documented as unconfirmed.
