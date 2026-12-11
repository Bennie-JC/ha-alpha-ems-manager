# current_integration — settings and discretisation vs the LP-based MPC

Question: how much of the gap between the production DP planner and the LP MPC closes by settings and
discretisation alone, and how does it compare with the AlphaESS default behaviour?
Data: `--data nl-real` 2025 (real day-ahead prices + weather, synthetic load), scenario 2027, 10 kWh / 5 kW,
twin degradation accounting 0.04 €/kWh DC, four weeks (13–19 Jan, 14–20 Apr, 14–20 Jul, 13–19 Oct 2025).
All strategies see the same windows and the same information (the frame's causal forecasts).
`self_consumption` is the **AlphaESS default self-use behaviour** (PV first into load and battery, discharge to the
load, never charge from the grid, never export from the battery). Savings = SoC-adjusted total vs `no_battery`
(`summary.json`, accounting block); "% of PF" = share of `perfect_foresight_lp` savings of the same week.

## Profiles (`--dp-profile`, `twin/strategies/current_dp.py::DP_PROFILES`; explicit `--dp-*` flags override)

| Profile | min_trade_gain | grid_charge_margin | throughput cost (AC, both dir.) | bucket | DP round trip |
|---|---|---|---|---|---|
| P0 `live` | 0.20 | 0.05 | 0 | production (0.2635 kWh) | 90 % |
| P1 `degradation` | 0 | 0.05 | 0.015 €/kWh | production | 90 % |
| P2 `fine` | 0 | 0.05 | 0.015 €/kWh | 0.10 kWh | 90 % |
| P3 `matched-eff` | 0 | 0.05 | 0.015 €/kWh | 0.10 kWh | 88 % (twin high band 0.94²) |

All: grid charge on, export on, SoC floor 20 %, 7-day history fallback forecasts as before.
**Bucket**: production's `select_bucket_kwh` is called as usual and `CurrentIntegration.reset` then overrides the
instance's `_bucket` before `ec.build_physics_table(..., bucket_kwh=...)`. Nothing in `economic` or `custom_components/`
is patched, so there is no global state to restore (tests assert the production bucket returns for the next strategy and
that `ec.select_bucket_kwh`/`ec.build_physics_table` are unchanged).

## Results (4 weeks)

### SoC-adjusted savings vs no_battery, € (% of PF)

| Strategy | 2025-01-13 | 2025-04-14 | 2025-07-14 | 2025-10-13 | Total |
|---|---|---|---|---|---|
| P0 live (quarterly) | -2.07 (-147 %) | +6.32 (87 %) | +3.43 (79 %) | +4.26 (66 %) | +11.94 (61 %) |
| P1 degradation (hourly) | -1.83 (-129 %) | +5.44 (75 %) | +2.63 (61 %) | +3.53 (55 %) | +9.77 (50 %) |
| P2 fine (hourly) | -1.50 (-106 %) | +6.00 (83 %) | +2.79 (64 %) | +4.29 (66 %) | +11.58 (60 %) |
| P3 matched-eff (hourly) | -1.62 (-115 %) | +6.07 (84 %) | +2.78 (64 %) | +4.26 (66 %) | +11.48 (59 %) |
| P1 degradation (quarterly) | -1.71 (-121 %) | +5.44 (75 %) | +2.61 (61 %) | +3.63 (56 %) | +9.97 (51 %) |
| self_consumption (AlphaESS default) | -0.88 (-62 %) | +4.59 (64 %) | +2.33 (54 %) | +4.36 (67 %) | +10.40 (54 %) |
| ems_lp | +0.95 (67 %) | +7.50 (104 %) | +4.76 (110 %) | +7.12 (110 %) | +20.32 (105 %) |
| mpc_lp | +0.95 (67 %) | +7.50 (104 %) | +4.76 (110 %) | +7.12 (110 %) | +20.33 (105 %) |
| perfect_foresight_lp | +1.41 (100 %) | +7.23 (100 %) | +4.32 (100 %) | +6.47 (100 %) | +19.43 (100 %) |

### Cycles / degradation € (twin accounting 0.04 €/kWh DC) per week, total

| Strategy | 2025-01-13 | 2025-04-14 | 2025-07-14 | 2025-10-13 | Total |
|---|---|---|---|---|---|
| P0 live (quarterly) | 3.3 / 2.83 | 3.7 / 3.21 | 3.8 / 3.27 | 3.6 / 3.09 | 14.4 / 12.40 |
| P1 degradation (hourly) | 3.7 / 3.22 | 4.2 / 3.66 | 5.0 / 4.32 | 3.7 / 3.15 | 16.6 / 14.36 |
| P2 fine (hourly) | 3.6 / 3.14 | 4.0 / 3.46 | 4.7 / 4.08 | 3.3 / 2.85 | 15.7 / 13.53 |
| P3 matched-eff (hourly) | 3.5 / 3.01 | 4.0 / 3.44 | 4.6 / 4.00 | 3.3 / 2.84 | 15.4 / 13.29 |
| P1 degradation (quarterly) | 3.7 / 3.16 | 4.3 / 3.68 | 5.0 / 4.32 | 3.6 / 3.14 | 16.5 / 14.29 |
| self_consumption (AlphaESS default) | 1.0 / 0.89 | 1.8 / 1.59 | 1.2 / 1.05 | 2.0 / 1.73 | 6.1 / 5.26 |
| ems_lp | 1.8 / 1.59 | 3.4 / 2.92 | 3.2 / 2.74 | 2.8 / 2.39 | 11.2 / 9.65 |
| mpc_lp | 1.8 / 1.59 | 3.4 / 2.92 | 3.2 / 2.74 | 2.8 / 2.39 | 11.2 / 9.64 |
| perfect_foresight_lp | 1.6 / 1.35 | 3.6 / 3.14 | 3.6 / 3.07 | 3.0 / 2.61 | 11.8 / 10.17 |

### DP runtime per call

| Profile | calls (4 weeks) | mean ms (per week) | p95 ms (per week) |
|---|---|---|---|
| P0 live (quarterly) | 2688 | 1694 / 1700 / 1779 / 1704 | 2689 / 2706 / 2845 / 2704 |
| P1 degradation (hourly) | 672 | 1900 / 1909 / 1906 / 1909 | 2986 / 2882 / 2898 / 2942 |
| P2 fine (hourly) | 672 | 11355 / 11419 / 11419 / 11426 | 18184 / 18423 / 18270 / 18278 |
| P3 matched-eff (hourly) | 672 | 18710 / 18681 / 18634 / 18599 | 33710 / 33825 / 32805 / 33747 |
| P1 degradation (quarterly) | 2688 | 3302 / 3337 / 3328 / 3310 | 5258 / 5423 / 5426 / 5338 |
| ems_lp | n/a | n/a / n/a / n/a / n/a | n/a / n/a / n/a / n/a |

### Share of the gap to mpc_lp / PF closed (totals)

- P0 live (quarterly): +11.94 € = 61 % of PF; 59 % of mpc_lp savings
- P1 degradation (hourly): +9.77 € = 50 % of PF; 48 % of mpc_lp savings
- P2 fine (hourly): +11.58 € = 60 % of PF; 57 % of mpc_lp savings
- P3 matched-eff (hourly): +11.48 € = 59 % of PF; 56 % of mpc_lp savings
- P1 degradation (quarterly): +9.97 € = 51 % of PF; 49 % of mpc_lp savings

End SoC (kWh) per strategy — savings above are SoC-adjusted, but note the large differences:

| Strategy | 2025-01-13 | 2025-04-14 | 2025-07-14 | 2025-10-13 |
|---|---|---|---|---|
| live | 9.5 | 9.2 | 11.7 | 6.6 |
| degradation | 9.5 | 6.1 | 5.9 | 6.1 |
| fine | 9.4 | 6.3 | 5.8 | 6.8 |
| self_consumption | 4.3 | 19.0 | 18.6 | 13.9 |
| mpc_lp | 4.3 | 19.0 | 19.3 | 18.5 |
| perfect_foresight_lp | 10.6 | 10.7 | 10.5 | 10.0 |
| matched-eff | 9.6 | 6.5 | 5.8 | 6.8 |
| degradation-quarterly | 9.4 | 6.1 | 6.0 | 6.1 |
| ems_lp | 4.3 | 19.0 | 19.2 | 18.5 |
| ems_lp_pessimistic | 4.3 | 19.0 | 19.3 | 18.5 |

New runs (seed 42, `end_soc_kwh` per strategy above): P3 `matched-eff` (hourly, 88 % DP round trip) is -1.62 / +6.07 / +2.78 / +4.26 € per week,
i.e. slightly below P2 fine (-0.10 € over four weeks), so matching the DP efficiency to the twin does not help here. A quarterly P1 gives
+9.97 € against +9.77 € hourly (+0.20 €), so most of the P0 → P1 loss is not hourly re-planning. `ems_lp` (+0.95 / +7.50 / +4.76 / +7.12 €) is the
LP of the EMS integration on the twin's frame with the central forecast; like `perfect_foresight_lp` it is a **near-upper-bound**
only (the LP's own physics, `bound_label` in `summary.json`), and it ends three weeks at 18–19 kWh against 10 kWh for PF, so the
SoC adjustment matters. `ems_lp_pessimistic` (forecast errors x1.5, auto-added by the runner) is reported next to it in each
`ems/<week>/summary.json` and in `REPORT.md`; its savings are +0.88 / +7.40 / +4.54 / +6.85 €. No job hit a time limit:
no row is `not run (time limit)`. The `ems_lp` runtime row is `n/a` because the ems runs have no `current_integration` timing.

Notes: P0 and the baselines re-plan every quarter. **P1 and P2 re-plan hourly** (`--dp-replan-every 4`) because of the
60-minute time box (P2 at 0.10 kWh needs ~11 s per call, 672 calls/week would take ~2 h). So P1 vs P0 mixes the
settings change with hourly re-planning; **P2 vs P1 is a clean bucket comparison** (both hourly). `mpc_lp` exceeds 100 %
of PF in three weeks: PF is the LP with perfect foresight at the twin's simplified physics, re-simulated on the true
battery, i.e. a near-upper-bound only (lesson e00413a1), and the weekly end SoC differs per strategy.

## What each step closes

Gap = `mpc_lp` − `self_consumption` = 9.93 € over the four weeks.
* AlphaESS default → P0 (live settings): +1.54 € (16 % of the gap). Production DP at live settings beats self-use in
  Apr/Jul, loses in Jan and Oct (SoC-adjusted).
* P0 → P1 (degradation cost, no trade gate, hourly replan): −2.17 €. Pricing degradation did not help here; part of it is
  hourly re-planning (a quarterly P1 recovers only +0.20 €, see Results), and it ends the weeks at lower SoC than P0.
* P1 → P2 (bucket 0.2635 → 0.10 kWh, both hourly): +1.81 €.
* P2 vs `mpc_lp`: 8.75 € behind; settings and discretisation alone do **not** close the gap (best DP = 60 % of PF
  and 57 % of mpc_lp). The remaining gap is the DP's cycling (14–17 cycles vs 11 for MPC), its forecast handling and
  the missing forecast-risk logic, not the grid.

## Runtime trade-off

DP call: production bucket ~1.7 s mean / ~2.7 s p95 (P0, this machine, 4 jobs in parallel; P1 hourly ~1.9 s), 0.10 kWh
bucket **~11.4 s mean / ~18.3 s p95**, i.e. ~6× slower for +1.81 € over four weeks (+0.45 €/week). A quarter-hourly
re-plan at 0.10 kWh would not fit in a 15-minute cycle comfortably on weaker hardware.

## Not run / limitations

* P3 matched-eff and a quarterly P1 were run on the four public weeks (see Results); jobs listed as not run (time limit) did not finish. **P1 and P2 are hourly** in the original table.
* Four synthetic-load weeks only; one seed; weekly results are noisy (Jan is negative for all DP profiles).
* The twin's forecast is not production's (production uses learned load slots and an external PV forecast).
* Only the desired solve (no forecast-risk passes, no export gate, no anti-churn), execution is constant power per quarter
  (see `CURRENT_DP.md`).
* Runtimes are wall clock on a shared machine; `timings.json` is the only non-deterministic file.

## Reproduce

```bash
python -m twin.run --data nl-real --year 2025 --scenario 2027 --capacity-kwh 10 --power-kw 5 \
  --degradation-eur-kwh 0.04 --seed 42 --strategies no_battery,self_consumption,mpc_lp,perfect_foresight_lp,current_integration \
  --window 2025-01-13:2025-01-19 --dp-profile live --out results/synthetic-2027-current/sample-weeks/live/2025-01-13/
# fine / degradation / matched-eff (hourly): add --dp-replan-every 4 (and --dp-profile <name>)
# degradation-quarterly: --dp-profile degradation without --dp-replan-every, --out .../degradation-quarterly/<week>/
# ems: --strategies no_battery,ems_lp --out .../ems/<week>/   (the runner adds ems_lp_pessimistic)
# table: python scripts/settings_table.py results/synthetic-2027-current/sample-weeks
```
Results: `results/synthetic-2027-current/sample-weeks/{live,degradation,fine,matched-eff,degradation-quarterly,ems}/<week>/` (the older `defaults/` dir is the earlier
synthetic-data run).

Note: the numbers above were computed from `results/`, which was generated with other battery defaults and is not regenerated.
