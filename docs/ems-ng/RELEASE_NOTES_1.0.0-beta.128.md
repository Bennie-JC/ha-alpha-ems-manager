# Release notes 1.0.0-beta.128

Programme line beta.128 on top of beta.127. The notes cover richer boiler and hold diagnostics, a hold benefit in the reserve decision log, and the repair of battery register gaps from the inverter energy counters.

1.0.0-beta.128 is published as a full release (not a pre-release), the same as the release gate card says. HACS offers it as the latest version.

No new inverter register is written and no cutoff or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched.

## Boiler and hold diagnostics

- `settlement_7d` gains a per-day plan over-estimate ratio and the dominant component (#5696).
- Boiler diagnostics explain the comfort penalty and the `zero_rows` plan state with real fields (#5697).
- One labelled `hold_value_gate_eur` with labelled sub-figures (#5698).
- The reserve decision log records the hold benefit with its write timestamp and basis (#5699).

## Battery register repair

- A pure counter-delta fill function for battery charge and discharge (#5700).
- Inverter energy counter samples are persisted for the battery register (#5701).
- Register gaps of restart quarters are filled from the counter delta at quarter close (#5702).
- Energy-weighted register coverage for charge and for discharge (#5703).
- `counter_pending` register quarters are backfilled once the lagging counter catches up (#5704).
- A per-day discharge figure in the register days list (#5705).
- Counter-fill fields in the evidence `quarter_history` row (#5706).
- Idle quarters with noise-level flow are reproduced and classified as `idle_noise` (#5707).

## Documentation

- The register repair fields are documented in the English and Dutch diagnostics docs (#5708).

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no price or tariff code is changed)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed; the 10 % inverter cutoff is never written or lowered by the EMS, the registers 0x0712 and 0x084F are untouched)
- Gate 9: evidence full CI run of the release PR to main (sensor values: no sensor value is changed)
- Gate 10: evidence full CI run of the release PR to main (regression), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## Install steps

- Install through HACS and restart Home Assistant.
- Do not update during the night charge window (02:15-05:00 UTC).
- Installation figures are reported separately and are not part of these notes.
