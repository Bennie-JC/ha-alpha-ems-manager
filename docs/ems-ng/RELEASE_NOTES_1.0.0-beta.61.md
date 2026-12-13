# Release notes: v1.0.0-beta.61

This pre-release modernises the forecast and expectation sensors. It is an initial note;
the full list follows with the release.

## Sensor modernisation

- All expectation sensors read one central expectation (LP plan and learned models).
- New: `expected_base_load`, `expected_pv`, `expected_heating_cooling`, `expected_boiler`,
  `expected_ev_need` (the last three only with the equipment set up), `actual_load_so_far`,
  `expected_remaining_load`, `expected_net_import`, `expected_net_export`,
  `expected_energy_cost` and `forecast_reliability`.
- Invariant: `expected_house_load_today` = `actual_load_so_far` + `expected_remaining_load`.
  The component sensors cover only the remaining plan of today.

## Migration

- `learning_confidence` and `forecast_error_7_days` are no longer created. Use
  `load_forecast_error_trend` and `forecast_reliability`. A repair notice names the
  replacement; registry entries and history stay.
- Update dashboards that used them. The example is `docs/dashboards/alpha-ems.yaml`.
- Storage behaviour is unchanged. See [BACKUP_AND_ROLLBACK.md](BACKUP_AND_ROLLBACK.md).
