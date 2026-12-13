# Config entry key map (beta.62)

Source of truth: `custom_components/alpha_ems_manager/config_keymap.py`
(workstream B; workstream H reads it). The options pages of beta.62 regroup
keys on pages but rename none of them.

## Tables

- `RENAMED_KEYS`: `old_key -> new_key` moves the value; `old_key -> None` drops
  it. Currently empty.
- `UNCHANGED_KEYS`: every `CONF_*` key in `const.py` that keeps its name.
  `tests/test_config_keymap.py` fails when a `CONF_*` key is in neither table
  (or in both), so add new keys to `UNCHANGED_KEYS` in the same change.

## Migration

The 2.5 to 2.6 step (`_migrate_2_5_to_2_6`) applies the table through
`migration.apply_mapping` and records every moved or dropped key in
`options["migration_backup"]["dropped"]`. Rules:

- A value is written to the new key before the old key is removed.
- An explicit value already stored under the new key wins.
- Unknown keys are preserved; no user value is dropped without a record.
- A second run changes nothing; an entry with a newer minor version
  (downgrade) is left untouched.

Adding a rename later: put it in `RENAMED_KEYS`, remove the old name from
`UNCHANGED_KEYS`, add the new name there, and bump `CONFIG_ENTRY_MINOR_VERSION`
with a new step if existing 2.6+ entries must be converted too. The config
entry version is separate from `manifest.json`.
