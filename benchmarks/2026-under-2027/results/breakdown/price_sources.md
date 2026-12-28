# Price and input sources: origin, measured or simulated, cross-check

## Series

| Series | Source | Measured / simulated | Cross-check or note |
|---|---|---|---|
| NL day-ahead market price, quarter-hour, 2026 | energy-charts.info (Fraunhofer ISE, from Bundesnetzagentur / SMARD.de, CC BY 4.0), `prices/prices_nl_2026_q.csv`, 34 656 rows | measured (published market result); no quarter is filled or simulated, no nulls | Frank Energie public GraphQL `marketPrice`, see below |
| Second price source | Frank Energie public GraphQL (no login) | measured | used only for the cross-check |
| Consumer import and export price (2027 regime) | computed by `scripts/tariffs_2027.py` from the registry on the 2026 market prices | simulated regime (2027 rules applied to 2026 prices) | decomposition checked per quarter in `scripts/breakdown.py` |
| PV and house load per quarter, trace start to the first measured quarter | KNMI De Bilt hourly weather plus a fit on measured days (`scripts/model_gap.py`) | simulated (KNMI-based): 6792 of 34628 quarters | cross-validated in the gap model report; the months are listed separately in `breakdown.md` |
| PV and house load per quarter, from the first measured quarter | Home Assistant long-term statistics (hourly), split to quarters (`scripts/disaggregate.py`) | measured: 27836 of 34628 quarters (hourly values split by a solar-weight profile) | battery counters start the same day; the hourly split is an assumption |
| Boiler energy (joint strategies only) | same statistics | measured from the first boiler quarter; before that inside the base load | see the private `results/joint.md` (sha256 in `MANIFEST.md`) |
| Weather (KNMI station 260) | KNMI hourly data | measured; the file ends 2 days before the trace end, so the last days are not in the fit | `weather/FETCH.md` |

## Cross-check against a second public source

Frank Energie `marketPrice` (excl. VAT) against the committed CSV, quarter by quarter, tolerance 0.0001 EUR/kWh, on days that differ from the 14 days of `prices/FETCH.md`: the 15th of every month and the last 14 days of the dataset (DST days are in FETCH.md).

- Days answered: 25 of 25.
- Quarters compared: 2400.
- Quarters outside the tolerance: 0.
- Largest absolute difference seen: 0.0 EUR/kWh.
- Together with FETCH.md the dataset is now checked on 39 days; result: no differences.
- ENTSO-E was not queried (a token is required; the script never reads credentials). Frank is the second source that is reachable without credentials. Note that Frank's market price may derive from the same day-ahead auction, so this checks transcription and timing, not the auction itself.

Raw result: `price_crosscheck.json` (script `scripts/price_crosscheck.py`).

## The last December days

- The price dataset ends 2026-12-27 23:45 local; the benchmark trace ends at the last measured quarter of 2026-12-27 (15:45 UTC, the official trace end). 361 days of prices, 360.71 days simulated.
- 28-31 December are NOT in the dataset and nothing was extrapolated or filled: the results cover 1 January to 27 December only and are not scaled to a full year.
- Re-check at the time of this analysis: energy-charts lists 96 quarters for 28 December and none for 29-31 December. The CSV was not extended (the dataset is not changed here); rerunning `fetch_prices.py` with `--end 2026-12-28` would add that day.
- Because the trace ends on a hard SoC condition (end = start), the cut does not leave an open battery position in the official totals.
