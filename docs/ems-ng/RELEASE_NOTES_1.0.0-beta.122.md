# Release notes 1.0.0-beta.122

Programme line beta.122 on top of 1.0.0-beta.121. The notes cover the two install-time options (`tolerate_role_gaps` and `financial_raise_min_benefit_floor`) and the other changes of the line. The full list with PR numbers is in `CHANGELOG.md`.

1.0.0-beta.122 is published as a full release (Latest) with `prerelease` false.

No new inverter register is written and no cutoff or threshold is changed for this option. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Option `tolerate_role_gaps`

- Key `tolerate_role_gaps`, advanced options, label "Tolerate role gaps (off by default)". The code default `DEFAULT_TOLERATE_ROLE_GAPS` stays False.
- Switch it ON at install of 1.0.0-beta.122. The option tolerates a few missing airco or boiler role quarters when a day's base load is summed. The coordinator config field `tolerate_role_gaps` (#5438) carries the stored value. In this release only the diagnostics block `tolerant_shadow` reads it: with the option ON it shows the extra valid days, the heating fit and the double-count verdict as they would be with tolerance of up to 4 missing role quarters, next to the live values. The helper `tolerant_day_sums` is not wired into any live code, and the role-gap diagnostics are shadow only, so switching it on changes no plan, no execution and no register write.
- Rollback: Switch it off again when the load double-count check deviates after 3 valid days.
- Installation figures are reported separately and are not part of these notes.

## Option `financial_raise_min_benefit_floor`

- Key `financial_raise_min_benefit_floor` (`CONF_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR`), economics options (#5402). The code default stays off.
- Switch it ON directly after install through the options flow. The economics form freezes the stored value on submit, so the value has to be set through the options flow.
- With it on, a financial reserve raise that does not protect a planned charge and whose known benefit is below EUR 0.10 is skipped with `hold_below_min_benefit` and takes no plan slot. An unknown benefit is still `hold_benefit_unknown`.
- Rollback: it goes off on any criterion of D-0552, listed in `docs/en/diagnostics.md` under "Rollback criteria for `hold_value_cumulative` (D-0552)".

## Rollback criteria documented (D-0552)

`docs/en/diagnostics.md` and `docs/nl/diagnostics.md` list the five rollback criteria of D-0552 for the option `hold_value_cumulative`, each with its diagnostics field (#5408). A load forecast deviation of 20 percent on 31-12 and 1-1 is no trigger.

## Boiler planning

- Horizon clamp (#5444): a boiler legionella deadline beyond the problem horizon is no constraint, and element steps past the horizon are dropped. A boiler that is dropped after an infeasible solve is reported in the failed list.
- Diagnostics `boiler_plan` (#5445): reports `boiler_not_modelled` instead of `zero_rows` when the solve was ok but the boiler is not in the plan.

## Other changes

- Airco expectation sensor shows `temperature_correction_reason` instead of `no_temperature_forecast` unless the forecast is truly missing (#5421).
- Diagnostics: `unprotected_valuable_hold` is valued by the remaining part of the hold window and no longer shows an old stored benefit (#5401, #5423); `hold_gate_comparison` stops counting discharge after the financial reserve ended (#5422); reason code `charge_while_plan_hold` (#5405); `expected_empty` for an empty expected boiler sensor (#5403); `role_gap_report` (#5424); role-quarter back-fill into the learned role series (#5425, #5428); battery standby day figure never negative (#5429).
- Internal: guarded flush of the `hold_gate_comparison` store on unload (#5441), tests (#5427, #5435, #5436) and the sync with main (#5406).

## Default change and the advanced form

Saving the `advanced` options form freezes the default of every field it shows, so a later change of a code default does not reach an installation that already saved the form. For that reason the manager hands the coordinator the option key `tolerate_role_gaps` and the value ON at release, and the coordinator sets it through the options flow.

Before submitting the form, expect the submit to freeze these fields (those not yet stored on the installation) at their current default: `probe_hub`, `probe_unit`, `probe_interval`, `managed_backup_reserve`, `inverter_guards_reserve`, `hold_value_worthy`, `hold_value_cumulative`, `tolerate_role_gaps`, `financial_hold_hysteresis`, `grid_margin_single_count`, `reserve_slot_requires_grid_charge`, `holiday_period_day_type`, `export_campaign_min_kwh`, `write_budget_constraint`, `planner_cap_rows_on_achievable_power`, `quarter_handover_continues`, `planned_action_follows_model`, `quarter_start_same_tick`, `serialize_control_writes`, `boiler_draw_lp_consistent`, `evening_hold_probe`, `planner_variant_shadow`, `regret_gap_tolerant_issued`, `regret_issued_min_coverage`, `learned_base_subtract_airco`, `learning_skip_infeasible_plan_days`, `learning_skip_external`.

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no price or tariff code is changed; the finance day store gains only battery standby bookkeeping fields, and the `financial_raise_min_benefit_floor` option is off by default; the targeted tests are in the CI run)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed and the reserve diagnostics in `backup_reserve.py` are display only; the 10 % inverter cutoff is never written or lowered by the EMS, the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (sensor values: no entity is added or removed; the airco expectation sensor only gains the attribute `display_reason`)
- Gate 10: evidence full CI run of the release PR to main (regression), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## Install steps

- Install through HACS and restart Home Assistant.
- Set `tolerate_role_gaps` to ON through the options flow, step advanced.
- Set `financial_raise_min_benefit_floor` to ON through the options flow (economics options), directly after install.
- Do not update during the night charge window (02:15-05:00 UTC).
