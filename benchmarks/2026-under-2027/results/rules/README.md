# Rule-based strategies S6-S8 (hand settings), 2026 under the 2027 rules

Three battery rules a household could set by hand, run on the same bundle,
tariffs, calibration, reserve rule, wear cost and hard end SoC as the official
figures, and compared with S0 (no battery), S3 (planner beta.113) and J_causal.
Results: `rules.json` (aggregates, EUR and ratios) and `rules.md` (rendered from
the json by `scripts/rules.py`; pinned by
`tests/test_rules.py::test_private_markdown_is_rendered_from_the_json`). Both are
PRIVATE: their cost items (import cost, energy tax owed) follow the household's
metered energy, so they are not in git; `../MANIFEST.md` records their sha256.

## Strategies and parameters

Parameters were fixed before the run and not fitted on the 2026 data. Hours are
local time (Europe/Amsterdam), windows are `[start, end)` and wrap midnight when
`end <= start`.

| Strategy | Rule | Parameters |
|---|---|---|
| `S6-night` | Night charging. In the night window, in the listed months: charge from the grid in the cheapest quarters of the remaining window (as many as needed at full charge power to reach the target SoC; prices only as published), never discharge inside the window. The rest of the day: own use (PV surplus charges, deficit discharges, as S2). | window 00:00-06:00, target SoC 100 %, months Oct-Mar (outside them: own use only) |
| `S7-hold` | Hold until the evening peak. PV surplus always charges; the battery discharges for own use only inside the evening window (which runs on into the night). No grid charging. | discharge 17:00-07:00 |
| `S8-export` | Active export. Own use as S2, plus full discharge power whenever the all-in 2027 export price of the current quarter reaches the threshold (the house load takes its part first, the rest is exported). No grid charging. | export price >= 0.30 EUR/kWh (about the top 1 % of 2026 quarters) |

Why these values: 00:00-06:00 holds the cheapest quarters of a typical Dutch
day-ahead night; a winter-only toggle (Oct-Mar) is what a household with PV
would set, because summer night charging displaces PV. 17:00 is the start of the
evening peak. 0.30 EUR/kWh is a round threshold a household would set, just
above the mean all-in import price (0.283 EUR/kWh in 2026 under the 2027
profile). Energy exported at that price would mostly have displaced import later,
so after round-trip losses and wear the rule can lose money; the 0.40 variant
tests a stricter setting.

Sensitivity (parameter variants; NOT headline figures, labelled as such in
`rules.md` and under `sensitivity` in `rules.json`): `S6-night-allyear` (night
charging all year), `S6-night-t60` (target 60 %), `S7-hold-evening` (discharge
17:00-24:00 only), `S8-export-t25` / `S8-export-t40` (threshold 0.25 / 0.40).

## Fairness: what is shared with the official runs

- Physics, reserve and floor: `runners/run_continuous.py:simulate_timevar` (the
  wrapper of the official S0-S2), one continuous timeline from 2026-01-01 00:00
  local to the last quarter of the official trace (2026-12-27 15:45 UTC),
  months are only a reporting split. Reserve by local date from the calibration:
  `reserve_frac_winter` in `reserve_winter_months` (Nov-Mar), `reserve_frac`
  otherwise; hard floor `floor_frac`. `simulate_timevar` raises on any
  discharge below the reserve and any SoC outside floor and capacity;
  `rules.check_reserve_and_floor` re-checks every quarter and the run records
  the count (`end_soc_check.<strategy>.quarters_differing`, 0 for every
  strategy). Reserve and floor fractions are installation values and are not
  written to the output.
- Accounting: `scripts/run_benchmark.py:strategy_row` (2027 supplier profile
  with markups for every quarter, energy tax, wear = rate x (DC charged + DC
  discharged) / 2, fixed items, the tax reduction x (1 + VAT) pro rata as
  `ems/comparison/simulator.py:315`, credited in full). `rules.json` keeps the
  euro fields only: total, variable, import cost, export revenue, wear, fixed,
  energy tax owed, tax reduction, residual value, adjusted.
- Hard end SoC: end = start = `end_soc_frac` 0.5 of capacity, as the official
  planner runs (`--end-soc-frac 0.5`). In the last 96 quarters (24 h) own-use
  discharge stops at the target and the SoC after each quarter is kept in the
  band from which the target is still reachable at full power, so the last
  quarter lands exactly on it (forced moves at the latest possible quarters,
  `rules.EndSoC`). The run refuses an end difference above 1e-6 kWh. S1/S2 are
  NOT hard-end in the official table (their end SoC is valued in the adjusted
  column); the comparison here uses the hard-end S3 and J_causal and S0.
- Causal: prices only through `strategies.BoundPrices` (next day published at
  13:00 local); the rules use only the measured load and PV of the current
  quarter (as S1/S2). Pinned by
  `tests/test_rules.py::test_rules_never_read_unpublished_prices`.
- Calibration: the canonical file outside git through `--calibration <path>` or
  `BENCH_CALIBRATION`; only its label and sha256 are recorded. No installation
  value is added to git by this folder.
- Bundle check: the script also recomputes S0 through the same pipeline and
  records it next to the official S0 (`runner_comparison.S0`, difference 0.00
  EUR), which proves the rebuilt bundle equals the official one.

## Reproduce

Private inputs stay outside git; every path below is a placeholder or under
`/scratch`. The mapping holds the six balance roles (pv, house_load,
grid_import, grid_export, battery_charge, battery_discharge; derived load), as
for `reference.json`.

```
python3 -m venv /scratch/venv && /scratch/venv/bin/pip install highspy==1.16.1 numpy ruff pytest
# PRIVATE_DATA/<quarter>/statistics.json: the four HA statistics files (symlinks to the
# read-only inputs; a directory symlink is not followed by the recursive search)
python -I benchmarks/2026-under-2027/scripts/build_bundle.py --data PRIVATE_DATA --config PRIVATE_IDS.json --out /scratch/private/bundle
```

The snapshot of 27 Dec runs a few hours past the official trace end, so the
bundle is cut at the last quarter of the official trace before the gap model:

```
python - <<'EOF'
import csv
src = "/scratch/private/bundle/bundle_15min.csv"
dst = "/scratch/private/bundle_trim/bundle_15min.csv"
with open(src, newline="") as f, open(dst, "w", newline="") as g:
    r = csv.reader(f)
    w = csv.writer(g, lineterminator="\n")
    h = next(r)
    w.writerow(h)
    ti = h.index("timestamp")
    for row in r:
        if row[ti] <= "2026-12-27T15:45:00Z":
            w.writerow(row)
EOF
python benchmarks/2026-under-2027/scripts/model_gap.py fetch --out /scratch/gap/knmi_260.csv   # sha256 0d13fc02...25fb2b
python benchmarks/2026-under-2027/scripts/model_gap.py run --bundle /scratch/private/bundle_trim/bundle_15min.csv --weather /scratch/gap/knmi_260.csv --out /scratch/gap/model
# S3 check (official command): 827.42 EUR, equal to the private results/s3.json
python benchmarks/2026-under-2027/runners/run_continuous_planner.py --bundle /scratch/gap/model/bundle_model_15min.csv --out /scratch/private/run_s3 --end-soc-frac 0.5 --worktree-parent /scratch
# rule strategies (about 3 s); --input records the sha256 of each private input under a label
python benchmarks/2026-under-2027/scripts/rules.py --bundle /scratch/gap/model/bundle_model_15min.csv --out /scratch/private/run_rules --end-soc-frac 0.5 \
  --input statistics-q1=PRIVATE_DATA/q1/statistics.json --input statistics-q2=PRIVATE_DATA/q2/statistics.json \
  --input statistics-q3=PRIVATE_DATA/q3/statistics.json --input statistics-q4=PRIVATE_DATA/q4/statistics.json \
  --input bundle-measured=/scratch/private/bundle_trim/bundle_15min.csv --input weather-knmi-260=/scratch/gap/knmi_260.csv
cp /scratch/private/run_rules/rules.json /scratch/private/run_rules/rules.md "$BENCH_PRIVATE_RESULTS/rules/"
BENCH_PRIVATE_RESULTS=... pytest -p no:cacheprovider -o addopts="" benchmarks/2026-under-2027/tests/test_rules.py
```

## Privacy

`rules.json` passes the unmodified `tools.simulation.privacy.check_sim_output`
(every key is on its allow-list; strategy names follow its `S<n>-suffix` rule)
and `rules.check_euro_only` (no key ending in `_kwh` unless it is a price). No
kWh totals, load or PV profiles, EV volumes, entity ids or private paths; inputs
are recorded as `label` + `sha256` only.
