# Price scenarios A-E: ems_lp, self-consumption and perfect foresight at two wear levels

Aggregates only (public Dutch day-ahead prices and De Bilt weather in `data/`, synthetic household
profile; calibration `none/example`, `external_files_sha256 == "none"` in every committed `summary.json`).
Results: `results/price-scenarios/<A..E>/deg<0.01|0.07>/`, each holding exactly `summary.json`,
`summary.md` and `timings.json` (`daily.csv` and `REPORT.md` were deleted after each run).

## Setup

- Command per run (10 runs, by hand, in parallel shells; a directory that already held a `summary.json` was skipped):
  `python -m twin.run --data nl-real --year 2025 --scenario 2027 --capacity-kwh 10 --power-kw 5 --seed 42
  --degradation-eur-kwh <0.01|0.07> --price-scenario <A..E> --strategies no_battery,self_consumption,ems_lp,perfect_foresight_lp
  --out results/price-scenarios/<A..E>/deg<wear>`
- Flags from #156: `--price-scenario` (choices `A`-`E`, independent of `--scenario`, the 2026/2027 tariff). The
  transforms are in `twin/scenarios.py`; the runner records `price_scenario` in `summary.json`.
- The runner adds `ems_lp_pessimistic` (errors x1.5) next to `ems_lp`; it is reported in every run.
- Wear levels, EUR per kWh discharged DC (README "Degradation basis" defines the basis): `0.01` and `0.07` are
  the low and high end of the documented sensitivity range (`README.md`); the same values exist as
  `results/nl-real-2025-2027-deg0.01` and `-deg0.07`. The default 0.04 was not re-run.
- Seed: 42, passed explicitly. Only `summary.json` is deterministic; `summary.md` and `timings.json` hold
  wall-clock figures and are not claimed to be.
- No `--window` was used: every run covers 2025-01-01 to 2025-12-31 (35,040 quarters).
- `ems_lp` and `perfect_foresight_lp` carry the runner's `near-upper-bound` label (constant efficiencies,
  re-simulated on the twin's physics; not a proven bound).
- Savings are against `no_battery` of the same scenario; the total is the SoC-adjusted total
  (end SoC valued at the documented price, see the README accounting).

## Stage timings

Three batches (4 + 4 + 3 invocations). The two scenario C runs were later repeated (2 parallel invocations) after the grid exclusivity fix.
Wall clock per invocation was about 730-780 s with four in parallel on a 32-core machine, so one batch took about
12.5 minutes; the whole sweep about 40 minutes. Not determinism evidence. For scale: the 189 s / 35,040 solves
figure in `results/nl-real-2025-2027-issue/timings.json` (`mpc_lp.total_s` 189.11, `solves` 35040) is the
`mpc_lp` analogue; `ems_lp` was not measured there.

## Scenario C: grid import/export exclusivity in perfect_foresight_lp

Under scenario C (daily spread x1.5) the minimum spot price is -0.528 EUR/kWh, and in 4 quarters the import
price falls below the export price (import = (spot + 0.015 + tax) x 1.21, export = spot + 0.0182). With no grid
limit, buying and selling in the same quarter is an unbounded gain, so the first run of `perfect_foresight_lp`
failed with `HiGHS status: Unbounded`. The LP now adds one binary per step where import price < export price,
making grid import and export mutually exclusive in that step (big-M = the grid flow the balance can need:
load - pv plus the battery power bound). Other steps get no binary, so the model is unchanged there. In A, B, D
and E no quarter has import < export, hence their `perfect_foresight_lp` models and committed numbers are
identical and were not re-run; only the two C runs were re-run, now with all five entries
(`lp_simultaneous_steps` of the C PF run: 45 at wear 0.01, 0 at 0.07: simultaneous battery charge and discharge
that the existing relaxation collapses to the net setpoint, unrelated to the grid).

## Results (EUR per year; SoC-adjusted total, savings vs no_battery, full cycles)

| Scenario | Wear (EUR/kWh) | Strategy | SoC-adjusted total (EUR) | Savings vs no_battery (EUR) | Cycles |
|---|---|---|---|---|---|
| A | 0.01 | no_battery | 259.79 | 0.00 | 0.0 |
| A | 0.01 | self_consumption | 84.82 | 174.98 | 81.4 |
| A | 0.01 | ems_lp | -199.34 | 459.14 | 200.0 |
| A | 0.01 | ems_lp_pessimistic | -190.76 | 450.55 | 200.5 |
| A | 0.01 | perfect_foresight_lp | -218.86 | 478.66 | 200.3 |
| A | 0.07 | no_battery | 259.79 | 0.00 | 0.0 |
| A | 0.07 | self_consumption | 190.37 | 69.42 | 81.4 |
| A | 0.07 | ems_lp | 31.48 | 228.31 | 146.5 |
| A | 0.07 | ems_lp_pessimistic | 39.33 | 220.46 | 146.8 |
| A | 0.07 | perfect_foresight_lp | 5.08 | 254.71 | 147.6 |
| B | 0.01 | no_battery | 141.35 | 0.00 | 0.0 |
| B | 0.01 | self_consumption | 11.41 | 129.93 | 81.4 |
| B | 0.01 | ems_lp | -97.05 | 238.40 | 169.9 |
| B | 0.01 | ems_lp_pessimistic | -89.38 | 230.73 | 171.0 |
| B | 0.01 | perfect_foresight_lp | -118.22 | 259.57 | 171.6 |
| B | 0.07 | no_battery | 141.35 | 0.00 | 0.0 |
| B | 0.07 | self_consumption | 116.97 | 24.38 | 81.4 |
| B | 0.07 | ems_lp | 74.69 | 66.66 | 90.2 |
| B | 0.07 | ems_lp_pessimistic | 79.06 | 62.29 | 88.9 |
| B | 0.07 | perfect_foresight_lp | 53.94 | 87.41 | 95.6 |
| C | 0.01 | no_battery | 378.24 | 0.00 | 0.0 |
| C | 0.01 | self_consumption | 158.22 | 220.02 | 81.4 |
| C | 0.01 | ems_lp | -354.27 | 732.52 | 237.1 |
| C | 0.01 | ems_lp_pessimistic | -346.64 | 724.88 | 238.3 |
| C | 0.01 | perfect_foresight_lp | -378.48 | 756.72 | 237.0 |
| C | 0.07 | no_battery | 378.24 | 0.00 | 0.0 |
| C | 0.07 | self_consumption | 263.77 | 114.47 | 81.4 |
| C | 0.07 | ems_lp | -73.04 | 451.28 | 185.4 |
| C | 0.07 | ems_lp_pessimistic | -66.73 | 444.98 | 186.0 |
| C | 0.07 | perfect_foresight_lp | -103.63 | 481.88 | 187.4 |
| D | 0.01 | no_battery | 426.44 | 0.00 | 0.0 |
| D | 0.01 | self_consumption | 213.77 | 212.67 | 81.4 |
| D | 0.01 | ems_lp | -300.63 | 727.07 | 222.1 |
| D | 0.01 | ems_lp_pessimistic | -296.38 | 722.81 | 223.1 |
| D | 0.01 | perfect_foresight_lp | -311.54 | 737.97 | 222.6 |
| D | 0.07 | no_battery | 426.44 | 0.00 | 0.0 |
| D | 0.07 | self_consumption | 319.32 | 107.12 | 81.4 |
| D | 0.07 | ems_lp | -32.65 | 459.09 | 186.5 |
| D | 0.07 | ems_lp_pessimistic | -28.97 | 455.41 | 186.6 |
| D | 0.07 | perfect_foresight_lp | -46.26 | 472.70 | 187.5 |
| E | 0.01 | no_battery | 153.88 | 0.00 | 0.0 |
| E | 0.01 | self_consumption | -4.27 | 158.15 | 81.4 |
| E | 0.01 | ems_lp | -264.07 | 417.95 | 189.8 |
| E | 0.01 | ems_lp_pessimistic | -255.68 | 409.55 | 190.4 |
| E | 0.01 | perfect_foresight_lp | -288.27 | 442.15 | 191.9 |
| E | 0.07 | no_battery | 153.88 | 0.00 | 0.0 |
| E | 0.07 | self_consumption | 101.28 | 52.59 | 81.4 |
| E | 0.07 | ems_lp | -45.78 | 199.66 | 144.1 |
| E | 0.07 | ems_lp_pessimistic | -37.31 | 191.18 | 144.6 |
| E | 0.07 | perfect_foresight_lp | -73.33 | 227.21 | 143.7 |

## Reading the table

- Raising wear from 0.01 to 0.07 removes about 35-70 % of the savings of `ems_lp` (C 38 %, D 37 %, A 50 %,
  E 52 %, B 72 %) and cuts its cycles by about a quarter to a half; `self_consumption` is insensitive to wear
  (81.4 cycles everywhere), so its savings change only through the scenario.
- `perfect_foresight_lp` beats `ems_lp` by 11-28 EUR in the runs that have both; `ems_lp_pessimistic` is
  costlier than `ems_lp` by 4-9 EUR in the SoC-adjusted total. The strategies end the year at different SoC
  (`end_soc_kwh` is in each `summary.json`), which is why the SoC-adjusted total is the comparison basis.
- Results are reported as produced; no scenario or parameter was tuned.

## Synthetic sun week

A fully synthetic seven-day case for the multi-day question: a warm-up Friday, a negative-price weekend
(spot -0.08 EUR/kWh from 11:00 to 16:00), three sunny weekdays (midday spot 0.02) and one dark day (PV at
10 % of a sunny day). All numbers are invented and generic (4 kWp, clear-sky yield 5 kWh/kWp, load 0.4 kW plus
1.2 kW from 18:00 to 21:00, weekend load +10 %); no file is read and the calibration is `none`.

```
python -m twin.sun_week --out <dir> --seed 42
```

- Runs `no_battery`, `self_consumption`, `ems_lp`, `perfect_foresight_lp` and the mandatory
  `ems_lp_pessimistic` (forecast error scale 1.5). Forecast errors are causal, grow with the lead and are
  drawn independently per issue (the existing issue model of `twin.forecast`); the module raises when the
  pessimistic run is not possible.
- `summary.json` holds aggregates only: `total_cost_eur`, `end_soc_kwh`, `soc_adjusted_total_eur`,
  `lp_objective_eur` (LP strategies only), `seed` and `calibration`. Compare strategies on the SoC-adjusted
  total, since they end the week at different SoC. Only the `perfect_foresight_lp` entry carries the label key:
  `upper-bound` when every check passes, otherwise `near-upper-bound`.
- A week is short: the figures illustrate the multi-day effect and are no savings claim. Results are only
  meaningful for the multi-day question once the LP handles negative prices (P-170) and has a terminal value
  (P-193); until then they show the current LP, not the intended one.

Note: the numbers above were computed from `results/`, which was generated with other battery defaults and is not regenerated.
