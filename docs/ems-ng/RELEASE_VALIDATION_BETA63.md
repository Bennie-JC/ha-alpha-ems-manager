# EMS-NG beta.63 release validation

Manual validation steps for the beta.63 release. They follow
RELEASE_READINESS.md: commit only `pass` or `fail` and the date, never figures.
The CI `twin` job only runs synthetic tests; the steps below run on private
data, manually or in an orchestrator sandbox with `/inputs`. No CI gate is
changed by them.

## Rules

- Inputs (snapshot, statistics, expectation, mapping) stay outside the
  repository. So does every output: pass `--out` a directory outside any git
  work tree and outside the data directory; both scripts refuse anything else.
- No private values in this document: no dates of the data, entity ids,
  consumption or cost figures.

## Steps

### Programme health

Run from the repository root, on the programme branch, before the release:

```
python scripts/programme_health.py
```

It runs all of `tests/ems` and every entry of `tests/guard_tests.txt`, then
prints one line per part and a final `programme health: pass` or
`programme health: fail`. Record only that word and the date.

### Replay of an installation snapshot

Run from `experiments/twin`:

```
python -m twin.replay_private_run --data <private data dir> --out <dir outside the repo>
```

The script is `experiments/twin/twin/replay_private_run.py`. `--data` holds a
`snapshot.json` (schema: `tests/fixtures/replay/snapshot.example.json`).

Pass criteria: the script exits 0, writes `replay_summary.json` (aggregates
only) and every check in it reports `pass`. A `fail` fails the step; a
`not_checked` (for example when the LP never solved) is investigated before
the step may be called pass.

- Result: pass / fail
- Date:

### Expectation plausibility

Run from the repository root:

```
python scripts/check_expectation_plausibility.py --expectation <expectation.json> --stats <statistics.json> --mapping <mapping.json> --out <dir outside the repo>/plausibility.json
```

The script is `scripts/check_expectation_plausibility.py`. It compares the
daily house and EV expectation with the percentile band of historical daily
consumption. The band limits are a release decision (`--low-pct`,
`--high-pct`, `--margin-pct`); record them outside the repository.

Pass criteria: exit code 0, so no day is missing, negative or outside the band.
Exit code 1 means fail or error.

- Result: pass / fail
- Date:
