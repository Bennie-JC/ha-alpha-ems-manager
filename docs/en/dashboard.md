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

Alpha EMS creates and updates its own dashboard automatically (option `auto_dashboard`, on
by default, see [configuration](configuration.md)). The dashboard only shows the equipment
you have set up, and it is not overwritten if you edit it yourself.

[`docs/dashboards/alpha-ems.yaml`](../dashboards/alpha-ems.yaml) is a **manual export** of
that dashboard for an installation with all equipment (PV, battery, EV, heating/cooling,
boiler, outage management). Use it if you switch `auto_dashboard` off. Paste it into a
dashboard in raw configuration mode. It uses the default entity ids of the integration
(`sensor.alpha_ems_...`); if you renamed entities, replace the ids, and remove the cards
for equipment you do not have.

The file is generated: do not edit it by hand. Run `python scripts/export_dashboard.py` to
rewrite it after the generator changes; a test checks that the committed file equals the
generator output and that every entity id in it exists in the integration.

### Requirements

- The file uses core Lovelace cards only (entities, statistic, history-graph, gauge), so it
  works without any custom card.
- The dashboard has not been tested in a running Home Assistant by hand; the managed
  dashboard is the supported route.
