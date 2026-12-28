# Value of flexible EV charging and airco use (EUR/yr)

Status: **NON-FINAL model result.** The official figures stay S3 = 827.42 EUR and
J_causal = 822.68 EUR (EV, boiler and airco as measured; hard end SoC
`--end-soc-frac 0.5`). The shifted-load runs below use the same planners, the same
canonical calibration (`config/calibration.2026.json`, kept outside git and read
via `--calibration` or `BENCH_CALIBRATION`, sha256 `1c265280e210…638ff`),
the same hard end SoC and the same 2027 tariffs (the tax reduction carries VAT as
`ems/comparison/simulator.py:315`, via the existing cost module). Data:
`flex_ev_airco.json`; script: `scripts/flex_ev_airco.py`; test:
`tests/test_flex_ev_airco.py`.

## Result (saving in EUR per year, positive = cheaper than the official run)

"Replanned" = the planner (S3, or the joint battery + boiler run J_causal) runs again
on the shifted house load; this is the figure to quote. "Direct" = the shifted load
priced at the 2027 import price with the battery left out: an UPPER bound (the
battery already earns part of the same price spread). Baselines in the same run:
S3 827.42, J_causal 822.68 (they equal the official figures).

| bound | measure | replanned S3 | replanned J_causal | direct (upper bound) |
|---|---|---|---|---|
| low | EV shift | 4.78 | 5.07 | 9.35 |
| low | airco shift | 1.72 | 1.69 | 7.57 |
| low | both | 6.25 | 6.46 | 16.92 |
| central | EV shift | 7.53 | 7.28 | 14.44 |
| central | airco shift | 7.16 | 7.38 | 23.27 |
| central | both | 15.19 | 15.11 | 37.71 |
| high | EV shift | 9.80 | 8.99 | 16.27 |
| high | airco shift | 7.26 | 7.11 | 32.39 |
| high | both | 17.67 | 16.54 | 48.67 |

Read it as: flexible EV charging and airco together are worth roughly 6 to 18 EUR
per year on top of the battery (central about 15), against 827 / 823 EUR per year of
total cost. Both loads are small in this household, so the value is small; it is a
bandwidth, not a point estimate.

## Assumptions per bound (`BOUNDS` in the script)

| bound | EV plug-in window around the measured charging span | airco |
|---|---|---|
| low | none: energy only re-spread inside the measured span | 1 h pre-shift, 10 % extra energy |
| central | 2 h before and 2 h after | 2 h pre-shift, 5 % extra energy |
| high | 6 h before and 6 h after | 2 h pre-shift, no storage loss |

* The statistics are hourly. The real plug-in and departure times are NOT known, so
  the EV window is an assumption; the energy of every charging session is conserved
  exactly and nothing is placed outside the window.
* A session is a run of charging quarters (gaps up to 1 h merged). A quarter holds at
  most the highest measured quarter of the charger, and never more than keeps the
  house load below the runner's plausibility ceiling.
* Airco energy is only moved EARLIER (pre-heating / pre-cooling, comfort kept), at
  most the window; a move happens only when it saves money. Greedy in time order: a
  lower bound of the optimum of this model.
* Shifts use the real day-ahead price (price-perfect). A causal shifter earns less.
* Only the part of EV or airco energy that the derived house-load counter really
  contains is moved (counter mismatch quarters are clipped first).
* Planner side: the forecaster (profile of earlier days) does NOT know the shift in
  advance, which understates the value; the "direct" column ignores the battery,
  which overstates it. The truth lies between the two.
* Annualisation: the EV and the airco are measured only from part of the year (before
  that the benchmark models house load and PV only). The saving over that window is
  scaled by 365 / measured days per measure. For "both" the interaction term is
  scaled with the airco factor. Seasonality is not corrected. The json holds the
  per-year savings only: the factor, the window savings and the window totals are
  left out, because together they reveal the number of measured days (household
  metadata, D-0488).
* Not diagnosed further: how much of the planner/direct gap is forecast mismatch and
  how much battery arbitrage that is lost.
* The airco mapping (two meters assumed to be the airco units) could not be confirmed:
  the day counters in the snapshot are empty, so the airco figure carries that risk.

## Reproduce

The statistics snapshot of the later run ends 6 hours after the official trace; the
bundle (outside git) is cut at the official trace end (`2026-12-27T15:45:00Z`),
which `prepare` does. Without the cut S3 is 828.38, with it 827.42.

    python benchmarks/2026-under-2027/scripts/build_bundle.py --data DATA --config IDS.json --out /scratch/private/bundle
    python benchmarks/2026-under-2027/scripts/model_gap.py fetch --out /scratch/gap/knmi_260.csv
    python benchmarks/2026-under-2027/scripts/model_gap.py run --bundle /scratch/private/bundle/bundle_15min.csv --weather /scratch/gap/knmi_260.csv --out /scratch/gap/model
    python benchmarks/2026-under-2027/scripts/flex_ev_airco.py prepare --bundle /scratch/gap/model/bundle_model_15min.csv --work /scratch/private/flex
    python benchmarks/2026-under-2027/scripts/flex_ev_airco.py run --work /scratch/private/flex --jobs 12
    python benchmarks/2026-under-2027/scripts/flex_ev_airco.py collect --work /scratch/private/flex --out /scratch/private/res --inputs INPUT_SHA256.json

(`--out` must be outside git; copy `flex_ev_airco.json` here. The three
`flex_ev_airco.py` steps need `BENCH_CALIBRATION` set or `--calibration <path>`.)
Official S3 command on the cut bundle: `runners/run_continuous_planner.py --bundle
<cut bundle> --calibration "$BENCH_CALIBRATION" --end-soc-frac 0.5`
(827.42). `run` is one short job per variant and kind, in parallel (about 11 minutes
for 20 jobs on 12 workers).
