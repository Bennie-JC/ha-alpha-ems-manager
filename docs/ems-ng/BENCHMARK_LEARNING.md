# Benchmark: self-learning effect per learned item

Script: `scripts/benchmark_learning.py`. Mode: shadow (no planner, optimizer or
execution change). The script does not run the benchmark and knows no harness
input key; this file is the operator's record of what was switched off.

## Run procedure (one with, N without)

1. Run `benchmark_fixed.py run` once with all learning data in the private
   input folder. This is the `--with` result set.
2. For each learned item, run it again with only that item's learning data
   removed or replaced by defaults. One run per item; every run uses the same
   calibration, so `calibration_sha256` is identical.
3. Compare:

```
python scripts/benchmark_learning.py --with <with>/results.json \
  --without cop_learn=<a>/results.json --without weather_sigma=<b>/results.json \
  [--strategy S3] [--out <path outside git>]
```

The block is merged into a history row by the caller through `build_row`.

## Definition

Effect per item = `annual.totals.<strategy>.total_cost_eur` without the item
minus the same figure with all learning, in EUR per year. Positive means
learning saves money. A negative effect sets `<item>_degradation` to true and
is printed as `degradation`. Zero gives false.

## Items and what is switched off in the control run

| Item slug | Module | Control run: switched off |
| --- | --- | --- |
| `cop_learn` | `forecast/cop_learn.py` | learned heat pump COP replaced by the default curve |
| `weather_sigma` | `forecast/weather_sigma.py` | learned weather sigma replaced by the default |
| `emergency_reserve` | `emergency_reserve/learned.py` | learned reserve replaced by the default reserve |
| `capacity` | `discovery/capacity.py` | discovered capacity replaced by the configured default |
| `efficiency` | `insight/efficiency.py` | learned efficiency replaced by the default |
| `reserve_raise` | `insight/reserve_raise.py` | learned reserve raise removed |

The operator removes or defaults the item in the private input folder; no
learned value or household figure is stored in this repository.

## Assumptions

- All result sets use the same calibration, period, strategy and regime.
- Items interact: per-item effects need not add up to the combined effect.
- Only the EUR figures are compared; nothing else of the results is read.
- `--out` refuses a path inside a git tree.
