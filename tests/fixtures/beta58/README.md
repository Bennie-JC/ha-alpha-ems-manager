# beta.58 migration fixture

Vendored copy of `async_migrate_entry` from beta.58, used by
`tests/test_beta58_rollback_migration.py` to prove that beta.58 accepts a
config entry written by the program build (version 2, minor version 2).

- Source path: `custom_components/alpha_ems_manager/__init__.py` on `origin/main`
- Source sha: `04ac121a04db0eb00fd2eb76827054f6b74c6602` (manifest `1.0.0-beta.58`)
- Date vendored: 2026-12-10
- `migrate.py` is the function body verbatim; only the module header and the
  imports are adapted (the entry type annotation is the plain `ConfigEntry`).
- `migrate.py` imports only `CONFIG_ENTRY_VERSION`, `LEGACY_CONF_MARKER` (both
  in `const.py`, with their main values) and the module logger.

The copy stays at the recorded sha by design: if beta.58 is patched, this
fixture is not updated. If a future copy would need more of the integration,
do not widen it; record that here and in the PR instead. The package is loaded
by the test as `beta58_pkg` and never shadows `custom_components.alpha_ems_manager`.
