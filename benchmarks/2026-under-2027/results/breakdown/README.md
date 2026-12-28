# Breakdown results (points 6, 7 and 8)

Files: `breakdown.md` / `breakdown.json` (cost items, months, seasons, PV forecast
error, negative prices; EUR) are PRIVATE: the monthly cost items follow the
household's metered energy, so they are not in git; `../MANIFEST.md` records their
sha256. Public here: `tariffs_2027.md` / `tariff_effects.json` (tariff
table with source or assumption per item and the EUR effect of each uncertainty),
`price_sources.md` / `price_crosscheck.json` (price series, measured or simulated,
second-source cross-check, the last December days).

All figures are for the OFFICIAL configuration (hard end SoC `--end-soc-frac 0.5`,
the canonical calibration, the 2027 tariff regime) except the variant
`S3-pvoracle` (S3 with the actual PV as forecast), which is a NON-official what-if
used only for the PV-forecast-error effect. Every strategy total equals the official
figure in `../MANIFEST.md` (S0 1203.25, S1 = S2 916.53, S3 827.42, J_causal
822.68, R 672.90, J_perfect 667.20 EUR); `breakdown.json` records the difference
(0.0000 EUR).

## Reproduction

The private statistics (outside git, mapping of statistic ids to roles in a private
file) go through `scripts/build_bundle.py`, then `scripts/model_gap.py` (KNMI gap
model, KNMI file sha256 `0d13fc0247dfdfc1a085fffff9f1904fb5c2d50bd6388d8625ea480d2025fb2b`).
The statistics snapshot of 27 December runs 6 hours beyond the official trace
end, so the merged bundle is CUT at 2026-12-27T15:45Z (the official trace end) before
any run; the uncut bundle gives S3 = 828.38 EUR (6 extra hours under the same
hard end), the cut one 827.42 EUR. The `ev_kwh` column of the bundle is zeroed
because `run_joint.py` refuses a bundle with EV energy (the EV stays in the base
load, as in the official bundle); no strategy reads that column.

    python benchmarks/2026-under-2027/runners/run_continuous_planner.py --bundle CUT_BUNDLE.csv --out OUT --end-soc-frac 0.5
    python benchmarks/2026-under-2027/scripts/breakdown_runs.py --bundle CUT_BUNDLE.csv --out PRIVATE_RUNS
    python benchmarks/2026-under-2027/scripts/breakdown.py analyse --runs PRIVATE_RUNS --out "$BENCH_PRIVATE_RESULTS/breakdown"
    python benchmarks/2026-under-2027/scripts/breakdown.py docs --runs PRIVATE_RUNS --out "$BENCH_PRIVATE_RESULTS/breakdown"
    python benchmarks/2026-under-2027/scripts/price_crosscheck.py --out benchmarks/2026-under-2027/results/breakdown/price_crosscheck.json
    pytest benchmarks/2026-under-2027/tests/test_breakdown.py

`PRIVATE_RUNS` holds per-quarter flows and must stay outside git, as do the
`breakdown.*` outputs (`$BENCH_PRIVATE_RESULTS`, or the git-ignored local copy). The calibration
is the canonical file outside git (`--calibration <path>` or `BENCH_CALIBRATION`,
for `breakdown_runs.py` and `breakdown.py analyse`; sha256
`1c265280e210803767d3c1f2f32da7a43cc945d39ea6d0833dc0cf3ea40638ff`, checked). Input
hashes are in the private `breakdown.json`. The tariff table gives no effect for feed-in costs:
any euro figure per stated cost per kWh is proportional to the exported energy and
would reveal it; `tariff_effects.json` holds the effects rounded to cents.

Limits: the negative-price effect is static (flows are not re-run); the PV-error
effect compares two full runs; both are in EUR only. 28-31 December are not in the
price dataset and are not filled (see `price_sources.md`).
