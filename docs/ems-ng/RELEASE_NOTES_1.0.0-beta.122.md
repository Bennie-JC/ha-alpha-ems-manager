# Release notes 1.0.0-beta.122

Programme line beta.122 on top of 1.0.0-beta.121. This part of the notes covers the option `tolerate_role_gaps`; other changes of the line are listed by the integration step.

1.0.0-beta.122 is published as a full release (Latest) with `prerelease` false.

No new inverter register is written and no cutoff or threshold is changed for this option. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Option `tolerate_role_gaps`

- Key `tolerate_role_gaps`, advanced options, label "Tolerate role gaps (off by default)". The code default `DEFAULT_TOLERATE_ROLE_GAPS` stays False.
- Switch it ON at install of 1.0.0-beta.122. The option tolerates a few missing airco or boiler role quarters when a day's base load is summed. In this release nothing reads it yet, so switching it on changes no behaviour; it places the stored value for the later wiring.
- Rollback: Switch it off again when the load double-count check deviates after 3 valid days.
- Installation figures are reported separately and are not part of these notes.

## Default change and the advanced form

Saving the `advanced` options form freezes the default of every field it shows, so a later change of a code default does not reach an installation that already saved the form. For that reason the manager hands the coordinator the option key `tolerate_role_gaps` and the value ON at release, and the coordinator sets it through the options flow.

Before submitting the form, expect the submit to freeze these fields (those not yet stored on the installation) at their current default: `probe_hub`, `probe_unit`, `probe_interval`, `managed_backup_reserve`, `inverter_guards_reserve`, `hold_value_worthy`, `hold_value_cumulative`, `tolerate_role_gaps`, `financial_hold_hysteresis`, `grid_margin_single_count`, `reserve_slot_requires_grid_charge`, `holiday_period_day_type`, `export_campaign_min_kwh`, `write_budget_constraint`, `planner_cap_rows_on_achievable_power`, `quarter_handover_continues`, `planned_action_follows_model`, `quarter_start_same_tick`, `serialize_control_writes`, `boiler_draw_lp_consistent`, `evening_hold_probe`, `planner_variant_shadow`, `regret_gap_tolerant_issued`, `regret_issued_min_coverage`, `learned_base_subtract_airco`, `learning_skip_infeasible_plan_days`, `learning_skip_external`.

## Install steps

- Install through HACS and restart Home Assistant.
- Set `tolerate_role_gaps` to ON through the options flow, step advanced.
- Do not update during the night charge window (02:15-05:00 UTC).
