# Plan publications diagnostics fields

Field names of the top-level `plan_publications` block in the diagnostics
download. They are stable: a rename is a breaking change for external replay
tools. New fields are only ever added.

The block is a bounded, in-memory, record-only log of the plan the coordinator
published. It is empty after a restart until the next publication. It holds no
entity ids and no installation specs. Its serialised size never exceeds
`MAX_SERIALISED_CHARS` (60000); over budget, the quarter detail of the oldest
publications is dropped first and `truncated` is set on their targets; if that is not enough, the per-row `clamp_reason` and `battery_kwh_unclamped` are dropped; only then the oldest `window_plans` entries go.

| Field | Type | Meaning |
| --- | --- | --- |
| `plan_publications.schema` | int | Schema version of the block. |
| `plan_publications.limit` | int | Maximum number of kept publications. |
| `plan_publications.rows_limit` | int | Maximum number of plan rows (and quarters per target). |
| `plan_publications.plan_rows` | list | Plan rows of the newest publication. |
| `plan_publications.order` | string | Order of `publications`: `oldest_first`. |
| `plan_publications.plan_rows_publication_index` | int or null | Index in `publications` of the entry the `plan_rows` belong to (the newest); null when empty. |
| `plan_publications.plan_rows_digest` | string or null | Digest of that publication; null when empty. |
| `plan_publications.window_plans` | list | Plan in force at the start of each UTC 4-hour window (first publication seen in it, never overwritten), oldest first; a window without an entry is absent. |
| `plan_publications.window_plans_limit` | int | Maximum number of kept window plans (12). |
| `plan_publications.persisted` | bool | Always `false`: the log is lost on a restart. |
| `plan_publications.window_plans[].window_start` | string | Window start (ISO, UTC). |
| `plan_publications.window_plans[].at` | string | Time of the publication kept (ISO). |
| `plan_publications.window_plans[].digest` | string | Digest of that publication. |
| `plan_publications.window_plans[].basis` | string | Energy basis of `quarters_kwh`: `ac` (battery AC side; the measured value is DC). |
| `plan_publications.window_plans[].quarters_kwh` | list | Planned battery kWh of the next 16 quarters (positive = charging); null where unknown. |
| `plan_publications.window_plans[].sum_kwh` | number | Sum of `quarters_kwh`. |
| `plan_publications.plan_rows[].start` | string | Row start time (ISO). |
| `plan_publications.plan_rows[].action` | string | Planned action of the row. |
| `plan_publications.plan_rows[].battery_kw` | number | Planned battery power. |
| `plan_publications.plan_rows[].import_price` | number | Import price of the row. |
| `plan_publications.plan_rows[].export_price` | number | Export price of the row. |
| `plan_publications.plan_rows[].clamp_reason` | string or null | What rewrote this row after the LP solve: `max_soc`, `dwell_shift`, `floor_hold`, `reserve_hold`, `financial_cap`, `self_consume_overlay` or `grid_charge_below_headroom`; null for an unmodified row. Evidence only: not part of the digest. |
| `plan_publications.plan_rows[].battery_kwh_unclamped` | number or null | Battery energy (kWh, AC, positive = charging) of the LP step before the rewrite; null when `clamp_reason` is null. Not part of the digest. |
| `plan_publications.totals` | object or null | Charge and discharge kWh of the newest publication, per source, and their difference; null when nothing is published. Not part of the digest. |
| `plan_publications.totals.targets` | object | Charge and discharge kWh of the newest publication targets. |
| `plan_publications.totals.targets.charge_kwh` | number | Sum of the positive `battery_kwh` of the target quarters. |
| `plan_publications.totals.targets.discharge_kwh` | number | Sum of the negative `battery_kwh` of the target quarters (as a positive number). |
| `plan_publications.totals.plan_rows` | object | Charge and discharge kWh of the plan rows. |
| `plan_publications.totals.plan_rows.charge_kwh` | number | Sum of the positive `battery_kw` x 0.25 h of the plan rows. |
| `plan_publications.totals.plan_rows.discharge_kwh` | number | Sum of the negative `battery_kw` x 0.25 h of the plan rows (as a positive number). |
| `plan_publications.totals.difference_kwh` | object | Targets minus plan rows, for charge and discharge. |
| `plan_publications.totals.difference_kwh.charge` | number | Targets charge kWh minus plan rows charge kWh. |
| `plan_publications.totals.difference_kwh.discharge` | number | Targets discharge kWh minus plan rows discharge kWh. |
| `plan_publications.publications[].totals` | object | Charge and discharge kWh of the targets of that publication. |
| `plan_publications.publications[].totals.charge_kwh` | number | Charge kWh of the targets of that publication. |
| `plan_publications.publications[].totals.discharge_kwh` | number | Discharge kWh of the targets of that publication. |
| `plan_publications.publications` | list | Newest distinct publications, oldest first. |
| `plan_publications.publications[].at` | string | Time of the publication (ISO). |
| `plan_publications.publications[].digest` | string | Short hash of the publication content. |
| `plan_publications.publications[].targets` | list | Published execution targets. |
| `plan_publications.publications[].targets[].campaign_id` | string | Campaign id. |
| `plan_publications.publications[].targets[].intent` | string | Intent of the target. |
| `plan_publications.publications[].targets[].window_start` | string | Start of the target window. |
| `plan_publications.publications[].targets[].battery_target_kwh` | number | Battery target. |
| `plan_publications.publications[].targets[].grid_target_kwh` | number | Grid target. |
| `plan_publications.publications[].targets[].truncated` | bool | Only present (true) when quarter detail was dropped for size. |
| `plan_publications.publications[].targets[].quarters` | list | Quarter schedule of the target. |
| `plan_publications.publications[].targets[].quarters[].start` | string | Quarter start (ISO). |
| `plan_publications.publications[].targets[].quarters[].battery_kwh` | number | Battery energy of the quarter. |
| `plan_publications.publications[].targets[].quarters[].grid_authorised_kwh` | number | Authorised grid energy. |
| `plan_publications.publications[].targets[].quarters[].grid_export_target_kwh` | number | Grid export target. |
| `plan_publications.publications[].targets[].quarters[].executable` | bool | Whether the quarter is executable. |
| `plan_publications.publications[].targets[].quarters[].not_executable` | string | Reason when not executable. |

When the log is absent or fails, the block is
`{"available": false, "reason": "<code>"}` instead.
