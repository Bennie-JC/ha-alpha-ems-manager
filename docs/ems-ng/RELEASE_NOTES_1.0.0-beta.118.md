# Release notes 1.0.0-beta.118

This release follows 1.0.0-beta.117. It adds records, diagnostics and shadow comparisons, one default-off export option and a fixed benchmark harness. It changes no planning, tariff or execution default.

1.0.0-beta.118 is a full release (Latest, prerelease false).

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options

- New and default off: publish and execute the planned export row of the running quarter, or skip it with an explicit reason (#4966); restore the base boiler setpoint once when `permit_boiler` closes (#4951).
- Everything that was on by default in beta.117 stays on.

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof. Items for 2027 (tariffs, post-netting behaviour, year boundary) are synthetic until proven on live data.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; 2027 regime tests are synthetic)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new records and diagnostics blocks are covered by their tests)
- Gate 10: evidence full CI run of the release PR to main (regression: the export row, battery flow register and year boundary tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## What changed for you

- **Fixes:** the running quarter's planned export row is published and executed or skipped with a reason, default off (#4966); battery flow register repairs and reasons for skipped quarters (#4954, #4953, #4958); `planned_discharge_executed` needs at least 50 % measured discharge (#4964); no post-netting export valuation without a known feed-in price (#4932); expected-empty payback status (#4967).
- **Diagnostics, record only:** month gap explanation, payback day completeness, rebuilt closed-day savings, plan row mismatch flag, published export row log, net_export campaign power basis, boiler breakdowns and read-back capability (#4918, #4943, #4945, #4973, #4957, #4994, #4921, #4933).
- **Shadow only, no live behaviour:** load forecast scoreboard, attribution and robust factor, euro-weighted valuation, PV forecast per Solcast site, cloudiness factor and offline PV error report (#4965, #4968, #4969, #4974, #4992, #4995, #4985); boiler shadow rows and windows (#4944, #4929, #4952, #4935).
- **Tooling and docs:** fixed benchmark manifest, script and documentation (#4986, #4987, #4990, #4993); forced regime replay switch (#4931); savings figure docs (#4942).
- **Tests:** tariff regime single source (#4930), year-boundary scenario and 2027 checklist mapping (#4934, #4936), running-quarter export regressions (#4946, #4975, #4991).

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.
- Do not update during the night charge window (02:15-05:00 UTC).
