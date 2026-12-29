# Boiler set-point: one-shot hardware confirmation

Alpha EMS can write the boiler set-point through `water_heater.set_temperature`.
That service has **not been confirmed on real hardware yet**. Until the owner has
run the procedure below, treat the write path as unconfirmed; this page does not
claim otherwise.

## What diagnostics shows

The `readback_capability` field of the `boiler_plan` block (read only, no write,
no service call) shows, independent of whether a write ever ran:

| Field | Meaning |
| --- | --- |
| `service_available` | `water_heater.set_temperature` is registered in Home Assistant |
| `temperature_attribute_readable` | the boiler entity exposes a numeric `temperature` attribute |
| `last_read_c` | that attribute's last value in °C |
| `last_verify_status` | status of the last write's read-back, `null` when no write was attempted yet |

A field that cannot be read is `null`. In the `boiler_shadow_exit_checks`
list, `writer_never_ran` means only that no write was attempted yet.

## Procedure (one write, about ten minutes)

1. Switch off your own boiler automation so nothing else writes the set-point.
2. Outside the expensive hours, turn `permit_boiler` on.
3. Let Alpha EMS write the base value once (within the 35–60 °C clamp). No inverter register is involved.
4. Read the boiler's `temperature` attribute. Expected: it equals the base value within 0.5 °C. Diagnostics then shows `last_verify_status` `written`; `verify_failed` means the read-back did not match.
5. Rollback: turn `permit_boiler` off and confirm the set-point is back at the base value. Switch your own automation on again.

If any reading differs from the expectation, leave `permit_boiler` off and report it; the write path stays unconfirmed.
