# Reserve decision log

Diagnostics key: `reserve_decision_log` (top level of the diagnostics download).

One list that lets every backup reserve decision be reconstructed afterwards:
each reserve write, each financial decision with its estimated benefit, each
refusal with its reason, each charge that did not start. Oldest entry first.

## Sources

- **Writes** are not copied. At publish time they are taken from the writer's
  `write_log_today` (today only, at most the last 12 writes) and shown with kind
  `write_<kind>` (`write_emergency`, `write_financial`, `write_financial_end`,
  `write_financial_reassert`). `write_log_today` itself only gained the additive
  field `source`.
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
- `charge_not_started`: a planned charge did not start; `reason` is the
  not-started reason, once per quarter and reason.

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
