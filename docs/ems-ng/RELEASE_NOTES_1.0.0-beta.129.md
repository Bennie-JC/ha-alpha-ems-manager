# Release notes 1.0.0-beta.129

Programme line beta.129 on top of beta.128. The notes cover more reliable repair of battery register gaps from the inverter energy counters, clearer reserve write counters and richer counter diagnostics.

1.0.0-beta.129 is published as a full release (not a pre-release), the same as the release gate card says. HACS offers it as the latest version.

No new inverter register is written and no cutoff or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched.

## Battery register repair

- Counter samples store a quarter-boundary anchor and a last sample at shutdown, so a restart quarter can be filled (#5726).
- The counter backfill also retries `counter_unavailable` quarters inside the backfill window, not only `counter_pending` (#5727).

## Reserve write counters

- `lifetime_writes_total` and `writes_total` are explained and reconciled (#5728).

## Diagnostics

- Diagnostics show the counter-fill sub-reason (missing, gap, reset) and the sample-buffer size (#5729).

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
