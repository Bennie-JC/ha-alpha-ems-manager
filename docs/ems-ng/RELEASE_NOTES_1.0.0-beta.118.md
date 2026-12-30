# Release notes 1.0.0-beta.118

Programme line beta.118 on top of 1.0.0-beta.117. It fixes the six-figure, month/year record and net-return restore figures around the 2026/2027 boundary, shows a clear status on the EV sensors when no car is connected, and adds many shadow-only diagnostics and records. The 2027 behaviour (tariff regime, netting rules) is proven by synthetic tests and replays only, not by live data, until it has been seen live after the year change.

1.0.0-beta.118 is a full release (Latest, prerelease false).

No new inverter register is written and no cutoff or threshold is changed by this release. With `financial_hold_between_charges` (on by default) the backup reserve level written in a hold between two charges can differ from beta.117 (the held SoC instead of the remembered level), still through the backup reserve writer and its gates. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options

An absent key resolves to the default named here; an explicit stored value stays.

- On by default: `export_running_quarter_row` (#4940, director decision): a planned export row for the running quarter is published and executed, or skipped with an explicit reason. Set to off it behaves as beta.117. `financial_hold_between_charges` (#5058): a hold of at least two quarters between two charges writes the held SoC instead of the remembered level; the budget, last-slot and value gates stay in force and off restores the old behaviour. Everything set on by default in beta.117 stays on.
- Default off: `boiler_release_on_gate_close` (#4907), `weather_load_add_back_flex` (#5000), `hold_value_cumulative` (#5024) and `dispatch_readback_settle` (#5078 / PR #5081).

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof; 2027 items stay synthetic until proven on live data.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: six-figure scopes, period records and net-return restore are covered by tests across the 2026/2027 boundary; the 2027 regime is proven synthetically, not live)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed; the held-SoC reserve write of #5058 is covered by its tests and the write guard tests; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new diagnostics, records and EV sensor statuses are covered by their tests)
- Gate 10: evidence full CI run of the release PR to main (regression: the year-boundary, reconciliation and export-row tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## What changed for you

Proof status: the 2027 items (tariff regime, netting rules) are covered by synthetic tests and replays only and stay synthetic until they are seen on live data after the year change. Nothing in this release has live proof yet.

- **Fixes (finance and records):** six-figure periods follow the local date (#5002) and read the regimes their period covers (#5005); net-return restore across a month boundary keeps the unsealed last day (#5003); the month record follows the calendar and the year record shows days with value (#5004); a missing `ev_kwh` in a finance day row is repaired from the EV power statistics (#5035); the open EV session build-up survives a restart (#5036); the 7-day performance window compares only efficiency source and wear basis (#5027).
- **Fix (EV sensors):** "not connected" instead of "unknown" and a separate "charger delivers no data" reason (#4997).
- **Execution fixes:** the running-quarter export row (#4940, on by default) and the held SoC in a hold between two charges (#5058, on by default). Both keep the reserve floor, the 14 kW limit and the existing write guards; no new register writer is added.
- **Other fixes:** payback shows an explicit "insufficient history" status (#4959); `practice_evidence` books a planned discharge only at 50 % or more of the planned kWh (#4955); battery flow register repairs (#4948, #4950); a post-netting quarter is never valued without a known feed-in price (#4923).
- **New sensors and display:** airco expected consumption (#5001); EV expected kWh without a car with a source kind (#4999); provisional today value (#5019); finance cell source model (#5017); import and export price sensors show 3 decimals (#5041); dashboard cards for reserve read-back, executed action, euro formatting, six-figures, comparison, investment and payback in Dutch (#5042 to #5049, #5060, #5062).
- **Shadow only and diagnostics, no live behaviour:** forecast error attribution and live-versus-shadow summaries (#4960, #4961, #4962), PV forecast per Solcast site and cloudiness factor (#4982, #4983), boiler shadow rows and diagnostics (#4900, #4903, #4906, #4908), export delivery and reason records (#4915, #4916), hold-gate comparison (#5026), `reserve_not_binding` (#5061), hold evidence and settlement (#5066 / PR #5079, #5067 / PR #5083), plan publication log marker (#5076 / PR #5080), quarter history first action and solve count (#5077 / PR #5082), post-stop peak record (#5054) and more; the changelog lists every issue.
- **Fixed benchmark and tooling:** versioned manifest, hash check and `run` subcommand (#4978, #4979, #4980), regime replay switch (#4926).
- **Tests and docs (synthetic proof, not live):** year-boundary integration and reconciliation tests (#5006, #5007), the 2027 checklist mapped to test names (#4928), savings figures documented (#4911), regression tests for export rows (#4938, #4970, #4988).

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.
- Do not update during the night charge window (02:15-05:00 UTC).
