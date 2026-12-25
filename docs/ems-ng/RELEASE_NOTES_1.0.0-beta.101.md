# Release notes 1.0.0-beta.101

This release collects the work on the programme line since beta.100: climate per-room shadow inputs, recognition diagnostics, an unconfirmed NextEnergy catalogue entry, the flex-route load bias shadow, and display and diagnostics fixes for the plan, the quarter record and the finance days.

**Everything new here is shadow or diagnostics only. There is no new automatic control.** Nothing new is sent to the charger, the car, the boiler or an airco. No inverter register, cutoff, reserve level, threshold or write gate is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof; practice proof on the installation is still open. The gates are
listed as evidence, not as pass. The route is: the full CI run of the release PR
to main, then Nightly on main after the merge, then Restart cycle on main, one
after the other. `release.yml` is dispatched with `prerelease=false` only when
they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the savings definitions, the finance-day comparison at equal end inventory and the self-consumption discharge value are covered by their unit tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; reserve and writer stay unchanged), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the climate_rooms block, the recognition checks, the load bias shadow evidence and the quarter record, with the entity count and the docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

One plain line per item (synthetic proof only; display and diagnostics unless stated):

- **Climate per-room inputs (#4015-#4017, #4023):** the per-room inputs are computed read-only when airco planning is off. Shadow only; no airco is controlled.
- **Climate migration (#4022):** the legacy `airco_devices` list is mapped to a `rooms` option when the entry moves from 2.14 to 2.15. This is a config migration only; no new control.
- **Climate diagnostics (#4024):** `climate_rooms` is a stable block per room with documented fields.
- **Recognition diagnostics (#4018, #4025):** diagnostics show the AlphaESS recognition checks behind `shadow_evidence` `not_recognised`. Diagnostics only.
- **NextEnergy Zonnebonus (#4019, #4021):** the 2027 catalogue holds the unconfirmed Zonnebonus component (max EUR 75 per contract year). It has no effect on planning or on the comparison.
- **Flex-route load bias shadow (#3998-#4000, #4001, #4002, #4005):** a pure shadow factor for the base-load part only (#4001), a daily shadow-versus-actual measurement (#4002) and a gate verdict in diagnostics (#4005). Measure only: no switch, no LP change.
- **Bias diagnostics (#3997):** diagnostics point `bias_correction` at `bias_evidence` when the load bias runs on the flex route.
- **Finance days (#4013, #4009):** the hindsight optimum and the realised day are compared at equal end inventory (#4013); the achievable level is explained or filled instead of `no_input` on every day (#4009). Display only.
- **Quarter record (#4010):** a quarter measured as M names the source sensor and its last value.
- **Quarter decision (#4011):** the effective hold is shown while the backup reserve holds the battery.
- **Savings figures (#4012):** one documented definition per level, with matching period, in sensors and diagnostics.
- **next_planned_action (#3996):** reports price, expected value and net value for a self-consumption discharge.
- **EV plan sensors (#3993):** report `not_connected` as the unknown reason when no car is connected; the EV unknown reasons are documented.
- **minimum_soc_forecast (#3992):** stays unknown while the plan holds the reserve floor; the projection floor is unrounded when the hard minimum already equals the reserve.

## Install steps

- Install through HACS and do a full Home Assistant restart. The 2.14 to 2.15 migration maps `airco_devices` to a `rooms` option; check the room options afterwards.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.101 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). None of the items is proven in practice on the installation yet; practice proof is still open and follows after installation. The shadow items prove nothing about live behaviour until they are measured on the installation.
