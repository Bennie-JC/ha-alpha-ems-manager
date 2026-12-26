# Health diagnostics fields

Field names of the `health` block in the diagnostics (`data.health`). They are
stable: a rename is a breaking change for external monitoring. New fields are
only ever added.

| Field | Type | Meaning |
| --- | --- | --- |
| `data.health.status` | string | Worst severity of all checks: `ok`, `warning` or `problem`. |
| `data.health.ok` | int | Number of check results with severity `ok`. |
| `data.health.warning` | int | Number of check results with severity `warning`. |
| `data.health.problem` | int | Number of check results with severity `problem`. |
| `data.health.failing` | list | One item per distinct non-ok check result, sorted by group, check, severity, reason and params. Empty when everything is ok. A check that returns two non-ok results yields two items. |
| `data.health.failing[].group` | string | Check group, for example `system`. |
| `data.health.failing[].check` | string | Check id, for example `solver`. |
| `data.health.failing[].severity` | string | `warning` or `problem`. |
| `data.health.failing[].reason` | string | Machine-readable message key of the result, for example `health.solve_fallback`. |
| `data.health.failing[].params` | map | Placeholders of the reason, plain JSON scalars (string, number, boolean). May be empty. |

`data.health` is `null` before the first health run.

## Example

The solver fell back because the plan was infeasible:

```json
{
  "status": "warning",
  "ok": 11,
  "warning": 1,
  "problem": 0,
  "failing": [
    {
      "group": "system",
      "check": "solver",
      "severity": "warning",
      "reason": "health.solve_fallback",
      "params": {"reason": "infeasible"}
    }
  ]
}
```
