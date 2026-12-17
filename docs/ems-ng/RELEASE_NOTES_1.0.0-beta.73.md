# Release notes 1.0.0-beta.73

## Outage: automatic phase-voltage source

Zero-config detection of the inverter's phase voltages as the outage source, with the confirmation time of `outage_confirm_seconds` (default 30 s). Synthetic tests:

- tests/ems/outage/test_autodetect.py
