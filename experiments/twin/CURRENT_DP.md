# current_integration — the production planner run offline in the twin

Step 3 of issue #2. Strategy `current_integration` (`twin/strategies/current_dp.py`) calls the
production DP `economic.solve` of `custom_components/alpha_ems_manager` at every quarter and maps
its first interval to a twin battery setpoint. Nothing under `custom_components/` is modified or copied.

## Reproduce

```bash
cd experiments/twin && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
python -m pytest -q
# one sample week (about 16 min: ~1.4 s per DP call, 672 calls); repeat for the four windows below
python -m twin.run --data synthetic --year 2025 --scenario 2027 \
    --strategies no_battery,self_consumption,perfect_foresight_lp,current_integration \
    --window 2025-01-13:2025-01-19 --out results/synthetic-2027-current/sample-weeks/defaults/2025-01-13/
# discretisation (DP vs LP, perfect foresight, single days)
python -m twin.strategies.current_dp --out disc.json [--bucket-kwh 0.1]
# replan every quarter vs every 4th, on two weeks
python -m twin.strategies.current_dp --replan-check 2025-06-02:2025-06-08,2025-01-13:2025-01-19
```

Windows: 2025-01-13:2025-01-19, 2025-04-14:2025-04-20, 2025-07-14:2025-07-20, 2025-10-13:2025-10-19.
`summary.json` records `external_files_sha256` (`"none"`: synthetic data, no calibration file).
`timings.json` (wall clock, DP call mean/p95) is the only non-deterministic file.

## Flags (defaults = production defaults)

`--dp-min-trade-gain 0.10` (EUR/run, `const.py:2144`), `--dp-degradation-eur-kwh 0` (DP throughput
cost, `const.py:2203`; independent of the twin's `--degradation-eur-kwh` accounting),
`--dp-round-trip-percent 90` (split evenly), `--dp-grid-charge-margin 0`, `--dp-no-grid-charge`,
`--dp-no-export` (production ships both OFF; the twin default is both ON),
`--dp-forecast-days 7`, `--dp-replan-every 1` (production, used for the sample weeks).
SoC floor 20 %, bucket from production `select_bucket_kwh` (0.2635 kWh for a 10 kWh pack).

## The shim (`twin/integration_shim.py`), approach (a)

Registers bare stub modules `custom_components` and `custom_components.alpha_ems_manager` in
`sys.modules` with `__path__` at the real directory, so `__init__.py` never runs and the real
`economic`, `battery`, `simulation`, `reserve`, `const` load. `simulation.py` imports `storage.py`,
which imports Home Assistant; only if `homeassistant` is not importable, exactly two names are stubbed:
`homeassistant.core.HomeAssistant` and `homeassistant.helpers.storage.Store` (never used on our path).

## Inputs rebuilt at decision time (same call pattern as `coordinator._solve_economic` / harness)

| Input | Source in the twin |
|---|---|
| prices | `info.known_prices()` (day-ahead, published 13:00); intervals beyond it are unpriced `IntervalPrice()`, so the solve horizon = production's priced prefix |
| load forecast | frame column `load_forecast_kw` if present, else same-quarter-of-day mean of the last 7 days of `info.history()` (strictly past rows); no history yet: the live reading |
| PV forecast | `pv_forecast_kw` if present, else the same causal profile (a weak proxy for a real PV forecast) |
| SoC | `state.soc_kwh` |
| demand horizon | priced intervals + 96 (production's forecast outlives the prices; feeds the reachability reserve and `post_horizon_window`) |
| reserve | production reachability: `build_reserve_reachable` twice with `uncertainty_margin` |
| terminal value | `edge_value_eur_per_kwh`, `edge_creditable_energy_kwh`, `post_horizon_window` -> `TerminalValue` |
| permitted actions | discharge, curtail, + charge / export per flags |

## Mapping plan -> setpoint (production execution rules)

* `charge` (grid purchase): constant AC charge power of the planned energy, capped so grid import
  never exceeds the planned import of the quarter, using the live meter reading (the 60 s loop may
  only reduce import, never add it; never negative).
* `export`: constant battery discharge power of the planned battery energy.
* every other action (hold, discharge = serve-load, curtail, idle): **no command**; the inverter's own
  self-consumption runs (`pv - load - standby`, same as the `self_consumption` strategy).
* Re-planning only at quarter boundaries (or every N-th with `--dp-replan-every`).

## Simplifications versus production (where the twin is NOT faithful)

1. **One solve instead of `build_outcome`'s passes.** Only the "desired" solve is run, with
   `forecast_risk=None`: no export-permission gate, no survival curves, no anti-churn head bump
   (production passes a measured `ForecastRisk`, unavailable here). The coverage / relaxed passes
   only produce labels. `mae_kwh_per_interval=None` (no forecast-error margin).
2. `head_run_state` is idle every solve (production reports the real Stage-B state), so a run in flight
   pays `min_trade_gain` again at each re-plan.
3. `ambient_self_consumption` is modelled only when export is disabled (production's default rule).
4. **Forecasts**: production uses learned household load slots and an external PV forecast; the twin
   uses a 7-day same-slot mean for both (no PV forecast in the synthetic frame). This is the largest
   source of divergence. No price forecasts beyond the day-ahead horizon (production may use them).
5. **Execution**: production runs a rolling controller over energy targets with a dispatch power step,
   deadband and dead-man timer (`execution.py`, `dispatch.py`); the twin applies constant power per
   quarter. A planned `charge` quarter with PV surplus is capped by planned import only.
6. The DP believes a flat 90 % round trip (0.9487 each way); the twin's physics has banded
   efficiencies (0.89/0.94) and a 40 W standby that the DP does not model. The mismatch is real in
   production too but its size here is an assumption of the twin.
7. A full year was NOT run: one DP call is ~1.4 s here (a quarterly year is ~35k calls, ~14 h; an
   hourly-replan attempt of ~3 h was lost to a sandbox restart). Four sample weeks instead. Re-planning
   every 4th quarter vs every quarter on two weeks (`replan_sensitivity.json`, total EUR): summer
   -1.41 vs -1.16; winter 22.38 vs 22.14, i.e. +-0.25 EUR/week either way.
8. Charging/export enabled by default in the twin (production default: off). Bucket choice, floor,
   efficiency split, gains and costs are production values.
9. The twin's synthetic 2027 tariff has no net metering and no sub-quarter dynamics.

## Discretisation measurement (DP vs perfect-foresight LP)

Open-loop, true load/PV, same constant one-way efficiency sqrt(0.9) in DP and LP, `min_trade_gain` 0,
no throughput cost, no standby, flat floor reserve instead of reachability, no terminal credit, start
SoC = floor (20 %) = terminal floor; the DP plan is replayed in the twin simulator, so both are costed by the
same accounting (the DP's own plan cost matches the replayed cost within ~0.01 EUR). Gap = DP - LP total
cost, EUR/day, and as % of the LP's savings versus `no_battery`. Four synthetic days.

| Bucket kWh | Day | LP € | DP € | DP − LP € | % of LP savings |
|---|---|---|---|---|---|
| 0.2635 (production) | 2025-01-15 | 1.2851 | 1.6622 | +0.3772 | 46.6 |
| | 2025-04-10 | 0.4654 | 0.7668 | +0.3014 | 41.8 |
| | 2025-06-18 | -1.8182 | -1.6670 | +0.1512 | 14.9 |
| | 2025-10-08 | -0.0831 | 0.2206 | +0.3037 | 34.0 |
| 0.10 | 2025-01-15 | 1.2851 | 1.4309 | +0.1458 | 18.0 |
| | 2025-04-10 | 0.4654 | 0.5891 | +0.1237 | 17.2 |
| | 2025-06-18 | -1.8182 | -1.7544 | +0.0639 | 6.3 |
| | 2025-10-08 | -0.0831 | 0.0348 | +0.1179 | 13.2 |
| 0.05 | 2025-01-15 | 1.2851 | 1.3497 | +0.0647 | 8.0 |
| | 2025-04-10 | 0.4654 | 0.5289 | +0.0636 | 8.8 |
| | 2025-06-18 | -1.8182 | -1.7833 | +0.0349 | 3.4 |
| | 2025-10-08 | -0.0831 | -0.0223 | +0.0608 | 6.8 |

Mean at the production bucket: +0.28 EUR/day (about 34 % of the LP's savings); it falls roughly in
proportion to the bucket size, so most of the gap is lattice discretisation (a pack-state lattice,
single direction per quarter, whole-bucket moves against quarter loads of 0.1-0.4 kWh), not
economics. The first part of the gap that does not vanish at 0.05 kWh (3-9 %) is the single
direction per interval. Raw files: `results/synthetic-2027-current/discretisation_*.{md,json}`.

## Results: four sample weeks, scenario 2027, production defaults, quarterly re-planning

Savings are versus `no_battery` on Total (net cost + the twin's 0.04 EUR/kWh degradation accounting;
the DP itself has throughput cost 0, as in production). End-of-week SoC is not corrected: all
strategies start at 50 % SoC. Files: `results/synthetic-2027-current/sample-weeks/defaults/<week>/`.

| Week | self_consumption € | perfect_foresight_lp € | current_integration € | CI % of PF | CI cycles (PF) |
|---|---:|---:|---:|---:|---:|
| Jan 13-19 | 0.34 | 2.03 | **-1.74** | -86 % | 3.5 (1.9) |
| Apr 14-20 | 2.20 | 2.62 | 2.05 | 78 % | 3.0 (2.1) |
| Jul 14-20 | 0.10 | 3.02 | 2.09 | 69 % | 4.5 (3.8) |
| Oct 13-19 | 1.69 | 1.51 | **-0.39** | -26 % | 2.5 (1.6) |

(The full table per week, including `self_consumption`, import/export kWh, is in each `summary.md`.)

**Finding:** with the production defaults (no degradation cost in the DP) and the twin's 0.04 EUR/kWh
degradation accounting, `current_integration` cycles about 1.2-1.9x as much as the oracle and in winter/autumn
loses to `no_battery` on Total in January and October, and to `self_consumption` in three of four weeks (only July is better); in January it still saves 1.31 EUR of net grid cost before degradation. Part of this is the causal
7-day-profile forecast (see simplification 4), part is the 5 % per-direction loss the DP believes
versus the twin's banded efficiencies. Quantifying each part is open.

DP runtime per decision: mean 1.45 s, p95 2.4 s (max 3.3 s) on this shared sandbox
(`timings.json` of each week; pure-Python DP, horizon 50-100 priced intervals).

## Open / not done

* Configuration B (min_trade_gain 0.20, grid_charge_margin 0.05) was not run (time box).
* `mpc_lp` is not on this branch (step 2 lives on `agent/exp-twin`), so it is not in the comparison.
* No full-year run; "SoC-adjusted" savings not computed (all strategies start at 50 % SoC; end SoC not equalised).
* Discretisation was measured on 4 single days only.

Note: the numbers above were computed from `results/`, which was generated with other battery defaults and is not regenerated.
