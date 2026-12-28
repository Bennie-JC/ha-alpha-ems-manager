# NL quarter-hour day-ahead prices 2026: fetch record

Dataset: `prices_nl_2026_q.csv` (2026-01-01 00:00 local to 2026-12-27 23:45 local).

Columns: `utc_start`, `local_start` (Europe/Amsterdam, with offset),
`price_eur_per_kwh_excl_vat` (EUR/kWh, excl. VAT, energy-charts EUR/MWh / 1000),
`source`.

## Sources

- Primary: energy-charts.info, `GET https://api.energy-charts.info/price?bzn=NL&start=2026-01-01&end=2026-12-27`.
- Cross-check: Frank Energie public GraphQL (`marketPrices(date, resolution: PT15M)`, field `marketPrice`, no login).
- ENTSO-E: optional in the script design (token only from the environment); not used for this dataset.

## Attribution (CC BY 4.0)

Price data: energy-charts.info, Fraunhofer ISE; data from Bundesnetzagentur | SMARD.de,
licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).
API licence field: `CC BY 4.0 (creativecommons.org/licenses/by/4.0) from Bundesnetzagentur | SMARD.de`.

## Fetch

- Fetch time: 2026-12-27T16:44:58Z
- Command (from the repository root):
  `python benchmarks/2026-under-2027/scripts/fetch_prices.py --start 2026-01-01 --end 2026-12-27 --out benchmarks/2026-under-2027/prices/prices_nl_2026_q.csv --crosscheck-days 12`
- Log summary: 34656 rows, 361 days, no days without a full set of quarters, no null values.
- CSV sha256: 045739d4ce60da65c18af0015ea17f090cfa3c82ffa8368a760a79cedcd50144

## Frank cross-check

14 days compared quarter by quarter (1344 quarters): the 12 sampled days
2026-01-04, 2026-02-03, 2026-03-05, 2026-04-04, 2026-05-04, 2026-06-03, 2026-07-03,
2026-08-02, 2026-09-01, 2026-10-01, 2026-10-31, 2026-11-30 plus the DST days
2026-03-29 (92 quarters) and 2026-10-25 (100 quarters).
Tolerance 0.0001 EUR/kWh on the Frank `marketPrice` (excl. VAT) against the CSV value.
Result: 0 differences.

## Late December

The source had no values after 2026-12-27 23:45 local at fetch time (the days
2026-12-28 to 2026-12-31 were not published). They are not in the CSV and
nothing was estimated or filled in. The dataset therefore holds 361 days
(2026-01-01 to 2026-12-27). Re-run the command with a later `--end` once those days are
published; update the sha256 above afterwards (the test checks it).
