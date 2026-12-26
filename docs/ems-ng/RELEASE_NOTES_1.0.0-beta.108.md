# Release notes 1.0.0-beta.108

This release improves the boiler element peak learning and the boiler plan display, adds shadow-log rows for EV sessions and a per-day boiler shadow summary, makes plan-derived insight sensors go unknown when a planner round fails, and adds `reason` and `params` to the failing health items in diagnostics.

1.0.0-beta.108 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; the shadow and display changes do not alter the LP or any cost), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new boiler learned-peak counts and reason, the `days` list in the boiler shadow settlement block and `reason`/`params` on failing health items, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR, including tests/test_boiler_power_levels.py, tests/test_dashboard_boiler_card.py and tests/test_health_summarize.py; the LP rows are unchanged), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Boiler element peak (#4202):** the peak is also learned from today's quarters, never lowered, and diagnostics explain why no peak is learned. The option is never changed.
- **Boiler plan display (#4203):** the shown temperature follows the planner model (element steps at efficiency 1.0) and is capped at the maximum plus 1.0 K. Display only.
- **Boiler shadow per day (#4204):** diagnostics list planned versus measured energy per day, with coverage and a reason.
- **EV shadow rows (#4209) and joint actual charge (#4208):** the shadow log gets an EV row per quarter, and the joint actual uses the running charge run.
- **Insight sensors (#4213):** plan net cost and solve time go unknown when a planner round fails.
- **Savings figures (#4214):** a note in `docs/ems-ng/FINANCIAL_DEFINITIONS.md` explains why two savings figures differ for the same week.
- **Health diagnostics (#4222):** failing items carry `reason` and `params`.

## Install steps

- Install through HACS and restart Home Assistant. No automation change is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.108 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). Nothing here is proven in practice on an installation yet.
