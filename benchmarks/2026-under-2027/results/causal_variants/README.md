# Causal planner variants: horizon x trade margin

**Not official figures.** A sensitivity of the causal J_causal planner (battery +
boiler, `runners/run_joint.py`). The official figures stay in `../MANIFEST.md`
(J_causal 822.68, S3 827.42, J_perfect 667.20 EUR).

- `causal_variants.md`: the table (year total, monthly totals, differences to
  J_causal, S3 and J_perfect, wear EUR, cycles, grid-charge cycles, checks,
  input sha256 values).
- `causal_variants.json`: the same in machine form; written by
  `scripts/causal_variants.py table` and checked by its allow-list (EUR,
  ratios and counts only, no energy amounts, no entity ids, no paths).
- Script: `scripts/causal_variants.py`; test: `tests/test_causal_variants.py`.

## What J_causal uses today

Horizon 48 h, re-plan every hour (`run_joint.run_causal(horizon_h=48,
cadence_q=4)`), and no trade margin: the joint LP has no hurdle term, so the
margin is 0 EUR/kWh. Variant `h48-m000` is therefore J_causal itself (the run
uses the unmodified `run_joint.joint_lp`) and reproduces 822.68 EUR.

## Variants

Horizon 24 h or 48 h, margin 0, 0.02 or 0.05 EUR per AC kWh charged from the
grid. The margin has the production planner's `hurdle_eur_kwh` meaning: a
planning cost on `grid_charge >= charge - pv_used` (PV-sourced charging carries
none). It is never part of the reported cost. Everything else is J_causal
unchanged: `PriceView` (day-ahead visible from 13:00 local, persistence for an
unpublished quarter), profile forecasts from earlier days only, hard end SoC
(end = start), the by-date reserve and the floor from the calibration file,
the executor physics and the cost code (2027 tariffs, VAT, tax reduction x
(1 + VAT) as `ems/comparison/simulator.py`, wear per DC kWh discharged).

## Period (cut of the private bundle)

The current private statistics snapshot ends at 2026-12-27T21:45Z; the
official trace ends at 2026-12-27T15:45Z. The merged gap-model bundle is cut
outside git at that quarter (header plus every row with `timestamp <=
2026-12-27T15:45:00Z`), so all runs use the official trace. Without the cut S3
gives 828.38 EUR (equal per month through November; December 6 hours longer).

## Commands

Private steps (mapping and data outside git, as for the private
`reference.md`; the mapping adds the boiler role, as for `joint.md`):

```
python3 -m venv /scratch/venv && /scratch/venv/bin/pip install highspy==1.16.1 numpy ruff pytest
python -I benchmarks/2026-under-2027/scripts/build_bundle.py --data PRIVATE_DIR --config PRIVATE_IDS.json --out PRIVATE_OUT
python benchmarks/2026-under-2027/scripts/model_gap.py fetch --out /scratch/gap/knmi_260.csv   # sha256 0d13fc02...25fb2b
python benchmarks/2026-under-2027/scripts/model_gap.py run --bundle PRIVATE_OUT/bundle_15min.csv --weather /scratch/gap/knmi_260.csv --out PRIVATE_MODEL
awk -F, 'NR==1 || $1 <= "2026-12-27T15:45:00Z"' PRIVATE_MODEL/bundle_model_15min.csv > PRIVATE_BUNDLE.csv
```

Baseline reproduction (same bundle):

```
python benchmarks/2026-under-2027/runners/run_continuous_planner.py --bundle PRIVATE_BUNDLE.csv --calibration "$BENCH_CALIBRATION" --out /scratch/bm/run_s3 --end-soc-frac 0.5     # S3 827.42
python benchmarks/2026-under-2027/runners/run_joint.py --bundle PRIVATE_BUNDLE.csv --calibration "$BENCH_CALIBRATION" --out /scratch/bm/joint   # J_causal 822.68, J_perfect 667.20
```

Variants, two parallel batches of three, then the table:

```
python benchmarks/2026-under-2027/scripts/causal_variants.py run --bundle PRIVATE_BUNDLE.csv --out /scratch/cv/runs --variants h24-m000,h24-m002,h24-m005 --jobs 3
python benchmarks/2026-under-2027/scripts/causal_variants.py run --bundle PRIVATE_BUNDLE.csv --out /scratch/cv/runs --variants h48-m000,h48-m002,h48-m005 --jobs 3
python benchmarks/2026-under-2027/scripts/causal_variants.py table --runs /scratch/cv/runs --out /scratch/cv/table
cp /scratch/cv/table/causal_variants.json /scratch/cv/table/causal_variants.md benchmarks/2026-under-2027/results/causal_variants/
pytest -p no:cacheprovider -o addopts="" --noconftest benchmarks/2026-under-2027/tests/test_causal_variants.py
```

`--calibration` defaults to `$BENCH_CALIBRATION` (the canonical file, kept
outside git) and must hash to its pinned sha256. Run time: about 1 min per 24 h variant and 2 min per 48 h
variant, one process each.

## Reading the result (non-official sensitivity)

- A margin of 0.02 EUR/kWh is the cheapest at both horizons (24 h: 813.50,
  48 h: 810.47 EUR, that is 9.19 and 12.22 EUR below J_causal): it skips the
  trades whose expected spread barely covers wear and forecast error, with
  fewer cycles and less wear. A margin of 0.05 skips too many good trades.
- 48 h is 2 to 3.6 EUR cheaper than 24 h at every margin.
- The gap to the theoretical J_perfect stays about 143 EUR at best.
