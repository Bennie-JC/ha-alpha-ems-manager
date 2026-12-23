# Release notes 1.0.0-beta.96

This release covers the financial hold fixes, the EV shadow, the boiler shadow, the Frank Energie 2027 tariff values and two replay tests. It includes everything from 1.0.0-beta.95.

**EV and boiler stay in shadow mode.** Nothing is sent to the charger, the car or the boiler, and the legionella protection is unchanged. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched. Register 0x0850 is written only through the managed backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof; practice proof follows after installation. The gates are listed
as evidence, not as pass. The route is: the full CI run of the release PR to
main, then Nightly on main after the merge, then Restart cycle on main, one
after the other. `release.yml` is dispatched with `prerelease=false` only when
they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the financial hold fixes, the winter-cycle replay, the year-boundary replay and the Frank 2027 feed-in rule), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: financial raises go through the managed writer only; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 only through the backup reserve writer; tests/test_backup_reserve_writer.py, tests/test_financial_reserve_handover.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics: the EV shadow fields, the shadow joint result, the boiler role evidence block and the falling-SoC-during-hold flag; tests/test_diagnostics.py, tests/test_diagnostics_ems.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards, including the EV and boiler shadow tests added on this line), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Financial hold fixes.** The hold survives a night charge and the 12 h raise limit until the valuable discharge (#3587). The effective battery state is reported while the LP does not steer (#3557), `quarter_history` records steering and held quarters (#3559, #3560), #3558 is fixed, and diagnostics flag a falling SoC during a hold that was not written (#3527). The 22-12 hold sequence is replayed through the real handover call site (#3526).
- **EV shadow.** Shadow gate, connected-state sensor, energy from power, unified permit key, stale-SoC tolerance, shadow charge plan, session store with live plug-in, unplug and window records, charge-need estimator, minimum charge current, a shadow joint problem beside the executed LP, an options page, a dashboard card, diagnostics and a decision-destination sensor (#3512-#3520, #3529-#3536, #3537, #3542-#3547). The `ev_shadow_joint_enabled` option is off by default.
- **Boiler shadow.** Role evidence in diagnostics, realised boiler energy and cost in the finance day rows, measured daily demand, a single sensor source of truth with migration, water temperature per quarter, sensor options page, learned power level, and self-learning of heat-up rate and standing loss (#3579-#3586). Legionella runs are kept out of the learned value.
- **Tariffs.** Frank Energie dynamic 2027 feed-in is max(market + 0.01815 EUR/kWh, 50 % of the bare supply tariff) (#3569-#3571), the year-boundary replay uses the real catalogue (#3554), a plan over midnight is priced per quarter (#3555), and unconfirmed components are never used as reliable (#3553). Also #3548, #3549 and #3552.
- **Tests.** EV is never a flex role (#3515) and the winter charge cycle replay (#3599).

## Install steps

- Install through HACS and do a full Home Assistant restart (not only a reload of the integration). There is no required options step; the new EV and boiler options only configure the shadow.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.96 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). Nothing in this release is proven in practice on the installation yet; practice proof follows after installation.
