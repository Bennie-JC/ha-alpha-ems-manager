# Frank-parity inventory for the own price source

The own price source must later match the feature set of the separate
ha-frank-quarter-prices integration, so users can drop that integration.
This is a checklist of those features with a status and a proposed owner phase.

## How to read this

- **Source**: where the feature is described. The upstream repository could not
  be read when this list was written, so every row comes from the second-hand
  research report and is marked `unverified` until re-checked against the
  upstream README or its issues.
- **M1 coverage**: `covered by M1` (milestone "Price source, quarter logic &
  storage"), `later phase`, or `dropped`.
- **Owner phase**: the proposed program phase that owns the item.
- The list holds generic feature descriptions only. No installation data.

## Fetching and refresh

| Feature | Source | Verification | M1 coverage | Owner phase |
| --- | --- | --- | --- | --- |
| GraphQL fetch with 15-minute (PT15M) resolution | Research report | unverified | covered by M1 | M1 price source |
| Request timeout of 30 s and 3 tries per fetch | Research report | unverified | covered by M1 | M1 price source |
| Full-day caching of the fetched series | Research report | unverified | covered by M1 | M1 price source |
| Refresh on quarter boundaries | Research report | unverified | covered by M1 | M1 price source |
| Tomorrow's prices requested from 12:00 market time | Research report | unverified | covered by M1 | M1 price source |
| Retry at most every 30 min after repeated errors | Research report | unverified | covered by M1 | M1 price source |

## Entities (19 in total)

| Feature | Source | Verification | M1 coverage | Owner phase |
| --- | --- | --- | --- | --- |
| Current import price sensor | Research report | unverified | later phase | Price sensors |
| Current return (feed-in) price sensor | Research report | unverified | later phase | Price sensors |
| Cheapest price today, with time | Research report | unverified | later phase | Price sensors |
| Most expensive price today, with time | Research report | unverified | later phase | Price sensors |
| Cheapest price tomorrow, with time | Research report | unverified | later phase | Price sensors |
| Most expensive price tomorrow, with time | Research report | unverified | later phase | Price sensors |
| Cheap zone start and end sensors | Research report | unverified | later phase | Price sensors |
| Expensive zone start and end sensors | Research report | unverified | later phase | Price sensors |
| Price series for today as attribute `prices` | Research report | unverified | later phase | Price sensors |
| Price series for tomorrow as attribute `prices` | Research report | unverified | later phase | Price sensors |
| Binary sensor: cheap period | Research report | unverified | later phase | Price sensors |
| Binary sensor: expensive period | Research report | unverified | later phase | Price sensors |
| Binary sensor: tomorrow available | Research report | unverified | later phase | Price sensors |
| Energy-dashboard compatible price sensors | Research report | unverified | later phase | Price sensors |
| Estimated return price | Research report | unverified | later phase | Price sensors |

## Options and extras

| Feature | Source | Verification | M1 coverage | Owner phase |
| --- | --- | --- | --- | --- |
| Optional optimal periods, 15-720 min | Research report | unverified | later phase | Price sensors |
| Option: feed-in adjustment, range -1 to 1 | Research report | unverified | later phase | Contract and options |
| Option: VAT on the return price | Research report | unverified | later phase | Contract and options |
| Option: cheap/expensive zone margins, 0-49 %, default 15 % | Research report | unverified | later phase | Contract and options |
| Recorder exclusion of the `prices` attribute | Research report | unverified | later phase | Price sensors |
| Redacted diagnostics | Research report | unverified | later phase | Diagnostics |

## Known upstream defects

| Feature | Source | Verification | M1 coverage | Owner phase |
| --- | --- | --- | --- | --- |
| Daylight-saving regression of upstream issue #8: the quarter 00:45Z-01:00Z on the autumn clock-change day must map to the right local quarter. Covered by the P-276 test (the autumn-day 00:45Z-01:00Z quarter). | Upstream issue #8 (via research report) | unverified | covered by M1 | M1 price source |

Note: at the time of writing the P-276 test is a planned item of the program
and is not on this branch yet. Link the test file here once it lands.
