# beta.59 loader fixture

Vendored copy of the beta.59 learning-store loader, used by
`tests/test_storage_migration_beta59.py` (check 8, rollback) to prove that
beta.59 still reads a `.storage` directory after the passive migration ran.

- Source: `custom_components/alpha_ems_manager/` at the release commit of
  1.0.0-beta.59, "release: 1.0.0-beta.59 (EMS Next Generation) (#491)"
- Release commit sha: `3eab7b5fbb403093e0aab456aac3097660b241ae`
  (`manifest.json` reads `1.0.0-beta.59` there; `storage.py` has not changed
  on `agent/ems-beta60` since)
- Date vendored: 2026-12-12
- Both modules are verbatim copies (`git show <sha>:<path>`); nothing is adapted.
  `storage.py` imports only from `.const` (plus the standard library and
  Home Assistant), so the copy is limited to those two modules and an empty
  `__init__.py`.

| File | sha256 |
| --- | --- |
| `__init__.py` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `const.py` | `f2b2432d9c41899d584fab22786c389c621656731f5aee20bada20fc0d5749e7` |
| `storage.py` | `5638566eb4a74431f3c224274d37cff4c3ca1b155a163ef7f5464d2448565a94` |

The copy stays at the recorded sha by design: if beta.59 is patched, this
fixture is not updated. If a future copy would need more of the integration, do
not widen it; record that here and in the PR instead. The test loads the package
as `beta59_loader_pkg` and it never shadows `custom_components.alpha_ems_manager`.
`ruff.toml` excludes this directory because the files are verbatim.
