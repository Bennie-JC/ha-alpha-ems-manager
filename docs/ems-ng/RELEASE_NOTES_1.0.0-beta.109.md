# Release notes 1.0.0-beta.109

This release marks estimated prices explicitly, stops boiler LP intents in a modelled-price quarter, removes stale health repair issues after a cold restart, and extends the flex shadow with a pooled-ratio base-load factor, per-quarter error metrics, a promotion criterion status and an indicative euro effect.

1.0.0-beta.109 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; the flex shadow records and the euro effect are indicative diagnostics only and do not alter the LP or any cost), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: `prices_estimated` and the first estimated quarter, the flex shadow fields and `flex_bias_shadow.promotion`, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR, including the boiler write tests, the health repair tests and the flex shadow tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Estimated prices (#4231):** diagnostics and the sensor attributes show `prices_estimated` and the first estimated quarter; `price_source` is correct when there are no prices.
- **Boiler (#4232):** no LP boiler intents are issued in a modelled-price quarter; the TTL fallback restores the base.
- **No-prices skip (#4233):** the `last_failure` reason is visible in diagnostics and nothing is written (test coverage).
- **Health repair issues (#4236):** stale `health_*` registry entries left after a cold restart are removed on the first sync.
- **Flex shadow (#4237, #4238, #4239, #4240):** a pooled-ratio factor for the base-load part, per-quarter WAPE, bias and under-forecast per closed day, the promotion status in `flex_bias_shadow.promotion`, and an indicative euro effect. Shadow and diagnostics only.

## Install steps

- Install through HACS and restart Home Assistant. No automation change is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.109 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). Nothing here is proven in practice on an installation yet.
