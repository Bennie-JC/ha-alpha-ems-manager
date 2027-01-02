🇳🇱 [Nederlands](../nl/dashboard.md) | 🇬🇧 **English**

# Dashboard example

A copy-paste Lovelace example for the [insight sensors](entities.md#insight-sensors). It uses
standard Home Assistant cards only; nothing needs a custom frontend build. One optional
section at the end uses the community `custom:apexcharts-card`.

## Finding your entity ids

The examples write entity ids as `sensor.<device>_<slug>`, where `<slug>` is the English
sensor name in lowercase with underscores (for example `sensor.<device>_next_action`).
Replace `<device>` with the prefix of your installation. To find the real id, open
**Settings > Devices & services**, pick the Alpha EMS device and click the entity: the id is
shown under the settings (cog) of that entity. The entity can have been renamed, so always
copy the id from there.

## Standard cards used

`entities`, `statistic` and `history-graph`.

## Status

```yaml
type: entities
title: Alpha EMS decisions
entities:
  - entity: sensor.<device>_next_action
  - entity: sensor.<device>_decision_reason
  - entity: sensor.<device>_active_strategy
  - entity: sensor.<device>_fallback_reason
```

## EV charging

```yaml
type: entities
title: EV charging
entities:
  - entity: sensor.<device>_ev_status
  - entity: sensor.<device>_ev_charge_plan
  - entity: sensor.<device>_ev_expected_soc_at_departure
  - entity: sensor.<device>_ev_decision_reason
  - entity: switch.<device>_ev_charge_now
```

## Reserve floor and decision reason

The "Reserve and outages" view starts with the reserve floor and the rule that set it (the reserve level and level source of the decision explanation), followed by the emergency reserve sensors. The "Current decision" card on the plan view ends with the decision reason. When the decision has not reported a value, the card shows an explanatory text instead of an unknown state. The "Emergency reserve status" card also shows the reserve guard (`inverter` or `ems_fallback`) and the dispatch mode the inverter reports. Both come from attributes of the emergency reserve reason sensor (`reserve_guard`, `dispatch_mode`) and are read-only.

The "Current decision" card on the plan view shows the state of the decision explanation (the short form), then the action in the dashboard language (for example "Hold" or "Charge"; an unknown value is shown as is), (when the executed action differs from the planned one, the sensor attribute `plan_differs` is true: the action shown is `executed_action`, for example "Battery covers house load: holding is not possible now, because the reserve is below the current charge", with the code in `executed_reason` translated from a closed set (`hold_not_executable`, `charge_tail_running`, `hold_by_reserve`, `hold_readback_unconfirmed` ("the reserve read-back is not confirmed yet", shown while the reserve read-back is stale or missing); an unknown code is shown as "no reason reported (code)"), followed by a second line "Planned: Hold" from `planned_action`; equal actions and a hold by reserve show only the one action line; `action`, `reason`, `benefit_eur` and `reasons` are unchanged), then the full explanation from `text_full_en` (`text_full_nl` in a Dutch dashboard) when it is not empty and differs from the state; an older sensor without that attribute shows no extra line. It also has a "Now (this quarter)" line: the action and battery power of the plan quarter that covers the current time (hold shows "Hold (no action)"), or "-" when no quarter covers it. The "Next planned actions" card lists only later quarters with a charge, discharge or export action (and runs of the battery covering the house load), each with its local start time as HH:MM; the quarter in progress is never listed there, so a later export is not mistaken for the current action.

When the plan holds the battery today for a better price tomorrow, the decision explanation ends with one estimate line: the best price left today against tomorrow, the kWh moved and the net value after efficiency and wear. The kWh moved never exceed what the battery can deliver above its reserve now, and today's price is that of the first discharge still planned today. It is display only: it sends no notification and changes no setting, and it is left out when tomorrow has no better price or any input is missing.

## Boiler card

The "Heating, cooling and hot water" view shows a boiler card when a boiler is set up: the boiler temperature (the temperature sensor of the boiler options) and the next legionella run. With boiler planning on, a plan card adds today and tomorrow: when the boiler heats, from-to temperature, kWh, price and the reason (sun, cheap hour or legionella run), plus the expected demand next to the energy measured so far today. Without a boiler there is no card.

## Devices by area

The "Devices by area" view lists the devices of your energy dashboard, one section per area (sorted by name, devices without an area last under "No area"). Each device has its own card with the device name, its function (for example washing machine or boiler) and its entities. The entities are the ones Alpha EMS confirmed in the entity registry; none is guessed from a name. When Alpha EMS is not sure what a device is, the card shows the device name with the note "Function unknown or uncertain". Choose its role in the repair issue *Device … needs a role* (*Settings → System → Repairs*); your choice is kept, and the view follows after the next dashboard update. Without devices the view is not created. The sample YAML below uses generic names such as "Washing machine" and "Living room".

## Recovery mode, level and source

The reserve lines of the dashboard show the level the inverter enforces, never the raw dispatch register (`dispatch_soc` is not read by any card). The explanation sensor publishes `reserve_readback_pct` (the fresh inverter reserve read-back; empty when the read-back is stale or unknown, so there is no fallback to the last written level) and `write_floor_pct` (the plan's write floor, `write_floor_percent`). The reserve floor card lists "Reserve (inverter)" from `reserve_readback_pct`, "Emergency reserve" from the emergency reserve percent sensor and "Write floor" from `write_floor_pct`; a value that is not a number is left out. The "Next planned actions" card shows "Reserve (inverter)" the same way (hidden without a fresh read-back) and the plan series `reserve_pct` only under the label "Plan floor". Display only: nothing is written.

The "Reserve and outages" view also has a "Recovery and reserve" card with the recovery mode, the reserve level and the level source of the decision explanation, and one line that tells the state of the emergency reserve: off (no reserve is held back), on but not raised (armed, level Normal or Winter), or raised (the level shown is the higher reserve floor and the source names the reserve). Known codes (for example `elevated_risk`, `storm`, `fresh`, `last_good`) are shown as localised words on this card, the reserve floor card and the decision card; an unknown value is shown unchanged and a missing one as `-`.

## Net return, savings and payback

The financial view shows, next to the net return cards, a card with the net return after wear and the savings versus no battery and versus self-consumption. Each of the three figures shows its window and day count (`period` and `sealed_days` for the net return, `window` and `days` for the two savings figures), and a "no value" text when the state is unknown or unavailable or one of those attributes is missing. The rows use short labels ("Net after wear", "Savings vs no battery (gross)", "Savings vs self-consumption"), the amount as euros (`€ 17.04`) and the window as dates with a day count (`2026-12-15 to 2026-12-31, 17 days`); the Dutch card shows `€ 17,04` and `15-12-2026 t/m 31-12-2026, 17 dagen`. The "Payback" card lists the payback in years in total and per device that has an investment amount. Only the battery has a measured return, so a payback that cannot be computed (for example `no_realised_benefit` or `no_investment_configured`) shows the reason, never a bare unknown. The five known reason codes (`no_investment_configured`, `no_realised_benefit`, `battery_investment_not_configured`, `no_realised_source`, `insufficient_history`) show a card text in the dashboard language (Dutch on the Dutch card), chosen from the `unavailable_reason` code; any other code falls back to the `unavailable_reason_text` attribute of the sensor, then to the raw code. Per component present (solar panels, battery, boiler) an "Investment" card shows the investment, a labelled "Realised" block (net saving, paid back, annual return) and a labelled "Forecast" block (remaining payback time, annual return). Each value is read from the payback sensor's attributes; while the sensor reports none, the card shows its reason, never an amount of its own. The code in `annual_return_reason` or `forecast_reason` (else `unavailable_reason`) is shown as a text in the dashboard language when it is one of the five known codes; an unknown code shows the sensor's `unavailable_reason_text` instead of the raw code. The attributes and their English texts are unchanged. The "Net return this year" card is a markdown card like the day and month cards: its full title, the cash result, the stored value and the total as euros (`-€ 1.57`), read from the attributes of the year net return sensor, with one line naming that source. It replaces the native statistic tile that cut off its name and showed `EUR`; an automation or dashboard that referred to that card type needs the new markdown card.

The financial view also shows one line under the six figures that names the days without a finance row, for example "No day figures for 16-12 and 20-12". It reads `missing_days` and `missing_days_total` (no row) and `unfigured_days` and `unfigured_days_total` (a row without a net cost figure) of the net return after wear sensor, merges both lists into one sorted list without duplicates, adds "and N others" when more days are affected than listed (counted from both totals), and the card is hidden (a conditional card: `missing_days_total` or `unfigured_days_total` above 0) when both totals are 0.

The self-consumption savings figure is shown only when it is reconciled: the sensor attribute `reconciliation_status` must be `ok`, so the amount appears with its window and day count. On `mismatch` or `unavailable` the card shows no amount, only an en dash and a short line: "No day figures for 20-12" when the reason (`reconciliation_reason`, the same check as `savings_reconciliation` in the diagnostics) says day rows are missing for those dates, otherwise "Not reconciled with the day rows". The sensor's English reason text is never shown on the card.

The financial view also has a finance card with every figure for seven periods (today, yesterday, this month, last month, this year, last year, since start), in two sections that never share a total, each with one small two-column table (figure and value) per period under a bold period line, so the card fits a phone without sideways scrolling: "Realised" (metered cash: bill saving, feed-in revenue, wear cost, net return, plus the battery loss as an information row) and "Theoretical" (solar benefit, battery benefit, EMS extra; each compared with a reference scenario). The last month, last year and since start periods show the value of one regime, with the regime in the period line (for example "Last month (netting 2026)" or "post-netting"; from `<period>_regime`), never inside a cell, so 2026 stays visible after 1 January; "since start" shows the latest regime and regimes are never summed (the legend under the table says so). A value whose figure covers fewer days than its period shows the day set after the amount, for example "€ 0.39 (1 of 15 days)" (from `<period>_<figure>_days_used` and `<period>_days_total`); a value with full coverage shows nothing extra. The "Since start" period line names the real first data day, for example "Since start (15-12-2026)" (from `lifetime_first_day`), not the install date. The today block is not final, because the day is not sealed yet; a today amount carries the short marker "(provisional)". A missing value shows as "–" in the cell; under each table a short legend explains every reason that occurs in that table (for example "Today: not sealed yet, no value guessed"). Euro amounts show two decimals with the language's separators (Dutch `€ 14,80`, English `€ 14.80`). A second card, "Month and year comparison", puts this month next to last month and this year next to last year with the difference (a signed euro amount, written with the minus sign U+2212), in four short columns (figure, this period, previous period and difference) so the card fits a phone without sideways scrolling. Both cards only read the finance figures; they never change the plan. Definitions and the reconciliation are in the economics page, section "The six separated figures".

The generated financial view also shows a battery return and wear card in plain language: "Recovered" (percent of the investment), "Throughput today" (kWh) and "Cycles today" (cycles), with the decimal separator of the dashboard language. A value that is unknown or unavailable shows an en dash and a short reason taken from `unavailable_reason` (for example no investment amount set), never a raw entity name; a real 0 shows as 0.000. The card is omitted without a battery.

The generated financial view shows net return today and this month as two markdown cards (cash result, stored value, total), with the euro sign first and the marker "(provisional)" because both periods are still open. A value of exactly 0 while `incomplete_minutes` is above 0 shows an en dash and "no measured figures yet"; a missing attribute shows an en dash. Net return this year is a third markdown card of the same kind, omitted when the sensor is absent. The cash result and the total read the same `today_`, `month_` and `year_net_return_eur` attributes of the net return after wear sensor as the "Six figures separated" tables, so the same figure is the same number in both places (in January This month equals This year). The stored value (`soc_revaluation_eur` of the period sensor) is a theoretical value, not cash, so it keeps its own labelled line; the total is the cash result plus that stored value. Manual example:

```yaml
type: horizontal-stack
cards:
  - type: statistic
    entity: sensor.<device>_net_return_today
    stat_type: state
    name: Net return today
  - type: statistic
    entity: sensor.<device>_net_return_this_month
    stat_type: state
    name: Net return this month
```

The integration also has the sensors `sensor.<device>_net_return_this_week` (from Monday) and `sensor.<device>_net_return_this_year` (from 1 January). They use the same cash definition as the month sensor and can be added with the same `statistic` card (the year sensor is already on the generated dashboard). See `docs/ems-ng/FINANCIAL_DEFINITIONS.md` for the benefit per day, week, month and year.

The "Expected today and tomorrow" view also has an "Expected EV charging" card. While no car is connected or the charging pattern is not reliable yet, the sensors stay unknown on purpose and the card prints the reason (`unavailable_reason_text`, with `unavailable_reason` as fallback) instead of a bare unknown.

The "Six figures separated" card shows one small table per period with real column headers (figure, amount and, except for today, days). An amount is always on one line (a non-breaking space follows the euro sign, for example `€ 0,28`) and is right-aligned. When a figure covers fewer days than its period, the note (for example `17 of 131 days`) sits in the days column, never in the amount cell. Home Assistant's markdown card strips width styling, so the ratio of the label and amount columns is not fixed by the card; the right alignment and short labels keep it steady. Under the table, a figure that left out days gets one plain line naming its input and the first and last affected day (dd-mm), for example "Solar data not available from 23-08 to 14-12"; it reads the flat attributes `<scope>_<figure>_missing_first` and `<scope>_<figure>_missing_last` (ISO days, `null` when no day is left out) and never shows a field name. Every left-out day carries one closed gap code (`field_not_recorded`, `measurement_gap` or `source_missing`), and a missing `net_result_eur` is rebuilt read-only from cash saving, wear and stored value when all three are stored.

The "Month and year comparison" card has four columns: figure, this period, previous period and difference. The difference is a signed euro amount when both periods have a value and a dash otherwise; the legend under the table names the reason of whichever side is missing.

## Entities that are not part of the integration

This integration does not create `sensor.alpha_ems_battery_savings_today`, `sensor.alpha_ems_trade_result`, `input_number.alpha_ems_trade_result` or `automation.alpha_ems_daily_battery_accounting`. Use the net return today sensor and the `last_campaign_trade_result_eur` attribute instead. If these entities exist on your system, they most likely come from your own Home Assistant package (this is not confirmed). Such entities are stale by design and you can remove them from your dashboard by hand. The integration never writes to them.

## Solve time and plan cost

```yaml
type: history-graph
title: Planner
hours_to_show: 48
entities:
  - entity: sensor.<device>_solve_time
  - entity: sensor.<device>_plan_net_cost
```

## Optional: net return per day (ApexCharts)

This section needs the community card `custom:apexcharts-card`, installed separately (for
example through HACS). Its options change over time; check its own documentation if the
card does not render. Skip it if you want standard cards only.

```yaml optional
type: custom:apexcharts-card
header:
  show: true
  title: Net return per day
graph_span: 14d
span:
  end: day
series:
  - entity: sensor.<device>_net_return_today
    type: column
    group_by:
      func: max
      duration: 1d
```

## Optional: 48 h battery outlook (ApexCharts)

The plan series lists every planned quarter. This card counts a quarter as discharge when
its action is `discharge`, or when it is `self_consume` and `battery_kw` is negative (the
battery covers the house load). It needs the community card `custom:apexcharts-card`,
installed separately. The kWh in the tooltip is an estimate: kW times a quarter of an hour.

```yaml optional
type: custom:apexcharts-card
header:
  show: true
  title: Battery outlook, 48 h
graph_span: 48h
span:
  start: hour
apex_config:
  tooltip:
    y:
      formatter: |
        EVAL:function(v) { return v.toFixed(2) + ' kW, ~' + (v * 0.25).toFixed(2) + ' kWh'; }
series:
  - entity: sensor.<device>_lp_plan_series
    name: Own consumption from battery
    type: column
    data_generator: |
      return entity.attributes.quarters
        .filter((q) => q.action === 'discharge' || (q.action === 'self_consume' && q.battery_kw < 0))
        .map((q) => [new Date(q.start).getTime(), -q.battery_kw]);
```

## Complete dashboard file

Alpha EMS creates and updates its own dashboard automatically (option `auto_dashboard`, on
by default, see [configuration](configuration.md)). The dashboard only shows the equipment
you have set up, and it is not overwritten if you edit it yourself.

[`docs/dashboards/alpha-ems.yaml`](../dashboards/alpha-ems.yaml) is a **manual export** of
that dashboard for an installation with all equipment (PV, battery, EV, heating/cooling,
boiler, outage management). The recommended route is the automatic dashboard
(`auto_dashboard`): it resolves entities through the entity registry, so it is not affected
by the device name or by translated entity ids. Use the manual export only if you switch
`auto_dashboard` off. Paste it into a dashboard in raw configuration mode.

The export uses the prefix `sensor.alpha_ems_` of a default install (device name "Alpha EMS"),
but the real prefix follows the device name: a device named "Alpha EMS Manager" gives `sensor.alpha_ems_manager_*`. Older sensors
can also have translated object ids (for example in Dutch). If cards show "entity not found",
find your real ids under Settings > Devices & services > Alpha EMS > entities, or in
Developer tools > States filtered on the device name. For a renamed device, generate a matching
file instead of editing the YAML:
`python scripts/export_dashboard.py --prefix alpha_ems_manager_ --output my-dashboard.yaml`
(`--prefix` requires `--output`, the committed file is not touched, and `--check` cannot be
combined with either option). Add `--json <path>` for the same dashboard as JSON. Remove the cards for equipment you do not have.

The file is generated: do not edit it by hand. Run `python scripts/export_dashboard.py` to
rewrite it after the generator changes; a test checks that the committed file equals the
generator output and that every entity id in it exists in the integration.

### Requirements

- The file uses core Lovelace cards only (entities, statistic, history-graph, gauge), so it
  works without any custom card.
- The dashboard has not been tested in a running Home Assistant by hand; the managed
  dashboard is the supported route.

## How the managed dashboard is created and updated

- **Creation.** When `auto_dashboard` is on and no Alpha EMS dashboard exists, the
  integration builds one from your entity registry, so it only shows the equipment you
  have set up, and stores it.
- **Update.** After a change in your equipment or in the integration, the integration
  regenerates the dashboard and replaces the stored one.
- **Protection from overwrite (hash ownership).** Every time the integration writes the
  dashboard it stores a hash of that configuration. Before it replaces the dashboard it
  hashes the live configuration. Only when both hashes are equal is the dashboard still
  the integration's own and is it updated. If you edited it, the hashes differ and the
  integration leaves your version alone. A dashboard that has content but no stored hash
  is never replaced.

## Regenerating the YAML export

[`docs/dashboards/alpha-ems.yaml`](../dashboards/alpha-ems.yaml) is generated and must
never be edited by hand. Change the generator, then run `python scripts/export_dashboard.py`
to rewrite the file (`--check` only reports whether it is up to date). A test fails when the
committed file differs from the generator output.

## Apply the dashboard after install and restart

Every release carries the dashboard as two assets: `alpha-ems.yaml` and `alpha-ems.json`
(the same dashboard as JSON). They hold only views, cards and entity ids, no states and no
personal data. Right after you install a release and restart Home Assistant, apply the
dashboard: paste the YAML in the dashboard raw configuration editor, or let your own script
load the JSON. The restart-cycle run (`python -m scripts.restart_cycle.run`) writes the same
JSON next to its result file and its `dashboard_export` check fails when the YAML is out of
date. `python scripts/export_dashboard.py --json <path>` writes the JSON by hand.

## Release check

Before a release, check the managed dashboard against a real Home Assistant:

- `python -m scripts.dashboard_e2e.run` boots a Home Assistant, opens the dashboard in a
  browser and reports every card that shows an error. It exits 0 only for a clean
  dashboard.
- `python scripts/dashboard_registry_check.py --export <export.json> --dashboard <dashboard>`
  compares the dashboard with a registry and state export. It reports every dashboard
  entity that is missing or unavailable, and it never writes.
- `python scripts/verify_dashboard_entities.py <states.json> --prefix <prefix>` is the
  post-install and post-restart check: every dashboard entity must exist and must not be
  `unknown` or `unavailable` unless it carries a listed `unavailable_reason`. Use
  `--prefix` when the entity ids do not start with `alpha_ems_`. The restart-cycle harness
  (`python -m scripts.restart_cycle.run`) runs the same check after each restart and
  records only the class counts in its result JSON, never an entity id or a state.

The export for the second tool comes from a real installation and is private: keep it
outside the repository and never commit it.

The dashboard figures (the six figures cards) read each day through the correction overlay: a corrected day shows its recalculated value, a withdrawn value never counts. The raw records are not changed; the overlaid days are listed in `finance_days.correction_overlay` of the diagnostics.
