🇳🇱 [Nederlands](../nl/economics.md) | 🇬🇧 **English**

# Economics

**In one sentence:** what your battery earns you, split into parts that do not overlap,
so you are allowed to add them together.

## Why this matters

"What is that battery actually earning?" is a hard question, because several answers are
all true and mean different things. This page starts with the simple answer and only then
goes deeper.

---

## The simple story: energy value

There are three ways your energy is worth money:

| What happens | How it counts |
|---|---|
| Solar → house | **Self-consumption** |
| Solar → grid | **Export** |
| Battery moves energy from cheap to expensive, or avoids expensive import | **Load shifting** |

Together they form the **energy value**:

```
Self-consumption   € 0.60
Export             € 0.15
Load shifting      € 1.25
---------------------------
Energy value       € 2.00
```

**Why you may add these up:** every kilowatt-hour counts in exactly one row. Solar that
goes into your house is self-consumption and not export. Solar that goes to the grid is
export and not self-consumption. The battery moving energy through time is load shifting
and nothing else. They are deliberately defined so that no kWh is counted twice.

### Self-consumption

Solar feeding your house directly is electricity you did not have to buy. Its value is
what you would otherwise have paid — the import price at that moment.

### Export

Solar you do not use yourself, going to the grid. Its value is what you receive for it:
the export rate.

⚠️ Importing and exporting are **not two sides of one number**. The import side carries a
fixed markup of roughly € 0.129/kWh in sourcing margin and energy tax; the export side
does not. So on a negative market price, importing still costs money while exporting earns
a negative amount.

⚠️ **This row is not your meter.** It answers "what would this array have sold *without*
a battery". It has to: some of what your meter sent out came from the battery, and that
sale is already counted under load shifting. Putting it here as well would count one sale
twice. If you want the meter, see [Your actual export](#your-actual-export) below.

### Load shifting

This is the battery's own work. Energy that went into the pack cheaply in the afternoon
and avoids expensive grid import in the evening. Or energy bought when it was cheap
rather than at the expensive moment you needed it.

With a dynamic contract this is usually the largest part.

---

## What you see on the sensor

`sensor.alpha_ems_economic_value` carries these four attributes, and they add up:

```
realised_today_eur              what the closed part of today realised
+ in_progress_interval_eur      what the quarter in flight has realised so far
+ remaining_expected_today_eur  what the plan still expects before midnight
+ forecast_revaluation_eur      how much the energy the day opened with has been
                                revalued
= total_economic_value_today_eur
```

In one sentence: **today's cash, plus what the pack is worth now, less what it was worth
when the day opened.**

This is an economic **position**, not money in the bank. The third term is a forecast and
two terms are planner valuations. The sensor says so itself, in `accounting_basis`.

**Two properties to know:**

- The **same counterfactual** is used throughout: a household with no battery at all. Not
  "what if the battery did nothing this interval".
- The **quarter in flight is a separate term** and only joins history when its measurement
  closes. That is why `realised_today_eur` can never go down.

**If one term is missing, the total is missing.** A zero is never substituted for an
unknown. `accounting_unavailable_reason` says which term it was. The two you are most
likely to see:

- `no_opening_valuation` — the first day after installing, until the next midnight
- `horizon_short_of_midnight` — only one price day is published, so part of your day has
  no price. Resolves once tomorrow's prices arrive.

---

## Your actual export

Two export figures, answering two different questions. Both are correct, and mixing them
up is the most common way to read a wrong number off this sensor.

| Attribute | The question it answers |
|---|---|
| `realised_export_value_eur` | What an array like yours **without a battery** would have sold. Part of the energy-value sum above. |
| `realised_metered_export_kwh` | How much energy **actually left your meter** today. |
| `realised_metered_export_revenue_eur` | What that energy fetched. |

A tile reading *Sold to grid — 0.49 kWh · € 0.11* wants the second pair.

**What the metered pair includes:** everything that crossed the meter outward, whether it
came from your panels or from the battery. Your meter cannot tell the difference, and this
figure is your meter's.

⚠️ **The volume is measured; the price may be reconstructed.** The kilowatt-hours come
from your grid sensor and carry no efficiency factor at all. The rate they are valued at
is the export rate recorded for each quarter, which Alpha EMS reconstructs from the market
price and your configured feed-in adjustment. It is a good figure to steer by, not a
settled invoice — your supplier's annual statement is the authority on what you were paid.

**Do not add the metered pair to the energy-value sum.** It is deliberately outside it. The
three components already account for every kilowatt-hour exactly once, and the metered
revenue is the same electricity under a different convention.

A quarter that exported while no export rate was recorded is **skipped**, not valued at
zero. So the pair can be a little low on a day with a price gap, and is never inflated.

---

## Comparing with the Alpha app

The Alpha app that came with your inverter shows its own Impact figures, and they will
**not** line up with these attributes row for row. That is expected: the two apps split
the same day along different lines. Only one row is measured on the same basis in both.

This table uses a real audited day so the sizes are concrete.

| Alpha row | Compare against | What to expect |
|---|---|---|
| Sold to grid — **9.7 kWh** | `realised_metered_export_kwh` | **Should reconcile closely.** Both are meter-side totals — the one like-for-like comparison here. |
| Sold to grid — **€ 5.65** | `realised_metered_export_revenue_eur` | Same physical energy, but the euros may differ: the two apps can treat the export price differently. |
| Self-consumption — **18.0 kWh** | *no counterpart is published* | **Not directly comparable** — see below. |
| Self-consumption — **€ 2.98** | `realised_self_consumption_value_eur` (**€ 2.668** on that day) | A difference exists. Its cause is **not established** — see below. |
| Load shifting — **€ 2.77** | `realised_load_shifting_value_eur` | **Not expected to match.** Different decomposition axis. |
| Total — **€ 11.40** | `realised_energy_value_eur` | Nearest realised comparison, but a **different baseline**. |
| — | `realised_export_value_eur` | **Matches no Alpha row at all.** |

### Sold to grid is the row that should agree

Alpha's *Sold to grid* is your **metered** export — everything that went out, whether it
came from the panels or from the battery, because a grid meter cannot tell the source. So
it is `realised_metered_export_kwh` that should reconcile with it.

⚠️ **Do not compare it against `realised_export_value_eur`.** That attribute answers a
different question: what an array like yours *without a battery* would have sold. It is
the export component of the energy-value sum, and it corresponds to **no row in the Alpha
app**.

### Self-consumption cannot be compared yet

On the audited day:

```
Alpha app          self-consumption                      18.0 kWh   € 2.98
Alpha EMS Manager  realised_self_consumption_value_eur              € 2.668
```

Alpha EMS Manager **publishes no self-consumption volume in kWh**, so there is nothing
to put beside Alpha's 18.0 kWh. Without it, the two definitions cannot be shown to cover the
same energy — and they may not: this integration's self-consumption is solar used *as it
was made*, and deliberately excludes production that went into the battery first, which
appears once inside load shifting instead. What Alpha's 18.0 kWh counts is not documented
here.

Two things could each explain part of the euro difference — the two apps counting
different energy, and the two apps valuing it at different prices. **From the figures
published today these cannot be separated**, so this page does not attribute the
difference to either. Establishing it needs a self-consumption volume on our side, or an
independent statement of what Alpha's row measures.

### Load shifting and the total

**Load shifting** is where the two are least alike. This integration's three components
are not a split by destination; they are two successive comparisons — first what having
solar panels changed, then what adding a battery changed on top of that. The battery
comparison is `realised_load_shifting_value_eur`. Whatever the Alpha app's row is built
from, there is no reason the two should be equal, and a mismatch here is not a fault in
either.

**The totals answer different questions too.** `realised_energy_value_eur` is measured
against a household with *neither* solar nor a battery. Alpha's total has no such
baseline. It is the nearest realised comparison, and it is still not the same quantity.

⚠️ `total_economic_value_today_eur` is **not** the figure to compare with Alpha's total.
It also carries what the plan still expects before midnight and how stored energy has
been revalued, neither of which is realised cash.

---

## Three numbers that look alike and are not

This is the most common misreading, so explicitly:

| Attribute | What it is | May you add it? |
|---|---|---|
| `realised_today_eur` | Cash actually realised in the closed part of today | Yes, with the other three terms |
| `total_economic_value_today_eur` | Today's whole position: the sum of the four terms | It *is* the sum |
| `decision_advantage_eur` | What the chosen plan does better than doing nothing, **from now on** | **No** |

`decision_advantage_eur` is the same value as the sensor's state. It is a forward-looking
comparison, not a realised quantity, and adding it to the four position terms produces a
number that means nothing.

Diagnostics also carries `net_cash_flow_eur`: import less export. There, a **negative**
value means money came in. That is not a profit and does not belong in a sum with the
rest.

The daily figures of the last closed day can differ in sign and size on purpose:
`daily_delta_eur` is the realised amount without the SoC revaluation, the
`savings_vs_self_consumption` sensor sums the sealed ledger days that carry a baseline (`total_eur` minus `self_consumption_total_eur`, the same function as `saving_vs_plain_self_consumption_eur`; its `days_used`, `date_from`, `date_to` and `excluded_count` name the days), and `saving_vs_baseline_eur` is
baseline cost minus realised cost. They differ in the SoC revaluation, the baseline
definition and the day boundary, so do not compare them one to one.
The baseline ends at the physical floor, not at the emergency reserve; see `baseline_reserve_respected` in the insight `comparison`.

### From `saving_vs_baseline_eur` to `net_result_eur`

Do not read `saving_vs_baseline_eur` and `net_result_eur` as one chain. The report's
`saving_vs_baseline_eur` is `baseline_cost_eur - realised_cost_eur`. On the stored day
row `baseline_cost_eur` is `plain_self_consumption_cost_eur`, a simulated plain
self-consumption baseline, and `realised_cost_eur` is `actual_net_cost_eur`. No field
splits the difference between that simulated baseline and the measured
`cost_without_battery_eur`, so the bridge below starts one step later, from the row's
measured saving `cost_without_battery_eur - actual_net_cost_eur`.

Signs: `wear_eur` and `conversion_loss_eur` are positive costs; every other term is a
return (positive is a gain).

Sign and basis of the cost-named fields: `actual_net_cost_eur` and
`plain_self_consumption_cost_eur` are the **negative of a net return** (savings + export
gain - wear + stored-value change), not a cash expense; `cost_without_battery_eur` is
pure cash on the AC load. Do not compare a cash figure with a negative return.

`actual_net_cost_eur` is the NEGATIVE of the evaluation-path net return. Every field is a
level (a cash amount) or a delta (a saving or return against a baseline); do not mix them.

| Field | Level or delta | Load basis | Basis | Sign |
|---|---|---|---|---|
| `cost_without_battery_eur` | level | AC load | pure cash | cash cost |
| `actual_net_cost_eur` | delta | evaluation path | wear and stored-value change included | negative of a net return |
| `plain_self_consumption_cost_eur` | delta | evaluation path | simulated plain self-consumption | negative of a net return |
| `cash_saving_eur` | delta | P1 meter (days with `baseline_meter_basis` = `p1`); house load for earlier days | saving against the net-return baseline | return |
| `delta_basis_gap_eur` | delta | P1 ledger against inverter-basis evaluation path; carries the meter-basis difference | `cash_saving_eur + actual_net_cost_eur` | return |
| `battery_standby_kwh` / `battery_standby_eur` | information | raw battery energy in quarters without an EMS command | net charge minus discharge (kWh) and its EUR at each quarter's import price; positive = cost, like `conversion_loss_eur`; already inside `cash_saving_eur`, shown and never subtracted again; none without raw values (EUR also none when a quarter has no price) Never negative: a negative net (every command-free quarter has flow data) is clamped to `0.0`, with its EUR, and the raw net is kept in `battery_standby_negative_net_kwh` and its raw EUR (each quarter at its own price, negative; `null` when a price is missing) in `battery_standby_negative_net_eur`. A command-free quarter without battery flow data (charge or discharge missing or not finite, or no figure in the flow register) is unknown and not in the sum: `battery_standby_unknown_quarters` counts them, `battery_standby_unknown_kwh` is the raw charge the register did not book (`null` when unknown), `battery_standby_unknown_reason` is `no_flow_data`. | kWh / EUR |
| `conversion_loss_gap_kwh` / `efficiency_above_100` | information | modelled against measured conversion loss | `conversion_loss_kwh` minus `loss_dc_kwh_measured` (kWh); the flag is `true` when the measured DC-side loss is negative (the battery gave back more than it took in) | in no sum | `null` (never 0) when an input is missing |
| `meter_basis_diff_kwh` / `meter_basis_diff_eur` | information | P1 meter minus inverter grid register | day sum of the quarter differences (kWh, priced EUR); information only, in no sum; explains `delta_basis_gap_eur` on days sealed on the P1 basis; none without quarter values or counter pairs; with no quarter value the four cumulative grid counters give the day figure (`meter_basis_source` = `counters`) | kWh / EUR |
| `baseline_gap_eur` (legacy) | mixed: delta minus level | house load and AC load | only on rows sealed before `delta_basis_gap_eur`; new rows hold none | return |
| `net_result_eur` | delta | sealed LP day | savings + export gain - wear + stored value | return |

| Step | Field | Sign | Synthetic example (EUR) |
|---|---|---|---|
| Start: realised net return of the evaluation path (the sign-reversed `actual_net_cost_eur`) | `-actual_net_cost_eur` | return | 1.20 |
| plus the delta-basis gap (cash saving plus `actual_net_cost_eur`, both deltas; it holds the wear, stored-value and load-basis terms) | `delta_basis_gap_eur` | return | +0.35 |
| = realised cash saving, net of the conversion loss | `cash_saving_eur` | return | 1.55 |
| plus the conversion loss (already inside the grid flows) | `conversion_loss_eur` | positive amount | +0.10 |
| = gross cash saving | `gross_cash_saving_eur` | return | 1.65 |
| minus the conversion loss again | `conversion_loss_eur` | positive amount | -0.10 |
| minus battery wear | `wear_eur` | positive cost | -0.30 |
| plus the value of the stored energy | `stored_value_eur` | return | +0.45 |
| = net result | `net_result_eur` | return | **1.70** |

Short form: `net_result_eur = (-actual_net_cost_eur) +
delta_basis_gap_eur - wear_eur + stored_value_eur` (1.20 + 0.35 - 0.30 + 0.45 = 1.70). The
conversion loss cancels, so it is not subtracted twice. Rows sealed before
`delta_basis_gap_eur` existed keep their stored `baseline_gap_eur` (legacy, a mixed
level-and-delta figure) and use `(cost_without_battery_eur - actual_net_cost_eur) +
baseline_gap_eur` for the first two terms.

`cash_saving_eur` and `net_result_eur` are re-based, not redefined: days sealed with `baseline_meter_basis` = `p1` price the no-battery baseline on the P1 meter (`pv + import - export + discharge - charge`) instead of the inverter house load. Earlier days keep their stored values.

Two differences are **not** captured by any field: the difference between the report's
`saving_vs_baseline_eur` (simulated `plain_self_consumption_cost_eur` baseline) and the
row's measured `cost_without_battery_eur - actual_net_cost_eur`, and the day boundary.
The day-boundary difference is derived from the documentation and is not verified in
code. The sensor headline and the day list also use different windows; the
`savings_reconciliation` block splits that gap (`headline_gap_split`, `windows`).

`stored_value_eur` values the change in stored energy, `soc_end_kwh - soc_start_kwh`,
at `stored_value_rate_eur_kwh`. `price_revaluation_eur` (the repricing of the opening
stock) is information only and is **not** a term of this bridge. The numbers above are
synthetic, not an installation's figures.

### So which amounts may you add?

There is an attribute for that: **`figure_basis`**. It names the basis of every amount on
the sensor:

| Basis | Meaning |
|---|---|
| `measured` | Measured, from real readings and published prices |
| `attributed` | Assigned by a fixed rule |
| `estimated` | Estimated, for example a forecast |
| `unclassified` | Not yet classified |

If you are building a dashboard, look here: adding amounts with different bases gives a
number you cannot use.

## Two month figures that differ

The diagnostics block `finance_days.month_figures` shows the insight month figure (`net_month_eur`: realised import saving plus export gain minus wear, with gap correction, without stored-value revaluation) next to the sum of the stored day rows' `net_result_eur` (over the days that have a value, including the stored-value revaluation). They are different definitions over possibly different day sets, so a gap between them is not an error by itself. Compare them only together with their day counts. Nothing is computed differently; which figure to keep is a separate decision.

## Four savings figures and what each includes

The sensors and diagnostics show several savings figures that differ **by definition and by window**, not by arithmetic. Each carries a `level` next to its value, plus the days it counts and the period it covers.

| Figure | `level` | Stored value | Wear | Window |
|---|---|---|---|---|
| Sensor `savings_versus_no_battery` | `realised_cash` | no | not subtracted | sealed days kept (`sealed_days`, `period`) |
| Sensor `savings_versus_self_consumption` | `realised_incl_stored_value` | yes | included | sealed ledger days with a `self_consumption_total_eur`, via the shared saving function also used by `return_levels` (`days_used`, `date_from`, `date_to`, `excluded_count`, `dates`, `excluded_dates`; `ledger_basis_saving_eur` equals the sensor value) |
| Sensor `net_return_after_wear` | `after_wear` | no | included | sealed days kept (`sealed_days`, `period`) |
| `finance_days` aggregate `net_result_eur` | `realised_incl_stored_value` | yes | included | the aggregate period (week, month, year, version) |
| `finance_days.return_levels` `realised_saving_eur` | `realised_incl_stored_value` | yes | included (net) | scope `day`, `last_7_days` or `month` (`days`, `window`); `last_7_days` covers only the regime of the newest sealed day, see `last_7_days_by_regime` for each regime |

Both savings sensors also carry `baseline`, `wear_included`, `stored_value_included`, `days` and `window` attributes.

The levels: `realised_cash` is money that moved, `realised_incl_stored_value` adds the value of the change in stored energy, and `after_wear` is the import saving plus export gain minus battery wear. A figure over 6 sealed days and one over 10 days are not comparable; compare `days` and `window` first. No figure is derived from another.

The diagnostics block `savings_definitions` lists every figure with `level`, `days`, `window` and `value`, read from the same readers as the sensors.

### The six separated figures

Six figures are kept apart per day, month and year (and per tariff regime), all read from the stored finance day rows:

| Figure | Formula | Basis |
|---|---|---|
| `bill_saving_eur` | `cash_saving_eur` | cash, no wear, no stored value |
| `wear_cost_eur` | `wear_eur` | cost (positive number) |
| `net_return_eur` | `cash_saving_eur - wear_eur` | cash minus wear |
| `solar_benefit_eur` | `cost_no_solar_no_battery_eur - cost_without_battery_eur` | cash |
| `battery_benefit_eur` | `net_result_eur` (cash saving - wear + stored value) | net return |
| `ems_extra_eur` | `plain_self_consumption_cost_eur - actual_net_cost_eur` | net return |

The reference scenario of `solar_benefit_eur` is a home with neither solar panels nor a battery (`cost_no_solar_no_battery_eur`, the AC-load cost without both). `cost_without_battery_eur` is the same load with solar but without the battery, so the difference is what the solar panels alone earn. `ems_extra_eur` compares against plain self-consumption (battery without optimisation). `feed_in_revenue_eur` (`export_revenue_eur`) and `battery_loss_eur` (`conversion_loss_eur + battery_standby_eur + wear_eur`) are informational: conversion loss and standby are already inside `cash_saving_eur`, wear is outside it, and the loss figure is never subtracted from the net return again. Figures 4 and 6 are on different bases and are not comparable with each other. A figure with a missing input is `null` with a reason, never 0. Published as `finance_days.six_figures` and as flat attributes of the sensor `net_return_after_wear` (see the diagnostics page). Display only: the plan is unchanged.

Why a stored day row can have an empty `cost_no_solar_no_battery_eur` or `export_revenue_eur`: both need a price for every quarter of the day. A row sealed by the coordinator records the cause in `reasons`. For `cost_no_solar_no_battery_eur` it is `no_prices` (no price series for the day) or `incomplete_quarters` (a quarter without a price or load), and `missing` when no reason was passed. For `export_revenue_eur` it is `no_prices` or `incomplete_quarters` (fewer quarters priced than the day has), and `no_input` only for rows that predate this reason. Rows reconstructed from recorder statistics use `no_sensor`, `price_gap` or `statistics_gap` for the reference cost and carry no reason for the export revenue (it is not derived there). Proposed backfill (not run, nothing was rewritten): re-derive the reason of sealed rows from the stored prices, and add the export revenue to the statistics reconstruction with the same three codes. Reasons only: no plan, planner or dispatch input changes.

The dashboard finance card shows every figure for seven periods (today, yesterday, this month, last month, this year, last year, since start) in two separate sections that never share a total, one small two-column table (figure, value) per period; the last month, last year and since start period lines name the regime. **Realised (metered, cash):** `bill_saving_eur`, `feed_in_revenue_eur`, `wear_cost_eur` and `net_return_eur`, plus `battery_loss_eur` as an information row (already inside the bill saving, except wear). **Theoretical (modelled):** `solar_benefit_eur`, `battery_benefit_eur` and `ems_extra_eur`, each compared with a reference scenario, so none is realised cash. The today column shows `–` while there is no reliable running-day value, and a provisional value followed by "(provisional)" otherwise. Euro amounts show two decimals with the language's separators (English `€ 14.80`, Dutch `€ 14,80`; negative `-€ 3.46`). A missing value shows `–` in the cell and a legend line under the table explains each reason that occurs there (from the `<scope>_<figure>_reason_code` attributes); a real 0 shows `€ 0.00`.

A second card, "Month and year comparison", puts this month next to last month and this year next to last year for `net_return_eur`, `feed_in_revenue_eur`, `battery_loss_eur` (realised) and `solar_benefit_eur`, `battery_benefit_eur`, `ems_extra_eur` (theoretical), in three short columns (figure, `current / previous` in one cell, and the difference with a short text bar of the current period appended), scaled to the larger absolute value of the pair (a negative value uses a lighter block). Amounts show as euros (`€ 14.80`, Dutch `€ 14,80`) and the difference is signed (`+€ 4.80`, `-€ 1.20`). A missing value shows "–" and gets no bar or difference; a short legend under each table names the reason. Read-only display; nothing feeds back into the plan.

### Comparison basis

The authoritative table is "Comparison basis" in `docs/ems-ng/FINANCIAL_DEFINITIONS.md`
(basis of order O-0114). In short: `savings_vs_no_battery` and `cash_saving_eur` are
gross of wear and exclude stored value; `savings_vs_self_consumption` and the
diagnostics figures `return_levels_*_realised_saving` (per sealed ledger day
`total_eur` minus `self_consumption_total_eur`, one shared definition in
`ems/insight/self_consumption_saving.py`) are net of wear and include stored value, and the
latter carries the same level `realised_incl_stored_value`. `cost_without_battery_eur` is a cash level on the AC
load and is never subtracted from a return; `load_basis_offset_eur` is the bridge
between the house-load and AC-load zero-lines. No new formula is introduced.
The `savings_reconciliation` diagnostics add a term `baseline_soc_value_eur` (`self_consumption_total_eur` minus `self_consumption_realized_eur`, the value of the baseline's simulated SoC change). It is a hypothesis for part of the unexplained remainder, awaiting confirmation on live data, not a stated cause.
`load_basis_offset_eur` is not a meter difference; see `meter_basis_diff_*` for the P1 meter
minus inverter grid register. That difference has two sources, given by `meter_basis_source`:
`quarters` (day sum of the quarter values), `counters` (the four cumulative grid counters, used
when no quarter value exists) or none; then `meter_basis_day_reason` names why (`no_counter`,
`counter_reset`, `no_alt_source`, `low_coverage`).

---

---

## Benefit of a decision: best rejected alternative

*Display only.* For every quarter (one plan step) the decision text and the decision card
name the cheapest alternative the plan rejected and what the chosen step saves against it.

- **Benefit per quarter** (`best_alternative_benefit_eur`) = cost of the cheapest rejected
  alternative minus cost of the chosen step.
- **Cost** = import cost + battery wear - export revenue - value of the energy left in the
  battery (stored-energy value).
- **`hold`**: the battery stays idle, so it has no wear term and no stored-value term,
  because the state of charge does not change. The house imports what the chosen step
  covered from the battery.
- **`self_consume`**: the battery only covers the house import need, so its discharge is
  capped at that need. It is not offered when the house needs nothing from the grid.
- The companion attributes are `best_alternative`, `best_alternative_cost_eur` and
  `best_alternative_reason` (why no benefit is shown, for example `no_alternative` or
  `recovery_charge`). When no benefit is calculated the card shows "not calculated" with
  that reason.

This figure is **not** `benefit_eur`. `benefit_eur` (used by the write gates) compares
against the hold alternative only and is unchanged by this display.

## Why there is no profit-per-trade figure

You would expect "this charge earned € 0.43". Alpha EMS deliberately does not publish
that.

To calculate it you must know *which* stored kilowatt-hour you are selling now — this
morning's at 0.20, or yesterday's at 0.31. **A battery does not track that.** There is no
label on an electron. Every answer therefore rests on a convention you choose yourself
(first-in-first-out, average price, or something else), and different conventions give
different profits for exactly the same day.

A number that depends on an arbitrary choice does not belong beside numbers that do not.
What *is* published is the measured result over a period — and that does not depend on a
convention.

---

## Payback: Battery Return

`sensor.alpha_ems_battery_return` answers the other money question: **how much of my
battery has been recovered?**

```
net investment = gross investment − subsidy − other one-time credit
```

Against that stands the accumulated, actually realised benefit of every **closed** day.
The sensor shows what percentage has been recovered.

**Measured cash only.** No forecast, no planner valuation, no day in progress. A day
counts only once it is closed, and that happens once — afterwards it does not change.

**This is reporting, not steering.** Entering your investment changes nothing about when
your battery trades. See [Configuration](configuration.md#economics).

**When is it unavailable?**

| Reason | Meaning |
|---|---|
| `no_investment_configured` | The net investment is zero or negative, or there is no purchase date. An empty investment is not this case: the default of 9,750 EUR net applies, unless `battery_investment_require_configured` is on (then see the next row). |
| `battery_investment_not_configured` | `battery_investment_require_configured` is on and no battery investment is set: the finance figures show it as unknown instead of the default amount. Only the finance readers change; the plan does not. |
| `no_finalised_days` | No day has closed yet. |
| `sealing_pending` | Finalised days exist, but the net return has not sealed one yet; the next day is sealed after the next day change. The last attempt is in the diagnostics as `net_return_last_seal`. |
| `no_finalised_days_in_accounting_period` | Closed days exist, but none inside the period since your purchase date. |

The attributes `unsealed_past_days`, `unsealed_by_reason` and `sealed_through` say which
days have not been counted and why — useful when the figure appears to be standing still.

**Wear rate per sealed day.** Each sealed day stores the wear rate (EUR per DC kWh) it was
sealed with. A sum over days adds each day's wear as sealed, at its own sealed rate; stored
days are never re-rated when the configured rate changes. The attributes
`wear_rate_min_eur_per_dc_kwh` and `wear_rate_max_eur_per_dc_kwh` show the range of rates
across the summed days, so a mixed-rate sum is visible. They are empty (unknown, never 0)
for days sealed before the rate was recorded.
Sealed days are not re-rated on purpose: the figures are the history as it was booked. The
attribute `wear_rate_applied_now_eur_per_dc_kwh` shows the rate applied now (the same value as
`wear_cost.value` in the diagnostics), so a difference with the sealed range is visible. The
diagnostics block `wear_cost.wear_rate_audit` lists the sealed and stored evaluation rate per
day and flags a difference. Wear is counted once, in the total.

---

## One ledger behind the financial sensors

With the LP steering the three financial sensors read the same ledger, the LP sealed
days (`realized_eur`: import saving + export gain − wear, without the SoC revaluation):

| Sensor | Shows | Window |
|---|---|---|
| `sensor.alpha_ems_economic_value` | Realised net value: the sum of the closed days | Since the accounting start (purchase date, or all history) |
| `sensor.alpha_ems_battery_return` | The same sum as a percentage of the net investment | Same window |
| Net return today / this month (`ng_net_return_*`) | The same figures for the current day or month, also with the day in progress | Today / this month |

Both net return sensors carry the attributes `baseline` (`house_without_battery`) and `basis_note`, a plain English string that is not translated: the figure is the saving against a house without a battery, not import minus export, and the stored-energy value (`soc_adjust_eur`, `soc_revaluation_eur`) is theoretical, not cash.

So `economic_value` divided by the net investment is `battery_return`, and the closed days
inside `ng_net_return_month` are part of the same sum. When no day is closed yet,
`economic_value` is `unknown` with `unavailable_reason` `no_finalised_days` (or
`no_finalised_days_in_accounting_period`). Outside LP steering the state is `unknown`: the
old plan-based forecast no longer exists.

**Reading a stored day row.** The row stores `cash_saving_eur` (already net of the conversion loss, because the loss is inside the realised grid flows) and `gross_cash_saving_eur = cash_saving_eur + conversion_loss_eur`. `wear_eur` and `conversion_loss_eur` are stored as positive costs; `cash_saving_eur`, `stored_value_eur` and `net_result_eur` are returns. So `net_result_eur = gross_cash_saving_eur - conversion_loss_eur - wear_eur + stored_value_eur`, which is the same as `cash_saving_eur - wear_eur + stored_value_eur`. The loss is not subtracted twice and `net_result_eur` is unchanged. Rows written earlier have no gross figure (it reads as unknown).

**Price revaluation of the opening stock.** Each day values its change in stored energy at its own `stored_value_rate_eur_kwh`; the opening stock is not revalued. Day sums therefore telescope into one closing valuation only while the rate is constant. The row carries the information term `price_revaluation_eur = soc_start_kwh * (stored_value_rate_eur_kwh - previous day's rate)`, using the sealed rate of the previous calendar day. Like `stored_value_eur` it is a return: positive means the opening stock became worth more. Then `sum(stored_value_eur) + sum(price_revaluation_eur)` equals the closing valuation minus the opening valuation over consecutive days. It is a design choice, information only: it is in no sum and `net_result_eur` is unchanged. It is unknown (not 0) when the previous day, its rate or `soc_start_kwh` is missing, for example for days sealed before those fields existed.

---

### Realised and forecast attributes

The payback sensors (per device and the total) show two separate groups. The **realised**
group (`investment_eur`, `realised_net_saving_eur`, `recovered_pct`, `annual_return_pct_realised`,
`annual_return_reason`) reads only sealed days. The **forecast** group (`forecast`,
`forecast_remaining_payback_years`, `forecast_annual_return_pct`, `forecast_basis`,
`forecast_reason`) is a clearly marked estimate from the trailing mean of the last 30 complete
days. Reason codes: `insufficient_history`, `no_realised_benefit`, `no_realised_source`, `no_investment_configured`, `battery_investment_not_configured`.
Both groups are reporting only. See [Sensors and entities](entities.md) for the full table.

An amount that is not set means unknown, never zero, and no solar panel price is assumed. Only
the battery amount feeds the wear cost; the other amounts are reporting only. The boiler and heat pump
sensors show the translated state "Not applicable (… in shadow)" (`not_applicable_shadow`, with `status` and `unavailable_reason: no_realised_source` as attributes) until a realised source is registered (the boiler is in
shadow mode); PV shows `no_realised_benefit` only until metered days exist.

## Two boundaries not to confuse

On a sale, more energy leaves the battery than arrives at the meter, because your house
takes its share first.

```
Out of the battery:  1.0 kW
House uses:          0.3 kW
At the meter:        0.7 kW
```

Alpha EMS publishes both, each at its own boundary, and says explicitly which is which:
`objective_boundary` is `battery` for a purchase and `meter` for a sale.

⚠️ **Every published objective is AC.** `objective_boundary` names the meter face it is
measured at, not whether it is AC or DC. So do **not** apply an efficiency factor to it.

---

## Export price floor and feed-in fee

Two optional assumptions on the export side, both off by default:

- **Export price floor** (`export_floor_eur_kwh`): the lowest export price you expect to receive. Empty means no floor.
- **Feed-in fee** (`feed_in_fee_eur_kwh`): a supplier fee per exported kWh. Default 0.

The order is: `raw = market + export adjustment + export tax refund`, `net = raw - feed-in fee`, and with a floor `export = max(net, floor)`. The floor applies to the final price after the fee. Example (invented values): market 0.05, adjustment 0.0182 and fee 0.01 give 0.0582; a floor of 0.07 raises it to 0.07.

**Both options follow the rules date.** The rules date is automatic: the statutory netting end applies, so both options are read. A date stored by an older version (`tariff_rules_from`) is kept as an override; the supplier page shows it read-only. Before the rules date (netting) the export price equals the import price and neither the floor nor the fee applies.

The `plan_export_basis` attribute of the export price sensor follows the regime of the shown quarter: `marginal_netting_blend` until 2026-12-31 and `supplier_feed_in` from 2027-01-01 (local time).

Whether you need a floor depends on your contract. The law sets a minimum of not less than 50% of the agreed price for supplied electricity; how it applies to your contract is for you to verify. The integration does not assume it, except for Frank Energie dynamic from 2027 (see below).

**Frank Energie dynamic from 2027.** The feed-in price is modelled as the higher, per quarter, of the market price plus 0.01815 EUR/kWh (advertised by Frank as 0.0182) and 50% of the bare supply price (market price plus purchase fee, without energy tax and VAT). At a zero or negative market price the 50% floor is not applied: the feed-in price is then the market price plus 0.01815. Source: the Frank Energie knowledge-base page on feed-in compensation.

---

## Price sources: terms of use and the ENTSO-E token

The own price source (always on) fetches day-ahead prices from public sources. The order is set in `own_price_source_order`: **Nord Pool** first, **Energy-Charts** as the fallback. **ENTSO-E** is optional and is only used with your own token.

- **Attribution:** Energy-Charts data comes from Fraunhofer ISE. Keep the attribution "Energy-Charts (Fraunhofer ISE)" wherever you republish those prices.
- **Licence:** Energy-Charts data is licensed under CC BY 4.0. Check the provider's current terms before reuse: [Energy-Charts](https://www.energy-charts.info/). Nord Pool and ENTSO-E have their own terms of use ([Nord Pool](https://www.nordpoolgroup.com/), [ENTSO-E Transparency Platform](https://transparency.entsoe.eu/)); check the provider's current terms. This page makes no legal claim.
- **No needless calls:** day-ahead prices change once a day. Alpha EMS does not poll for data it already has, and you should not add automations that call these sources more often.
- **Request budget:** the scheduler requests tomorrow's prices from 12:00 market time, at most one successful fetch per source per day, with a few spaced retries when a source has not published yet. The exact numbers follow the scheduler (issue #521); check the provider's current terms for its own limits.

### Where the ENTSO-E token is entered

Open **Settings → Devices & services → Alpha EMS Manager → Configure → Advanced**. The field is **ENTSO-E token (optional)** (`entsoe_token`, a password field). Leave it empty to not use ENTSO-E. You request a token from ENTSO-E yourself; the token is a secret and is never logged or put in diagnostics. Do not paste it into issues or screenshots.

---

## Supplier registry, 2027 rules and confirmation

Alpha EMS Manager ships a small registry of supplier tariff profiles and a rule set for the Dutch 2026 and 2027 tariff rules. Both are optional. The rules date is automatic (you do not enter it): the rule set selects the rules by date, and you never enter statutory values yourself.

**When it applies.** The supplier path runs when a supplier and contract are chosen (`supplier_id`, `contract_id`). The rules date is automatic; a date stored by an older version (`tariff_rules_from`) is kept and overrides the statutory netting end. Without a supplier, prices are still built from the statutory rules, never from the bare market price.

**Energy tax.** Without your own setting the energy tax comes from the statutory table by date: 0.09161 EUR/kWh excl. VAT in 2026 and 0.08802 from 2027-01-01. A flat energy tax above 0 or an energy tax table overrides it. A flat 0.0 counts as unset, so it cannot switch the tax off. If the statutory value for a date is missing, the price is never computed with tax 0: those intervals keep the supplier-finished price and are flagged unconfirmed. Users who left the energy tax unset see import prices rise by the statutory tax.

**What the registry holds.** Per supplier and contract: dated components such as a purchase markup, a feed-in markup, a per-kWh fee, a bonus or a fixed monthly fee, each with a source and a version. The registry holds no personal data. It is bundled with the integration. No remote update is switched on: the integration does not download registry data by itself, and a downloaded file would only be accepted after strict checks and never applied without your confirmation.

**Confirmed and unconfirmed values.** Every component is marked confirmed or unconfirmed. Unconfirmed components (for example a value taken from a contract capture rather than an official page, or a lower bound such as "at least 50% of the supply tariff") are never applied silently. The 2027 energy tax and tax reduction are unconfirmed as well: the rules are not final until the Eerste Kamer has decided, and they are re-checked after that vote. Check every value against your own contract. The registry makes no claim that a value is right for you.

**The confirm or correct step.** After you choose a supplier and contract, the options flow shows the profile with all components and its source. You can:

- confirm the profile as shown (`confirm_profile`);
- enter your own value per component (a personal discount or a different markup); your own value counts as confirmed;
- tick the bonus conditions that apply to you (`confirmed_conditions`).

Leave "confirm" off and the profile stays unconfirmed and is not applied.

**When a profile changes.** If the registry gets a new version of your profile, or a component is unconfirmed, Home Assistant shows a repair issue "Supplier profile needs confirmation". Until you confirm the new version, prices **keep using the last confirmed profile** (or no profile if you never confirmed one). Open the options, go to the supplier and prices page and confirm the supplier terms to apply the new version.

**Unconfirmed tariffs: no grid trading.** While the tariff assessment is unconfirmed (for example the energy tax or VAT is not confirmed, or no assessment exists yet right after a restart), Alpha EMS plans no grid charging or export, and the dispatcher refuses any such target on its own as a second safeguard. The battery stays in self-consumption mode, the decision reason sensor shows `blocked_unconfirmed_tariffs`, and Home Assistant shows the repair issue `tariffs_unconfirmed`, which names the missing items (never amounts). It clears by itself once the tariffs are confirmed.

**Rule values, status and source.** Values as shipped (money in EUR, excl. VAT). A source link is only given where an official page was read; the others have none.

| Value | Year | Status | Source |
|---|---|---|---|
| Energy tax 0.09161 EUR/kWh (up to 10,000 kWh) | 2026 | confirmed | [Wet belastingen op milieugrondslag, art. 59](https://wetten.overheid.nl/jci1.3:c:BWBR0007168&hoofdstuk=4&artikel=59&z=2026-01-01&g=2026-01-01) |
| Tax reduction 519.80 EUR/year per connection | 2026 | confirmed | [Wet belastingen op milieugrondslag, art. 63(1)](https://wetten.overheid.nl/BWBR0007168/2026-01-01) |
| Energy tax 0.08802 EUR/kWh | 2027 | confirmed | [Ministry of Finance: Belangrijkste wijzigingen belastingen 2027, table 35](https://open.overheid.nl/overheid/openbaarmakingen/api/v0/attachment/069a9693-c0ec-4c94-ac6e-249532632171); [Staatscourant 2026, 41510 (Bijstellingsregeling indirecte belastingen 2027, art. 59 lid 1 onderdeel c Wbm)](https://zoek.officielebekendmakingen.nl/stcrt-2026-41510.html); statute text on wetten.overheid.nl not read (#3390) |
| Tax reduction 519.58 EUR/year | 2027 | confirmed | [Ministry of Finance: Belangrijkste wijzigingen belastingen 2027, table 35](https://open.overheid.nl/overheid/openbaarmakingen/api/v0/attachment/069a9693-c0ec-4c94-ac6e-249532632171); statute text on wetten.overheid.nl not read (#3390) |
| Frank Energie dynamic 2027: fixed fee 7.25 EUR/month, purchase and feed-in markup 0.01815 EUR/kWh (incl. VAT) | 2027 | confirmed | [Frank compare page](https://www.frankenergie.nl/nl/dynamisch-energiecontract/dynamisch-energiecontract-vergelijken); VAT basis derived (incl. VAT) from Frank's worked example; no primary source with VAT basis or 2027 start date found, checked 28-12-2026 |
| End of net metering 2027-01-01 | 2027 | confirmed | [Rijksoverheid: Salderingsregeling stopt in 2027](https://www.rijksoverheid.nl/themas/klimaat-milieu-en-natuur/energie-thuis/salderingsregeling). Statuses: confirmed, announced (not final yet) or missing (not published, never 0) |
| VAT 21% | all | confirmed | [business.gov.nl](https://business.gov.nl/finance-and-taxes/vat/vat-rates-and-exemptions/) |

**Energy tax and VAT are applied once.** The profile supplies the markup excluding VAT; energy tax and VAT are added once by the price builder, not a second time on top of the supplier value. On the export side from the rules date there is no energy tax or VAT on the feed-in. Negative market prices behave as described under [Export](#export) above.

Example (invented values): a market price of 0.10, a confirmed markup of 0.02 excl. VAT and an energy tax of 0.09 give an import price of (0.10 + 0.02 + 0.09) x 1.21.

## Updating tariffs

Tariffs change. This section says how to update them yourself, and what the integration does when the data is invalid or not confirmed. It lists no tariff amounts.

**The override file.** Put a file named `registry_override.json` in the folder `<config>/alpha_ems_manager/` (next to your `configuration.yaml`; create the folder if it is missing). It is a JSON document in the same format as the bundled registry: `schema_version` (the integer 1), `data_version`, `generated_at` and a list of `profiles`. Each profile has a `supplier_id`, a `contract_id`, a `version`, a `source` (url, retrieved_at, doc_date) and a list of `components`, each with a `kind`, a `value`, a `unit` and a `confirmed` flag. The file is read when the integration loads; reload the integration after you change it.

**The validity date per tariff.** Every profile has a `valid_from` date and optionally a `valid_to` date (exclusive; empty means open). A profile applies on days with `valid_from <= day < valid_to`. For a new tariff, add a new profile with a new `valid_from` and close the old one with `valid_to`. Validity windows of the same supplier and contract must not overlap.

**Validation.** The file is checked strictly: it must be readable JSON, every field must have the right type, numbers must be finite, dates must be ISO dates, and `valid_to` must be after `valid_from`. One error makes the whole file invalid; it is never half applied.

**Fallback order.** The integration uses, in this order:

1. the override file, when it passes validation;
2. the registry bundled with the integration;
3. none: when even the bundled file cannot be read, the supplier path is switched off and the statutory rules apply with the default terms.

A missing override file is normal and is not an error.

**Invalid data: the repair issue and diagnostics.** When the override file is unreadable or invalid, the integration falls back to the bundled registry and Home Assistant shows the repair issue `tariff_registry_invalid` with a reason code (for example `override_invalid` or `override_unreadable`). It is raised once per change and disappears by itself when the registry is valid again. The diagnostics download has a block `tariff_registry` with the keys `source` (`override`, `bundled` or `none`), `valid`, `expired`, `reason`, `uncertain` and `any_uncertain`. The block holds reason codes only, no file contents.

**No network at startup.** The integration never downloads tariff data while it starts. Without your action it only reads the two local files.

**Optional remote update.** The switch `registry_remote_update` (on the Statutory values - override only page, menu entry *Supplier: statutory values*, `supplier_advanced`) is **off by default**. Only when you switch it on does the integration check the public registry of this project. A downloaded file passes the same strict validation and is never applied without your confirmation.

**Tax reduction.** If your own tax reduction (heffingskorting) differs from the bundled value, set it in the options: `tax_reduction_eur_year` (EUR per year) and `tax_reduction_from` (an ISO date, from which it applies). Both stay empty by default; empty means the bundled value applies. Only the contract comparison reads them.

**Unconfirmed status.** A component that is not confirmed (`confirmed` false in the file, or no official source) is **unconfirmed**. The integration never invents an amount for it and never fills in a silent 0. It is not applied until you confirm it or enter your own value (see the confirm or correct step above), and diagnostics list it under `uncertain`; `any_uncertain` is true while at least one such component exists. Treat prices that depend on an uncertain component as an estimate.

---

---

**Wear basis (`battery_wear_basis`).** `current` (default) keeps the calendar marginal factor. `marginal` uses the marginal throughput wear: the expected cycles over the warranty (estimated cycles per year x 10 warranty years, 3,650 without usage history) against the warranty throughput of 3,110 cycles. Up to the knee the value is a fixed share of the throughput-bound wear, then it rises linearly to it. `throughput_bound` spreads the net investment over all 3,110 warranty cycles. The capacity trend and a higher stored floor still apply, and the fallback is unchanged. A missing or invalid value counts as `current`.

## Battery warranty source

The default expected life (10,000 cycles, `battery_expected_life_cycles`) is a technical
figure used as the wear divisor, not a warranty. The legacy key `battery_warranty_cycles` (now labelled "Battery expected life, legacy (cycles)") is still read when the new key is unset; there is no migration and the stored value is kept. The warranty terms (3,110 cycles, 10 years,
70% end-of-warranty capacity) come from the AlphaESS document "Warranty Conditions for the AlphaESS Residential Product SMILE-G3 Series
(EU, systems installed from 2026-01-01)":
<https://www.alphaess.com//Public/Uploads/files/20260115/20260115044658444_1083101_685473.pdf>

## Further reading

[Sensors and entities](entities.md) · [How Alpha EMS works](how-it-works.md) ·
[Contract comparison](contract-comparison.md) · [Diagnostics](diagnostics.md) · [Trading Log](../TRADING_LOG.md)
