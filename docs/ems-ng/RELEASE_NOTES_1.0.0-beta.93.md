# Release notes 1.0.0-beta.93

Correction release on 1.0.0-beta.92 for one steering problem: after the day rollover the plan horizon runs into the next day, which has only modelled prices. When no charge or discharge target was active, a blocked modelled-price row anywhere in the horizon put the LP selector into own (native) mode. The planned financial hold was then not protected, and the battery could drain before the evening peak.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. Nothing in this release is proven on the installation yet. The
gates are listed as evidence, not as pass. The route is: the full CI run of the
release PR to main, then Nightly on main after the merge, then Restart cycle on
main, one after the other. `release.yml` is dispatched with `prerelease=false`
only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the planned financial hold stays protected when the horizon holds a blocked modelled-price row far ahead; the regression tests of #3406), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: the hold reserve is still written or reasserted while the LP keeps steering; the 10 % inverter cutoff and the registers are untouched), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics: no new diagnostics fields; the existing selector mode reporting is unchanged apart from the corrected mode choice), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards, including the selector tests changed in #3406), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md; no stored state changes), required green before release.yml is dispatched

## What changed for you

- A blocked modelled-price row far ahead in the plan horizon no longer switches the selector to own mode when no charge or discharge target is active. Only a blocked modelled row in the current or the next quarter does.
- Otherwise the LP keeps steering, and the hold reserve is still written or reasserted, so the planned financial hold is protected after the day rollover.

## Install steps

- Install through HACS and restart Home Assistant fully, as for any version. There is no new steps file, no options step and no dashboard rebuild.
- No migration: no storage change, no schema change, no new options and no dashboard change. The tariff catalogue `data_version` stays 20. Learning data and stored days are kept on upgrade.

## What changed

- Fix: a blocked modelled-price row far ahead must not put the LP selector into own mode. (#3406)

## Proof

All proof is synthetic (unit tests). Nothing on this line is proven in practice on the installation yet: the behaviour shows after a day rollover with a planned financial hold.
