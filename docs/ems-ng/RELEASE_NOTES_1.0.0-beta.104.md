# Release notes 1.0.0-beta.104

This release contains the practice-evidence diagnostics, a fail-closed hold write gate, clearer savings figures per scope, the load forecast gap breakdown with its backtest, EV status, discovery and shadow improvements, the shadow quarter log with EV, climate and boiler settlement, and several diagnostics and reserve fixes.

1.0.0-beta.104 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11


These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the new savings attributes only expose existing figures and no tariff calculation is changed), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: the hold gate is fail-closed and writes no new register; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new `practice_evidence` block, the new savings attributes and the forecast gap breakdown, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR; the forecast additions are diagnostics only and the LP, learned days and stored history are unchanged), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Hold write gate (#4060):** the benefit is resolved from the explanation, then the holding figure; when it is unknown the write is skipped (fail-closed).
- **Hold label (#4061):** the hold label and the reserve-holds check compare the register read-back with floor(SoC).
- **Practice evidence (#4062, #4063):** a new diagnostics block `practice_evidence` with hold events, planned discharge executed and charge confirmed by SoC change.
- **Shared hold decision (#4064):** `next_action` and `next_planned_action` use one held-at-reserve decision.
- **Financial basis (#4065):** one financial comparison basis is documented in `FINANCIAL_DEFINITIONS.md`.
- **Savings sensors (#4066, #4067, #4068):** baseline, level, wear and stored-value inclusion are exposed; saving versus no battery and versus plain self-consumption are shown separately per scope; payback time has a seasonal correction as a separate attribute.
- **Sealed day rows (#4069, #4070, #4075):** diagnostics explain a null `planned_net_cost_eur`; purchase value and stored value follow one valuation rule; the finance-day efficiency source is sealed from the key the settlement emits.
- **Settlement tests (#4071, #4072):** a 2027 day-settlement test without netting and a test across the 31-12 to 1-1 transition.
- **Performance windows (#4074):** each excluded day reports the assumption field or tuple mismatch.
- **Load forecast (#4076, #4077, #4078, #4079):** a gap breakdown of champion, legacy total and actual base load; a backtest against a base-load-native profile; a base-load-native issued series recorded in shadow (diagnostics only); the double-count check names its rejection reasons and gives a labelled provisional verdict.
- **Reserve recovery (#4122):** a sub-1-point shortfall that is only the rounding gap above the device stop level is ignored.
- **EV status and charge now (#4098, #4100, #4101, #4103):** `awaiting_authorization` is its own state; `ev_status` exposes target SoC source and need source; `ev_required_energy_kwh` is an optional fallback hidden when an EV SoC sensor is linked; Charge now reports `authorization_required` at the deadline.
- **EV discovery (#4097):** suggests car charge limit, plug, SoC age and energy counter entities.
- **EV shadow (#4096, #4099, #4102):** the charge is planned while authorization is awaited; the real EV reason is shown beside `no_ev_spec`; the side plan replans on a new SoC.
- **Shadow quarter log and settlement (#4091, #4092, #4093, #4088):** persistent per-quarter store; measured EV session charge and session rows; measured airco energy and EUR per room; boiler settlement gaps explained and reported in `settlement_7d`.
- **Diagnostics and sensors (#4128, #4129, #4131):** the economic action sensor ignores a stale `stop_reason`; reliability and confidence figures label their basis; `finance_days` reports a missing day as a gap.
- **Prices and tariffs (#4090, #4089):** the second price source is cross-checked once per newly stored day; an end-to-end test covers a supplier switch.

## Install steps

- Install through HACS and restart Home Assistant. No automation change is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.104 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). None of the items is proven in practice on the installation yet.
