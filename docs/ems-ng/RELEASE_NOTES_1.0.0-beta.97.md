# Release notes 1.0.0-beta.97

This release covers the self-learning foundation (measurement and shadow only), fixes for the EV shadow joint solve and its sensors, the energy-balance monitor fix, the rounded write floor with a clearer `decision_reason`, the price source and redacted options in diagnostics, the tariff gate status, `next_planned_action`, and the boiler alternative price. It includes everything from 1.0.0-beta.96.

**EV and boiler stay in shadow mode.** Nothing is sent to the charger, the car or the boiler, and the legionella protection is unchanged. The self-learning additions only measure and report: they never change the reserve, the write floor or the dispatch. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched. Register 0x0850 is written only through the managed backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof; practice proof follows after installation. The gates are listed
as evidence, not as pass. The route is: the full CI run of the release PR to
main, then Nightly on main after the merge, then Restart cycle on main, one
after the other. `release.yml` is dispatched with `prerelease=false` only when
they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the rounded write floor in the LP and the plan; tests/ems/test_lp_floor_rounded.py, tests/test_floor_yoyo_regression.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: self-learning never loosens reserve, floor or dispatch; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 only through the backup reserve writer; tests/test_self_learning_never_loosens_limits.py, tests/test_backup_reserve_writer.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and sensors: the new diagnostics blocks, the shadow joint result, the destination and expected EV need sensors; tests/test_diagnostics.py, tests/test_diagnostics_ems.py, tests/test_destination_sensor.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards, including the energy-balance, decision-day store, regret attribution and migration 2.12 tests added on this line), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Energy-balance monitor.** A failed, non-gross check right after a house-load step (more than 150 W) is attributed to the new `load_transition` regime and no longer counts toward the warning. Sustained or gross imbalances still warn after three checks; the tolerance is unchanged (#3676, #3678).
- **Write floor and decisions.** The LP and the plan use the rounded write floor, so no discharge below it is planned (#3632). `decision_reason` shows a hold at the reserve as `held_at_reserve` (#3631). `next_planned_action` takes its kWh and EUR from the plan over its own quarters and names a later reserve-lowering discharge during a hold (#3634, #3612).
- **Prices and tariffs.** A `not_published` next day does not add to the price refresh backoff, and `next_attempt` is exposed (#3633). The tariff gate reports `missing` for any unconfirmed supplier profile (#3611). Price diagnostics name the source in use (`source_in_use`) and add `import_price_breakdown` for the current quarter (#3622, #3691).
- **EV shadow.** The shadow joint solve is no longer skipped when the extended dispatch gate is open (#3663). The expected EV need sensor says `ev_shadow_only` in shadow stage (#3690). The destination explanation sensor stays available with state `unknown` and a reason while the joint result is not ok (#3692). Shadow joint diagnostics add the grid import limit, a joint-versus-side-plan comparison and the actual session charge (#3671, #3673, #3675). The 2.11 to 2.12 migration stores `ev_control_stage` as `shadow` when absent (#3623).
- **Diagnostics.** `last_reload_reason` (#3625), the emergency postcode option redacted (#3638), the boiler alternative price on the decision-destination sensor (#3624), the top regret quarters of the last closed day (#3626), and honest forecast window sizes (#3645). The restart marker is deleted when the entry is removed (#3670).
- **Self-learning foundation (measurement and shadow only).** Load forecast alignment, the leading load-forecast metric, the double-counting check, regret attribution with a recurring-category flag, a persistent decision-day store with decision rows and a `decision_days` block, a passive bias-evidence collector (correction stays inactive), forecast-error storage, and `performance_windows` with forecast-error KPIs (#3643, #3644, #3658, #3664-#3669, #3672, #3674, #3677, #3679-#3681).
- **Docs and tooling.** The dispatch HOLD fallback is removed from `docs/ems-ng` (#3636), and `scripts/aarch64_wheel_check.py` checks the highspy aarch64 wheel statically (#3689).
- **Tests.** Self-learning never loosens the limits (#3662, #3682) and one flaky test is repaired (#3617).

## Install steps

- Install through HACS and do a full Home Assistant restart (not only a reload of the integration). There is no required options step. The config entry moves from minor version 2.11 to 2.12 automatically; the new decision-day store is created on first use.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.97 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). Nothing in this release is proven in practice on the installation yet; practice proof follows after installation.
