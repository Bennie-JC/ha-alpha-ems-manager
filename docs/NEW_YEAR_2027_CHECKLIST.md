# New-year 2027 night checklist

Expected diagnostics values for the seven moments of the night 31-12 to 1-1.
All values are derived from code; a value that cannot be derived is marked
`to confirm`. Clock times are UTC (Z). The Dutch local day changes at 23:00Z
(winter time, UTC+1). Formulas only: no real prices and no installation data.

Where to read: the tariff gate block comes from `_tariff_gate_block` in
`custom_components/alpha_ems_manager/diagnostics.py`; the export attributes come
from `_export_price_attributes` in `custom_components/alpha_ems_manager/sensor.py`;
the regime switch comes from netting_active_at in
`custom_components/alpha_ems_manager/ems/tariffs/rules.py`.

## Import price formula

import price = (market + purchase_markup + energy_tax_excl) x 1.21

- energy_tax_excl is 0.09161 EUR/kWh until 31-12 and 0.08802 EUR/kWh from 1-1
  (energy_tax_at in `custom_components/alpha_ems_manager/ems/tariffs/rules.py`;
  values in `custom_components/alpha_ems_manager/ems/tariffs/data/registry.json`).
- 0.08802 is only the per-kWh part of the 2027 tax. The yearly tax reduction
  (519.58 EUR in 2027, same registry file) is never part of a per-kWh price; it
  is a yearly amount applied on the bill
  (`custom_components/alpha_ems_manager/ems/comparison/simulator.py`).
- The breakdown shows it as `energy_tax_excl_vat` (`_import_price_breakdown_block`
  in `custom_components/alpha_ems_manager/diagnostics.py`).

## 1. Pre-check on 31-12

Source: the daily status check (`tariff_status_check` in the tariff gate block,
`_tariff_gate_block`).

- `next_year_ready`: true.
- `next_year_missing_kinds`: empty list.
- `next_year_unconfirmed_kinds`: empty list.
- Anything else: stop and fix the tariff data before the night. Which kinds
  are still open for the installed contract: `to confirm` against the live block.

## 2. 22:00Z (last hour of the old day, local time before midnight)

Source: `_tariff_gate_block`, build_tariff_gate in
`custom_components/alpha_ems_manager/ems/tariffs/gate.py`.

- `regime_today`: `netting_2026`.
- `regime_window_start`: `netting_2026`.
- `regime_window_end`: `post_netting_2027` once the plan window reaches the new
  year, else `netting_2026` (the gate takes the regime of the last window date).
- `tariff_status`: `confirmed`.
- `blocked_steps`: 0.
- `reasons`: empty list.
- `planning_basis`: `confirmed` (`_PLANNING_BASIS` in `diagnostics.py`).
- `export_basis`: `netting_import_price` (`_export_price_attributes`).
- `plan_export_basis`: `marginal_netting_blend` (P-2211 change in `sensor.py`).
- Import tax part: 0.09161 excl. VAT.

## 3. 22:45Z (last netting quarter)

- `regime_today`: `netting_2026`.
- `regime_window_start`: `netting_2026`; `regime_window_end`: `post_netting_2027`.
- `tariff_status`: `confirmed`; `blocked_steps`: 0; `reasons`: empty list.
- `planning_basis`: `confirmed`.
- `export_basis`: `netting_import_price`.
- `plan_export_basis`: `marginal_netting_blend` (P-2211 change in `sensor.py`: the
  shown quarter is still before the end of netting).
- Import tax part: 0.09161 excl. VAT.

## 4. 23:00Z (first 2027 quarter)

- `regime_today`: `post_netting_2027` (local date is now 1-1).
- `regime_window_start`: `post_netting_2027`; `regime_window_end`:
  `post_netting_2027`.
- `tariff_status`: `confirmed`; `blocked_steps`: 0; `reasons`: empty list.
- `planning_basis`: `confirmed`.
- `export_basis`: `supplier_feed_in`.
- `plan_export_basis`: `supplier_feed_in` (P-2211 change in `sensor.py`).
- Netting headroom: `headroom_kwh` is 0 (`_netting_headroom_block` in
  `diagnostics.py`); the exact value on the live system is `to confirm`.
- No fallback state: `fallback_active` false and `fallback_reason` empty
  (`_netting_headroom_block`); `to confirm` on the live system.
- Import tax part: 0.08802 excl. VAT.

## 5. 23:15Z

- Same values as at 23:00Z for every field above.
- Import tax part: 0.08802 excl. VAT; the import price follows the formula.
- No new `reasons` and `blocked_steps` stays 0.

## 6. Morning of 1-1

- `regime_today`: `post_netting_2027`; `regime_window_start` and
  `regime_window_end`: `post_netting_2027`.
- `tariff_status`: `confirmed`; `blocked_steps`: 0; `reasons`: empty list.
- `planning_basis`: `confirmed`.
- `export_basis` and `plan_export_basis`: `supplier_feed_in`.
- `headroom_kwh`: 0; `fallback_active`: false.
- `next_year_ready`: refers to the following year; its value is `to confirm`.

## 7. Day report

- The report of 1-1 uses the 2027 tax part 0.08802 excl. VAT per kWh for every
  quarter from 23:00Z on, and 0.09161 for the quarters before it
  (energy_tax_at).
- The yearly tax reduction is not in any per-kWh figure of the report.
- Any quarter with a status other than `confirmed` or any entry in `reasons`:
  record it and compare with the formula above; the expected count is zero.
