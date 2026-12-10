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

Beta.58 accepts a config entry at version 2, minor version 2 unchanged (see
`tests/test_beta58_rollback_migration.py`), but restoring `core.config_entries`
from the backup returns the entry to its pre-upgrade state anyway.

Beta.58 ignores the program-only `.ems` and `.ledger` files, so they may stay or be deleted.
