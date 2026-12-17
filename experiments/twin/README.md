# twin — digital twin / backtest for a home battery + PV on dynamic prices

Research code for order O-0085 (experiment branch `agent/exp-twin`, **never merged to main**).
It simulates an AlphaESS-like home battery + PV on 15-minute data with NL dynamic prices and
compares control strategies. Step 1: core, baselines, perfect-foresight LP. Step 2: real NL prices and weather, forecasts, MPC and a rule-based competitor.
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

Useful flags: `--scenario 2026|2027`, `--seed`, `--kwp` (default 5), `--pv-array`, `--inverter-ac-kw`, `--annual-load-kwh`,
`--capacity-kwh`, `--power-kw`, `--degradation-eur-kwh` (sensitivity range 0.01–0.07),
`--lp-window-days N [--lp-commit-days M]` (rolling horizon instead of one solve),
`--lp-binary` (MILP, see below), `--data nl-real` (real prices + weather PV + synthetic load), `--data ha-stats|ha-history --file X --mapping Y`,
`--rbc-quarters N`, `--terminal-frac F` (MPC terminal value), `--kwp`.
Strategies: `no_battery, self_consumption, rbc_price_threshold, mpc_lp, mpc_milp, perfect_foresight_lp`.

## Layout

| Module | Content |
|---|---|
| `twin/frame.py` | frame contract + `validate_frame` |
| `twin/synthetic.py` | deterministic one-year generator |
| `twin/loaders.py` | HA statistics / history CSV loaders, mapping files |
| `twin/battery.py` | `BatteryParams` (all defaults are ASSUMPTIONS), band efficiency helpers |
| `twin/tariff.py` | `TariffParams` (all defaults are ASSUMPTIONS), scenarios 2026 / 2027 |
| `twin/simulator.py` | step simulator, `State`, `Info`, accounting |
| `twin/strategies/` | `no_battery`, `self_consumption`, `rbc_price_threshold`, `mpc_lp`, `mpc_milp`, `perfect_foresight_lp` |
| `twin/scenario_compare.py` | synthetic day, 6 variants (export / self-consumption / hold, with and without netting) on the production LP, `python -m twin.scenario_compare [--preset tie_3515_345] [--sweep]`; net EUR = cash + terminal value - wear; synthetic frames only |
| `twin/accounting.py` | per-strategy cost breakdown, monthly and seasonal, missed opportunities vs PF |
| `twin/realdata.py` | price/weather snapshot loaders, PV-from-irradiance model, `nl-real` frame |
| `twin/forecast.py` | PV error model + integration-style load forecast |
| `scripts/fetch_*.py` | one-off fetchers (the only code that touches the network) |
| `data/` | committed dated snapshots (prices, weather) |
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

**Degradation basis.** `--degradation-eur-kwh` (`BatteryParams.degradation_eur_kwh`) is a price *per kWh
discharged (DC)*; charged energy is never charged on top. A figure quoted per kWh of cycle throughput
(charge + discharge) must be **doubled** before use here. The simulator, the LP (`d_ac / eta_d` is the
DC discharge) and the MPC all use this one basis; `tests/test_accounting.py` guards it.

## Cost breakdown (`twin/accounting.py`)

Every run writes `strategies.<name>.accounting` in `summary.json` (keys `annual`, `monthly`,
`seasonal`) and a `REPORT.md` with the tables. Fields: import/export kWh and EUR, `avoided_import_eur`
and `net_savings_eur` versus `no_battery`, `losses_kwh` and `losses_value_eur` (valued at the import
price of the quarter), `degradation_eur`, `soc_adjustment_eur`, `net_cost_eur`
(= import - export + degradation, before the SoC adjustment), `soc_adjusted_net_cost_eur`
(= the simulator's `soc_adjusted_total_eur`), the battery flows `grid_to_battery_kwh`,
`pv_to_battery_kwh`, `battery_to_load_kwh`, `battery_to_grid_kwh` (allocation: PV serves the load
first, then charges the battery) and `curtailed_kwh` (always 0, the simulator never curtails).
Seasons: winter Dec-Feb, spring Mar-May, summer Jun-Aug, autumn Sep-Nov.
`missed_vs_pf_eur` is the SoC-adjusted gap to `perfect_foresight_lp`, split into `arbitrage`,
`self_consumption`, `negative_price` and `other` with simple per-quarter rules (see the module
docstring). **These buckets are approximations**, not a causal decomposition; `other` also holds the
end-SoC difference; it is large for `rbc_price_threshold` mainly because that
strategy grid-charges on days where perfect foresight does not charge. Net-metering credit and fixed costs exist only in the annual figures.

`scripts/sweep_degradation.py` sweeps the planning cost (0-0.10 EUR/kWh) for `mpc_lp` and
`perfect_foresight_lp` and writes the A (planned) x B (true cost) matrix to
`results/degradation-sweep-2025/SWEEP.md`.

## Price scenarios (`--price-scenario A|B|C|D|E`)

Pure transforms of the raw spot series (`twin/scenarios.py`), applied right after the frame is
built and recorded as `price_scenario` in `summary.json` (absent without the flag: output unchanged).
They are documented design choices for robustness testing, **not forecasts**. They act on the spot
price, so tariff markups, energy tax and VAT still apply on top.

* **A** base (identity). **B** spread x0.5 around each local day's mean; **C** spread x1.5
  (daily mean unchanged; DST days use the quarters actually present).
* **D** solar dip: 11:00-15:00 local time, April-September: `max(p - 0.10, -0.20)` EUR/kWh.
* **E** `p + 0.05` EUR/kWh on every quarter.

## Tariff

* import = (spot + import markup + energy tax) × (1 + VAT 0.21). Import markup **0.015 excl.
  VAT** (= 0.01815 incl.) is verified against Frank Energie's `allInPrice` on 2026-12-01 to 5
  decimals (spot 0.16875, EB 0.0916 → 0.33317; asserted in the tests). Energy tax (EB, excl. VAT):
  **0.0916 for 2026** (enacted), **0.0880 for 2027 — a proposal, ASSUMPTION**.
* export = spot + export markup 0.0182, no energy tax, no VAT, not clipped (can be negative).
  `import_markup` and `export_markup` are separate parameters; `export_apply_markup` /
  `export_apply_vat` switch them on or off.
* **2027 scenario** (main): no net metering. **2026 scenario**: net metering, settled
  chronologically per quarter like the product (`split_export`): an exported kWh is valued at
  the import price instead of the export price while it fits in the year-to-date headroom
  `max(0, ytd_import − ytd_export)` before that quarter; counters reset per calendar year.
  `ytd_netting_room_kwh` sets the headroom a frame that starts mid-year carries into its first
  year (default 0); it is the same for every strategy.
* Fixed supplier costs and the annual tax reduction are per-day constants (default 0) added
  equally to every strategy, so they never change the ranking.

## Battery (all ASSUMPTIONS, replace with measured values)

The 5 kW power limit is a neutral example value; `--power-kw 6` can be run as a sensitivity.

Usable 10 kWh (neutral example value), SoC floor 20 %
(2 kWh), max 5 kW charge and discharge (neutral example value), one-way efficiency
0.89 up to 0.5 kW and 0.94 above (≈0.79 round trip at low and ≈0.88 mid power), standby 40 W
(`const.py:331`), degradation 0.04 €/kWh throughput (sensitivity 0.01–0.07), start SoC 50 %.

## perfect_foresight_lp (a near-upper bound)

The schedule is optimal for the *simplified* LP model; it is then **re-simulated on the true physics**
(power-band efficiencies, SoC limits). It is therefore a near-upper-bound, not a strict one: the LP
objective (`lp_objective_eur` in `summary.json`, a true bound for the simplified model, hard
terminal SoC ≥ start) is reported next to the simulated total. Piecewise-linear efficiency bands
were *not* added: the band curve is convex (more stored per AC kWh at higher power), which an LP
would fill in the wrong order; an exact version needs binaries (MILP), so PF and MPC share the
same top-band simplification.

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
* **`--pf-eff-mode {top,bands}`** (default `top`): `bands` lets the perfect-foresight MILP use the
  power-dependent efficiency bands (implies binaries, MILP gap `--pf-bound-gap`, default 1e-9). The
  `perfect_foresight_lp` entry carries `bound_label` and `bound_checks`; `upper-bound` is set only when
  all hold: scenario is not 2026, one full-horizon solve (`--lp-window-days 0`), every solve status is
  `Optimal`, gap <= 1e-9, `--same-physics` given (necessary, never sufficient), the bands result is not
  worse than the `top` result (1e-6 tolerance; SoC-adjusted total, or total cost on equal terminal SoC),
  and the bands LP objective, minus the 1e-7 tie-break terms over all charge/discharge/curtail columns, is
  no better than that of `top`. A `top` run has no such comparison and is always `near-upper-bound`.
* **2026 net-metering caveat**: by default the LP/MPC model netting per exported kWh (`nm_t ≤ exp_t`,
  `Σ nm ≤ Σ imp + room` per year, `room` = `ytd_netting_room_kwh` for the first year of a solve
  from the frame's start) and so choose the most valuable exports to net, ignoring the order of
  imports and exports, while the simulator settles chronologically per quarter with room
  `max(0, ytd_import - ytd_export)` (every export consumes room). The optimisers' 2026 results are
  therefore **overestimated** (also because grid-charged energy can be exported and netted), and
  `perfect_foresight_lp` is then no true lower bound. `--lp-chronological-netting`
  (`PerfectForesightLP(chronological_netting=True)`) models the simulator's room exactly: a
  cumulative headroom per quarter, binaries for `max(0, room)` and for import/export exclusivity, so
  the LP's netting credit equals the settled credit of its own flows. It is a MILP and much slower
  (a synthetic week hits a 60 s time limit against about a second for the LP), so it is opt-in; use
  `time_limit_s` as the cap. Remaining simplifications: a rolling window after the first starts with
  room 0, and the LP uses constant top-band efficiencies while the simulator uses the power bands.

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

## Accounting of the end SoC

Strategies end the period at different SoC (e.g. `self_consumption` ends near the floor, the PF LP
at ≥ its start SoC). Every summary has `end_soc_kwh` and `soc_adjusted_total_eur` =
total − (end SoC − start SoC) × mean import price of the period × discharge efficiency (stored
energy is valued as the grid import it later avoids). **All savings and the "% of PF savings"
use the SoC-adjusted total.**

## Real data (`--data nl-real`)

* **Prices**: `data/prices/nl_day_ahead_2024-01-01_2026-12-08_fetched-2026-12-08.csv`, NL day-ahead
  from the Energy-Charts API (`api.energy-charts.info/price?bzn=NL`), hourly until 2025-09-30 and
  15 min from 2025-10-01; hourly values are repeated over four quarters. The source misses local
  2026-11-21: the loader fills it from the same quarters of the previous day (reported as
  `filled_quarters`; irrelevant for the 2024 and 2025 runs).
  **Attribution**: Energy-Charts (Fraunhofer ISE), data from Bundesnetzagentur | SMARD.de,
  licence CC BY 4.0.
* **Weather**: `data/weather/debilt_2024-01-01_2026-12-08_fetched-2026-12-08.csv`, De Bilt
  (52.10 N, 5.18 E), hourly `temperature_2m`, `shortwave_radiation` and `global_tilted_irradiance`
  (35° tilt, south) from the Open-Meteo archive API. **Attribution**: Weather data by Open-Meteo.com,
  CC BY 4.0 (<https://open-meteo.com/>). Radiation is the mean over the preceding hour and is
  linearly interpolated to quarters.
* **PV** = `kWp × GTI/1000 × 0.86 × (1 − 0.0035 (T_cell − 25))`, `T_cell = T + 0.03·GTI`, clipped to
  [0, kWp]; default 4.0 kWp, 35° south (ASSUMPTION, all factors in `PVParams`).
* **Load is STILL SYNTHETIC** until the owner's export arrives: the daily profile of the synthetic
  generator plus a temperature-dependent heating term (0.012 kW/K below 16 °C, shaped to morning
  and evening; ASSUMPTION), 3500 kWh/yr. Results on `nl-real` are real-price, real-weather but
  not real-household results.
* The snapshots are refreshed only by running `scripts/fetch_prices.py` / `scripts/fetch_weather.py`
  by hand (rate limit ≈ 2 requests/min, the price script sleeps 31 s between its three requests).

## Information at decision time and forecasts

* Prices: the next day's day-ahead prices are known from 13:00 Europe/Amsterdam; before that
  the horizon ends at midnight (`Info.known_prices()`).
* **PV forecast** (ASSUMPTION, Solcast-like): actual PV × `exp(bias + 0.25·z_day + 0.10·u_t)` with a
  seeded daily AR(1) (ρ 0.5) and intra-day AR(1) (ρ 0.9) error, capped at kWp; P10/P90 =
  forecast × `exp(∓1.2816·0.27)`. Bias defaults to 0. The error does not depend on lead time.
* **Load forecast**: reimplementation of the integration's method (`const.py` `FORECAST_WINDOWS`
  / weights, `forecast.py` `_blend_slot`; read only): per quarter-hour slot and day type
  (weekday/weekend), mean over the last 7/30/90/180/365 days with weights 0.35/0.27/0.20/0.12/0.06;
  a window needs ≥ 2 observations else falls back to all day types; weights renormalise. A day is
  forecast from the days before it only (no same-day adaptation) and, with too little history, from a
  fixed nominal load (annual/8760). The 2024 runs start without history, so January 2024 is forecast worse.

## Strategies added in step 2

* **`mpc_lp`**: every 15 min a LP over the known price horizon (≤ 48 h), with forecasts for later
  steps (live meter for the current one), degradation cost and a *soft* terminal value
  `0.8 × median(import price over the horizon) × discharge efficiency` per DC kWh left in the
  battery (`--terminal-frac`); only the first step is executed. Same top-band efficiency
  simplification as the PF LP.
* **`mpc_milp`**: the same with one binary per step (no simultaneous charge/discharge), 10 s limit
  per solve (a failed solve → idle step, counted in `mpc_failed_solves`).
* **`rbc_price_threshold`**: grid-charge at full power when the current import price is among the
  cheapest N (=16) quarters of the known horizon (N capped at a quarter of it) and
  `mean(top-N price)·η_c·η_d − price − degradation > 0`; otherwise self-consumption (the
  "discharge in the most expensive quarters" rule coincides with the self-consumption fallback).

## Optional household calibration (private, never committed)

A real calibration is private data: keep it **outside the repository** and pass it with
`--calibration /path/cal.json` or `TWIN_CALIBRATION=/path/cal.json`. Only
`calibration.example.json` (generic values) is in the repo. Schema (all keys optional):

```json
{
  "monthly_mean_daily_load_kwh": [12 numbers],         // mean kWh per day, Jan..Dec
  "block_load_share": [6 numbers summing to 1],        // load share per 4 h block 00-04 ... 20-24
  "ev": {"kwh_per_event": 20, "events_per_month": [12 numbers], "charge_power_kw": 7.4},
  "battery": {"capacity_kwh": 20, "max_charge_kw": 8, "max_discharge_kw": 8},  // any BatteryParams field, e.g. "inverter_ac_kw"
  "pv_arrays": [{"name": "east", "kwp": 3.0, "azimuth_deg": 90, "tilt_deg": 30}]   // see "PV arrays and shared AC limit"
}
```

It rescales the synthetic base load of `--data nl-real` (4 alternating block/month passes), adds the
separate EV load (seeded evening events) and overrides battery parameters (the CLI flags
`--capacity-kwh`, `--power-kw`, `--degradation-eur-kwh` are applied on top of it). Every `summary.json` has
`"calibration"`: the sha256 of the calibration file used, or `"none/example"`. The CLI refuses to
write the results of a real calibration inside the repository. Committed results use no calibration.

## Step 2b: causal load forecast, lead-dependent PV error

* `rbc_price_threshold` is a weak baseline: it grid-charges in the cheapest quarters but discharges
  only to load, so it over-cycles. It is not representative of a competitor.
* **Load forecast is causal**: it lags two days (`lag_days=2`), so a decision on day D-1 for day D
  never uses any actual of day D-1. The old behaviour is `lag_days=1`.
* **PV forecast error grows with lead time** (`--pv-error-mode lead`, default): log-error sigma
  `scale × (0.10 + 0.30 × min(1, lead/24 h))`, evaluated per decision in `Info.forecasts`; P10/P90
  use the same sigma. `s_far = 0.40` was picked by sweeping it until the day-ahead (issued 12:00 the day
  before) daily-energy MAPE on days with ≥ 1 kWh was ≈ 30 % (2025: 28.5 %, 2024: 31.2 %); the pessimistic
  `--pv-error-scale 1.5` gives 41.4 % for 2025. `--pv-error-mode static` keeps the step-2 behaviour.
  The `pv_noise_z` frame column is simulator-internal (the fixed noise field).
* `--load-forecast-noise S` multiplies the load forecast by extra seeded log-noise. The synthetic load
  forecast has a day-ahead daily MAPE of 7.4 % (2025) because the synthetic load is regular; `S = 0.4`
  gives 37.2 %. Forecast MAPEs are in `summary.json` under `forecast`.

## Step 2c: independent per-issue forecast errors (headline runs: `results/*-issue*`)

* Forecast errors are drawn **independently per forecast issue** (every 6 h, seeded by absolute
  time, so the same date gets the same draw whatever slice is simulated); a decision uses the
  latest issue at or before it and the error grows with the hours since that issue. The old
  shared-noise-field mode is gone; `--pv-error-mode static` / `--load-error-mode static` keep the
  step-2 / step-2b behaviour.
* PV also loses intra-day shape with lead: the forecast blends the actual profile with a 4 h
  moving average (`--pv-shape-mix 0.7` at ≥ 24 h lead; 0 = keep the true shape).
* Calibration (sigma at ≥ 24 h lead 0.40 for PV, 0.35 for load, 0.10 at lead 0; swept until the
  day-ahead daily-energy MAPE, issued 12:00 the day before, was ≈ 30 %): PV 27.0 % (2025) / 29.9 % (2024),
  load 30.0 % / 27.3 %. Pessimistic `--pv-error-scale 1.5 --load-error-scale 1.5`: PV 40.2 %, load 47.8 %.
* **The MPC share of PF is an estimate under the stated forecast model**, not a measurement.
  Caveats: step 0 of each decision uses the live meter values (realistic for the integration too);
  errors are synthetic log-normal, not fitted to a real forecaster; the load is synthetic; PF/MPC use the
  simplified top-band-efficiency LP. Older runs are marked SUPERSEDED in `results/REPORT.md`.

## PV arrays and shared AC limit (`results/pv-arrays-2025-*`, `PV_ARRAYS.md`)

* `--pv-array NAME:KWP:AZIMUTH_DEG:TILT_DEG` (repeatable, `--data nl-real`; calibration key `pv_arrays`;
  azimuth 90 = east, 180 = south, 270 = west) replaces the single `--kwp` array. Per array the
  plane-of-array irradiance is computed from the snapshot's GHI (Erbs diffuse split, Hay-Davies
  transposition, Spencer solar position, albedo 0.2; `twin/pvarray.py`), then the same PV model as before
  (temperature derating, system factor). `frame["pv_kw"]` is the sum; per-array power is in `pvarr_<name>_kw`.
  Without arrays nothing changes: `--kwp` stays the single array of the snapshot's fixed plane (bit-identical results).
* Forecast error per array: same causal per-issue rules, error growing with the lead; each array's log error is
  `sqrt(0.7) * common + sqrt(0.3) * own` noise (`PV_ARRAY_CORR`, clouds hit both roofs); one array = exactly the
  old single-array forecast. Hook for a multiplicative per-array, per-local-hour correction:
  `forecast.fit_hourly_bias_correction(actual, forecast, hours)` and `build_nl_real(pv_bias_corr={name: 24 factors})`
  (unit-tested on synthetic data only; no measured PV exists yet).
* `--inverter-ac-kw L` (calibration: `battery.inverter_ac_kw`; default off): DC-coupled hybrid inverter whose AC
  port carries `pv - curtailed - p` (`p` = battery setpoint, + charge) and stays within +-L. Discharge is limited
  to `L - pv`, grid charging to `pv + L`, PV above what the battery takes plus L is curtailed and reported as
  `curtailed_kwh` (summary and accounting). Enforced in the simulator and as constraints in the LP, MPC and PF LP
  (`pv - L <= c - d + cur <= pv + L`). PV and battery efficiencies are already in `pv_kw` and the efficiency bands,
  so no separate inverter efficiency is applied and degradation stays on the DC discharged energy, counted once.
  The limit only applies when a battery (the hybrid inverter) is installed: `no_battery` is unlimited.
* `private_run` takes the same two flags (`--pv-array` replaces `--pv-kwp`) and records only kWp per array
  and the limit in `meta`; azimuth and tilt are never written out.

## Private run (orchestrator)

`twin/private_run.py` is a fixed, **offline** entry point for runs with the owner's PRIVATE Home Assistant
data. It is meant for an isolated container: no network, `/data` and the code read-only, writes only to `/out`.

```bash
python -m twin.private_run --data /data --out /out
```

`--data` / `--out` default to the env vars `TWIN_PRIVATE_DATA` / `TWIN_PRIVATE_OUT`, so `--data /inputs/<name>`
(a read-only mount outside git) works as well. Other flags: `--year-scenario 2027` (default), `--strategies`
(default: all except `mpc_milp`), `--degradation-eur-kwh`, `--power-kw`, `--capacity-kwh`, `--pv-kwp` (default 5,
ASSUMPTION), `--pv-array NAME:KWP:AZ:TILT` (repeatable), `--inverter-ac-kw`, `--ev-mode include|exclude` (default `include`), `--min-quarters` (90), `--min-segment-days` (3).

**Expected `/data` layout** (the files of the Alpha EMS integration, copied from HA `.storage`):

```
/data/ha_storage/alpha_ems_manager.<entry>.learning          # days {m, e, x, tz}, decisions {solve_ms, ...}
/data/ha_storage/alpha_ems_manager.<entry>.forecast.YYYY-MM  # issued load forecasts: s[] {iat, p[96], ...}
/data/ha_storage/alpha_ems_manager.<entry>.forecast_index    # per day sum {ps, as, ae, cf}
/data/ha_stats/*.csv + /data/mapping.json                    # optional: HA statistics CSV (twin.loaders mapping)
```

The nesting inside the store files was only known from a summary, so the loaders (`twin/private_data.py`)
*search* for the shapes: a mapping `date -> {m: [...]}`, a dict with a list `s` of `{iat, p}` (target day = the
nearest date-like ancestor key, `p` starts at local midnight of that day), a dict with `sum: {ps, as}`. Sources
form a registry (`private_data.SOURCES`); a `home-assistant_v2.db` reader is not implemented. The optional stats
CSV must map `load_kw`, `pv_kw` and a price column (the existing loader requires all three); where it has
`pv_kw` it replaces the modelled PV (reported as `measured+modelled`).

**What is simulated.** Quarters from `m` (Europe/Amsterdam -> UTC; `m` includes EV charging; `--ev-mode exclude`
subtracts `e`, spreading a daily number over the highest-load quarters). A day with fewer than 90 measured
quarters is excluded; runs of consecutive included days are simulated as separate segments (shorter than 3 days
dropped) and summed. Up to 8 missing quarters inside an included day are interpolated and the share is reported.
Prices and weather come only from the committed snapshots in `data/`; PV is **modelled** from irradiance.
Two load-forecast variants run on exactly the same period: `twin_forecast` (the twin's causal forecast with
synthetic per-issue errors) and `integration_forecast` (the forecasts the integration really issued: per decision
time the latest issue with `iat` <= now; the twin forecast only where no issue exists). Strategies that use no
forecast are run once and shared. All savings are SoC-adjusted (see "Accounting of the end SoC").

**What is written** (`/out`): `results.json` and `results.md` only. Per variant and strategy: net cost, savings vs
`no_battery`, % of PF savings, cycles, end SoC; a monthly breakdown (NOT SoC-adjusted, so only indicative; months with fewer than 5 included days are hidden and counted); MAPE and bias of the integration forecast per
month (vs actual incl. and excl. EV, and the integration's own `forecast_index`); solve-time median/p95/max;
coverage counts; a heating/cooling energy signature (`twin/signature.py`: `load = base + h*max(0,Tb_h-T) + c*max(0,T-Tb_c)` on daily load excl. EV vs daily mean temperature; coefficients, balance temperatures, R2, days, in-sample and leave-one-out MAPE, next to the integration forecast's daily MAPE on the same days; aggregates only); the sha256 of every input file (by role, not by name), of the public snapshots, and the git commit.

**Privacy guarantees.** No network code is used (a test runs the whole entry point with sockets disabled). Only
aggregates are written: an output guard rejects lists longer than 24 values (of any type) and any `sensor.` string, and
a test asserts that no per-quarter array, per-day date or sensor string occurs. The guard also rejects any Home Assistant entity-id token (`domain.object_id`). Key names from the private stores are
reported only if they are on an allow-list (`iat n h p f ctx fp mv mp s`); every other key is only counted. Entity ids, sensor names,
addresses and the forecast `bd` field are never read into results. Log lines carry counts and key names only.
`--out` is refused inside any git work tree. The results are private: never commit them (the repository is public).
`tests/fixtures/private_like/` is SYNTHETIC (generated by `generate.py` from invented numbers).

## Private group-meter analysis (orchestrator)

`python -m twin.private_groups` reads an HA history CSV (`entity_id,state,last_changed`, UTC, `state` = power in
W) of two electricity sub-meter sensors and writes AGGREGATES only. It is meant to run offline in an isolated,
read-only container; nothing per day, per quarter or per entity id is written.

```
python -m twin.private_groups --data /data --history /data/ha_history/ha-history-kwh-meters-vermogen.csv --out /out --meter-totals 1585.4,2864.3
```

Flags: `--history` (required), `--out` (required; refused inside a git tree), `--data` (optional; root with
`ha_storage/`, gives the household total per day), `--meter-totals A,B` (optional cumulative kWh meter
readings, in the order of the SORTED entity ids, i.e. A belongs to `group_1` and B to `group_2`), `--min-quarters` (90).

- **Loader** (`twin/group_meters.py`): streamed CSV; each state is a step function until the next row, resampled
  to time-weighted 15-minute means; a state is not held across a gap longer than 2 h (those quarters are missing
  and the share is reported). Entities become `group_1`, `group_2` by sorted entity id; the id is never printed.
- **Per group**: kWh per month (months with fewer than 5 included days hidden), integrated / cumulative meter
  total (may be <= 1, the counter starts at installation), share of the household total on common days, energy
  signature on daily kWh vs daily mean outdoor temperature (public snapshot, `twin/signature.py`), kWh per degree-day
  (reference 18 C) in 5 C bins (an electric intensity proxy, NOT a COP), energy share in four 6-hour blocks per
  season (no finer profile), the summer night test (22:00-07:00 energy on May-September days only, Tmax > 28 C vs Tmax < 24 C, with the day count of each set; with fewer than 5 days in either set it is reported as `insufficient` and not scored), and two separate seasonal responses (heating slope below Tb on October-April days, cooling slope above Tb on May-September days; evidence only, not scored).
- **`aircon_group_guess`**: `group_1`, `group_2` or `undetermined`. Rule: per group +1 for R2 >= 0.3, +1 for a large
  fitted temperature response (10 K heating plus 5 K cooling >= 25 % of the base), +1 for a night ratio hot/cool
  >= 1.25 (May-September, >= 5 days each, else not scored); the best group wins with >= 2 points and a lead of >= 1. The evidence numbers are in the output.
- **Output** (`/out`): `results_groups.json` and `results_groups.md`, with the sha256 of the history CSV, the weather
  snapshot and the `ha_storage` files, and the git commit (`unknown` without git). Everything passes
  `check_group_output`: the entity-id pattern guard, lists <= 24 items, no dates or clock times, no real entity id.
- **Fixture**: `tests/fixtures/private_like/ha_history/` (synthetic, made by `generate_history.py`); tests in
  `tests/test_private_groups.py`.

## `ems_lp` forecasts: causality tests and the central / pessimistic pair

* `EmsLP` takes its load and PV forecast for decision time t from `Info.forecasts` (the per-issue
  model above, or real `IssuedForecasts` when the frame carries them) through
  `EmsLP.forecast_arrays`; there is no second forecast path and `forecast.py` is unchanged.
* `tests/test_ems_forecast_causal.py` checks the arrays `EmsLP` receives: mutating load, spot (and,
  for static PV columns, PV) values after t leaves them bit-identical, as do issues published after
  t; the PV model's forecast is a noisy copy of the synthetic PV truth by design, so only
  non-PV future values are mutated there. The forecast error std grows over the lead buckets
  0-6, 6-12, 12-24 and 24-36 h; consecutive issues are independent (checked per target quarter
  across seeds 0..199, since one seed gives a single strongly autocorrelated realisation); the same
  seed gives byte-identical arrays.
* `python -m twin.run --strategies no_battery,ems_lp ...` writes the central `ems_lp` run and an
  `ems_lp_pessimistic` run (PV and load error scales multiplied by `--pessimistic-scale`, default
  1.5) side by side under "ems_lp forecast sensitivity" in `summary.md`, and `forecast_label` in
  `summary.json`. The central run is labelled **upper estimate**: its synthetic errors are not fitted
  to a real forecaster. Read both numbers as a range; the pessimistic one can hide real gains.
  Frames with static forecast columns have no error model to scale, so no pessimistic run is made.
* Parameters in git are synthetic defaults; any real calibration stays outside git.

## Shielded EmsLP backtest on private data (`twin.ems_private_run`)

`python -m twin.ems_private_run --data <path> --out <dir> [--seed 42]` (or `TWIN_PRIVATE_DATA`) runs `ems_lp`,
the current-DP strategy and `self_consumption` on private data and writes only `ems_summary.json` to `--out`.
`--out` must be outside any git work tree (symlinks resolved) and outside the data directory; it is refused before
`--data` is opened. The result has a fixed key set (`ALLOWED_KEYS`): per strategy the total, the SoC-adjusted total,
the end SoC, the pessimistic delta (and the LP objective for `ems_lp`), up to 12 month rows (month index, days, net
cost; thin months hidden), and the sha256 of every input. It passes `private_run.check_output` before anything is
created. This note contains no figures; never commit a real output.

## Contract comparison on private data (`twin.contract_private_run`)

`python -m twin.contract_private_run --data <path> --contracts <path>/contracts.json --out <dir> [--seed 42]`
(or `TWIN_PRIVATE_DATA`) runs every contract through the twin simulator (`ems_lp`) and writes only
`contract_summary.json` to `--out`. `--out` follows the same rules as above (outside any git work tree and outside
`--data`, refused before `--data` is opened). `--contracts` is a private JSON file below `--data` that never goes into
git: a list of at most 12 objects whose keys are `TariffParams` field names, for example (invented values):

```json
[
  {"import_markup_eur_kwh": 0.02, "energy_tax_eur_kwh": 0.09, "vat": 0.2},
  {"import_markup_eur_kwh": 0.05, "export_markup_eur_kwh": 0.01, "net_metering": true}
]
```

Unknown keys or wrong value types are refused naming the contract index only. The result (schema version 2) holds per
contract its index, the total on the base frames and the total on the pessimistic frames, plus the sha256 of the five
inputs (`prices`, `load`, `pv`, `config`, `contracts`). The same seed gives byte-identical output.

## Outage simulation on a private snapshot

`python -m twin.outage_private_run --data /inputs/<folder> --out /out` runs the outage simulation over a
read-only snapshot folder (`states.json`, `history.json`, `statistics.json` and a `roles.json` that maps four
roles to entities; see the module docstring) and writes `outage_summary.json`: monthly aggregates of mode hours,
the sha256 of each input, thin groups hidden. `--out` must lie outside any git work tree and the data folder;
`--data` defaults to `TWIN_PRIVATE_DATA`. The synthetic fixture is `tests/fixtures/outage_snapshot/`.

## Audit of EMS decisions on a private snapshot (`twin.audit_private_run`)

```
python -m twin.audit_private_run --data /data --out /out --terms /terms.json
```

`--data` is a read-only snapshot directory (schema in `twin/audit_loader.py`), `--terms` the supplier terms JSON
(see `terms.example.json`), both outside the repo. `--out` is refused before anything is read or written when it is
inside a git work tree or inside `--data`. Without `--terms` only `audit_load_summary.json` (counts and aggregates,
checked by `check_output`) is written.

With `--terms` the tool also writes a daily report, `report.json` and `report.md`: per day the actual cost, the
hindsight optimum and the self-consumption baseline with the result against each, the costly quarters (regret above
`COSTLY_REGRET_EUR`) each in one class, the totals per class and the forecast uncertainty per track (PV, load, price,
EV). The class rules are ordered and documented in `twin/audit_classify.py`; the thresholds are named constants. Optional
diagnostics columns carry the forecasts (`pv_forecast_kwh`, `load_forecast_kwh`, `ev_forecast_kwh`, `ev_kwh`,
`price_forecast_eur_kwh`); a missing forecast never produces an error class. Prices: the annual netting cap in 2026,
per quarter from 1 January 2027, as in the price step.

The report holds per-quarter values by design, so it is private data: `check_output` is not used on it. Its only
protection is the destination guard (`refuse_out`) in `write_report`, which is tested to write nothing on refusal.
Never copy the report into the repo.
