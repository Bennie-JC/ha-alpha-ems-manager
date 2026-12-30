# Plan publications diagnostics fields

Field names of the top-level `plan_publications` block in the diagnostics
download. They are stable: a rename is a breaking change for external replay
tools. New fields are only ever added.

The block is a bounded, in-memory, record-only log of the plan the coordinator
published. It is empty after a restart until the next publication. It holds no
entity ids and no installation specs. Its serialised size never exceeds
`MAX_SERIALISED_CHARS` (60000); over budget, the quarter detail of the oldest
publications is dropped first and `truncated` is set on their targets.

| Field | Type | Meaning |
| --- | --- | --- |
| `plan_publications.schema` | int | Schema version of the block. |
| `plan_publications.limit` | int | Maximum number of kept publications. |
| `plan_publications.rows_limit` | int | Maximum number of plan rows (and quarters per target). |
| `plan_publications.plan_rows` | list | Plan rows of the newest publication. |
| `plan_publications.order` | string | Order of `publications`: `oldest_first`. |
| `plan_publications.plan_rows_publication_index` | int or null | Index in `publications` of the entry the `plan_rows` belong to (the newest); null when empty. |
| `plan_publications.plan_rows_digest` | string or null | Digest of that publication; null when empty. |
| `plan_publications.plan_rows[].start` | string | Row start time (ISO). |
| `plan_publications.plan_rows[].action` | string | Planned action of the row. |
| `plan_publications.plan_rows[].battery_kw` | number | Planned battery power. |
| `plan_publications.plan_rows[].import_price` | number | Import price of the row. |
| `plan_publications.plan_rows[].export_price` | number | Export price of the row. |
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
