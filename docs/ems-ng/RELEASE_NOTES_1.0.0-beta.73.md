# Release notes 1.0.0-beta.73

## Outage: automatic phase-voltage source

Zero-config detection of the inverter's phase voltages as the outage source, with the confirmation time of `outage_confirm_seconds` (default 30 s). Synthetic tests:

- tests/ems/outage/test_autodetect.py

## Outage: always-present grid outage binary sensor

`binary_sensor.alpha_ems_grid_outage` now exists on every install. Without a source its state is unknown, with the attributes `source`, `detection_state`, `since` and `reason`. The inverter work mode `ups` is no longer a default BAD work mode (unconfirmed). Synthetic tests:

- tests/ems/outage/test_grid_outage_view.py
