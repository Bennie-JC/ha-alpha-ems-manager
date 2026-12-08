# twin — digital twin / backtest for a home battery + PV on dynamic prices

Research code for order O-0085 (experiment branch `agent/exp-twin`, **never merged to main**).
It simulates an AlphaESS-like home battery + PV on 15-minute data with NL dynamic prices and
compares control strategies. Step 1: the core, baselines and the perfect-foresight optimum.
Nothing here touches `custom_components/`; there are no network calls at runtime.

## Run

```bash
cd experiments/twin
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt            # exact pins

python -m pytest -q                        # tests (~3 s)
python -m twin.run --data synthetic --year 2025 --scenario 2027 \
    --strategies no_battery,self_consumption,perfect_foresight_lp \
    --out results/synthetic-2027/
```

Output in `--out`: `summary.json`, `summary.md` (table per strategy), `daily.csv` (per day and
strategy), `timings.json` (wall-clock, the only non-deterministic file). The committed
`results/synthetic-2027/` is reproducible: re-running gives byte-identical summary/daily files.

Useful flags: `--scenario 2026|2027`, `--seed`, `--kwp` (default 5), `--annual-load-kwh`,
`--capacity-kwh`, `--power-kw`, `--degradation-eur-kwh` (sensitivity range 0.01–0.07),
`--lp-window-days N [--lp-commit-days M]` (rolling horizon instead of one solve),
`--lp-binary` (MILP, see below), `--data ha-stats|ha-history --file X --mapping Y`.

## Layout

| Module | Content |
|---|---|
| `twin/frame.py` | frame contract + `validate_frame` |
| `twin/synthetic.py` | deterministic one-year generator |
| `twin/loaders.py` | HA statistics / history CSV loaders, mapping files |
| `twin/battery.py` | `BatteryParams` (all defaults are ASSUMPTIONS), band efficiency helpers |
| `twin/tariff.py` | `TariffParams` (all defaults are ASSUMPTIONS), scenarios 2026 / 2027 |
| `twin/simulator.py` | step simulator, `State`, `Info`, accounting |
| `twin/strategies/` | `no_battery`, `self_consumption`, `perfect_foresight_lp` |
| `twin/run.py` | CLI |

## Data model

A pandas frame, tz-aware index (`Europe/Amsterdam`), strictly regular 15 minutes (a DST day has
92 or 100 rows). Columns (`load_kw`, `pv_kw` are positive numbers):

| Column | Required | Meaning |
|---|---|---|
| `load_kw` | yes | household consumption (excl. battery), avg kW per interval |
| `pv_kw` | yes | PV production, avg kW per interval |
| `spot_eur_kwh` | yes | raw day-ahead price, EUR/kWh (no tax, VAT or markup) |
| `temp_c` | no | outdoor temperature |
| `pv_forecast_kw`, `pv_p10_kw`, `pv_p90_kw`, `load_forecast_kw` | no | forecasts as issued at the time (for later strategies) |

Import and export prices are *derived* from `spot_eur_kwh` by the tariff model.

## Strategy interface and information discipline

```python
class Strategy:
    uses_battery = True
    def reset(self, ctx): ...                        # optional
    def decide(self, state, info) -> battery_kw: ... # + charge, - discharge (AC kW)
```

`state` = step, timestamp, SoC. `info` (see `Info` in `simulator.py`) exposes only what is known at
decision time: the live meter readings of the current interval (`load_kw`, `pv_kw`, a nowcast like a
reactive controller sees), current prices, `known_prices()` (day-ahead published at 13:00 for the
next day), `history()` (rows strictly before now) and `forecasts()` (forecast columns, if present).
The simulator never passes the future. The perfect-foresight strategy is an *oracle*: it
deliberately receives the whole frame in its constructor. A single signed setpoint means a
strategy cannot charge and discharge simultaneously; the simulator clips to power and SoC limits.

## Simulator

Per step: `import − export = load + standby − pv + battery_kw`. Charging stores
`AC × eff_charge(band)`, discharging delivers `DC × eff_discharge(band)`; the AC power limits and
the SoC window are enforced by inverting the band curve (`max_ac_for_dc`). Standby (a constant AC
draw) is only charged when a battery is installed (not for `no_battery`).

Accounting: `grid_cost = Σ(import·p_import − export·p_export)·0.25h`;
`net cost = grid cost − net-metering credit + fixed costs`; throughput = DC kWh *discharged*;
cycles = throughput / usable capacity; degradation = throughput × €/kWh;
`total = net + degradation`; **savings are computed on total** versus `no_battery`.

## Tariff (all ASSUMPTIONS, exact values come from the tariff research)

* import = (spot + supplier markup 0.0182 + energy tax) × (1 + VAT 0.21); tax 0.0880 (2027) /
  0.09161 (2026), excl. VAT.
* export = spot + 0.0182 markup, no tax, no VAT, not clipped (can be negative).
  `export_apply_markup` / `export_apply_vat` switch these on or off.
* **2027 scenario**: no net metering. **2026 scenario**: net metering — per calendar year the
  exported kWh are netted proportionally up to the imported kWh and valued at the import price
  instead of the export price (`f = min(1, imp/exp)`, credit = `f·Σ exp_t (p_imp_t − p_exp_t)`).
* Fixed supplier costs and the annual tax reduction are per-day constants (default 0) added
  equally to every strategy, so they never change the ranking.

## Battery (all ASSUMPTIONS, replace with measured values)

Usable 21.6 kWh (reference installation, CHANGELOG.md / tests/beta41_trace.py), SoC floor 20 %
(4.32 kWh), max 10 kW charge and discharge (unverified test-fixture value), one-way efficiency
0.89 up to 0.5 kW and 0.94 above (≈0.79 round trip at low and ≈0.88 mid power), standby 40 W
(`const.py:331`), degradation 0.04 €/kWh throughput (sensitivity 0.01–0.07), start SoC 50 %.

## perfect_foresight_lp

LP over the whole frame (or rolling windows) with HiGHS (`highspy`): separate charge and
discharge variables, minimises `Σ dt (p_imp·imp − p_exp·exp + degradation·d/η_d)` (minus the
netting credit in 2026) subject to the energy balance, the SoC window and a terminal SoC ≥ start SoC
(rolling: ≥ SoC at the window start).

* **Simultaneous charge/discharge**: the default is the plain **LP relaxation, no binaries**.
  The LP could only profit from it to burn energy when the effective price is negative
  (negative export price with PV surplus and full battery). The strategy returns the *net*
  setpoint `c − d`, so such a pair collapses to the lossless net value, and the number of such
  steps is counted (`lp_simultaneous_steps` in `summary.json`; 0 in the committed run).
  `--lp-binary` switches to a MILP (`c ≤ P·z`, `d ≤ P·(1−z)`) which excludes it exactly; it is
  slow for a full year, use it with rolling windows.
* **Efficiency bands**: the LP uses one constant efficiency per direction (top band, or `mean`
  via the API) because the band curve is non-concave for the LP. The **simulator re-evaluates
  the schedule with the true bands**, so reported numbers are real-model outcomes; the LP plan
  drifts a little in SoC because of low-power losses (SoC is clipped by the simulator).
* 2026 net metering is modelled exactly in the LP, but the LP nets the most valuable exports
  while the simulator nets proportionally, so the LP is slightly optimistic there.

## HA data formats and mapping

(a) **Long-term statistics CSV**: `statistic_id,start,mean,min,max,state,sum` (`start` = period
start, UTC). Instant entities use `mean`; cumulative ones use `sum` (override with `field`). HA
stores the counter value at the *end* of the period, so a cumulative sample is placed at
`start + period_minutes` (default 60).

(b) **History CSV**: `entity_id,state,last_changed`. Non-numeric states (`unknown`,
`unavailable`) are ignored. Instant states are held until the next change (max
`max_hold_minutes`, default 120) and averaged time-weighted per 15 minutes.

Both use a YAML or JSON mapping (see `tests/fixtures/*mapping*`):

```yaml
timezone: Europe/Amsterdam      # default
period_minutes: 60              # stats only
max_hold_minutes: 120           # longest hold/gap; per entity override possible
max_gap_steps: 8                # interior gaps up to 2 h are interpolated, longer ones raise
entities:
  sensor.house_power: {column: load_kw, unit: W}
  sensor.pv_energy:   {column: pv_kw, unit: kWh, kind: cumulative}   # counter -> avg kW
  sensor.grid_power:  {column: load_kw, unit: W, sign: -1}           # entities of one column are summed
  sensor.spot:        {column: spot_eur_kwh, unit: ct/kWh}
```

Units: power `W kW MW`; energy (cumulative only) `Wh kWh MWh`; price `EUR/kWh ct/kWh EUR/MWh`;
temperature `C`. `sign` multiplies the value (e.g. −1 for an inverted export meter). Cumulative
counters are linearly interpolated onto 15-minute boundaries; a drop in the counter is treated
as a reset to zero. Combining several entities per column (sum with signs) lets you derive
`load_kw` from grid + PV + battery meters.

## Synthetic generator

`generate(year, seed=42, kwp=5)`: household load (daily profile, weekday/weekend, season,
AR(1) noise, spikes; 3500 kWh/yr), PV (clear-sky from solar elevation at 52.1°N × random
cloudiness, ~900 kWh/kWp, clipped at kWp), NL-like prices with morning/evening peaks, a solar
dip that goes negative on sunny summer middays and day-to-day wind variation. All shapes and
levels are illustrative.

## Known limitations

* Synthetic data only so far; its price/PV/load statistics are plausible, not fitted.
* Standby is a constant AC load, independent of SoC and activity.
* No PV curtailment: negative export prices cannot be avoided by curtailing.
* One-step (15 min) resolution, no ramp rates, no temperature or ageing dependence.
* The 2026 netting also rewards grid-charged energy that is exported (arbitrage via netting).
* `perfect_foresight_lp` is a bound, not a deployable strategy; one constant efficiency in the LP.
* Rolling LP with terminal SoC ≥ start SoC is a heuristic; there is no terminal energy value.
