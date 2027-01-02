# Release notes 1.0.0-beta.130

Emergency line beta.130 on top of beta.129. The notes cover one emergency fix for Easee EV charging, a fix for the since-start figures and two dashboard changes.

1.0.0-beta.130 is published as a full release (not a pre-release), the same as the release gate card says. HACS offers it as the latest version.

No new inverter register is written and no cutoff or threshold is changed. The 10 % inverter cutoff is untouched.

## EV charging

- Emergency EV fix (#5735): an Easee charger without any limit read-back entity no longer blocks live writes. The new option `ev_write_without_readback` (default off) lets a live write through when the service call succeeded, without verifying it. Leave it off if your charger has a read-back entity.

## Financial figures

- The since-start six figures sum the 2026 and 2027 regimes instead of showing one regime only (#5740).

## Dashboard

- The month and year comparison table no longer overflows: the text bar is gone and each amount stays on one line (#5741).
- The dashboard end-to-end screenshots of the financial view are taken at 390 and 1440 px (#5742).

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no price or tariff code is changed)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed; the 10 % inverter cutoff is never written or lowered by the EMS)
- Gate 9: evidence full CI run of the release PR to main (sensor values: no sensor value is changed)
- Gate 10: evidence full CI run of the release PR to main (regression), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## Install steps

- Install through HACS and restart Home Assistant.
- Do not update during the night charge window (02:15-05:00 UTC).
- Installation figures are reported separately and are not part of these notes.
