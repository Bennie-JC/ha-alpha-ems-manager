# Causal planner variants (horizon x trade margin), 2026 under the 2027 rules

**Not official figures: a sensitivity of the causal J_causal planner.** The
official figures stay those of `combined.md` (J_causal 822.68, S3 827.42, J_perfect 667.20 EUR).

J_causal today plans with a 48 h horizon, re-plans every hour and has no
trade margin (0 EUR/kWh: its LP has no hurdle term). `h48-m000` is
J_causal itself; baseline check (h48-m000 minus the official J_causal): +0.00 EUR.

Net cost in EUR over the whole single trace (2026-01-01 to the last
official quarter on 27 Dec, hard end SoC = start SoC), wear included.
Cycles = DC throughput / (2 x capacity). Grid-charge cycles = equivalent
full charges from the grid (charge minus the PV used, the base of the
margin): how much the planner trades, as a count, not an energy amount.

| Variant | Horizon | Margin EUR/kWh | Total | vs J_causal | vs S3 | vs J_perfect | Wear EUR | Cycles | Grid-charge cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| h24-m000 | 24 h | 0.00 | 824.68 | +2.00 | -2.74 | +157.48 | 152.39 | 156.3 | 81.6 |
| h24-m002 | 24 h | 0.02 | 813.50 | -9.19 | -13.93 | +146.29 | 139.24 | 142.8 | 51.5 |
| h24-m005 | 24 h | 0.05 | 823.22 | +0.54 | -4.20 | +156.02 | 126.64 | 129.9 | 33.5 |
| h48-m000 | 48 h | 0.00 | 822.68 | +0.00 | -4.74 | +155.48 | 151.19 | 155.1 | 80.4 |
| h48-m002 | 48 h | 0.02 | 810.47 | -12.22 | -16.96 | +143.26 | 137.91 | 141.5 | 50.0 |
| h48-m005 | 48 h | 0.05 | 819.61 | -3.07 | -7.81 | +152.41 | 126.19 | 129.4 | 33.2 |

## Monthly net cost (EUR)

December is partial (to 27 Dec). Months are a reporting split of the one
trace (no reset at month borders).

| Month | h24-m000 | h24-m002 | h24-m005 | h48-m000 | h48-m002 | h48-m005 |
|---|---:|---:|---:|---:|---:|---:|
| 2026-01 | 158.66 | 159.29 | 160.50 | 158.56 | 158.98 | 160.30 |
| 2026-02 | 110.76 | 110.70 | 111.01 | 110.69 | 110.70 | 110.97 |
| 2026-03 | 24.86 | 23.60 | 24.49 | 24.72 | 23.39 | 24.03 |
| 2026-04 | -48.28 | -48.36 | -47.70 | -48.30 | -48.51 | -47.88 |
| 2026-05 | -11.47 | -12.69 | -12.42 | -11.45 | -12.54 | -12.29 |
| 2026-06 | -19.38 | -20.65 | -20.28 | -19.83 | -21.11 | -20.87 |
| 2026-07 | 0.84 | -2.43 | -0.97 | 0.53 | -3.12 | -2.40 |
| 2026-08 | 0.36 | -2.48 | -2.15 | 0.36 | -2.40 | -1.65 |
| 2026-09 | -4.03 | -5.10 | -3.43 | -4.20 | -5.30 | -3.45 |
| 2026-10 | 104.85 | 104.51 | 105.58 | 106.46 | 104.42 | 105.04 |
| 2026-11 | 269.46 | 269.46 | 268.62 | 267.18 | 268.93 | 268.21 |
| 2026-12 | 238.06 | 237.65 | 239.96 | 237.96 | 237.02 | 239.60 |

## Monthly difference to the official J_causal (EUR)

| Month | h24-m000 | h24-m002 | h24-m005 | h48-m000 | h48-m002 | h48-m005 |
|---|---:|---:|---:|---:|---:|---:|
| 2026-01 | +0.10 | +0.74 | +1.95 | +0.00 | +0.42 | +1.74 |
| 2026-02 | +0.08 | +0.02 | +0.32 | +0.00 | +0.02 | +0.28 |
| 2026-03 | +0.14 | -1.13 | -0.23 | +0.00 | -1.33 | -0.69 |
| 2026-04 | +0.02 | -0.06 | +0.60 | +0.00 | -0.21 | +0.41 |
| 2026-05 | -0.02 | -1.24 | -0.96 | +0.00 | -1.09 | -0.84 |
| 2026-06 | +0.45 | -0.83 | -0.45 | +0.00 | -1.28 | -1.05 |
| 2026-07 | +0.31 | -2.97 | -1.50 | +0.00 | -3.65 | -2.93 |
| 2026-08 | -0.00 | -2.84 | -2.51 | +0.00 | -2.76 | -2.01 |
| 2026-09 | +0.17 | -0.91 | +0.76 | +0.00 | -1.10 | +0.75 |
| 2026-10 | -1.61 | -1.95 | -0.88 | +0.00 | -2.04 | -1.41 |
| 2026-11 | +2.27 | +2.28 | +1.43 | +0.00 | +1.75 | +1.03 |
| 2026-12 | +0.10 | -0.31 | +2.00 | +0.00 | -0.95 | +1.64 |

## Checks per variant

| Variant | End SoC - start SoC | Re-plans | Hard-end fallbacks (equal/equal, equal/tank min, SoC min) |
|---|---:|---:|---|
| h24-m000 | +0.0e+00 | 8729 | 64 / 32 / 0 |
| h24-m002 | +0.0e+00 | 8729 | 64 / 32 / 0 |
| h24-m005 | +0.0e+00 | 8729 | 64 / 32 / 0 |
| h48-m000 | +0.0e+00 | 8801 | 160 / 32 / 0 |
| h48-m002 | +0.0e+00 | 8801 | 160 / 32 / 0 |
| h48-m005 | +0.0e+00 | 8801 | 160 / 32 / 0 |

Floor, the by-date reserve (both read from the calibration file) and the
AC port are asserted on every executed quarter
(`run_joint.check_battery`); the boiler tank,
element power and legionella cycles by `run_joint.check_flex`. A variant
that broke one would have aborted the run.

## Assumptions

- Planner: `runners/run_joint.py` `run_causal`, unchanged (forecasts,
  `PriceView` causality, terminal value, hard end, executor physics). Only
  the horizon argument and, for a margin above 0, the LP differ.
- Prices: only through `PriceView`: day-ahead visible from 13:00 local, a
  quarter not yet published gets the persistence price (same quarter on the
  latest published day); the real price never enters a plan. A 48 h
  horizon therefore sees at most the published day-ahead plus persistence.
- Margin: production `hurdle_eur_kwh` semantics, a planning cost on
  `grid_charge >= charge - pv_used`; never part of the reported cost.
- Tariffs, VAT, the tax reduction (x (1 + VAT), as
  `ems/comparison/simulator.py`) and wear (full rate per DC kWh
  discharged) as `run_joint.joint_row` and `run_benchmark`.
- EV not modelled (no energy sensor); airco in the base load.
- Period: the current private statistics snapshot runs a few hours past
  the official trace end. The merged gap-model bundle is cut (outside
  git) at the last official quarter, 2026-12-27T15:45Z, so every variant
  runs on the same trace as the official figures (S3 reproduces 827.42
  and h48-m000 J_causal 822.68 EUR on it).

## Inputs (sha256)

- calibration `config/calibration.2026.json`: `1c265280e210803767d3c1f2f32da7a43cc945d39ea6d0833dc0cf3ea40638ff`
- prices `prices/prices_nl_2026_q.csv`: `045739d4ce60da65c18af0015ea17f090cfa3c82ffa8368a760a79cedcd50144`
- bundle (private, outside git; merged gap-model bundle cut at the official trace end): `40c078a4b1bcaaad7fc8cf4009de675e678a9ae790218cc15e4772a2b8cb7d28`
- `run_joint.py` at run time: `1072f0d94b132ffd57819979fd51f4e4e7bcfb35679cd6ac309da0a10f1e48c3`
- `scripts/causal_variants.py` at run time: `82401b3fdb612eeff033791d58f3e374a4cd0ec9c73464f42e61cc7251c9f13d`
- official `results/joint.json`: `0661dfb8ef154b5b45d1577ef9775bf42c7e3383528c3c4b902349e013767388`
- official `results/s3.json`: `b5fedaaaac964dc599d30bf1eeb4879b3a8df16ca662c90c2582d95b9cb47954`
