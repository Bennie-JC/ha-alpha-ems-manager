# Negative-price fields of the decision row (schema 3)

Computed per closed day by `ems/insight/negative_prices.py` from the
`quarter_history` and `execution` sections. A quarter is negative-import when
`price < 0` and negative-export when `export_price_eur_kwh < 0`; a price of exactly 0
counts in neither. The report reads
`grid_net_sample_mean_kwh` (a mean of instant samples, import positive, export
negative; rows stored before it existed fall back to `grid_net_kwh`), so all kWh
figures are approximate. It does not read the P1 integral in `grid_net_kwh`; that
is a separate, later decision.

| Field | Meaning |
| --- | --- |
| `negative_import_quarters` | Quarters with an import price below 0, or `null` (reason in `reasons`). |
| `negative_export_quarters` | Quarters with an export price below 0, or `null`. |
| `negative_price_actions` | Dict of classes with `quarters`, `kwh`, `eur`, plus `unknown_estimation_quarters` and `skipped_quarters`. |

Classes in `negative_price_actions`:

| Class | Rule | kWh | EUR |
| --- | --- | --- | --- |
| `charged_from_grid` | negative import, `planned_action` `charge`, `measured_battery_kwh` above 0.05, `grid_net_kwh` above 0 | `min(measured_battery_kwh, grid_net_kwh)` | `-(kwh * price)` (a gain) |
| `held` | negative import, `planned_action` `hold`, `battery_held` true | grid import | `null`, reason `not_priced` |
| `exported_at_negative_price` | negative export, `grid_net_kwh` below 0 | `-grid_net_kwh` | `kwh * export_price` (a cost) |
| `curtailment_not_possible` | the same quarters while the LP steered (`steering` `lp`) | `null` | `null`, reason `curtail_no_executable_path` |
| `estimated_only_not_executed` | negative import, `price_estimated` true, `charge`, `execution_gap` `not_executed` | planned kWh | `-(planned_battery_kwh * price)` (forgone gain) |

A quarter with `price_estimated` `null` counts in `unknown_estimation_quarters`, never
in the estimated-only class. A quarter with a missing price or grid value is skipped
(`skipped_quarters`, reasons `negative_price_skipped_no_price` / `_no_grid`). A class
without a qualifying quarter has `kwh` and `eur` `null` with reason
`no_qualifying_quarters`, never 0. Older rows (schema 2) read `null`.

`diagnostics.decision_days.negative_prices` holds `{"7d": {regime: cell}, "30d": {...}}`
ending on the newest stored row: `days`, `days_without_data`, the two quarter counts and
`actions` (the sums per class). A sum is `null` when no row had the value.
