# Benchmark 2026-under-2027: result manifest

## 2027 tariff correction

- Code: `scripts/tariffs_2027.py:150` (`price_quarters` prices every quarter with
  the 2027 profile via `REGIME_STAMP`; its own timestamp only drives DST and local
  time) and `scripts/tariffs_2027.py:188` (tax reduction x (1 + VAT), as
  `ems/comparison/simulator.py:315`), on the integration's
  `ems/tariffs/calculator.py:106-111`.
- Landed in commit `7f2735a` ("price 2026 quarters with the 2027 profile, add tax
  owed") on `agent/benchmark-2026`.
- Derivation from the bundled registry (2027 Frank dynamic profile, statutory
  rules 2027): import = (m + 0.01815 / 1.21 + 0.08802) x 1.21; export =
  max(m + 0.01815, 0.5 x m), the floor only at m > 0; no feed-in cost per kWh, no
  netting; tax reduction 519.58 x 1.21 per year, pro rata per day, once per
  period. At m = 0: import 0.12465, export 0.01815 EUR/kWh.
- Test: `tests/test_tariff_correction_2027.py`
  (`test_2026_quarter_prices_under_the_2027_correction`,
  `test_market_zero_gives_the_client_figures`,
  `test_tax_reduction_is_counted_once_not_per_kwh`,
  `test_export_never_nets_against_import`,
  `test_registry_derivation_of_the_expected_prices`).

## Calibration

- File: kept outside git (installation specifications, D-0487/D-0488); passed with
  `--calibration <path>` or `BENCH_CALIBRATION`. Results label it
  `config/calibration.2026.json`, its former place in this folder (removed from
  git in a later commit, without a history rewrite).
- sha256: `1c265280e210803767d3c1f2f32da7a43cc945d39ea6d0833dc0cf3ea40638ff`
- Pinned in `scripts/calibration_source.py` (every script refuses other bytes) and
  by `tests/test_calibration_source.py`, which also fails when a
  `config/calibration*.json` other than the example is tracked; `combine_results.py`
  keeps any group that declares another (or no) hash out of the totals.
- Structure: `config/calibration.example.json` (fictional values).

## Private result files (not in git)

The run results are derived from the household's private meter data (energy
aggregates, monthly figures, end states of the battery), so they are NOT in this
public repository. This manifest records the sha256 of each file instead of its
content. A local copy may sit in `results/` (git-ignored) or in the directory that
`BENCH_PRIVATE_RESULTS` names; the tests that read a private file skip when it is
absent and check its bytes against this table when it is present
(`tests/private_results.py`). Only the official EUR figures below are public.

| File | sha256 | Content |
|---|---|---|
| `reference.json` | `e97f45280e01edd90db856afef400b5886e342e4dc32eb3570dbe7c4f2d08349` | group `reference`: S0, S1, S2, R |
| `reference.md` | `a60c17dd95d04e7ea5bd47abb803492ff2a5eb392e43b280f4ae2dc90b500dc0` | report of `reference.json` |
| `s3.json` | `b5fedaaaac964dc599d30bf1eeb4879b3a8df16ca662c90c2582d95b9cb47954` | group `s3`: planner beta.113 (`79cf2ef`), hard end |
| `s3.md` | `4c0abf134bcef01e87c0d237cb62d8bd73878ec6139450c88f4853b5c43d0372` | report of `s3.json` |
| `s4.json` | `5af4e3052fe462a96cef5096cba648d074aadedacd67c77ba15528dca243debf` | group `s4`: planner of `agent/ems-beta116` at `e686d443`, options at defaults, hard end |
| `s4.md` | `b19a0f7753d80ba1a689d4378bbc811285925ede7231c21fc00568ebca87dd37` | report of `s4.json` |
| `variants.json` | `d4dd40c83178382bb844e746778911c8295698294c3d66a13b2c842bfc7ac9e5` | group `variants`: S5 planner variants, hard end |
| `variants.md` | `6f7240d95b751205c6c89006ece12f1d3366376c3981994d4725a03091e30efa` | report of `variants.json` |
| `joint.json` | `0661dfb8ef154b5b45d1577ef9775bf42c7e3383528c3c4b902349e013767388` | group `joint`: J_causal, J_perfect_foresight_theoretical (battery + boiler), hard end |
| `joint.md` | `7c599e932b8bb81b26b9f1e6f1a709ac678254078597d72844316d4474e483c3` | report of `joint.json` |
| `sensitivity.json` | `6348a5d5ad2a5474d7735dd02e32f70d69b8a9d35c3274b6a19fff06a560ece3` | R and S3 with house load and PV at +-1 CV of the gap model (free end) |
| `sensitivity.md` | `7e3f0d5714cfb7e8efe5b65806e05ebbbb18c6d84c453cad3949ef515548850e` | report of `sensitivity.json` |
| `split_proof.json` | `51f1607f35dc48456dd3e8916412219d7e8f0e9d3d6b709d0e5b051445f79cef` | S3 split = continuous proof (free end) |
| `split_proof.md` | `8c693ae8653864ab874530372e84864c0b883c9d32284a5c1dc2b267ffac91a9` | report of `split_proof.json` |
| `combined.json` | `281a0bef1cb09673f270a2f68e2856fc94a5b7a80995c8adfe05c369403f5c0a` | final table per strategy (`combine_results.py`) |
| `combined.md` | `e45545c48530478f9712437d66cc8c623d4aaa9db0157d2ceb8d3b0436b0701f` | report of `combined.json`, incl. the per-month table |
| `breakdown/breakdown.json` | `f81c3890b4331e88dea9b411785023828f68c187f030913373662967832ffc70` | cost breakdown per component and month (`scripts/breakdown.py`) |
| `breakdown/breakdown.md` | `3ed324efa86467702f7e97fe2f54f4f3ec523c082a346b6a4bdb3b66c7a92c00` | report of `breakdown.json` |
| `rules/rules.json` | `122a3856c8991a5f84bdc7ab9689b7ea2f59ae6de52728d13597894671b8b145` | rule-based strategies S6-S8 (`scripts/rules.py`) |
| `rules/rules.md` | `ce3380b99a4ddae742e932731e94a6852142a22312c5f0e18e17af82f760a5b2` | report of `rules.json` |

Every data file above except `breakdown/breakdown.json` declares
`calibration_sha256` `1c265280…638ff` (the canonical file). `combined.json` records the sha256 of its seven source files in
`sources`; they equal the rows above. `rules/rules.json` was run against earlier
byte versions of `reference.json`, `s3.json` and `joint.json` (it records their
sha256 at that time); the comparison totals it uses equal the official figures
below.

## Official figures (EUR, public)

Net cost in EUR under the 2027 tariffs, wear included, for the whole single
trace (2026-01-01 up to the last bundled quarter in December, 360.71 days, every
month including the partial December). Every planned-battery run uses the hard
end SoC (SoC at the trace end = start SoC); S1/S2 are rule-based and end at 80 %
of the start SoC, valued in the adjusted figure.

- causal: S0 1203.25; S1 = S2 916.53 (adjusted 917.17); S3 = S4 = S5-profile
  827.42; J_causal 822.68 (adjusted 822.62).
- noisy oracle (forecast = actual x log-normal error, sigma 0.25, not causal):
  S5-h24 769.39, S5-m002 767.17, S5-m005 778.20, S5-zero 767.71.
- theoretical: R 672.90, S5-sigma0 679.27, J_perfect_foresight_theoretical
  667.20.
- S4 equals S3 in every monthly and total field (8657 re-plans in both, 0 with a
  different plan): the beta.116 optimizer options are default-off.
- SUPERSEDED / non-official: every free-end figure (S3-free / S4-free /
  S5-profile free 828.43, residual-corrected 826.32), the other free-end variants,
  the split proof's runner comparison and the S3 sensitivity base 826.32. Void:
  planner results computed before commit `57f5be6` (LP at half the wear rate).

## Runners and scripts

- Runner scripts live in `runners/` (never under `results/`):
  `run_continuous.py` (reference group), `run_continuous_planner.py` (S3, S4;
  `--name S4 --compare S3`), `run_variants.py` (S5), `run_joint.py` (joint),
  `continuous_planner.py`, `run_split_proof.py` and `run_sensitivity.py` (proof
  and sensitivity), `check_s3_causality.py` and `s4_default_equivalence.py`
  (checks). Every run writes to a directory outside git and passes the
  unmodified `tools.simulation.privacy.check_sim_output` (tests in
  `tests/test_simulation_bundle.py`).
- Final table: `python benchmarks/2026-under-2027/combine_results.py
  --results-dir "$BENCH_PRIVATE_RESULTS" --out /scratch/combined`;
  `tests/test_combine_results.py::test_committed_combined_files_are_reproduced_byte_for_byte`
  checks that the command reproduces the private `combined.json` and
  `combined.md` byte for byte.
- Guards: `tests/test_results_privacy.py` (no runner and no raw result key in
  any tracked file under `results/`) and the repository guard
  `tests/test_repo_privacy_guard.py`.

## Public files under `results/`

- `causal_variants/`: sensitivity runs of J_causal (horizon and margin), EUR
  only; `official_sources` records the sha256 of the private `joint.json` and
  `s3.json` above.
- `flex_ev_airco/`: non-final EV and airco shift savings in EUR per year.
- `breakdown/price_crosscheck.json`, `price_sources.md`, `tariff_effects.json`,
  `tariffs_2027.md`: public prices and tariffs only.
