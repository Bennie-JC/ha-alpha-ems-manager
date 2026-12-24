# Destination explanation fields

Field names of `sensor.alpha_ems_destination_explanation` (key
`ng_destination_explanation`). They are stable: a rename is a breaking change for
the coordinator's watch.

The sensor is additive. It is created only with the option
`ev_shadow_joint_enabled`, reads only `ems_shadow.shadow_joint` (the
`ShadowJointResult`) and `explain_destination`, and sends no notification and no
repair issue. With the option off it does not exist. With the option on it stays
available: the state is unknown (never 0) and the attributes
`unavailable_reason` and `unavailable_reason_text` say why, when `shadow_joint` is
`None` (`shadow_joint_pending`), skipped (`recognition_not_ok`, `no_ev_spec`),
failed (`shadow_joint_failed`), or `ok` without an explanation
(`destination_explanation_missing`). With an explanation neither reason attribute
is present.

The state is the chosen destination: `battery`, `boiler`, `ev` or `export`.
It is unknown when no destination has an available value.

## Attributes

| Field | Unit | Meaning |
| --- | --- | --- |
| `reason_en` | text | Why that destination was chosen, in English. |
| `reason_nl` | text | The same reason in Dutch. |
| `runner_up` | text | The second best destination, or `None` when only one has a value. |
| `battery_eur_per_kwh` | EUR/kWh | Avoided import price x round-trip efficiency minus wear cost. `None` while an input is missing. |
| `boiler_eur_per_kwh` | EUR/kWh | Avoided heat cost per kWh of heat: `boiler_flat_cost_eur / boiler_kwh` of the most recent finance day row with `boiler_kwh > 0` (the unsteered cost, i.e. that day's mean import price; a plan-time reference, not a saving claim, and it can differ from a real alternative heat source). `None` (never 0) with boiler planning off, no finance store or no qualifying row. |
| `ev_eur_per_kwh` | EUR/kWh | Shortfall price, or the avoided import price. `None` while an input is missing. |
| `export_eur_per_kwh` | EUR/kWh | The export price. `None` while it is unknown. |
| `shadow_net_cost_eur` | EUR | Net cost of the shadow joint plan. |
| `shadow_ev_kwh` | kWh | EV energy of the shadow joint plan. |
| `shadow_boiler_kwh` | kWh | Boiler energy of the shadow joint plan. |
| `shadow_battery_charge_kwh` | kWh | Battery charge (AC) of the shadow joint plan. |
| `shadow_battery_discharge_kwh` | kWh | Battery discharge (AC) of the shadow joint plan. |
| `shadow_export_kwh` | kWh | Export of the shadow joint plan. |

A value is `None` when its inputs are missing, never 0.
