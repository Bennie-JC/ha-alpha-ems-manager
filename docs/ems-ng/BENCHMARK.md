# Fixed benchmark

The fixed benchmark compares every release of the planner in the same way: the
same period, the same private inputs, the same tariff set and the same archived
harness. The tooling is `scripts/benchmark_fixed.py`; the versioned definition
is `benchmarks/fixed-2026/manifest.json`; results are appended to
`benchmarks/fixed-2026/history.jsonl`. It is tooling only and never runs in CI.

## Comparability rule

Results only count when all manifest input hashes and the tariff set
(`tariff_set` in the manifest) match. A result with a differing hash is not
comparable with the history rows of that manifest version. Every history row
records the manifest hash and the manifest version it was produced with.

Fields of the manifest:

- `manifest_version`, `comparability_rule`, `period` and `regime`: what is
  replayed.
- `inputs`: per input a `role`, a `file_name` and a `sha256`.
- `tariff_set`: the tariff label, the harness profile file and, per baseline
  version, the planner commit with the sha256 of the registry files at that
  commit.
- `parameters`: planner horizon, replan interval, forecast mode, seed and
  battery model settings.
- `harness`: the archive tag, the harness commit and `pin_patch_sha256`.
- `tool_versions`: Python, numpy and highspy versions.
- `baselines`: the reference rows per baseline version. The `source` of a row is
  `reproduced` for the planner row and `research report` for the other rows.

## When to run it

Once per release candidate on the programme line, never per build or per review
round. The manager runs it.

Run durations are measurements, not estimates:

- The planner run alone took 169.5 s (measured in the research).
- A run with all runs started at once on 2 CPU took 2,985 s for the planner
  comparison run and about 45 to 50 minutes for the variants and joint runs
  (measured).
- A sequential full run has not been measured. The `runtime_s` field of the
  history row is the record.

## Private input

The calibration, the bundles, the mapping and the weather file are private. They
are read from the directory given by `--inputs-dir` (the agent input folder),
each by the `file_name` in the manifest. The names are unique; the copies of the
raw and trimmed bundle and of the modelled and joint bundle carry the distinct
names of the manifest. Only their sha256 is in git. The calibration is derived
from the private installation snapshot and is never committed.

The joint bundle (EV column 0) is an input that the person supplying the inputs
prepares; `run` does not create it.

Check the inputs against the manifest:

```
python scripts/benchmark_fixed.py verify --inputs-dir /path/to/inputs
```

`manifest-hash` prints the canonical hash of the manifest:

```
python scripts/benchmark_fixed.py manifest-hash --manifest benchmarks/fixed-2026/manifest.json
```

## Rebuilding the private inputs

The fixed dataset is not rebuilt per release. Rebuild the private inputs only
when they are lost, and always from Home Assistant statistics snapshots. The
inputs are named by role, the roles of `manifest.inputs`: `raw_bundle`,
`trimmed_bundle`, `modelled_bundle`, `joint_bundle`, `mapping`,
`weather_knmi_de_bilt_260` and `calibration`.

1. Export the statistics snapshot (long-term statistics) from Home Assistant
   into the private input folder in scratch, outside git.
2. Rebuild the `mapping` and the `weather_knmi_de_bilt_260` file.
3. Build the `raw_bundle` from the snapshot with the mapping, then derive the
   `trimmed_bundle` from it.
4. Derive the `modelled_bundle` and the `joint_bundle` (EV column 0) from the
   bundles above, and the `calibration` from the private installation
   snapshot.
5. Run `verify`; the rebuilt files must reproduce the manifest hashes:

   ```
   python scripts/benchmark_fixed.py verify --inputs-dir /scratch/inputs
   ```

The private files live only in scratch or in the agent input folder, never in
git. Household data stays in the private input folder.

`verify` is the acceptance check. A rebuild has shown that the mapping,
weather and modelled-bundle hashes can differ while the run still matches the
baseline. Such a run is only usable when `verify` passes. When `verify` fails,
the run is a check run and is not appended to history.

Backfilling rows for beta.117, beta.118 and beta.119 happens only after
`verify` passes on the private inputs.

## How to run

1. Fetch the archived harness tag in a fresh repository (the tag is not in the
   project clone; the date is only part of the tag name):

   ```
   git init /scratch/harness
   cd /scratch/harness
   git fetch --depth 1 <repo url> refs/tags/archive/benchmark-2026-final-20261229
   git checkout FETCH_HEAD
   ```

2. Apply the calibration pin edit, in scratch only: replace the old canonical
   calibration hash by the calibration hash of the manifest in
   `benchmarks/2026-under-2027/results/MANIFEST.md` and
   `benchmarks/2026-under-2027/scripts/calibration_source.py` (`sed -i`). `run`
   checks that `git diff` of that checkout hashes to `pin_patch_sha256` of the
   manifest.
3. Create a separate planner checkout of the release (the tag repository does
   not contain it).
4. Run the benchmark:

   ```
   python scripts/benchmark_fixed.py run \
     --inputs-dir /path/to/inputs \
     --harness-dir /scratch/harness \
     --planner-ref <release tag or commit> \
     --planner-repo /path/to/planner-checkout \
     --work-dir /scratch/bench-work \
     --history benchmarks/fixed-2026/history.jsonl
   ```

5. Read the history file: the new row has the version, the commit, the manifest
   hash, the results per strategy and `runtime_s`.

## Comparing two versions

`compare` reads the latest history row of two versions and prints (and with
`--output` also writes) a markdown table for one strategy (`--strategy`,
default `S3`):

```
python scripts/benchmark_fixed.py compare \
  --from 1.0.0-beta.118 --to 1.0.0-beta.119 \
  --strategy S3 \
  --history benchmarks/fixed-2026/history.jsonl \
  --output /scratch/compare.md
```

The table shows the net energy cost before and including wear (EUR/yr, lower
is better), cycles, wear, DC kWh, net per month and per quarter (sum of the
three months), the advantage versus no battery (`S0`) and versus default
self-consumption (`S1`) as `cost(reference) - cost(strategy)` (positive means
the strategy is cheaper), the manifest hash and version, the regime, the input
hashes per role and the runtime. The delta column is `to - from`. Figures that
depend on the wear tariff are labelled `assumed (wear tariff)`, the others
`measured`; a null value reads `not available`. The line `Other regimes: not
available` is always printed.

`compare` exits 1 and names the field when the regime, the manifest hash or an
input hash differs, when a version has no row, or when a row lacks the
strategy. Rows with different manifest hashes are refused unless
`--allow-manifest-change` is given. It lifts only the manifest hash refusal and
the input hash refusal that follows from it; the table header then states
`MANIFEST CHANGED: <from> -> <to>`. The regime refusal stays.

```
python scripts/benchmark_fixed.py compare \
  --from 1.0.0-beta.118 --to 1.0.0-beta.120 --allow-manifest-change
```

### Changed planner files

With `--planner-repo <path>` (a clone of the planner repository), `compare`
adds a section `Changed planner files`: the files changed between the commit of
the `--from` row and the commit of the `--to` row
(`git diff --name-only <from_commit> <to_commit>`, read-only) inside
`ems/optimizer`, `ems/assets`, `ems/forecast`, `ems/tariffs` and
`ems/emergency_reserve/shortfall.py`. Each file is marked `exercised by the
benchmark` or `not exercised by the benchmark`, according to the constant
`HARNESS_EXERCISED` in the script: the six planner files the harness loads.
That list is derived from the harness imports, not measured, so a file the
harness imports indirectly can be missing from it.

```
python scripts/benchmark_fixed.py compare \
  --from 1.0.0-beta.118 --to 1.0.0-beta.119 \
  --planner-repo /path/to/planner-clone
```

When the net energy cost including wear and the cycles of both rows are equal,
the section ends with a verdict: `expected equal: no exercised file changed
(not proof that the change is neutral)`, or `equal despite changed exercised
files` when a changed file is exercised. Without `--planner-repo` the section
reads `not available`.

## History row fields

`eur_per_year` is the net energy cost including wear, in EUR per year (lower is
better). Every per-strategy field is a dict keyed by strategy (`S0`, `S1`, `S3`
for the planner, and so on):

- `eur_per_year`, `cycles`, `wear_eur`: as reported by the harness
  (`total_cost_eur` includes wear).
- `net_before_wear_eur_per_year`: the net energy cost before wear, defined as
  `eur_per_year[s] - wear_eur[s]` (the wear is inside `eur_per_year`).
- `dc_kwh_charged`, `dc_kwh_discharged`: battery DC kWh per year.
- `net_eur_by_month`: `{"YYYY-MM": EUR}`, net energy cost including wear.
- `regime`: copied from the manifest. `input_hashes`: `{role: sha256}` of the
  manifest inputs (hashes only).

An optional field (the DC and monthly ones) that the harness emits for no
strategy is `null` as a whole; when it is emitted for some strategies the
others are `null`, never 0. Rows written before these fields existed stay
valid; readers treat the new fields as optional.

## Manifest versioning and tariffs

The tariff hashes in a manifest are recorded per baseline version (beta.113 and
beta.117 differ in the registry files yet gave identical results). They are
checked against the blobs at those commits, never against the live files, so
ordinary tariff updates do not touch the manifest.

When the benchmark is to use different tariff data (for example definitive 2027
supplier tariffs), a new calibration, another period or another harness commit,
create a NEW manifest version: `fixed-2026-v2`, a new file next to the old one,
with its own baseline. The old manifest and its history rows are never
overwritten.

A tariff value that cannot be re-confirmed never turns a confirmed profile into
an unconfirmed one.

## Limits

The benchmark replays only the optimizer, not the execution layer or the wear
derivation of the product. 113 equals 117 here by design.

## Privacy

The repository is public. Never commit the private inputs, the calibration, or
values derived from the installation. Git holds the manifest hashes and
aggregate results only. See `tests/test_repo_privacy_guard.py`
([guard test](../../tests/test_repo_privacy_guard.py)).
