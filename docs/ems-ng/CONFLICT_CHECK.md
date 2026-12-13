# Offline conflict check

`scripts/ems_conflict_check.py` reports every other automation or script that
writes the battery, inverter or charger entities the EMS writes. It works on an
exported snapshot, never calls Home Assistant, opens no network connection and
writes nothing but its report on stdout.

```
python scripts/ems_conflict_check.py --snapshot /path/outside/repo/snapshot.json [--show-entities]
```

The path can also come from `EMS_CONFLICT_SNAPSHOT`. The snapshot is private
data: the script refuses a path inside any git work tree (exit 2).

## Snapshot shape

JSON, version 1; the schema is `tests/fixtures/conflict_snapshot/snapshot_schema.json`.
`ems_write_targets` lists the entity ids the EMS writes; `automations` lists
each automation or script with the entity ids it writes (`targets`). Other
shapes fail with a clear message (exit 2).

## Output

Aggregates only: sha256 of the input, counts of automations, targets,
conflicting entities and entities with more than one foreign writer. Entity and
rule ids are printed only with `--show-entities`. Exit code 0 means no
conflict, 1 means conflicts found.
