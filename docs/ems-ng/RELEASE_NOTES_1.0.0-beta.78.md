# Release notes 1.0.0-beta.78

Feature release on 1.0.0-beta.77.1. Every point below is proven by synthetic tests only. None of it is yet proven on a live installation.

Points: (a) a read-only register probe, (b) grid outage detection and sensors, (c) plan and reserve consistency, (d) daily_performance and diagnostics improvements.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## What changed

### Read-only register probe

- A reader reads a few inverter registers with function code 03 only (#2966). It adds no dependency and never writes.
- Two new optional settings on the advanced options step: the Modbus hub name and the unit id (#2967). Both are empty by default, which means no reads and no traffic.
- The probe reads once at start-up and then every 900 s, with a 120 s budget per round.
- The diagnostics show a `register_probe` block (#2968). It includes the UPS reserve registers, read only (#2969), and the configuration blocks with per-block changes, so you can compare a before and an after scan (#2970).

### Grid outage

- The inverter work mode (UPS mode) is a live release source for a grid outage (#2947).
- Every outage sensor has a defined state or an explicit reason, and stays available (#2953, #2982).
- The outage shadow runs when a detection source is configured, not only when the outage option is on (#2983).
- The diagnostics show the state of the phase-voltage listener under `outage.listener` (#2961).

### Plan, reserve and weather

- Plan and executed floor agree, so reserve-bound plan rows show no discharge (#2950).
- The self-consumption reference simulation applies the emergency-reserve floor (#2951).
- The KNMI weather-warning dataset name is verified and its 404 handling is pinned (#2952).
- A planned grid-sourced SoC rise is never shown as a hold row without a reason (#2954).
- The decision explanation and next-action sensors say the battery is held at the emergency reserve when it sits on the floor (#2988).

### daily_performance and diagnostics

- Shows why finance_days has no sealed rows, in plain words (#2962).
- Small data gaps are filled by a documented rule and the missing-quarter count is reported (#2963).
- The summary table shows the window actual from statistics (#2964).
- The default plan snapshot time is 16:30 local (#2965).
- The `control.device` diagnostics block has its own read time and age (#2981).
- `execution.device_readback.dispatch_time_s` reads the dispatch time register (#2984).

## Tests

- tests/test_dispatch_deadman_short.py `test_no_inverter_register_0x0850_0x0712_0x084f_is_ever_written`
- tests/test_register_probe.py

## Safety (release gate conditions)

Proof level: synthetic test only.

1. Nothing writes the inverter's UPS-reserve registers 0x0850, 0x0712 and 0x084F. The regression test `tests/test_dispatch_deadman_short.py::test_no_inverter_register_0x0850_0x0712_0x084f_is_ever_written` is present and green. The probe only reads them.
2. The owner's 10 % inverter cutoff and the reserves are unchanged and are not written by the EMS.
3. No write limits discharge during a grid outage.

## Upgrade notes

No option migration. The probe is off until you set a Modbus hub name. Stored options, the reserves and the learned data stay as they are.

## Known limitations

- All proof is synthetic until the post-install check.
- The probe reads only while Home Assistant and the named Modbus hub run.
