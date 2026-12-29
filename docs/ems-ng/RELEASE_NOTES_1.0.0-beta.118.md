# Release notes 1.0.0-beta.118

Programme line beta.118 on top of 1.0.0-beta.117. It fixes the six-figure, month/year record and net-return restore figures around the 2026/2027 boundary, shows a clear status on the EV sensors when no car is connected, and adds many shadow-only diagnostics and records. The 2027 behaviour (tariff regime, netting rules) is proven by synthetic tests and replays only, not by live data, until it has been seen live after the year change.

1.0.0-beta.118 is a full release (Latest, prerelease false).

No inverter register, cutoff, reserve level or threshold is changed by this release. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options

- Everything set on by default in beta.117 stays on.
- New options are default off: the published export row of the running quarter (#4940) and the one-time boiler setpoint rollback when `permit_boiler` closes (#4907). An absent key resolves to off.

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof; 2027 items stay synthetic until proven on live data.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: six-figure scopes, period records and net-return restore are covered by tests across the 2026/2027 boundary; the 2027 regime is proven synthetically, not live)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new diagnostics, records and EV sensor statuses are covered by their tests)
- Gate 10: evidence full CI run of the release PR to main (regression: the year-boundary, reconciliation and export-row tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## What changed for you

- **Fixes (finance and records):** six-figure periods follow the local date (#5002) and read the regimes their period covers (#5005); net-return restore across a month boundary keeps the unsealed last day (#5003); the month record status follows the calendar and the year record shows days with value and total days (#5004).
- **Fix (EV sensors):** the sensors show "not connected" instead of "unknown" and name a separate "charger delivers no data" reason (#4997).
- **Fixes (planning and evidence):** a planned export row for the running quarter is published and executed or skipped with a reason, behind a default-off option (#4940); payback shows an explicit "insufficient history" status (#4959); `practice_evidence` books a planned discharge only at 50 % or more of the planned kWh (#4955); battery flow register repairs for grid-charge quarters (#4948, #4950); a post-netting quarter is never valued without a known feed-in price (#4923).
- **Shadow only and diagnostics, no live behaviour:** forecast error attribution and live-versus-shadow summaries (#4960, #4961, #4962), PV forecast per Solcast site and cloudiness factor (#4982, #4983), boiler shadow rows and diagnostics (#4900, #4903, #4906, #4908), export delivery and reason records (#4915, #4916), campaign power basis (#4989) and more; see the changelog for every issue.
- **Fixed benchmark and tooling:** versioned manifest, hash check and `run` subcommand (#4978, #4979, #4980), regime replay switch (#4926).
- **Tests and docs:** year-boundary integration and reconciliation tests (#5006, #5007), the 2027 checklist mapped to test names (#4928), savings figures documented (#4911), regression tests for export rows (#4938, #4970, #4988).

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.
- Do not update during the night charge window (02:15-05:00 UTC).
