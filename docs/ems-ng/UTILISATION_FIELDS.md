# Utilisation fields

Utilisation measures how much of the perfect-foresight optimum the installation
realised. It is derived from stored finance figures only; nothing new is
stored or recomputed.

```
utilisation = (reference - actual) / (reference - perfect_foresight)
```

- reference: `plain_self_consumption_cost_eur`
- actual: `actual_net_cost_eur`
- perfect foresight: `hindsight_cost_eur`

A negative ratio is kept. A missing input gives `null` with reason `no_source`;
a denominator below 0.05 EUR gives `null` with reason `denominator_too_small`.
Neither is ever read as 0.

## Decision row fields (schema 2)

| Field | Meaning |
| --- | --- |
| `utilisation_ratio` | The day ratio, or `null` (reason in `reasons.utilisation_ratio`). |
| `utilisation_numerator_eur` | Reference minus actual cost. |
| `utilisation_denominator_eur` | Reference minus perfect-foresight cost. |

Rows stored with schema 1 decode with these three fields as `null`. The tariff
regime is the existing `regime` field.

## Diagnostics: `finance_days.utilisation`

`{"7d": {<regime>: cell}, "30d": {<regime>: cell}}`, windows ending yesterday
(day included, day minus N excluded; a gap shortens `days`, nothing is
extrapolated). Regimes (`netting_2026`, `post_netting_2027`) never share
a cell. The ratio is sum/sum: summed numerator over summed denominator.

| Cell field | Meaning |
| --- | --- |
| `numerator_eur`, `denominator_eur` | Sums over the days of the cell. |
| `ratio` | Sum/sum ratio, `null` when the summed denominator is below 0.05 EUR. |
| `days` | Days in the cell. |
| `days_end_inventory_unequal` | Days whose end inventory differs from the optimum beyond tolerance. |
| `end_soc_basis` | `minimum_equal`: the optimum ends at least at the actual SoC, within tolerance. |
| `reason` | `denominator_too_small` when `ratio` is `null`, else `null`. |

The netting-regime ratio is not comparable with the post-netting ratio: the
optimum has no netting credit, so the 2026 ratio is structurally lower.
