# Release notes 1.0.0-beta.113

This release adds shadow scoring and a promotion gate for the weather load model, a simulation harness with two beta.113-versus-beta.112 scenarios, a second version of the plan-input archive with bounded retention, and new evidence: utilisation versus perfect foresight, quarter history price fields and a negative-price section in the daily report. It also fixes a negative `readback_age_s`, clarifies several next_action and EV sensor attributes, and stops the boiler being counted twice in the plan load while load buckets are immature.

**The weather load model only drives the plan after its promotion gate is met.** The gate needs at least 14 recorded days on the same basis, a MAE gain of at least 5 % with at least 10 days better, and a bias within the limits (see `ems/forecast/load_promotion.py`). Until then the model is scored in shadow and the learned load is used. Switching the option off keeps it in shadow for good. Whether the gate is ever met on a real installation is not known yet.

1.0.0-beta.113 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; the new utilisation and negative-price figures are diagnostics only, and the plan load change affects the forecast input, not a price or tariff), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the `ems_load_gate` promotion fields, the `forecast_archive`, `utilisation` and `negative_prices` blocks, the new quarter history fields, `planned_kwh_reason`, `floor_pct` and the EV `not_applicable_reason`, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR, including the load promotion, challenger gate, flex shadow, plan-input archive, evidence store, utilisation, negative price and plan horizon default tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Weather load promotion (#4354, #4356, #4357, #4358):** the challenger gate keeps a 28-day same-basis record window, a read-only promotion status reports MAE, bias and a reason, and `ems_load_gate` shows it with the active load source. The plan uses the weather load only once promotion is met.
- **Load forecast monitoring (#4348):** the champion is stored on the base-load basis and the window bias is pooled.
- **Shadows (#4339, #4341, #4342, #4343):** a fast 2-day ratio, an absence flag and an intraday re-anchoring shadow, with promotion status and flagged days. Shadow only; none steers the plan.
- **Plan load (#4340, #4347):** day +2 and +3 follow the public-holiday profile, and modelled flexible roles are no longer added back twice while buckets are immature.
- **Plan-input archive (#4364, #4365):** schema v2 with the estimated flag, published market price and temperature per quarter, a byte budget per day and a `forecast_archive` diagnostics block.
- **Evidence (#4366, #4367, #4368):** quarter history price fields, utilisation versus perfect foresight and a negative-price daily report section. Diagnostics only.
- **Sensors (#4331, #4332, #4333, #4334):** no negative `readback_age_s`, the write floor shown for `below_reserve`, `planned_kwh` from the planned LP energy and EV sensors marked not applicable while no car is connected.
- **Tooling and tests (#4344, #4355, #4359, #4360, #4361, #4362, #4363):** `docs/CONTRIBUTING.md` with the simulation rule, the harness in `tools/simulation/README.md`, the scenario `tools/simulation/scenarios/beta113_vs_beta112.py`, a plan horizon default test and a forecast learning data upgrade test.
- **Plan ownership repair (#4400, #4401, #4402, #4404):** the newest publication governs at quarter boundaries, a decision hold stops a running dispatch, early stops are recorded and stale admitted rows are superseded.
- **Newer net_export publication (#4410):** it supersedes a frozen grid_charge schedule so the export row starts in the same quarter. A code fix was needed (admission rule), with regression tests.
- **Export price sensor (#4405):** `plan_export_basis` follows the strategy regime of the shown quarter.
- **Dashboard (#4406):** the action now is separated from the next planned action, which shows its start time.
- **Line-115 port (#4409; #4389, #4390, #4393, #4397):** the `load_source` diagnostics field, `admitted_power_kw` on `battery_planned_power` and usable energy counted above the rounded write floor.
- **Write feasibility (#4395):** a hold covered by the active raise costs no write in the replay.
- **LP charge ceiling (#4396):** the learned table stays active when a higher SoC band has a higher limit.
- **Shadow only (#4398):** the write-budget constrained LP is measured in shadow (`lp_shadow` diagnostics) while the option is off, which is the default. It does not steer the plan.

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.113 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests, CI and the simulation scenarios). The simulation results come from synthetic and historical bundles and are not observed field behaviour. Nothing here is proven in practice on an installation yet: in particular, no field run has shown the weather load model meeting its promotion gate, and no field day has shown a negative-price quarter handled with the new report.
