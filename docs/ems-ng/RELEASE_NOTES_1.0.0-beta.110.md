# Release notes 1.0.0-beta.110

This release makes the readable car charge limit the only EV target and removes the `ev_charge_limit` option, remaps and guards against a home-battery counter used as EV session energy, persists EV session energy and cost, adds an EV connection verdict and a shadow-exit checklist, improves hold settlement and hold evidence, reports the effective boiler power, isolates input faults in the battery plan, and seals finance rows with a reliable `efficiency_source`.

1.0.0-beta.110 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; the hold settlement is relabelled as a price comparison with the leak loss shown separately, sealed finance rows get a labelled `efficiency_source`, and the EV session cost is persisted as a record only), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the boiler power diagnostics, the EV connection verdict, the shadow-exit checklist, `measured_ev_so_far_kwh` and the EV target number removal, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR, including the EV planning, config migration 2.15 to 2.16, boiler and hold evidence tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **EV charge limit (#4259, #4264, #4268):** the readable car charge limit is the only target. The `ev_charge_limit` option and the EV target number are removed; existing entries migrate (2.15 to 2.16) to no EV cap. Every change of the car limit triggers a replan (#4265).
- **EV session energy (#4269, #4270):** a home-battery counter configured as `ev_energy_added_entity` is detected and remapped, and never read as EV session energy at runtime.
- **EV session record (#4261, #4260, #4267):** session kWh and cost are kept across restarts, the per-quarter EV charger power is recorded, and the shadow plan is stored at session start.
- **EV connection and shadow exit (#4262, #4263):** one connection verdict with its source, and a read-only shadow-exit checklist in diagnostics.
- **'Nu laden' stop check (#4266):** uses the session-energy estimate and the car limit.
- **Hold (#4247, #4248, #4249, #4281):** per-quarter over-limit sample evidence, the leak evidence excludes over-limit samples (not the control path), the settlement is a price comparison with the measured loss shown separately, and a hold after a restart is counted with its reason.
- **Boiler (#4254, #4255, #4257, #4280):** the effective boiler power is used in the surplus-export settlement and reported with its source; quarters with a modelled price are left out of the boiler expectation; shadow boiler data stays usable across migration, restart and pruning.
- **Battery plan (#4256, #4258):** a fault in the airco, boiler or EV input is isolated and the planner falls back stepwise before giving up.
- **Finance and load (#4279, #4282):** sealed finance rows carry a reliable `efficiency_source`; the expected house load lists the measured EV.

## Install steps

- Install through HACS and restart Home Assistant. The config migration runs on its own; check that you no longer rely on an EMS EV charge cap.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.110 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). Nothing here is proven in practice on an installation yet.
