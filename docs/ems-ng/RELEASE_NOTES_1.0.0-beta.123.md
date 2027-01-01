# Release notes 1.0.0-beta.123

Programme line beta.123 on top of 1.0.0-beta.122. The notes cover the financial dashboard corrections, the finance day row and savings bridge, the boiler planning, the fix that shows the frozen below_reserve hold, the plan_rows diagnostics and the options that are off by default. The full list with PR numbers is in `CHANGELOG.md`.

1.0.0-beta.123 is published as a pre-release (`prerelease` true, not Latest).

No new inverter register is written and no cutoff or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options that are off by default

Both options sit in the advanced options and are never switched on by a migration. Neither is switched on at install of this release.

- `release_last_slot_without_night_charge` (`CONF_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE`, code default False). Off at install. With it on, the last daily reserve-write slot is also open to a hold that is not worthy on its own when no grid-fed charge lies ahead in the plan and no day-long hold is planned. The daily write budget stays 4. Diagnostics `backup_reserve.last_slot_released_no_night_charge` shows when the release changed the verdict (#5500, #5506, #5509).
- `pv_charge_surplus_only` (`CONF_PV_CHARGE_SURPLUS_ONLY`, code default False). Off at install. With it on, battery charge from PV per quarter is limited to the PV surplus above the house load; the plan row that carries only non-steerable PV charge is shown as hold / PV surplus (#5478, #5515, #5517, #5518, #5519). Saving the `advanced` options form freezes one more default (`pv_charge_surplus_only` = false), so a later change of `DEFAULT_PV_CHARGE_SURPLUS_ONLY` does not reach an installation that has saved the form.
- Rollback for both: switch the option off again in the advanced options.

The options `tolerate_role_gaps` and `financial_raise_min_benefit_floor` from 1.0.0-beta.122 are unchanged; see `RELEASE_NOTES_1.0.0-beta.122.md` for their install steps.

## Financial dashboard corrections

- Missing days card hidden when no day is missing (#5547) and missing finance days shown in plain Dutch (#5558).
- Comparison card and the "Zes cijfers apart" table without horizontal overflow, with a readable regime label (#5549, #5551).
- Net return after wear and savings card in plain Dutch, with euros and dates (#5553); battery return and wear card and battery efficiency and wear card with units and dashes (#5546, #5556).
- Today cards show "voorlopig" or a dash instead of a guessed zero (#5555).
- Audit of the financial view for remaining English or raw entity text, with a guard test (#5559).
- Throughput and cycles sensors are unknown instead of 0 when nothing was measured (#5550).

## Finance day row and savings bridge

- The finance day row keeps the raw negative battery standby EUR next to the kWh (#5564); the seal call site is pinned by a test (#5560).
- Per-day cash-to-ledger-to-evaluation savings bridge in the savings reconciliation (#5563).
- Interior finance-day gaps are traced and exposed (#5554). Finance period records are rebuilt after a late wear, flow or planned-cost completion of a sealed day (#5538).
- `insight.comparison` gains `baseline_reserve_respected` (#5557).
- Two new sensors, `battery_grid_charged_today` and `battery_pv_charged_today`: daily grid-charged and PV-charged battery energy, estimated and with coverage (#5522, #5489, #5524).

## Boiler planning

- The boiler comfort temperature option `boiler_comfort_c` with a derived default and validation, in the options and preferences forms (#5469, #5494). Migration 2.17 to 2.18 adds the comfort value to existing entries (#5488).
- The boiler LP uses comfort as target, min as floor and max as headroom, with extra storage only when priced beneficial (#5499). Ambient-temperature and water-temperature dependent COP (#5507).
- Learning: hot-water tap events from temperature drops (#5470), legionella recognition without fixed 60/61 C thresholds (#5471), per workday/weekend and season draw profile (#5520), boiler plan errors recorded (#5502) and fed back into the draw profile and heat-up rate (#5525).
- During a recognised legionella run there are no setpoint writes and no above-max alarm (#5508), and the upper band is released (#5523). Comfort setpoint level in `boiler_intent` (#5516).
- Shadow: diagnostics `lp_shadow` cost figures without the comfort-slack penalty and comfort slack in degrees per load (#5526, #5521). The trace of the boiler input into the main plan versus the shadow joint is documented (#5486).

## Frozen below_reserve hold on the dashboard

The next action, the explanation and the steering status show the frozen below_reserve hold instead of the LP charge row (issue #5565, PR #5566). Display only: the plan and the reserve writes are unchanged.

## plan_rows versus published targets (#5536)

Diagnostics show per-source charge totals and a per-row clamp reason for `plan_rows` versus the published targets (#5552). Diagnostics only.

## Other changes

- Expected house load today sensor gains `unadapted_baseline_total_kwh` and `adapted_forecast_total_kwh`; `baseline_forecast_total_kwh` stays as a deprecated alias of the adapted total (#5535, #5541).
- Diagnostics: exact bucket sums and a null split without cost (#5511), write feasibility lost value with the reserve floor and a shared budget (#5537), a concrete reason for a missing `planned_net_cost` (#5487), expected and missing quarters of the issued plan (#5498), `planned_sum_kwh` flagged as not a plan (#5495), `import_energy_check` independence marker (#5501), quarter cost split in `cash_saving_reproduction` (#5514).
- Docs: `trading_gain_vs_self_consumption_eur` includes the end-SoC value (#5532).

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no price or tariff code is changed; the finance day row and the savings bridge are bookkeeping and display; both new options are off by default; the targeted tests are in the CI run)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed; `release_last_slot_without_night_charge` is off by default and never changes the reserve floor; the 10 % inverter cutoff is never written or lowered by the EMS, the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (sensor values: two sensors are added, `battery_grid_charged_today` and `battery_pv_charged_today`; throughput and cycles are unknown instead of 0 when nothing was measured; the house load sensor gains two attributes)
- Gate 10: evidence full CI run of the release PR to main (regression), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## Install steps

- Install through HACS and restart Home Assistant.
- No option has to be switched on; `release_last_slot_without_night_charge` and `pv_charge_surplus_only` stay off.
- Do not update during the night charge window (02:15-05:00 UTC).
- Installation figures are reported separately and are not part of these notes.
