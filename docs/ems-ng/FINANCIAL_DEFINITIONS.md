# Financial definitions

One source of truth for the money figures. The code is
`custom_components/alpha_ems_manager/ems/insight/returns.py`; sensors call it and
do not recompute. It composes `accounting.NetReturn` (import saving, export gain,
wear) and never receives an LP plan type. Nothing here is a forecast: every
quantity below has kind `realised` (a `Reading` of `Kind.REALISED`).

Signs: a positive number is money earned or saved, a negative number is a cost.
Unit: EUR unless stated. A quantity without a value carries a reason code and is
never replaced by a guess or a zero.

## Quantities

| Quantity | Formula | Unit | Kind |
|---|---|---|---|
| `savings_vs_no_battery` | import saving + export gain, versus no battery and no smart boiler (gross of wear) | EUR | realised |
| `savings_vs_self_consumption` | total of the system (net return after wear plus the value of its change in stored energy) minus the total of plain self-consumption over the same flows (its cash after wear plus the value of its simulated change in battery content, at the same stored-energy value); sealed days without a stored baseline total are excluded and counted in the attribute `legacy_baseline_days_excluded`; the attributes `sealed_dates`, `system_total_sum_eur` and `baseline_total_sum_eur` give the summed days and both sums (value = system sum minus baseline sum) | EUR | realised |
| `net_return_after_wear` | import saving + export gain + wear (wear is stored negative); the attributes `baseline` (`house_without_battery`) and `basis_note` name the baseline | EUR | realised |
| `residual_value` | investment x max(0, 1 - age / life) | EUR | realised |
| `payback_time` | (investment - cumulative net return) / mean daily net return over the last 90 sealed complete days (at least 30; below that `insufficient_history`) | days | realised |
| `payback_seasonal_days` | the same payback with the trailing mean multiplied by a seasonal factor `(1/12) / mean monthly PV-yield share of the observed days` (static public profile, `estimate`, reporting only; factor above 1 for winter-only days, below 1 for summer-only days); a number only with at least 3 observed calendar months (10+ days each), else `insufficient_history`; `basis` names `factor_source`, `factor`, `days_covered`, `months_covered` | days | realised |

## Savings figures: gross, net, estimate, cash comparator

| Figure | Basis | Wear | Stored value |
|---|---|---|---|
| `savings_vs_no_battery` (entity name "Savings versus no battery (gross, before wear)") | gross: import saving + export gain against no battery | not subtracted | not included |
| `savings_vs_self_consumption` | net: system total (cash after wear + stored-energy value) minus plain self-consumption total | included | included |
| `net_return_after_wear` | net of wear: import saving + export gain + wear | included | not included |
| `benefit_eur` (plan decision card, label "Benefit (estimate)") | model estimate of the plan, not a realised figure | included | terminal value included |
| `_day_benefit_eur` (coordinator, no dashboard label) | realised cash comparator of a day | not subtracted | not included |

Each of the first three carries a `level` attribute: `realised_cash`,
`realised_incl_stored_value` and `after_wear` respectively. The window of each is
`period` over `sealed_days`; the `finance_days` aggregate `net_result_eur`
(`realised_incl_stored_value`) covers its aggregate period, and
`return_levels.realised_saving_eur` (`realised_incl_stored_value`) its scope `window`. The
diagnostics block `savings_definitions` lists them with `days` and `window`.

Read `savings_vs_no_battery` as the gross figure and `net_return_after_wear`
as the net one beside it; the two differ by the wear.

Totals are the sum over devices. A total residual value or payback is
unavailable (reason, no partial sum) when any device has no known investment.

## Comparison basis

Basis of order O-0114 (financial decision-making, practice proof). This section only
fixes which baseline each figure uses and which terms it includes; it defines no new
formula, and every definition is the one stated elsewhere in this file. The window of
every figure is the one named in the table above (`sealed_days` and `period`, or the
`days` and `window` of the diagnostics block `savings_definitions`).

| Figure | Baseline | Kind | Wear included | Stored value included | Window |
|---|---|---|---|---|---|
| `savings_vs_no_battery` | no battery, no smart boiler (`accounting.baseline_step`) | return (`realised_cash`) | no (gross) | no | `sealed_days` over `period` |
| `savings_vs_self_consumption` | plain self-consumption total of the same flows | return (`realised_incl_stored_value`) | yes | yes | sealed days with a baseline total |
| `return_levels_*_realised_saving` (diagnostics, per scope `day`, `last_7_days` (newest day's regime only), `month`) | `plain_self_consumption_cost_eur` minus `actual_net_cost_eur` (evaluation path) | return (`realised_incl_stored_value`) | yes | yes | scope `window` and `days` |
| `cost_without_battery_eur` | no battery, cash on the AC load | cash level | no | no | the day row window |
| `cash_saving_eur` | no battery, on the P1 meter (`baseline_meter_basis` = `p1`) or the house load for earlier days | return (a saving) | no (conversion loss inside) | no | the day row window |
| `plain_self_consumption_cost_eur` | simulated plain self-consumption, evaluation path | negative of a net return | yes | yes | the day row window |

Conversion loss is inside the realised grid flows of every figure above and is never
subtracted again. `return_levels_*_realised_saving` carries the same level as
`savings_vs_self_consumption` (`realised_incl_stored_value`): the same basis. It has a
different baseline and different wear and stored-value terms than `savings_vs_no_battery`
(`realised_cash`): read the table as well as the label.

### Headline per period

One figure is the headline for each period: realised cash after wear, because revaluation
of stored energy is not cash. Every other figure is a different level or day set and is a
supporting figure, not a competing total. The diagnostics block `savings_definitions`
repeats the mapping as text under `headline_per_period`.

| Figure | Level | Day set | Wear included | Stored value included | Headline for |
|---|---|---|---|---|---|
| `ng_net_return_today` (net return today sensor) | `after_wear` | today | yes | no | day |
| `ng_net_return_month` (net return month sensor) | `after_wear` | days of the calendar month | yes | no | month |
| `net_return_after_wear` (diagnostics `sensor_net_return_after_wear`) | `after_wear` | all sealed days kept | yes | no | total |
| `sensor_savings_vs_no_battery` | `realised_cash` | sealed days over `period` | no (gross) | no | none |
| `sensor_savings_vs_self_consumption` | `realised_incl_stored_value` | sealed days with a baseline total | yes | yes | none |
| `return_levels_day_realised_saving` | `realised_incl_stored_value` | newest day | yes | yes | none |
| `return_levels_last_7_days_realised_saving` | `realised_incl_stored_value` | last 7 days (newest day's regime only) | yes | yes | none |
| `return_levels_month_realised_saving` | `realised_incl_stored_value` | days of the month with a value | yes | yes | none |
| `finance_days_month_net_result` | `realised_incl_stored_value` | days of the month with a finance row value | yes | yes | none |

The month figures differ because `ng_net_return_month` is cash after wear without
stored-value revaluation, while `finance_days_month_net_result` includes the revaluation
and covers only days with a value.

### Why `savings_vs_self_consumption` and `last_7_days` can differ

`savings_vs_self_consumption` and `return_levels.last_7_days.realised_saving_eur` use
the same baseline (plain self-consumption) and the same wear and stored-value terms, so
a gap between them is not a baseline difference. It comes from the days each figure
covers. `savings_vs_self_consumption` sums every sealed day of the net-return ledger
that carries a stored baseline total (the newest `SEALED_DAYS_KEPT` days, not a fixed
number of dates); sealed days without that total are left out and counted in
`legacy_baseline_days_excluded`. `last_7_days` sums the finance-day rows of the 7
calendar dates ending at the newest sealed day, limited to the tariff regime of that
day (`regime`; the other-regime days of the window are left out and counted in
`excluded_other_regime_days`, so `days` can be lower than the window;
`last_7_days_by_regime` has one scope per regime); a date without a row is a gap, and a
row missing a saving input is listed in `saving_days_excluded`. Compare `days` and
`window` first (the block `savings_definitions` and the scope `last_7_days` both carry
them), then `legacy_baseline_days_excluded` and `saving_days_excluded`. A figure over
many sealed days is not comparable to one over 7 dates. No further cause is known;
a gap that remains with equal `window` and `days` and no excluded days is a bug to
report as a separate issue.

Two valuations exist side by side and are never mixed or added together. Purchase
value is the average-cost shadow inventory (`inventory_average_cost`,
`battery_inventory_buckets`): display and shadow use only. Stored value is the sealed
rate of the day row (`stored_value_rate`, field `stored_value_rate_eur_kwh`, derived by
`accounting.stored_value_eur_kwh`). The stored-value rate is authoritative for every
realised figure (`stored_value_eur`, `net_result_eur`); no realised sum or day-row total
reads the inventory. Conversion loss is inside the net flows and wear is its own term,
so each is counted once in `net_result_eur`. The diagnostics block
`insight.valuation_basis` names the valuation per figure.

Rule: a cash level (`cost_without_battery_eur`) and a return (every other figure above)
are never subtracted from one another, and two returns are compared only when their
baseline, wear and stored-value columns agree. The bridge between the two zero-lines
(house load against AC load) is `load_basis_offset_eur`, described under "Net return,
wear and losses"; it is information only. No measured values are quoted here.

## Benefit per day, week, month and year (net return sensors)

All four sensors (`ng_net_return_today`, `_week`, `_month`, `_year`) show the
realised cash against a house without a battery: import saving plus export
gain minus wear, without the revaluation of the stored energy. Local time
decides the periods.

| Period | Starts | Source |
|---|---|---|
| day | local midnight | the open day's flows (the value behind `net_today`) |
| week | local Monday 00:00 | sealed days of the week plus the open day |
| month | local first of the month 00:00 | flows of the month, sealed days keep their stored wear |
| year | local 1 January 00:00 | sealed days of the year plus the open day |

Week and year always are the sum of `realized_eur` of the sealed days (each with
its stored wear, no re-rating) plus the open day, counted once; the attribute
`basis` is `sealed_days+open_day`. The month flows are dropped at a month start,
so week and year cannot come from them. On 1 January the year equals the open
day. Sealed days older than their retention limit are missing from the sum; the
figure then covers fewer days and `incomplete_minutes` only counts minutes of
the days that are present.

**Month sensor versus finance aggregate.** The month sensor can read 12.14 EUR
(15 days, cash without revaluation, open day included) while the finance
aggregate of the same month reads 14.17 EUR (13 days, including the SoC
revaluation, only days with a value). The difference is the revaluation and the
days covered, not an error; `MONTH_FIGURE_DEFINITIONS` in diagnostics names the
pair.

## Net return, wear and losses

Import saving and export gain are measured against the no-battery baseline of
`accounting.baseline_step` (negative export prices are curtailed in the
baseline). Wear is always included, also when zero; it is never dropped.
Conversion losses are already inside the realised grid flows, so they are not
subtracted again. `roundtrip_loss_kwh` reports the loss in kWh from the
efficiency band of the battery at the given power (`EfficiencyBand`,
`BatterySpec.roundtrip_efficiency_at`) and is carried in the reading basis.
The SoC revaluation (`soc_adjust_eur`) is not part of the realised return.
Day row identity: `gross_cash_saving_eur = cash_saving_eur + conversion_loss_eur`
and `net_result_eur = gross_cash_saving_eur - conversion_loss_eur - wear_eur +
stored_value_eur`. `wear_eur` and `conversion_loss_eur` are stored as positive
costs; the other terms are returns. The loss is not subtracted twice (it is
already inside `cash_saving_eur`) and `net_result_eur` is unchanged.
Level or delta, and load basis, of the day-row finance fields:

| Field | Level or delta | Load basis |
|---|---|---|
| `cost_without_battery_eur` | level (cash cost of the window) | AC load |
| `actual_net_cost_eur` | delta (negative of the evaluation-path net return) | evaluation path |
| `plain_self_consumption_cost_eur` | delta (negative of a simulated net return) | evaluation path |
| `cash_saving_eur`, `gross_cash_saving_eur` | delta (a saving against the baseline) | P1 meter (days with `baseline_meter_basis` = `p1`); house load (house load minus PV) for earlier days |
| `net_result_eur`, `stored_value_eur` | delta (a return) | sealed LP day |
| `wear_eur`, `conversion_loss_eur` | delta (positive cost) | battery DC / inverter |
| `delta_basis_gap_eur` | delta | P1 ledger against inverter-basis evaluation path; carries the meter-basis difference |
| `baseline_gap_eur` (legacy) | mixed (delta minus level) | house load and AC load |
| `day_path_gap_eur` | delta (a return) | sealed LP day against evaluation path |

Sign convention: `actual_net_cost_eur` is the NEGATIVE of the evaluation-path net
return.
Delta-basis gap: `delta_basis_gap_eur = cash_saving_eur + actual_net_cost_eur`, `None`
when either is `None`. Because `actual_net_cost_eur` is the negative of the net return,
this is `cash_saving_eur - net_return_evaluation`: both sides are deltas on the same
basis, and no cash level is subtracted. It collects the wear term, the stored-value term
and the house-load versus evaluation-path difference. Rows written before it existed
keep their stored legacy `baseline_gap_eur = cash_saving_eur -
(cost_without_battery_eur - actual_net_cost_eur)`, which subtracted a level
(`cost_without_battery_eur`, an AC-load cash level) from a delta and so read far from
zero (about -9 EUR on a day whose true gap was about -0.27 EUR). New rows write
`baseline_gap_eur` as `None`; old rows decode `delta_basis_gap_eur` as `None`.
`cash_saving_eur` and `net_result_eur` are re-based, not redefined: for days sealed with
`baseline_meter_basis` = `p1` the no-battery baseline load of each step is
`pv + import - export + discharge - charge` on the P1 (billing) meter instead of the
inverter `house_load`, so the meter difference no longer shows up as a battery loss. The
evaluation path stays on the inverter basis, so for those days `delta_basis_gap_eur`
also carries the meter-basis difference. Earlier sealed days are not rewritten.
Load-basis offset: `load_basis_offset_eur` is the no-battery net cash of the day on the
house load minus the same on the AC load (house load less the modelled conversion loss),
the two zero-lines behind `cash_saving_eur` and `cost_without_battery_eur`. Per quarter
it is the modelled loss priced at the import price when the quarter imports on both loads,
at the export price when it exports on both, and a blend when the quarter crosses from
import to export. So it is not the loss at the import price alone (`conversion_loss_eur`),
and the loss is counted once. It is information only: in no sum, not in `NUMERIC_FIELDS`, `REQUIRED_FIELDS` or the aggregates, and no basis
is rewritten. `None` when either window is unavailable; old rows decode it as `None`.
It is not a meter difference; see `meter_basis_diff_*`: the offset is a modelled no-battery cash difference between two loads, not P1 minus inverter grid register.
Meter-basis difference: `meter_basis_diff_kwh` and `meter_basis_diff_eur` are the day sums of the
per-quarter P1 net import minus the inverter grid-register net import and of that kWh priced at
the quarter's import price (quarters without a value are skipped). They are information only: in
no sum, not in `sum_check`, `cash_saving_eur` or `net_result_eur`. On days sealed on the P1 basis
they explain `delta_basis_gap_eur`. `None` when no quarter of the day has a value (never 0); old
rows decode them as `None`.
Counter source: with no quarter value the day figure comes from the four cumulative grid counters (P1 import and export, inverter import and export): the day delta of P1 import minus export minus the same on the inverter. `meter_basis_source` is `quarters` (sum of the quarter values), `counters` (cumulative counters) or `None` (no figure). With no figure `meter_basis_day_reason` says why: `no_counter` (a counter pair is missing or not finite), `counter_reset` (a counter ended below its start), or the reasons `no_alt_source` and `low_coverage`. The EUR figure is the kWh at the day's mean import price, only when that price is known.
Battery standby: `battery_standby_kwh` is the day sum of the raw battery charge minus discharge
(signed net) of the quarters without an EMS command; `battery_standby_eur` prices each quarter's
net at its own import price. Sign: positive = cost, the same convention as `conversion_loss_eur`
and `wear_eur` (a net-charging standby day is positive, a net-discharging one negative). Quarters
with an EMS command contribute nothing. It is information only: already inside the P1-basis
`cash_saving_eur`, so it is shown and never subtracted again; in no sum, not in `sum_check` or
`net_result_eur`. `battery_standby_kwh` is `None` (never 0) without raw values;
`battery_standby_eur` is `None` when any contributing quarter has no price; old rows decode both
as `None`.
Clamp: `battery_standby_kwh` is never negative. A negative net is clamped to `0.0` (EUR with it)
and the raw net is kept in `battery_standby_negative_net_kwh`, its raw EUR (each quarter at its own
price, negative = sell-side, `None` when a price is missing) in `battery_standby_negative_net_eur`. A command-free quarter without
battery flow data (charge or discharge missing or not finite, or no figure in the flow register) is
unknown and not in the sum: `battery_standby_unknown_quarters` counts them,
`battery_standby_unknown_kwh` is the raw charge the register did not book (`None` when unknown),
`battery_standby_unknown_reason` is `no_flow_data`. Information only; no plan input.
Boiler energy and cost: `boiler_kwh` is the measured boiler sub-meter energy of the day
(sum of the boiler role quarters). `boiler_cost_eur` is REALISED: the sum of each
quarter's kWh times that quarter's all-in import price. `boiler_flat_cost_eur` is a
THEORETICAL reference, not a measurement: the same kWh at the day's time-weighted mean
import price, i.e. an unsteered, evenly spread boiler. It must not be used to claim a
saving. All three are `None` (never 0) when fewer than 80 % of the day's quarters have a
boiler reading and a price (`BOILER_MIN_COVERAGE`); quarters without either are left out
of the sums. They are information only: in no sum, not in `NUMERIC_FIELDS`,
`REQUIRED_FIELDS` or the aggregates, `net_return` and every total are unchanged, and a row
sealed before the fields existed keeps them absent and is not rewritten.
Boiler settlement: `boiler_settlement` is a dict with the day's frozen planned boiler kWh
(`boiler_planned_kwh`) against the measured kWh, both priced at the same quarter's own
import price (the integration's price store, never a supplier sensor): `planned_kwh`,
`planned_eur`, `measured_kwh`, `measured_eur`, `delta_kwh`, `delta_eur` (measured minus
planned), `overlap_kwh` (sum of the per-quarter minimum) and `coverage`. The reference is
the measured cost of the running automation (`reference: reference_measured`), a comparison
and never a saving claim. Only quarters with a plan, a reading and a price count; below
80 % coverage, or without a stored plan, the key is absent (never zeros). Information only,
in no sum. The per-quarter rows come from `ems/insight/boiler_settlement.py`.
Sign and basis:

| Field | Basis | Sign |
|---|---|---|
| `cost_without_battery_eur` | pure cash on the AC load, no wear, no stored value | cash cost |
| `actual_net_cost_eur` | evaluation path: wear and stored-value change included | negative of a net return |
| `plain_self_consumption_cost_eur` | simulated plain self-consumption baseline | negative of a net return |
| `net_result_eur` | sealed LP day: savings + export gain - wear + stored value | return |

`actual_net_cost_eur` and `net_result_eur` are each other's negative when both use the
same stored-value rate and the same flows. Comparing a cash figure with a negative
return compares two kinds of number.
Bridge to `net_result_eur`: `net_result_eur = (-actual_net_cost_eur) +
delta_basis_gap_eur - wear_eur + stored_value_eur` (the conversion loss cancels; a
legacy row uses `(cost_without_battery_eur - actual_net_cost_eur) + baseline_gap_eur`
for the first two terms). The report's `saving_vs_baseline_eur` is built on
`plain_self_consumption_cost_eur` instead, and no field captures that difference.
`price_revaluation_eur` is information only and not a term. A worked example is in
`docs/en/economics.md`. The day-boundary difference is derived from docs, not verified
in code.
### Stored day flows

A finance day row also stores the measured energy of the day, in kWh, for
information only. They are in no sum and never change `complete`. Each is
`None` (with a reason code) when its source is missing or the day had
unmeasured minutes; a partial sum is never stored as the day.

| Field | Basis |
|---|---|
| `import_kwh`, `export_kwh` | grid meter, sum of the day's flow steps |
| `load_kwh` | house load (not the AC load), sum of the day's flow steps |
| `pv_kwh` | PV production, sum of the day's flow steps |
| `charge_dc_kwh`, `discharge_dc_kwh` | battery, DC side (throughput minus discharge, and discharge) |
| `ev_kwh` | sum of the day's EV quarters; `None` if any quarter is missing |
| `boiler_kwh` | sum of the boiler role quarters (existing field) |
| `conversion_loss_kwh` | modelled inverter conversion loss of the day |
| `conversion_loss_gap_kwh` | information only: `conversion_loss_kwh` minus the measured `loss_dc_kwh_measured`; `None` when either is missing |
| `efficiency_above_100` | information only: `true` when the measured DC-side loss is negative (energy out above energy in); `None` when it is missing |

The six grid, load, PV and battery sums are sealed with the net-return day; a row
sealed earlier is completed from it. Rows written before these fields decode
them as `None`.

### Idle-day residual (measurement only)

On a day with battery DC throughput (`charge_dc_kwh + discharge_dc_kwh`) below
0.5 kWh (`IDLE_THROUGHPUT_KWH`), the row also stores two residuals. They report
only what lies above the two named lines already on the same row,
`battery_standby_*` and `meter_basis_diff_*`; they make no claim about the
cause and are in no sum.

- `idle_residual_eur = |cash_saving_eur + conversion_loss_eur + wear_eur +
  battery_standby_eur|`. `cash_saving_eur` is a saving (negative is a loss);
  `conversion_loss_eur`, `wear_eur` and `battery_standby_eur` are positive
  costs. The standby is already inside the P1-basis `cash_saving_eur`, so it is
  added back here. `meter_basis_diff_eur` is never applied to EUR.
- `idle_residual_kwh = import - export - (load - pv) + battery_ac_net_out -
  meter_basis_diff_kwh`, with
  `battery_ac_net_out = discharge_dc - charge_dc - conversion_loss_kwh`. A
  positive value is grid import that neither the house load, the battery nor the
  meter offset explains. The import and export are P1 values, so the P1-minus-
  inverter offset is subtracted once (m = 1: a negative offset raises the
  residual). The standby is not subtracted (s = 0): it is already inside the
  SoC-derived `charge_dc`/`discharge_dc`.

A named line that is `None` is never treated as 0: the residual stays raw and
carries a reason, `standby_not_netted` (EUR, missing `battery_standby_eur`) or
`meter_diff_not_netted` (kWh, missing `meter_basis_diff_kwh`). That code wins
over `estimated_quarters`, which is reported only when no line is missing. A
missing line never turns the other field or the idle gate into `None`.

On any other day, or when an input is `None`, both are `None` with the reason
`not_idle_day` or `no_input`. Rows written before these fields decode them as
`None`; a row sealed without the flows is completed once they arrive, using the
two lines of that row. A row whose residuals are already non-`None` is not
rewritten.

## Evaluation path against the sealed LP day (replay split)

`tests/ems/insight/test_day_paths_replay.py` feeds one synthetic day (idle, cycling
and mixed; no owner data) through both real paths with identical grid, PV, house-load,
SoC and price series: the evaluation path (`build_day_inputs`, `missed_value`,
`build_record`, `build_day_row`, giving `actual_net_cost_eur`) and the sealed LP day
(`NetReturnAccumulator.add` over a day rollover, giving `net_result_eur`). Both run
`accounting.net_return`. The difference
`diff = net_result_eur - (-actual_net_cost_eur)` is a net-return difference (signs of a
return; `actual_net_cost_eur` is the negative of a net return) and splits into:

| Term | Sign | Formula | Status |
|---|---|---|---|
| `cash_term` | return | sealed (import saving + export gain) minus evaluation's | zero by design: same load, PV, grid flows and prices |
| `conversion_loss_term` | return | none | zero by design: the loss is inside the grid flows and is never subtracted again |
| `price_basis_term` | return | none | zero by design in the replay: both paths take the same quarter prices |
| `wear_basis_term` | return | `-wear_rate * (sum discharge on the sealed battery meter - sum DC discharge from the SoC steps)` | deliberate basis difference when the meter reads DC energy (then zero); a defect candidate when the meter reads AC energy: the sealed wear is then too low by `wear_rate * (1 - eta) * D_dc` |
| `stored_value_term` | return | `(soc_end - soc_start) * (sealed rate - rate used by the evaluation)` | deliberate while a day is evaluated before it is sealed (live price against sealed rate); zero once the evaluation uses the sealed rate, and zero on a day that ends at its start SoC |

In the replay the named terms sum to the difference within 0.001 EUR on all three day
shapes. Findings:

* An idle day gives no difference; every term is zero.
* On a cycling day the difference is the wear-basis term only, and only if the battery
  meter reads AC energy. With a one-way efficiency of 0.95, a wear rate of 0.05 EUR per DC
  kWh and one 7 kWh cycle the sealed day is 0.0175 EUR higher. The conversion loss itself
  cancels; the hypothesis that the 22-12 difference equals the conversion loss (0.229) is
  not supported by this split: at realistic wear rates the wear-basis term is far smaller.
* What this replay cannot show: whether the owner's battery meter reads DC or AC energy,
  and any gap quarter, restart or price-hole effect. The sealed path's gap tally
  (`_with_gap`) and the evaluation's coverage skip are outside the fixture.
  The 22-12 difference is therefore not explained by the replay and needs the basis
  of the meter and the stored-value rate used at close time checked on the real day.
* Rounding: the day record stores energies to whole Wh and the evaluation record to six
  decimals, which is below 0.0001 EUR a day and not a term.

### Final state

No term is a defect: the replay shows both paths agree to 0.01 EUR once the two
deliberate terms are named. `FinanceDay.day_path_gap_eur = net_result_eur +
actual_net_cost_eur` (`None` when either is `None`; information only, in no sum) is
the named field that carries them. Per term:

| Term | Final state |
|---|---|
| `cash_term` | zero by design, no field |
| `conversion_loss_term` | zero by design, no field (`conversion_loss_eur` stays information) |
| `price_basis_term` | zero by design, no field |
| `wear_basis_term` | deliberate, inside `day_path_gap_eur`; zero when the meter reads DC energy |
| `stored_value_term` | deliberate, inside `day_path_gap_eur`; zero when the day is evaluated at the sealed rate or ends at its start SoC |

Like-with-like comparison: `day_path_gap_eur` minus the wear-basis and stored-value
terms is zero within 0.01 EUR on the idle, cycling and mixed days. No reserve, floor,
efficiency, cycle, wear tariff, stored-value rate or warranty option changed. Stored
rows keep their values; rows written before the field decode `day_path_gap_eur` as
`None`.

The attributes `baseline` (`house_without_battery`) and `basis_note` (plain English, not translated) name the baseline: the saving against a house without a battery, wear included, no stored-energy value, not a cash balance. For `ng_net_return_today` and `ng_net_return_month` the same two attributes say that `soc_adjust_eur` is a theoretical stored-energy value, not cash.

Netting: under net metering the import and export prices of a step are the
effective prices of that step as supplied by the caller; this module applies
them as given and does not model netting itself.

## Residual value (straight-line depreciation)

`residual = investment x max(0, 1 - age_years / life_years)`, age counted from
the investment date (365.25 days per year), never negative, never above the
investment (age before purchase counts as 0).

Provenance is in `basis["origin"]`: `Origin.USER` when the user entered the life,
`Origin.UNCONFIRMED` for the documented default life. Defaults
(`DEFAULT_LIFE_YEARS`: battery 15 years, smart boiler 15 years, other 15 years)
are unconfirmed assumptions, not measurements.
Limits: no market price, no capacity fade, no maintenance; it is a simple rule.
Non-positive net investment (or missing investment date; an unset investment uses the 9750 EUR net default) gives the reason
`no_investment_configured`.

## Payback

Running rate = net return after wear of the period / days in the period.

- Net investment <= 0 (an unset investment uses the 9750 EUR net default): reason `no_investment_configured`.
- Rate zero, negative or unknown: reason `no_realised_benefit`.
- Investment - residual value <= 0 (already recovered): value 0 days with
  `basis["recovered"] = True`.
- Otherwise: (investment - residual) / rate, in days.

`recovered_pct` (attribute of each payback sensor, per device and total): cumulative net return divided by the net investment, times 100, rounded to one decimal. It is not clamped, so values above 100 occur once the investment is recovered. It is None when the investment is unknown or not above 0, when no cumulative net return is available, and for devices without a registered realised source (`no_realised_source`).

`realised_net_saving_eur`, `annual_return_pct_realised` and `annual_return_reason` (attributes of each payback sensor; the total also carries `investment_eur`, the sum over `devices_included`): the realised net saving is the cumulative net return of the sealed days counted from the purchase date; the annual return is that saving divided by the investment, times 365 over the counted days, in percent (one decimal). It is None with `insufficient_history` below 30 counted complete days (the total counts its sealed days), `no_realised_benefit` when the saving is not positive, `no_investment_configured` without a known investment, and `no_realised_source` for devices without a registered realised source (boiler, heat pump). Reporting only: the sensor state and the plan do not read it.

`forecast`, `forecast_remaining_payback_years`, `forecast_annual_return_pct`, `forecast_basis` and `forecast_reason` (the separate forecast group of the same sensors, always exactly these five keys, `forecast` is `true`): trailing-mean based (`forecast_basis` = `trailing_mean`), years remaining = max(investment - realised saving, 0) / (mean x 365), annual return = mean x 365 / investment in percent. The total uses the summed investment, saving and trailing means of its included devices. None with `insufficient_history` below 30 complete days, `no_realised_benefit` for a mean that is not positive (a device without a registered realised source gives `no_realised_source`), `no_investment_configured` without a known investment. Shadow reporting only; no realised key carries a forecast value.

## Replay fixtures

`tests/replay/test_replay_returns.py` replays seeded synthetic series from
`tests/replay/harness.py` (no owner data) through these definitions: sign and kind
of every quantity, and netting on, ending and off for 2026 and 2027, compared
with hand-computed totals.

## Two savings per scope (return_levels)

Each `return_levels` scope reports `saving_vs_no_battery_eur` (the stored
`cash_saving_eur`, a cash saving) and `saving_vs_plain_self_consumption_eur`
(`plain_self_consumption_cost_eur - actual_net_cost_eur`, a return) as separate keys
over the same sealed days (`saving_days_used`). A day lacking either input is listed
in `saving_days_excluded` with its reasons. `cost_without_battery_eur` (a cash level)
is never subtracted from a return. Bridge between the two zero-lines:
`cash_saving_eur = cost_without_battery_eur - realised cash cost + load_basis_offset_eur`.

The `savings_reconciliation` diagnostics list per day the terms `ledger_soc_adjust_eur`,
`load_basis_offset_eur` and `baseline_soc_value_eur` (`self_consumption_total_eur -
self_consumption_realized_eur`, the value of the baseline's simulated SoC change).
`explained_eur` is their sum, `None` when any is missing (never 0); the common totals sum
only days with all three. `baseline_soc_value_eur` is a hypothesis for part of the
unexplained remainder, awaiting confirmation on live data; it is not stated as the cause.

Each row also carries an informational `bridge` from the cash figure to the ledger and
evaluation savings, from stored figures only, in this order:
`cash_minus_wear_plus_stored_eur = cash_saving_eur - wear_eur + stored_value_eur`
(evaluation day); `cash_to_ledger_remainder_eur = ledger_saving_eur -
cash_minus_wear_plus_stored_eur` (negative: the ledger saving is below it);
`ledger_to_evaluation_difference_eur = ledger_saving_eur - evaluation_saving_eur`, with
the `unexplained_eur` left after the terms above. The ledger day's own `wear_eur` and
`soc_adjust_eur` are echoed for reading only. A missing input gives `None` (never 0) and
`bridge.reasons` names it. `common_total_cash_to_ledger_remainder_eur` sums only days with
every input. The baseline SoC term stays a hypothesis; the remainder is not a cause.

## Utilisation of the perfect-foresight optimum

Utilisation = (`plain_self_consumption_cost_eur` - `actual_net_cost_eur`) /
(`plain_self_consumption_cost_eur` - `hindsight_cost_eur`) per closed day. Windows
of 7 and 30 days sum numerator and denominator (sum/sum) separately per regime;
the 2026 netting ratio is not comparable with 2027. The hindsight end-SoC is a
minimum (`end_soc_basis` `minimum_equal`). Field names: `UTILISATION_FIELDS.md`.
