# Release notes 1.0.0-beta.119

Programme line beta.119 on top of 1.0.0-beta.118. It adds diagnostics and record-only additions (reserve read-back, discharge blocks per evening, read-back mismatch sizes, decision-day error register, dispatch path per quarter), a default-off option that subtracts airco energy from the learned base, a text fix on the decision card, and more year-boundary and 2027 finance tests. The 2027 behaviour (tariff regime, netting rules, prices) is proven by synthetic tests and replays only, not by live data, until it has been seen live after the year change.

1.0.0-beta.119 is a full release (Latest, prerelease false).

No new inverter register is written and no cutoff or threshold is changed by this release. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options

An absent key resolves to the default named here; an explicit stored value stays.

- New, default off: `learned_base_subtract_airco` (#5136, PR #5155), `plan_rows_suppress_charge_near_full` (#5104), `open_row_for_published_grid_charge` (#5101), `execution_carry_within_soc_step` (#5103) and the option that lets a restart after `stage_a_hold` in the same quarter skip the start cooldown (#5102). With them off, live behaviour equals beta.118.
- Everything set by default in beta.118 stays as it was.

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof; 2027 items stay synthetic until proven on live data.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the year-boundary, payback and 2027 finance tests cover the 2026/2027 boundary; the 2027 regime and prices are proven synthetically, not live)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new diagnostics, records and payback attributes are covered by their tests)
- Gate 10: evidence full CI run of the release PR to main (regression: the year-boundary, payback and execution tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## What changed for you

Proof status: the 2027 items (tariff regime, netting rules, price path, hold value with export below import) are covered by synthetic tests and replays only and stay synthetic until they are seen on live data after the year change. Nothing in this release has live proof yet.

- **Diagnostics and record-only, no live behaviour:** `backup_reserve_readback_percent` next to `inverter_cutoff_percent` (#5086), an `unclassified` remainder in recurring faults (#5085), planned-versus-executed discharge per evening block (#5089, #5090), read-back mismatch size and retry result (#5093, #5094), dead-man alternation read-back counted separately (#5097), decision-day `error_register` and `gap_counts` (#5119), dispatch path and fallback-path reason per quarter (#5148), the shadow value learned base without airco (#5135).
- **Airco and the learned base:** option `learned_base_subtract_airco` (#5136), default off. Off keeps the learned base as in beta.118.
- **Execution (all default off):** a named refusal when a published grid-charge target has no open quarter (#5100), a regression test for the 06:00-06:45 sequence (#5099), and the options listed above (#5101, #5102, #5103, #5104).
- **Payback:** `complete_days` and a reason per incomplete day (#5111), a day with at least 95 % measurement coverage counts (#5113).
- **Fixes:** the decision card no longer says "reserve below the current charge" when the reserve read-back is not fresh (#5133); restart-cycle skips airco sensors the seed does not create (#4996); regime replay refuses an unconfirmed purchase markup (#5151).
- **Tests (synthetic proof, not live):** year-boundary payback and partial-first-day tests (#5112, #5114), regime label (#5138), 2027 price path (#5139), hold value with export below import (#5140), battery double energy tax scope (#5141), new-year checklist guard (#5152).

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.
- Do not update during the night charge window (02:15-05:00 UTC).
