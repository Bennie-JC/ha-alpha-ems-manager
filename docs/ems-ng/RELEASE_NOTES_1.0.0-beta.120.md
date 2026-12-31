# Release notes 1.0.0-beta.120

## Duplicate sensors disabled by default (#5314)

Three sensors that duplicate another one are disabled in the entity registry (`disabled_by=integration`) on new and existing installations. Nothing is deleted. A one-off migration at setup disables the existing entries only when they are enabled (a user-disabled entry is untouched) and never runs twice, so a sensor you re-enable stays enabled.

| Disabled entity id (default pattern) | Key | Use instead |
| --- | --- | --- |
| `sensor.alpha_ems_measured_load_so_far` | `measured_load_so_far` | `sensor.alpha_ems_actual_load_so_far` |
| `sensor.alpha_ems_economic_value` | `economic_value` | `sensor.alpha_ems_net_return_after_wear` |
| `sensor.alpha_ems_ng_destination_explanation` (only with the EV shadow joint option) | `ng_destination_explanation` | `ev_status`, `ev_connection_status` |

Kept because the dashboard reads them: `outage_mode`, `outage_status`, `outage_state` (`dashboard/generator.py` `_OUTAGE_KEYS`) and `ev_status`, `ev_connection_status`. The diagnostics `economic_value` key (coordinator value) is unchanged. No register is written; the 10 % cutoff is untouched.
