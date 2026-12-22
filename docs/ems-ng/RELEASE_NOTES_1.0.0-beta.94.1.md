# Release notes 1.0.0-beta.94.1

This hotfix fixes a restart gate that could stay shut for many hours (issue #3456). It includes everything from 1.0.0-beta.94.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The fix is tested with synthetic tests only; practice proof
follows after installation. The gates are listed as evidence, not as pass. The
route is: the full CI run of the release PR to main, then Nightly on main after
the merge, then Restart cycle on main, one after the other. `release.yml` is
dispatched with `prerelease=false` only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no pricing, tariff or settlement code changes in this hotfix; the purchase rule still refuses far rows and they are never executed), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve writer change; the 10 % inverter cutoff and the other registers are untouched), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics: the new restart gate field purchase_class_block), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards, including the restart gate tests changed on this line), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Restart gate.** After a restart the gate could stay shut for many hours when the plan's only charge rows were refused by the purchase rule far ahead in the horizon, for example a night charge at the end of the horizon before the next day's prices are published. The gate now blocks on a refused charge row only when it starts within the next two hours (`RESTART_GATE_PURCHASE_WINDOW_QUARTERS = 8`). Refused far rows stay refused and are never executed.
- **Diagnostics.** The restart gate diagnostics gain `purchase_class_block`: null, or `{start, kwh, class}` of the blocking row.

## Install steps

- Install through HACS and do a full Home Assistant restart (not only a reload of the integration). There is no new options step, no schema change and no dashboard rebuild.

## What changed

- Fix: restart gate blocks on a purchase-refused charge row only within the next 8 quarters. (#3456)
- Diagnostics: `purchase_class_block` in the restart gate diagnostics. (#3456)

## Proof

All proof is synthetic (unit tests). Nothing in this hotfix is proven in practice on the installation yet; practice proof follows after installation.
