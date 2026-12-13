# EMS beta.60 program

## Program goal

Alpha EMS Manager becomes independent of separate price integrations. The user
only selects a supplier, a contract, equipment and sensors. The EMS itself
provides prices, contract terms, financial calculations, forecasts and control.

## Scope

- Price source, quarter-hour logic and storage.
- The supplier registry of Dutch dynamic energy suppliers and the 2027 rules.
- Price sensors and the link to the LP-MPC optimizer.
- Migration from the separate quarter-price integration, and beta.59 field
  findings.
- Contract comparison.

## Branch rules

- Work lands on `agent/ems-beta60` via pull requests with the label
  `programma:ems-beta60`.
- `main` and the published 1.0.0-beta.59 are not touched until the maintainer
  approves a release.

## Data rule

This repository is public. Do not commit personal installation data, meter
values or contract details, not even derived ones.

## Documents

- [Frank-parity inventory for the own price source](PRICE_PARITY.md)
- [DP and safety_buy removal inventory](DP_REMOVAL_INVENTORY.md)
- [Release notes for v1.0.0-beta.60](RELEASE_NOTES.md)
- [Storage layout and migration](STORAGE.md)
