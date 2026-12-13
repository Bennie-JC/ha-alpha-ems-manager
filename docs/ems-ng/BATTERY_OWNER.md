# Battery owner

The integration keeps one model of **who controls the battery right now**. It is
shown by `sensor.alpha_ems_battery_owner` and is what the `take_over` and `release`
services act on. This page is for users and template authors.

All entity names below other than the sensor are invented placeholders
(`switch.<name>`, `input_boolean.<name>`); use your own.

## The four owner states

| state | who controls the battery | what the integration does |
|---|---|---|
| `automatic` | the planner | plans and dispatches as usual |
| `manual` | you, through the `take_over` service | stops its running campaign and writes nothing to the battery until the takeover ends |
| `external` | another writer (for example a schedule automation) | stops its running campaign and writes nothing while the other writer is active |
| `returning` | handing back to the planner | writes nothing yet; replans on the live state of charge, then switches to `automatic` |

`sensor.alpha_ems_battery_owner` is an enum sensor whose state is always one of the
four names above. Use it as a trigger or condition in your own automations.

## Services

Both services are **admin-only**: a non-admin user is refused.

- `alpha_ems_manager.take_over` with `duration` (seconds, **60 to 86400**, required)
  moves the owner to `manual`. A value outside the bounds is rejected with an error.
- `alpha_ems_manager.release` ends a `manual` takeover early. It does nothing in any
  other state.

Both accept an optional `entry_id`. It is required when more than one entry of the
integration is loaded.

```yaml
# Invented example: pause the planner while a guest uses the battery switch.
automation:
  - alias: "Hand the battery over while the guest mode is on"
    trigger:
      - platform: state
        entity_id: input_boolean.<guest_mode>
        to: "on"
    action:
      - service: alpha_ems_manager.take_over
        data:
          duration: 7200
  - alias: "Hand the battery back when the guest mode ends"
    trigger:
      - platform: state
        entity_id: input_boolean.<guest_mode>
        to: "off"
    condition:
      - condition: state
        entity_id: sensor.alpha_ems_battery_owner
        state: "manual"
    action:
      - service: alpha_ems_manager.release
```

## Timeouts and the way back

- **Takeover expiry.** A takeover lasts `duration` seconds. The owner model is
  advanced on every quarter boundary, so an expired takeover is picked up at the
  quarter boundary after `duration` has elapsed at the latest. It then becomes
  `returning`, or `external` when another writer is active at that moment.
- **External writer gone.** After the last other writer disappears, the owner leaves
  `external` only after **2 consecutive clear readings** and **60 seconds**
  (`BATTERY_OWNER_CLEAR_READINGS`, `BATTERY_OWNER_CLEAR_SECONDS`). Any new sighting
  resets the count.
- **Returning.** In `returning` the integration refreshes its plan on the live state
  of charge and only then switches to `automatic`. When no usable plan exists it
  retries on the next tick and stays in `returning`; after
  `OWNER_RETURN_MAX_ATTEMPTS` (5) failed attempts it logs one warning and keeps
  retrying.

## Extended dispatch modes and the owner

The extended AlphaESS modes (PV-only charge, PV switch off) start only while the
owner is `automatic` and the extended dispatch gate is open (see
[the dispatch reference](ALPHAESS_DISPATCH.md)). In `manual`, `external` or
`returning`, and with `dry_run` on, no such step is written. When the owner
leaves `automatic` during a run, the run is stopped and the PV switch is
restored to on. Battery temperature and charge/discharge current limits are not
available to the integration; the inverter's own battery management applies.

## Campaign events

When the owner leaves `automatic` while a campaign runs, the campaign is stopped and
closed. The `alpha_ems_campaign` events `stopped` and `removed` then carry two extra
fields:

- `interruption`: `manual_takeover` or `external_writer`, or `null` when the campaign
  was not interrupted by an owner change.
- `owner_state`: the owner state at the time of the event, or `null` when unknown
  (for example for an event replayed after a restart).

The stop reasons are `manual_takeover` (you took over) and `external_writer` (another
writer is active). A campaign closed this way ends with the result `partial`. See
[the trading log](../TRADING_LOG.md) for how to render the events.

Related: [safety checklist](SAFETY_CHECKLIST.md), [release readiness](RELEASE_READINESS.md).
