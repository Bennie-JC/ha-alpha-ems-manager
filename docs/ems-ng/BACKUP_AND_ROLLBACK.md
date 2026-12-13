# Backup and rollback to beta.58

Generic guide. `<entry_id>` is the id of your config entry; no installation
data belongs in this document.

## What beta.58 stores

All files live in the Home Assistant `.storage/` directory:

- the learning store: `alpha_ems_manager.<entry_id>.learning`
- the forecast-history index: `alpha_ems_manager.<entry_id>.forecast_index`
- the forecast-history months: `alpha_ems_manager.<entry_id>.forecast.<month>`
- the config entry, inside `core.config_entries`

The program build also writes program-only files for the same entry; see the
last section.

## Before installing the program build

1. Stop Home Assistant (or at least reload nothing while copying).
2. Copy the learning file, the forecast index file, every forecast month file
   and `core.config_entries` to a safe place outside `.storage/`. A full Home
   Assistant backup works as well.
3. Start Home Assistant and install the program build.

## Restoring

1. Stop Home Assistant.
2. Copy the backed-up files back into `.storage/`, replacing the current ones.
3. Start Home Assistant.

## Rolling back to beta.58

1. Remove the program build and install beta.58 through HACS.
2. Stop Home Assistant.
3. Restore the learning file, the forecast files (index and all months) and
   `core.config_entries` from the pre-upgrade backup. Use the backup copy of
   the learning store, not the file the program build has been writing: its
   contents after a program run are not verified as compatible with beta.58.
4. Start Home Assistant.

## Learned data

The learning store and the forecast history hold what the integration has
learned about your installation. After a program run they may contain data that
beta.58 has not verified, so a rollback restores the copies you made before the
upgrade. Anything learned while the program build ran is lost; the integration
learns it again.

## Config entry version

The program build writes the config entry as version 2, minor version 2
(2.2); beta.58 wrote 2.1. Beta.58 accepts a 2.2 entry unchanged (see
`tests/test_beta58_rollback_migration.py`): it keeps data and options as they
are and does not downgrade the version. Restoring `core.config_entries` from
the backup returns the entry to 2.1 anyway, which is the cleaner route.

## Program-only files

Beta.58 ignores the program-only `.ems` and `.ledger` files of the entry (`alpha_ems_manager.<entry_id>` plus that suffix), so they may stay or be deleted; if you go forward to the program build again, keeping them preserves its history.

## beta.61

Storage behaviour is unchanged in beta.61: the same files, the same backups and the same
rollback steps as described for beta.60 below. beta.61 only changes sensors: it adds the
expectation sensors and stops creating `learning_confidence` and `forecast_error_7_days`.

## Storage migration and rollback to beta.59 (beta.60)

Generic guide; `<entry_id>` is the id of your config entry.

### What beta.60 does today

Beta.60 still reads and writes the beta.59 storage layout until a migration is
verified. Setup starts the storage activation in a background task (setup does
not wait for it) unless the marker is `rolled_back`, refused, complete or
verified:

- the step engine and the verification (`storage_migration.py`) are run by that
  task through `async_activate_storage`; an interrupted run resumes at the next
  step and a `failed` marker is verified again;
- `async_rollback_storage` sets the marker state to `rolled_back` and removes the
  `verified` step. Every old and new file and every backup stays. The marker is
  saved, so the rollback survives a restart and the old files stay the source;
- the dual-write helper (`storage_dual_write.py`) is not called by anything and
  sits behind the internal constant `STORAGE_LAYOUT_COMPAT`, which is `False`;
- readers use the new stores only for a verified marker that is neither failed
  nor rolled back.

A half-done or rolled-back storage migration is never active in beta.60. Rolling back from
beta.60 to beta.59 is therefore safe: the old files are the ones beta.60 has been
writing, and beta.59 reads them as they are. The normal backup and restore steps
above still apply.

### Rollback limit in later releases

Once a later release switches readers to the new layout:

- **Flag on (`STORAGE_LAYOUT_COMPAT = True`).** Each finalized day and the
  runtime fields are written to the new stores first and then also to the old
  `.learning` file, so a rollback to beta.59 reads current data. This is the
  dual-write helper described above; it is not enabled in beta.60.
- **Flag off.** The old stores are no longer written after the switch. A
  rollback to beta.59 is only safe if it happens before that point; afterwards
  beta.59 would read stale data, so restore the pre-upgrade backup instead and
  accept that data learned since is lost.

The flag is internal: it is not an option, has no config flow field and no
translation. It is dropped in the cleanup release.

The atomic sealed cursor across old and new stores is planned in #584 and is
not described here.

### Names used by the migration

Both names are defined in `custom_components/alpha_ems_manager/storage_migration.py`
(not in `const.py`); the flag is in `const.py`.

| What | Name | Defined in |
| --- | --- | --- |
| Backup suffix | `.beta59.bak` (`BACKUP_SUFFIX`) | `storage_migration.py` |
| Marker document key | `alpha_ems_manager.<entry_id>.migration` (`MIGRATION_STORAGE_KEY`) | `storage_migration.py` |
| Compat flag | `STORAGE_LAYOUT_COMPAT` (`Final = False`) | `const.py` |

Before any old file is loaded, the raw bytes of `.learning`, `.ems`,
`.ev_write`, `.ledger`, `.forecast_index` and `.forecast.*` are copied to
`<file>.beta59.bak`. A backup that exists is never replaced. The sha256 of the
original bytes is stored in the marker document. The migration only reads the
old files (from the backups) and never saves them. These files appear only when
the migration is run, which beta.60 does not do.

### Removal of the new keys

`remove_migration_files` in `storage_migration.py` deletes the marker, the
`.beta59.bak` files of the entry and the new stores (`.runtime`, the net-return
store and `.learned`). It is **not implemented in the removal path yet**:
`async_remove_entry` does not call it, so removing an entry does not remove
these keys. Until it is wired, delete such files by hand if they exist.

See [STORAGE.md](../ems-beta60/STORAGE.md) for the stores, keys, migration steps and the reader switch.
