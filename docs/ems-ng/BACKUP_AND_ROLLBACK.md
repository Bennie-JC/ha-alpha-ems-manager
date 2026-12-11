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
