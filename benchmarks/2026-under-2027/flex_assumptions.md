# Benchmark 2026-under-2027: EV and boiler flexibility models

Hand-written (unlike `assumptions.md`, which is generated). Code: `scripts/flex_loads.py`
(models), `scripts/run_flex_baseline.py` (measured baseline per month). Tests:
`tests/test_flex_loads.py`, `tests/test_flex_baseline.py`. Specifications (battery,
power, window, tank, temperatures, COP) come from the private calibration file
(`flex` section, `--calibration`); git only holds generic example values in
`config/calibration.example.json`.

## Commands

```
pytest -p no:cacheprovider -o addopts="" benchmarks/2026-under-2027/tests/test_flex_loads.py benchmarks/2026-under-2027/tests/test_flex_baseline.py
python benchmarks/2026-under-2027/scripts/run_flex_baseline.py --bundle OUT_DIR/bundle_15min.csv --calibration PRIVATE_CAL.json --out RUN_DIR --jobs 4
```

Needs `highspy` and `numpy`. `RUN_DIR` gets `flex_baseline.json`, `.csv` and `.md`
(aggregates only, checked with `check_sim_output`). One run takes seconds.

## What is measured and what is simulated

- Measured: the hourly statistics of the EV and boiler energy counters, spread flat
  over the four quarters of the hour (no sub-hour timing exists). Cost = kWh x the
  2027 all-in import price of that quarter (same tariff code as the runner).
- Simulated ("flex"): the same energy need scheduled at minimal cost by an LP.
- Months before a sensor existed are `n/a` (no measurement, nothing simulated).
  Months in which a sensor started mid-month carry a note; the days before it count 0.
- Cost is gross: PV that covers the load and the home battery are not netted.

## Model assumptions

- EV: a charge day runs 12:00 to 12:00 local. The need of a day is its measured energy
  (days below `min_session_kwh` are noise), capped at `battery_kwh x target_soc`
  (clipped energy is reported). The car is plugged in from `plugin_hour` and charging
  must stop at `min(stop_hour, departure_hour)`. Measured energy outside that window
  is reported (`ev_outside_window_kwh`) and is moved into the window by the model: it
  overstates flexibility when the real car charged there for a reason the model does
  not know. The measured EV data contradicts the spec's charge stop: part of the
  measured EV energy was charged after the stop time. The model cannot reproduce that
  energy inside the window, so the flexible EV cost (Table A of the deliverable, spec
  as given) is overstated; read it together with the sensitivity run without the
  stop. Charger power is `max_kw` flat. Departure SoC is not modelled beyond the
  target cap; arrival SoC is unknown.
- Boiler: thermal capacity `V x 4.186/3600 x (t_max - t_min)`; the comfort band is
  that tank energy range. Daily heat draw = measured electric energy x COP minus the
  constant standing loss, spread over the day with an hourly profile (generic
  default). The COP, loss and profile are assumptions (no heat meter). The tank starts
  and ends at `tank_start_frac` (equal start and end state), so a month delivers the
  measured heat; electric energy equals the measured energy except for the
  legionella correction.
- Legionella: one cycle per ISO week of `legionella_kwh` electric energy
  (default `V x cp x (t_legionella - t_max) / legionella_cop`), taken out of the
  measured weekly energy and scheduled again once, in the quarters of that week inside
  the horizon. A week belongs to the month that holds its Thursday, so no week is
  counted twice; a week without measured boiler energy has no cycle. The cycle is a
  pure extra load (its heat is not stored in the comfort band).
- Shared limits: EV + boiler + base load within the grid limit from the private calibration per
  quarter; boiler element power `element_kw`.
- Soft constraints: unmet EV need, comfort draw and legionella are penalised at
  1000 EUR/kWh and reported as shortfall (kWh), never hidden.
- Battery: the models never discharge the home battery and write no inverter register
  (`battery_discharge_kwh == 0`, `register_writes == ()`, asserted). For the joint
  strategy `battery_available_to_flex_kwh` gives the energy above the reserve (the
  reserve lies at or above the hard floor).
- Exclusion: with a `blocked` mask (quarters in which the battery charges from the
  grid) the loads are shut unless the all-in import price is negative
  (`may_overlap_grid_charge`). Whether that overlap is net cheaper is decided by the
  joint strategy (S6), not here.
- Simplifications that can overstate flexibility: perfect foresight of the need and of
  prices inside the month; no EV arrival-time uncertainty; no tank stratification.
