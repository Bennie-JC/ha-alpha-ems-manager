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
  - entity: sensor.<device>_ev_charge_plan
  - entity: sensor.<device>_ev_expected_soc_at_departure
  - entity: sensor.<device>_ev_decision_reason
  - entity: switch.<device>_ev_charge_now
```

## Net return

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

## Complete dashboard file

[`docs/dashboards/alpha-ems.yaml`](../dashboards/alpha-ems.yaml) is a complete dashboard with
six views: **Now**, **Plan**, **Financial**, **Learning**, **Diagnostics** and **Plan (core
cards only)**. Paste it into a dashboard in raw configuration mode. It uses the default
entity ids of the integration (`sensor.alpha_ems_...`); if you renamed entities, replace the
ids. A test checks that every entity id in the file exists in the integration.

### Expectation cards

The **Learning** view shows the central expectation as it is, without template maths:
total today and tomorrow, measured so far, remaining, net import and export, cost, PV,
reliability, and the component breakdown (base, heating/cooling, boiler, EV). The
heating/cooling, boiler and EV cards are **optional**: those sensors exist only when the
equipment is set up, so remove the rows you do not have. Total today = measured so far +
remaining; the components cover the remaining plan only.

### Line convention

- **Measured** values are a thick solid line.
- **Forecast** values are a dashed line.
- **Planned** values (the battery plan) are a translucent fill.

### Requirements

- Views 1 to 5 use `custom:apexcharts-card` for charts of future data (plan, prices). Install
  it separately, for example through HACS.
- View 6 uses core cards only, so it works without any custom card.
- The apexcharts options in the file have not been verified against a specific card version,
  and the dashboard has not been tested in a running Home Assistant. If a chart does not
  render, check the card's own documentation.
