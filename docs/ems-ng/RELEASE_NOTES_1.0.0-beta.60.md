# 1.0.0-beta.60: LP only, own price engine

This pre-release makes the LP the only optimizer and lets the integration fetch its own
day-ahead prices. Anything that writes to a device is still off by default.

## What is on and what is off

- **On by design:** the LP is the only optimizer (steering `ems_lp`; the legacy DP
  planner is removed and the inverter's own mode is the fallback), and the own price
  engine leads the price path (`own_price_source_enabled`).
- **Off by default:** control execution; EV, boiler and airco planning and control;
  weather-driven load; the 96 h horizon; grid charging and battery export; export
  price floor empty; feed-in fee 0.

## Highlights

- **Own price engine:** Nord Pool, then Energy-Charts, with an optional ENTSO-E token.
  Frank Quarter Prices is optional and stays a fallback.
- **Migration:** the config entry migrates from minor 2.3 to 2.4. A setup that used
  Frank Quarter Prices is mapped onto the own engine; options are only added.
- **Planning:** price staleness is judged by coverage; the reserve-floor projection
  explains when the floor is not reached; new sensor `minimum_soc_forecast`.
- **Accounting:** net-return flows are priced in their own quarter.
- **Contract comparison:** annual cost simulation per contract and a per-contract LP
  re-run on a rolling horizon.
- **Storage:** quarter-measurement and price stores are passive groundwork; no
  migration of existing data is wired.

Previous release: [1.0.0-beta.59](RELEASE_NOTES_1.0.0-beta.59.md).
