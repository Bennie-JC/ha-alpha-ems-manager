# Release notes 1.0.0-beta.115

**1.0.0-beta.114 was never published.** The line base commit is a no-release merge and the last published release before this one is 1.0.0-beta.113. The complete beta.114 content is therefore first published in beta.115; read [`RELEASE_NOTES_1.0.0-beta.114.md`](RELEASE_NOTES_1.0.0-beta.114.md) together with this file. Its default-off options, shadow diagnostics, finance and payback figures, decision card and year-boundary proofs all ship here.

On top of the beta.114 content, this release adds the line issues listed below: a few evening and night execution fixes behind options, two execution options that are now on by default, a battery flow allocation record, and display and diagnostics corrections.

1.0.0-beta.115 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options that are on by default

These options change live behaviour on a battery or execution path with the default configuration. The list is exactly the set of `DEFAULT_*` constants that are `True` in `const.py` at release time. An absent key resolves to on; an explicit stored `false` stays off.

Set in this release line:

- `execution_single_authority` (#4829, coordinator decision D-0513): the newest publication that re-affirms the carried run replaces the frozen schedule from the next quarter boundary, so a newer plan's export rows are commanded. Proven by a regression replay.
- `quarter_handover_continues` (#4800, option from #4788, decision D-0509): a quarter hand-over in the same direction no longer stops the dispatch with `quarter_expired`, so an evening discharge continues across the boundary.
- `serialize_control_writes` (#4780, option from #4798 and #4802): one control write in flight per entity, a newer write is queued (latest wins) and skipped writes are counted; this prevents overlapping AlphaESS writes.

Carried over from earlier releases (unchanged in this release):

- `execution_stop_wait_dispatch_inactive` (#4686, #4687, decision D-0497, first published here with beta.114 content): a two-phase own stop defers the dispatch cleanup until Dispatch Start reads 0.
- `execution_post_stop_peak_shadow` (#4685, decision D-0497): measurement only, no steering.
- `weather_load_enabled` (#2143): the temperature-aware load model, used only after its promotion criterion is met.
- `auto_dashboard`: installs and updates the managed dashboard.
- `inverter_guards_reserve` (beta.79): the inverter guards the reserve when the read-back is fresh and matching; the EMS hold is the fallback.

Default-off in this release: `deadman_review_after_stop_guard` (#4813), the late dispatch start fix (#4810) and the quarter history label option (#4826).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; the finance, payback and allocation changes are sensors, stored rows and records only)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer; the backup reserve write guard test from #4789 runs in CI)
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the battery flow allocation record, the executed-charge figures, the hold execution diagnostics and the start_refused record are covered by their tests and by the docs in en and nl)
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR, including the option-off comparison tests for every default-off option and the option-default tests for the three options turned on), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Execution defaults turned on (#4800, #4788, #4780, #4798, #4802, #4829):** evening discharge hand-over, serialized control writes and the single authority splice, see the list above.
- **Execution fixes behind options (#4810, #4813, #4826):** the late dispatch start at a quarter boundary, the dead-man review after the stop guard and the quarter history label for a modelled hold. All default off.
- **Hold settlement (#4783, #4785, #4793):** the settled volume is capped at what was physically dischargeable and the value is labelled as a valuation, not cash.
- **Diagnostics and records (#4789, #4812, #4819, #4831, #4832, #4801):** hold execution diagnostics, unambiguous executed-charge figures that match the inverter counters, the per-quarter battery flow allocation record with day totals, the start_refused record with refused-start steering text, row-size figure docs and a documented source of the "Already running" log lines. Record and display only.
- **Display (#4790, #4811, #4830, #4787, #4792, #4827):** next and economic action never show charge at the charge ceiling or when PV cannot cover the load, an LP export row with discharge is no longer shown as idle, the flex-route load bias is shown as not applied by design, `no_realised_source` is pinned for boiler and heat pump, `payback_total` needs two measured devices, and the base-load error trend counts mature learner quarters only.
- **Tests (#4791, #4825, #4786):** the restart-cycle install scenario seeds charge ahead, replay tests for the commanded export rows and sale, and the base merge.
- **Fix (pending merge of the cross-intent P0 fix):** Single plan authority: a carried export run with no open row and no active dispatch now yields to the newest publication whose charge row starts within the lead time, so a planned night charge is no longer refused as lp_other_intent (option off keeps beta.113 behaviour).
- **Content from beta.114:** everything in the beta.114 notes.

## Known limits

- The 27-12 case is not proven with a replay.
- Replays on reconstructed days test energy, not euros or SoC (D-0516).

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.
- The options above are changed in the integration options; installation figures are reported separately and are not part of these notes.
