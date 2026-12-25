# Release notes 1.0.0-beta.100

This release collects the work on the programme line since beta.99: the EV executor and status sensor, room (airco) control, boiler learning and settlement, grid-connection limits in the planner, price-path hardening and diagnostics. The beta.99 fix for the restored financial hold is included.

**EV, boiler and room control stay in shadow mode unless stated below.** Nothing new is sent to the charger, the car, the boiler or an airco by the shadow parts. No inverter register, cutoff, reserve level, threshold or write gate is changed in the diff since beta.99. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof; practice proof on the installation is still open. The gates are
listed as evidence, not as pass. The route is: the full CI run of the release PR
to main, then Nightly on main after the merge, then Restart cycle on main, one
after the other. `release.yml` is dispatched with `prerelease=false` only when
they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the boiler settlement, the hold valuation against direct discharge and the price path are covered by their unit tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; reserve and writer stay unchanged on stale or missing prices), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the EV status sensor, boiler ownership and settlement, grid connection and room diagnostics, with the entity count and the docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

Behaviour changes (these are real changes, not shadow):

- **Own price source is always on (#3900, #3922).** The `own_price_source_enabled` option is removed from the form, translations and docs. A stored `false` is migrated away, so an installation that had it off now runs the own price service.
- **EV read-back source (#3896).** The charger current limit can be read back from a configurable source. If no read-back is available the diagnosis says `readback unavailable` and the live gate stays blocked.
- **EV charger-level limit (#3979).** The EV writer targets the charger-level dynamic limit, not the circuit limit; a package-wide guard rejects circuit and max-current Easee services (#3980).
- **Boiler base setpoint (#3890, #3910, #3899).** The base setpoint is restored when the entry is disabled or removed, and sent as a fallback while the LP is suspended.
- **Price path (#3882).** A supplier (Frank) forecast is never used when the own store cannot price a day. Price watch no longer creates a PriceWatch on Frank entities (#3889).

New and shadow items (synthetic proof only):

- **EV:** status sensor with six states (#3952), executor with wait, start and stop per plan (#3981), 24 h plan horizon (#3976), target SoC and departure entities (#3919), car charge limit as target (#3973), stale-SoC fallback (#3917), external-session adoption (#3969), "charge now" survives a restart (#3967), Easee service check (#3901), charger limit cleared on unload (#3974), no battery discharge into the EV (#3956).
- **Rooms and airco:** room datamodel, comfort band, migration, options flow and control blocks (#3942, #3954, #3955, #3957, #3961); per-room LP inputs are shadow (#3962); the airco write gate, central and per-room switches and manual-change detection (#3968, #3971, #3977).
- **Boiler:** learned heat-up efficiency, peak power, draw profile and legionella energy (#3903, #3884, #3958, #3963); LP pricing of stored heat (#3873, #3913); legionella element and measured maximum power (#3978, #3921); false-reading rejection (#3892); ownership read-back and diagnostics (#3885, #3939, #3898); settlement planned against measured, persisted per quarter and shown in the day report (#3909, #3918, #3923).
- **Planner and insight:** LP cost per load (#3959), surplus-export missed value and shadow routing rule (#3953, #3975), per-phase grid connection limit in the planner problem, shadow first (#3915), shadow check of the connection limit (#3920).
- **Holds and load:** hold valued against direct discharge and shown consistently (#3964, #3965, #3966); no add-back of flex roles on immature buckets (#3970); restart days accepted in load alignment (#3941).
- **Diagnostics, data and tests:** forecast load evidence (#3895), weather backtest diagnosis (#3960), price backfill guard (#3904), EV power cap fix (#3902), boiler energy counted once (#3868), tariff catalogue 2027 for Zonneplan and Tibber (#3867, #3888), tests for the year boundary and for stale prices (#3883, #3843), aarch64 wheel check instead of arm-runner jobs (#3972).
- **Display fix (#3986):** `forecast_total_kwh` on the expected house load today and tomorrow sensors now equals the sensor state, and the EV-excluded baseline is the new `baseline_forecast_total_kwh` attribute. Synthetic proof only; display only, no effect on planning.

## Install steps

- Install through HACS and do a full Home Assistant restart. There is a migration: a stored `own_price_source_enabled` is dropped, and `airco_devices` are migrated to rooms. Check the options of the EV read-back source before going live.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.100 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). None of the items is proven in practice on the installation yet; practice proof is still open and follows after installation. The shadow items prove nothing about live behaviour until they are measured on the installation.
