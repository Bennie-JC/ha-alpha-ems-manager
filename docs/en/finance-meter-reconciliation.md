# Finance meter reconciliation script

`scripts/finance_meter_reconciliation.py` is a read-only, offline tool. It
compares the finance day rows with the hourly meter statistics of a Home
Assistant snapshot, per day.

```
python -m scripts.finance_meter_reconciliation --snapshot <dir> [--map <file>] [--out <file>] \
    [--price-eur-kwh <price>] [--tolerance-kwh <kWh>]
```

It needs no Home Assistant installation: only `ems/insight/meter_basis.py`
and the two modules it imports are loaded, by file path.

The snapshot directory must live outside the repository. It is a real
`ha_snapshot` folder and holds:

- `statistics.json`: an object keyed by entity id. Each value is a list of
  hourly rows with `start` (epoch milliseconds) and `change` (kWh in that
  hour). Hours are grouped into local Europe/Amsterdam days (23 or 25 hours on
  DST days).
- `diagnostics*.json`: the integration diagnostics file. The finance day rows
  are `data.finance_days.rows`, with `date` (ISO date) and the EUR fields
  `cost_without_battery_eur`, `conversion_loss_eur`, `wear_eur`,
  `stored_value_eur`.

The kWh fields (`p1_import_kwh`, `p1_export_kwh`, `battery_charge_kwh`,
`battery_discharge_kwh`, `pv_kwh`, `house_load_kwh`) are read from the entity
given by `DEFAULT_ENTITY_MAP` in the script (generic AlphaESS and P1 total
names). `--map` takes a JSON object `{"<field>": "<entity id>"}` that replaces
single defaults for another installation.

Per day the output lists those items, the daily kWh sums, and
`p1_minus_inverter_kwh` (P1 net import minus the inverter-side net import
from the energy balance, via `ems/insight/meter_basis.py`). A missing value is
printed as `None` with a reason, never as 0.

Privacy: output holds aggregates only, built from fixed keys. Entity ids, key
names and file contents of the snapshot are never echoed, and any output
string shaped like an entity id is rejected. `--out` refuses any path inside a
git tree (exit code 2, nothing written). Never commit snapshot data or output.

## Per-day closure

Every day line also carries `p1_net_import_kwh`, `inverter_net_import_kwh`,
`meter_basis_kwh` (P1 minus inverter, as above),
`inverter_balance_residual_kwh` (house load + charge - discharge - PV - P1 net
import), `row_balance_residual_kwh` (the finance row's own closure: PV + import
+ discharge - charge - export - `load_kwh`), `row_status` and `closes`.

- `row_status` is `ok`, `gaps` (a row kWh field is None; the residual is None
  with a reason) or `missing_finance_row` (no row for that day, never 0).
- `closes` is `true` only when both residuals are known and within
  `--tolerance-kwh` (default 0.05). An unknown residual does not close.
- A summary line with counts (`days`, `non_closing_days`,
  `missing_finance_row_days`) goes to stderr.
- A euro column (`meter_basis_eur`) is printed only with `--price-eur-kwh`;
  there is no assumed price.

## Export check in the diagnostics report

`finance_days.import_energy_check` also measures the export side per day:
`p1_export_delta_kwh` (the P1 export counter, hourly statistics),
`row_export_kwh`, `export_difference_kwh` (row minus P1) and `export_reason`.
A missing counter or row value is `null` with a reason, never 0. It reads the
same counters as the import side in one executor-based statistics read, and it
is record-only (shadow).

Each day also carries `independent_check`, `independent_check_reason` and
`difference_minus_ev_kwh`. A day with no sampled quarter or no quarter with a P1
integral has `independent_check=false`: its row import is derived from the P1
counter, so `difference_kwh` is no cross-check. `difference_minus_ev_kwh` is
`difference_kwh - ev_kwh` (`null` when either is missing); it implies no cause.

## Stored P1 deltas and EV handling

Since row schema 3 the closed day row keeps `p1_import_delta_kwh` and
`p1_export_delta_kwh`, read once at sealing (recorder executor, record-only),
so the EMS-versus-P1 difference no longer depends on the statistics still being
readable later. A missing counter is `null` with a reason, never 0.

The EMS day import includes EV charging: it is the measured grid import, and
`ev_kwh` is an informational subset that is not subtracted. An EMS-versus-P1
difference on an EV day is therefore not an EV-exclusion effect. Test:
`test_ev_energy_is_inside_the_ems_day_import`.

### Acceptance re-run on a real snapshot

```
python -m scripts.finance_meter_reconciliation --snapshot <dir outside repo> --out <file outside repo>
```

Report aggregates only (no household kWh totals are committed):

```
days=<n> non_closing_days=<n> missing_finance_row_days=<n>
row_status gaps=<n>, inverter residual outside tolerance=<n>
```
