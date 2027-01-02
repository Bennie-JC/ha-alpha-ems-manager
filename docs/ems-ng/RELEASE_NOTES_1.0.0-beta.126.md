# Release notes 1.0.0-beta.126

Programme line beta.126 on top of beta.125. The notes cover the raised daily financial write budget of the backup reserve writer, the lifetime write counter for register 0x0850, the limit-16 shadow scenario, the sensor fixes at the day rollover and for the recorder limit, and the default-off option `estimated_price_cap` with its helper, application, shadow figure, measurement and docs.

1.0.0-beta.126 is published as a full release, the same as the release gate card says. HACS offers it as the latest version.

No new inverter register is written and no cutoff or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options that are off by default

- `estimated_price_cap` (advanced options): off at install, absent equals off, never switched on by a migration. Plumbing (#5661), the pure helper `cap_estimated_prices` (#5662), its application to estimated quarter prices with night-fixture and regression tests (#5663) and the docs in English and Dutch (#5666). With it off, live behaviour is unchanged.

## Backup reserve writer

- The daily financial write budget is raised from 4 to 16 and the raise budget from 6 to 16 (D-0607), so 15 plan slots remain and one write stays reserved for the restore. The emergency path keeps 6 writes per day; the 15-minute interval and the permanent 10 % floor are unchanged (#5655).
- A lifetime write counter for register 0x0850 with a 30-day average. One WARNING is logged when the total exceeds 6000 or the 30-day average exceeds 20 writes per day; no notification. Diagnostics `backup_reserve` carries `lifetime_writes_total`, `writes_per_day_30d` and `lifetime_warning` (#5656).

## Shadow and diagnostics (steer nothing)

- `write_budget_shadow` gains `scenarios.limit_16`, the same six figures at a fixed daily budget of 16 writes (#5657).
- `insight.price_fill` carries an estimated-price cap shadow figure, always computed (#5664).
- The read-only `price_estimate_check` diagnostics block compares the estimate with the later published price and reports grid charging on estimated quarters (#5665).

## Sensors

- `battery_grid_charged_today` and `battery_pv_charged_today` report 0 kWh instead of unknown at the local day rollover until the first quarter of the new day is recorded; a stalled register stays unknown (#5659).
- `net_return_after_wear`: the bulky reason text and gap edges are live-only, so the recorded attributes stay under the 16384-byte recorder limit; every key stays on the live state and in diagnostics (#5660).

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no price or tariff code is changed by default; the new option is off by default; the targeted tests are in the CI run)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed; the 10 % inverter cutoff is never written or lowered by the EMS, the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (sensor values: the two charge-split sensors report 0 kWh at the day rollover and the recorded attributes of one sensor are trimmed; no other sensor value is changed)
- Gate 10: evidence full CI run of the release PR to main (regression), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## Install steps

- Install through HACS and restart Home Assistant.
- No option has to be switched on; `estimated_price_cap` stays off.
- Do not update during the night charge window (02:15-05:00 UTC).
- Installation figures are reported separately and are not part of these notes.
