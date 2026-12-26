# Release notes 1.0.0-beta.107

This hotfix release keeps the battery plan during a boiler legionella cycle. In 1.0.0-beta.106 (and 105) the boiler legionella-step upper bound could make the LP infeasible, so the solve failed and the battery plan disappeared. The planner now retries once without the boiler load and keeps the battery plan. It also contains an EV entity discovery fix and three small execution and display changes that were merged on the line after 1.0.0-beta.106.

1.0.0-beta.107 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; the retry without the boiler only runs after an infeasible solve), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new `boiler_dropped` key in the boiler_plan diagnostics and the held-quarter reason `below_minimum_delivery`, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR, including tests/ems/planner/test_loop.py and tests/test_boiler_plan_diagnostics.py; with a feasible LP the plan is unchanged), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Boiler infeasible hotfix (#4196):** when the LP is infeasible with the boiler (the legionella-step upper bound), the plan is solved again without the boiler, so the battery plan stays. The `boiler_plan` diagnostics block shows `boiler_dropped`, and a warning with the reason `boiler_infeasible` is logged. The boiler plan of that round is empty.
- **EV charger energy sensor (#4206, #4207, via #4216):** EV entity discovery never suggests a home-battery energy counter as the charger energy sensor, and the options flow rejects such a counter as `ev_energy_added_entity`.
- **Execution target tolerance (#4189):** one shared constant in `const.py`.
- **Charge run treated as target met (#4190):** shown as hold, 0 kW, reason `below_minimum_delivery`, so the displayed power agrees with execution.
- **Consistency test (#4191):** displayed power versus execution for a run.

## Install steps

- Install through HACS and restart Home Assistant. No automation change is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.107 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI): the retry is tested with a stubbed infeasible solve in tests/ems/planner/test_loop.py. It is not proven in practice on an installation yet; that follows after the update runs through a legionella cycle.
