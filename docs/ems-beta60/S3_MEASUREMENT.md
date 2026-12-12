# S3 measurement: forecast-error archive sizes

Measurement only (issue #593, review correction 8). No store is added and no
production file changes. The numbers come from the invented beta.59 seed
(`tests/fixtures/beta59/seed.py`, 60 forecast days ending 2026-12-10) and are
produced by `tests/test_forecast_error_sizes.py`. Seeded sizes only approximate
real ones; treat them as an order of magnitude, not as a forecast of a real
installation.

Sizes are bytes of compact JSON (`separators=(",", ":")`, sorted keys).

## Shapes measured

- `sum`: `DayOutcome` summary, stored in the forecast index per day
  (`DayIndexRow.summary`). In the seed it is `{"mae": ..., "days": 1}`.
- `o`: the outcome of a day inside its month partition (finalisation instant,
  zone, interval count, actual values per quarter, status string, flags).
- Candidate S3 row: `[target quarter, lead bucket, family, forecast, actual]`,
  one per (quarter, lead bucket, family).

## Results (seed, 96-quarter day)

| Shape | Per day | Per month (30 days) |
| --- | --- | --- |
| `sum` | 23 B | 687 B |
| `o` | 759 B | 22 741 B |
| candidate rows (1152 rows) | 23 941 B | 714 762 B |

A 100-quarter day (autumn DST change) measures `o` 785 B and 1200 rows
(24 817 B); a 92-quarter day is smaller. Across the 60 seeded days the average
is `sum` 22.9 B, `o` 758.3 B and candidate rows 23 844.6 B per day.

## Candidate row count bound

At most 96 quarters x 3 lead buckets x 4 families = **1152 rows per day**
(1200 on a 100-quarter day, 1104 on a 92-quarter day). The test asserts this
bound for every seeded day.

## Caveats

- The seed holds two issuances of one family and a minimal `sum`. The candidate
  rows reuse its values across all 3 lead buckets and 4 families, so row count
  and value width are representative but the values are not.
- The report's 40-60 KB/day estimate is not confirmed by the seed: `sum` and `o`
  together are under 1 KB/day, and the worst-case candidate rows are about
  24 KB/day. A real `sum` with richer statistics would be larger; this must be
  measured on real data outside the repository before S3 is designed.
