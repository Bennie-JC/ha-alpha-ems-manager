# Reserve decision log

Diagnostics key: `reserve_decision_log` (top level of the diagnostics download).

One list that lets every backup reserve decision be reconstructed afterwards:
each reserve write, each financial decision with its estimated benefit, each
refusal with its reason, each charge that did not start. Oldest entry first.

## Sources

- **Writes** are not copied. At publish time they are taken from the writer's
  `write_history` (the last 7 days, at most 200 writes; it survives the daily
  roll and a restart, and the writer diagnostics show it as `write_history`) and
  shown with kind
  `write_<kind>` (`write_emergency`, `write_financial`, `write_financial_end`,
  `write_financial_reassert`). Each history entry has `day`, `at`, `kind`, `level`,
  `benefit_eur`, `source`, `reason` and `slot_index` (the counter of that kind
  after the write). `write_log_today` (today only, last 12) is unchanged.
- **Decisions** are kept in a list of their own, capped at
  `RESERVE_DECISION_LOG_MAX` (100) entries, newest kept. It is stored with the
  diagnostics counters, so it survives a Home Assistant restart, and it is
  separate from `dispatch_gap_records`, whose ring of 16 records is overwritten
  quickly.

## Entry shape

Every entry has the same keys:

| key | meaning |
| --- | --- |
| `at` | ISO time of the write or decision |
| `kind` | see below |
| `value` | reserve level in percent (writes, decisions, refusals) or SoC in percent (`charge_not_started`); null when unknown |
| `source` | what produced it, see below |
| `benefit_eur` | estimated benefit in EUR of the plan step behind a `financial_decision` or `release_withheld`; null otherwise or when unknown |
| `benefit_basis` | only on a `financial_decision` with a benefit: `gate`, the figure the write gate used; the entry's `at` is the time of that benefit |
| `benefit_at` | only on write rows (`write_<kind>`) whose round had a benefit: ISO time of the round that computed `benefit_eur`; absent (null) when that round had no benefit |
| `reason` | why: decision reason, refusal reason, or the not-started reason |
| `quarter_start` | ISO start of the quarter for `charge_not_started`; null otherwise |

## Kinds

- `write_emergency`, `write_financial`, `write_financial_end`,
  `write_financial_reassert`: a reserve write that was made.
- `financial_decision`: the financial plan raised the reserve target (logged when
  the target changes), with `benefit_eur`.
- `release_withheld`: the release of a raise was withheld because the estimated
  benefit of the charge is below the minimum; `reason` is `below_min_benefit`.
- `refusal`: the writer held a write back; `reason` is the writer's reason
  (for example `min_interval`).
- `charge_not_started`: a planned grid charge did not start; `reason` is the
  not-started reason, once per quarter and reason. Reasons:
  - `no_soc_headroom`: the battery was already at or above the level the plan
    charges to.
  - `no_ownership`: the charge was booked without a run that belongs to this
    integration.
  - `no_schedule_row`: the plan has a charge for this quarter, but the execution
    schedule has no row for it.
  - `nothing_to_command`: the safety check found no command to send for the
    planned charge quarter.

  The matching `dispatch_gap_records` entry (kind `charge_not_started`) also has
  an `explanation` field: one plain-language sentence per reason
  (`CHARGE_NOT_STARTED_EXPLANATION`). The `explanation` is on that gap record
  only; the decision log entry keeps the fixed key set above.

## Sources

`emergency`, `financial_plan`, `financial_end`, `financial_reassert`, `restore`
(a raise handed back from storage after a restart) for writes; `financial_plan`
for decisions and withheld releases, `writer` for refusals, `charge_start` for
not-started charges.

## Example (synthetic)

```json
[
  {"at": "2030-01-02T09:00:00+00:00", "kind": "write_emergency", "value": 30,
   "source": "emergency", "benefit_eur": null, "reason": "written",
   "quarter_start": null},
  {"at": "2030-01-02T10:00:00+00:00", "kind": "financial_decision", "value": 80.0,
   "source": "financial_plan", "benefit_eur": 0.42, "reason": "raise",
   "quarter_start": null},
  {"at": "2030-01-02T10:05:00+00:00", "kind": "refusal", "value": 81,
   "source": "writer", "benefit_eur": null, "reason": "min_interval",
   "quarter_start": null}
]
```
