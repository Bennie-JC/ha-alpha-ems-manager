# Release notes 1.0.0-beta.106

This release contains a shared reserve-shortfall tolerance for the LP and the execution side, a more robust frozen car SoC handling for the EV plan (detection, a session-based SoC estimate as plan input, and new plan sensor and diagnostics fields), an EV plan restore that logs why it rejected a stored plan, an EV session counter that survives a restart, and an optional write-budget constraint in the LP (off by default).

1.0.0-beta.106 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer. The new option `write_budget_constraint` is off by default; with it off the plan is identical to 1.0.0-beta.105.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; the write-budget constraint is off by default and the shared shortfall tolerance only removes a recovery buy for a gap of at most 1 % of capacity), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: the shortfall tolerance is tested in tests/ems/test_emergency_reserve_*.py and a larger gap is still recovered in full; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new EV plan sensor attributes, the plausibility marker and the plan_restore and soc_energy_entity diagnostics keys, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR, including tests/test_ev_plan_restore.py and tests/ems/optimizer/test_write_budget_constraint.py; the LP is unchanged with the option off), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Option write budget in plan (#4151, #4152):** `write_budget_constraint` is an advanced option, off by default. When on, holds the daily write budget cannot carry out are forbidden and the plan is solved once more, and the LP discharge limit gets the same 5 % margin as charge.
- **Reserve shortfall tolerance (#4161, #4163):** the LP and the execution side share one tolerance of 1 % of the battery capacity, so a rounding gap below the recovery floor no longer forces a charge or a recovery buy.
- **Reserve decision log (#4162):** an entry without an anchor key no longer raises a KeyError.
- **Diagnostics plausibility (#4160):** `normalized_flows_now` shows whether the flows are plausible and why not.
- **Frozen car SoC (#4168, #4169, #4170, #4171):** the EV plan sensor shows `soc_unchanged_min`, `soc_source` and `soc_reason`; when the car SoC is frozen, the SoC estimated from the session energy is the plan input. The diagnostics name the energy entity behind the estimate (`soc_energy_entity`).
- **Target mismatch (#4172):** the EV plan sensor shows the car's charge limit, the planned target and a `target_mismatch` with its reason.
- **EV plan restore (#4178, #4179):** the outcome is in the diagnostics (`plan_restore`) and a rejected restore is logged with its reason. A plan whose target moved by more than 0.5 point is not restored.
- **EV session after a restart (#4180):** the energy counter and `running_since` survive a restart in the middle of a session.

## Install steps

- Install through HACS and restart Home Assistant. No automation change is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.106 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). None of the items is proven in practice on the installation yet.
