# Storage layout and migration (beta.60 program)

Generic description; `<entry_id>` is the id of your config entry and no
installation data belongs here. All files live in the Home Assistant
`.storage/` directory. Key names are kept in the one table below; the
"Defined in" column says where each constant lives. Prices are described in
issue #518 and not repeated here.

This document describes what has merged. The migration step engine, the
verification and the dual-write helper exist as code but are **not called by
`async_setup_entry` or `async_remove_entry`** and `STORAGE_LAYOUT_COMPAT` is
`False`, so a normal install keeps using the beta.59 layout until a later
release wires the migration in. For backup, restore and rollback steps see
[BACKUP_AND_ROLLBACK.md](../ems-ng/BACKUP_AND_ROLLBACK.md).

## Stores and keys

| Store | Key (under `alpha_ems_manager.`) | Defined in |
| --- | --- | --- |
| Old learning store (beta.59, still live) | `<entry_id>.learning` (`STORAGE_KEY_TEMPLATE`) | `const.py` |
| Old EMS store | `<entry_id>.ems` (`EMS_STORAGE_KEY`) | `const.py` |
| EV write store (backed up, never migrated) | `<entry_id>.ev_write` (`EV_WRITE_STORAGE_KEY`) | `const.py` |
| EV plan store (backed up, never migrated) | `<entry_id>.ev_plan` (`EV_PLAN_STORAGE_KEY`) | `const.py` |
| Old ledger | `<entry_id>.ledger` (`LEDGER_STORAGE_KEY`) | `const.py` |
| Price days | `<entry_id>.prices` (`PRICE_STORAGE_KEY`) | `const.py` |
| S1: quarter measurements, one partition per month | `<entry_id>.q.<YYYY-MM>` (`QUARTER_STORAGE_KEY`) read by the quarter store; the migration writes `<entry_id>.learning.<YYYY-MM>` (`S1_PARTITION_KEY`) | `const.py`; `storage_migration.py` |
| S2: daily aggregate and S5 week aggregates, sealed cursor (`daily` section) | `net_return.<entry_id>` (`NET_RETURN_STORAGE_KEY`) | `ems_flow_store.py` |
| Runtime: balance, open integration, last finalized, execution, replay cursor | `<entry_id>.runtime` (`RUNTIME_STORAGE_KEY`) | `const.py` |
| Learned carry-over | `<entry_id>.learned` (`LEARNED_CARRY_KEY`) | `storage_migration.py` |
| Migration marker | `<entry_id>.migration` (`MIGRATION_STORAGE_KEY`) | `storage_migration.py` |
| Backup copy of each old file | `<old file>.beta59.bak` (`BACKUP_SUFFIX`) | `storage_migration.py` |

Note: the S1 partition key written by the migration
(`.learning.<month>`) and the key the quarter store loads (`.q.<month>`) are
different constants in the current code. This is documented as found and is
for the step that wires the migration in to resolve.

## Migration steps and flags

Run order (`CONVERSION_STEPS`): `s1`, `s2`, `s5`, `runtime`, `learned`.

1. **Backup.** Before any load of the old files, the raw bytes of `.learning`,
   `.ems`, `.ev_write`, `.ledger`, `.forecast_index` and `.forecast.*` are
   copied to `<file>.beta59.bak`. An existing backup is never replaced.
2. **Marker.** `<entry_id>.migration` records the layout version, the source
   integration version, the start time, `fresh_install` (no source files) and
   the sha256 of every backed-up file.
3. **Conversion.** Each step writes its target documents whole and atomically,
   and only then sets its flag in the marker. A restart repeats a step that has
   no flag; converters are pure, so the same bytes are written again. The old
   files are only read (from the `.bak` copies), never saved. A corrupt source
   gives `skipped:corrupt` for the steps that need it; a source written by a
   newer version gives the state `refused:newer_than_known` before any target is
   written. The marker ends at `state == "steps_done"`.
4. **Verification.** Compares the old documents with the new stores (days,
   kWh, sealed days, `bf`) within `1e-4`, then sets `verified` or `failed`.
   After `failed` only the verification repeats, never the steps.
5. **Complete.** A separate `complete` step; after it the migration never runs
   again.

## Dual-write and rollback

`STORAGE_LAYOUT_COMPAT` is an internal constant, not an option, with no config
flow field and no translation. While it is on, each finalized day, the sealed
day and the runtime fields go to the new stores first, then the old
`.learning` is saved through its existing delayed writer, so beta.59 can read
current data after a rollback. A new-store write that is refused does not stop
the old write. While it is off every dual-write function returns before
touching any store, and the old stores are no longer written once readers have
switched: a rollback to beta.59 is then only safe if it happens before that
point; otherwise restore the pre-upgrade backup and accept that data learned
since is lost. Limits and exact steps: [BACKUP_AND_ROLLBACK.md](../ems-ng/BACKUP_AND_ROLLBACK.md).
The atomic sealed cursor across old and new stores is planned in #584.

## Reader adapter and when it switches

`storage_reader.py` gives readers one entry point for both layouts:

- `new_layout_active(coord)` is true only when the coordinator's
  `storage_marker` is `verified` (the `verified` step is present) **and** its
  state is not `failed`. No marker, an unverified marker or a failed one gives
  false, and the old store stays the source.
- `learned_days(coord, before=None)` returns the learned day records, oldest
  first: from the quarter store when the new layout is active, else
  `coord.store.learned_days(before=...)`.
- `all_days(coord)` returns every day record including the in-progress day,
  from the new stores when active, else from the old store.
- `balance_stats(coord)` reads the runtime store when active and falls back to
  the old store when the runtime store or its `balance` section is absent.

## Retention

- Quarter measurements: `DEFAULT_QUARTER_RETENTION_DAYS` = 400 days; older raw
  days are dropped from their month partition.
- Price days: `DEFAULT_PRICE_RETENTION_DAYS` = 400 days, `0` keeps everything,
  never below `PRICE_STORE_MIN_KEEP_DAYS` = 14 days.
- Ledger weeks: `LEDGER_KEEP_WEEKS` = 30.
- The S2 daily aggregate is never pruned.

## What is deliberately not stored

- The Home Assistant recorder is never read; history comes from the EMS's own
  stores only.
- `decisions` are not part of the new layout. `decision_records(coord)` returns
  the old store's decisions only while `STORAGE_LAYOUT_COMPAT` is on, else an
  empty list.
- The `dp` ledger source is dropped from the week aggregates (`LEDGER_SOURCES`
  is `lp` and `baseline`); only its replay cursor moves to the runtime store.
