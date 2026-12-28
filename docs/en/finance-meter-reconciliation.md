# Finance meter reconciliation script

`scripts/finance_meter_reconciliation.py` is a read-only, offline tool. It
compares the finance day rows with the hourly meter statistics of a Home
Assistant snapshot, per day.

```
python -m scripts.finance_meter_reconciliation --snapshot <dir> [--out <file>]
```

The snapshot directory must live outside the repository. It holds:

- `statistics.json`: hourly rows with `start` (ISO time) and the kWh fields
  `p1_import_kwh`, `p1_export_kwh`, `battery_charge_kwh`,
  `battery_discharge_kwh`, `pv_kwh`, `house_load_kwh`.
- `finance_days.json`: day rows with `day` (ISO date) and the EUR fields
  `zero_reference_eur`, `conversion_loss_eur`, `sell_revenue_eur`, `wear_eur`,
  `stored_value_eur`.

Per day the output lists those items, the daily kWh sums, and
`p1_minus_inverter_kwh` (P1 net import minus the inverter-side net import
from the energy balance, via `ems/insight/meter_basis.py`). A missing value is
printed as `None` with a reason, never as 0.

Privacy: output holds aggregates only, built from fixed keys. Entity ids, key
names and file contents of the snapshot are never echoed, and any output
string shaped like an entity id is rejected. `--out` refuses any path inside a
git tree (exit code 2, nothing written). Never commit snapshot data or output.
