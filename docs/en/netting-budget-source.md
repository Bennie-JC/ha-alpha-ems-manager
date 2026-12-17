# Netting budget source for the last days of 2026

Developer and research note (English only). No behaviour changes with this page.
All numbers below are synthetic; they are not taken from any installation.

## Question

Under net metering (salderingsregeling) a quarter's export is valued at the
import price while the remaining yearly budget (`import - export`, floored at 0)
lasts. In the final days of 2026 this budget decides the value of exporting.
Where does a reliable budget come from when the ledger started late in the year?

## Candidate sources (AC-1)

Code path: `ems_runner.py` reads the meter statistics with
`year_stats.async_read_year_points` and passes them to
`ems/tariffs/year_totals.py:resolve_year_totals`, which feeds
`ems/tariffs/marginal_export.py:marginal_export_prices`.

| # | Source | Available now | Failure modes |
|---|---|---|---|
| 1 | Recorder long-term statistics (`sum`) of the configured grid import and export energy entities | Yes. It is already the first choice in `resolve_year_totals`; the result is `source="statistics"`, `partial_year=False`. | Needs a statistics row at or before the local 1 January start for both meters. Missing when the entity has no `state_class` total/total_increasing, was created or renamed after 1 January, the recorder is not loaded, rows were purged, or the query fails. Then both lists are empty and the resolver falls back (source 3). Hourly resolution adds at most one hour of error at the year start. A reset-heavy meter is handled by summing positive deltas only. |
| 2 | Meter lifetime readings (the raw state of the import and export energy entities) | Readable, but not usable alone. | Lifetime counters give `import_total - export_total` since installation, not since 1 January. Without a reading at the year start, the year value is unknown. Subtracting an unknown start gives a wrong budget of either sign. |
| 3 | Integration ledger counters (`NettingYtd` in `ems_ledger_store.py`) | Yes, always (fallback today). | Counts only baseline-source slots since the ledger started. `partial_year=True` when it started mid-year or the document had no counters. `marginal_export_prices` then sets the headroom to 0, so every netting quarter exports at its feed-in price, because the ledger balance cannot be matched against the months the ledger does not cover. A ledger from another year resolves to zero and partial. |
| 4 | Year-start baseline stored by the integration (a snapshot of both meter readings at the first refresh after 1 January) | No. Does not exist. Would only help from 2027 onward; for 2026 it cannot be created retroactively. | Not relevant to the scheme: from 1 January 2027 there is no netting. |
| 5 | A user-entered year-to-date budget (option) | No. | Manual, goes stale, easy to mistype. |

Finding: for 2026 the meter statistics path already exists, so the ledger is
only used when statistics do not cover the year start. The weak spot is
that fallback, not the primary path.

## Does import minus export derive from the meter?

Yes, when the statistics reach back to 1 January: `year_import - year_export`
from `sum` deltas is exactly the netting balance. When the statistics start
late, the start is unknown and the balance cannot be derived from readings alone.
The only exact fallback is a statistics row near the start, so neither the
ledger nor lifetime readings can replace it.

## Public rules for 2026 (AC-3)

- Net metering ends on 1 January 2027; 2026 is the last year it applies.
  Source: Rijksoverheid, "Salderingsregeling stopt in 2027":
  https://www.rijksoverheid.nl/themas/klimaat-milieu-en-natuur/energie-thuis/salderingsregeling
  (the same link is cited by `RuleSet.netting_end_value` in
  `ems/tariffs/rules.py`, status CONFIRMED).
- The netting balance is settled per calendar year per connection; the
  supplier, not the integration, produces the official figures. Check the
  supplier's year statement and the Rijksoverheid page above; the official
  settlement of the final days is not modelled here.

Still to model for the final days (not done by this issue): the exact
settlement of the remaining balance by the supplier after year end, and whether
quarters on 31 December are all inside the netting year (the code treats
`netting_ends = 1 January 2027` as the boundary).

## Quantification with synthetic numbers (AC-2)

Assume import price 0.30 EUR/kWh, feed-in 0.05 EUR/kWh and 20 kWh of export
planned in the last days. The ledger started in November and counted
10 kWh import and 40 kWh export.

| Case | True year balance (statistics) | Planner budget (ledger, partial) | Planner value of 20 kWh | True value | Error |
|---|---|---|---|---|---|
| A: under-estimate | import 3500, export 2000 -> budget 1500 | 10 | 10 x 0.30 + 10 x 0.05 = 3.50 | 20 x 0.30 = 6.00 | -2.50 EUR |
| B: over-estimate | import 3000, export 3200 -> budget 0 | 10 | 3.50 | 20 x 0.05 = 1.00 | +2.50 EUR |

The sign depends on the household, so the ledger fallback is neither safe nor
conservative; it is only bounded by `year_import` of the partial ledger.

## Recommendation (AC-2)

- Primary: recorder statistics of the configured import and export energy
  meters (source 1). Already implemented; keep it first.
- Fallback: the ledger counters (source 3), but flagged. When the result is
  `partial_year`, surface it (diagnostics) and prefer the conservative value
  (budget 0 means export at the feed-in price) over `max(0, year_import)`,
  because a wrong "room left" costs real money in case B
  while a wrong "no room" only costs the lost upside in case A. Implemented: with
  `partial_year` the headroom is 0.
- Last resort for the final days: an optional user-entered year-to-date
  balance (`netting_ytd_balance_kwh`, import minus export, 0 or more), used only
  when statistics are missing. Fixed priority: statistics for both meters; a
  complete (`partial_year` False) ledger of the current year; the manual value
  (source `manual`, import = balance, export 0, `partial_year` False), only in
  local year 2026 and when the ledger is partial or of another year; the
  partial ledger (budget 0).

## Follow-up acceptance criteria

- AC-F1: `resolve_year_totals` with statistics covering 1 January returns
  `source="statistics"`, `partial_year=False` and balance `import - export`
  (test in `tests/` next to the existing year-totals tests).
- AC-F2: with statistics missing for one meter, the result is the ledger and
  `partial_year=True`; with a partial ledger `marginal_export_prices`
  values export at the feed-in price (budget 0), decided per the
  recommendation above. Test both case A and case B of the table.
- AC-F3: a diagnostics entry names the budget source (`statistics` or
  `ledger`) and whether it is partial; docs/en and docs/nl entity tables are
  updated in the same PR.
- AC-F4: a statistics row exactly at, one hour before and one hour after the
  local 1 January start (DST-safe, Europe/Amsterdam) gives the documented
  tolerance of at most one hour of energy.
- AC-F5: quarters from 1 January 2027 keep their own feed-in price and carry no
  headroom (existing behaviour; regression test across the year boundary).
- AC-F6 (done): the manual year-to-date option, with validation and a test
  that it is ignored whenever statistics resolve.
