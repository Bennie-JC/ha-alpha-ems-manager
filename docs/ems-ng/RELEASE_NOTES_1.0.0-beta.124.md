# Release notes 1.0.0-beta.124

Programme line beta.124 on top of 1.0.0-beta.123. The notes cover the terminal-value options and diagnostics, the quarter-boundary charge row after a campaign ends, the fault-cause counting, the campaign-boundary diagnostics, the `grid_margin_single_count` shadow variant, the `missed_night_charge` diagnostics field and the options that are off by default. The full list with PR numbers is in [`CHANGELOG.md`](../../CHANGELOG.md).

1.0.0-beta.124 is published as a pre-release (`prerelease` true, not Latest).

No new inverter register is written and no cutoff or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options that are off by default

All options below sit in the advanced options and are never switched on by a migration. None of them is switched on at install of this release.

- `terminal_outlook_net_load`: the later-price outlook of the terminal value uses the PV-uncovered (net) load (#5570 plumbing, #5601 behaviour). No effect while off.
- `terminal_daytype_shadow`: diagnostics record a day-type (weekend) shadow correction of the terminal slope (#5570 plumbing, #5604). Shadow only, the plan is unchanged.
- `open_row_after_campaign_boundary`: opens a schedule row for the planned grid charge when a campaign ended on the quarter boundary (#5579 plumbing, #5585 behaviour). Criteria and limits are in `docs/en/configuration.md`.
- `grid_margin_single_count`: counts the grid-charge margin once (#5597). Off by default; the shadow variant of the same name in `planner_variant_shadow` (option `planner_variant_shadow`, off by default) shows its effect without changing the plan.

## Terminal value

- Two new options, `terminal_outlook_net_load` and `terminal_daytype_shadow` (#5599). The net-load input is read behind its option (#5601).
- `plan_terminal_detail` shows the outlook price and the clamp (#5603), and the weekend shadow correction of the terminal slope is recorded in diagnostics (#5604). Diagnostics only.

## Quarter-boundary charge row after a campaign ends

- A regression test pins the quarter-boundary row replay (#5580). The existing option `open_row_for_published_grid_charge` is pinned; the new behaviour is described by the option `open_row_after_campaign_boundary` above (#5585).
- Diagnostics count, per local day, the published grid-charge rows at a campaign boundary, started and not started, in the `campaign_boundary_quarters` block (#5595).
- Fault-cause counting: stored execution gap codes are counted in the `unclassified` recurring fault when the regret split is unavailable (#5578).

## Shadow variant and missed night charge

- `planner_variant_shadow` gains the variant `grid_margin_single_count` with night-charge figures (#5597), and `planner_variant_daily` keeps per-night figures (#5602). A regression test on the night fixture pins the behaviour (#5598).
- Diagnostics field `missed_night_charge` says what charging more in the cheap night quarters would have saved. Read-only, no option, the plan is not changed (#5596, #5600).
- A regression test pins that `write_budget_constraint` removes a `hold_last_slot_reserved` hold from the published night plan (#5594).

## Release acceptance and logging

- Release acceptance accepts the agreed unknown-sensor reasons `too_few_samples` and EV `not_connected` (#5582, #5584).
- Price-source 5xx logging (energy-charts) is dampened per outage episode: one WARNING at the start, DEBUG while failing, one INFO on recovery (#5583).
- Options label "Plan the boiler (shadow)" is renamed to "Plan the boiler" (nl: "Boiler plannen"): with "Permit: boiler" on it steers the boiler. Regression tests pin that an update and saving one options step keep the boiler options.
- Internal: merge-sync of main into the programme line (#5593).

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no price or tariff code is changed; all new options are off by default; the targeted tests are in the CI run)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed; the 10 % inverter cutoff is never written or lowered by the EMS, the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (sensor values: no sensor is added or changed; the agreed unknown reasons `too_few_samples` and `not_connected` are accepted)
- Gate 10: evidence full CI run of the release PR to main (regression), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## Install steps

- Install through HACS and restart Home Assistant.
- No option has to be switched on; all options above stay off.
- Do not update during the night charge window (02:15-05:00 UTC).
- Installation figures are reported separately and are not part of these notes.
