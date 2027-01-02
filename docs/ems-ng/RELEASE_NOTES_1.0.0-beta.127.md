# Release notes 1.0.0-beta.127

Programme line beta.127 on top of beta.126. The notes cover the fix that lets the boiler and airco writers reach their gates on real planner inputs, the boiler control status and card, a guard test and an extra diagnostics figure.

1.0.0-beta.127 is published as a full release (not a pre-release), the same as the release gate card says. HACS offers it as the latest version.

No new inverter register is written and no cutoff or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched.

## Writers

- The boiler writer resolves the planned boiler from `inputs.problem.loads`. Before, it never ran on real planner inputs, so the boiler was never controlled (#5683).
- The airco writer resolves the airco load and room ids from `problem.loads`, with the same root cause (#5684).

## Diagnostics and card

- Boiler diagnostics report the control status from the writer outcome, not from the plan (#5685).
- The boiler card shows 'not executed' (`not_executed`) when the writer never ran (#5687).
- `load_double_count_check` records the plan/actual quarter overlap and the threshold per rejected day (#5681).

## Tests

- Guard test: the boiler writer must reach its gates on real PlannerInputs (#5686).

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
