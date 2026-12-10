# EMS validation report: template

The report is generated from the aggregated output (`ems_summary.json`) of the shielded backtest route; it is not
written by hand. Generate it on the machine that holds the aggregate, with `--out` outside the repository:

    cd experiments/twin
    python -m twin.validation_report --in <ems_summary.json> --out <report.md> [--realized <realized.json>]

The generator refuses anything that is not a valid aggregate (unknown or missing keys, a wrong `schema_version`,
long lists, dates, epoch values, entity-like strings, more than 1500 values) and refuses an `--out` inside a git
work tree. It shows no input file names and no data paths. The example below uses invented values only.

Sign convention: `total_eur` and `soc_adjusted_total_eur` are costs (lower is better). `delta_eur` is the EMS LP
minus the reference, so a negative delta means the EMS LP is cheaper. `delta_pct` is relative to the absolute
reference total and is omitted when that total is zero.

## Sections

1. Summary: what was compared, on which route.
2. Net return vs. current version and vs. self-consumption: `delta_eur`, `delta_pct` and the three SoC-adjusted totals.
3. Pessimistic delta: `pessimistic_delta_eur` per strategy.
4. SoC-adjusted totals: `total_eur`, `soc_adjusted_total_eur`, `end_soc_kwh` per strategy, plus `lp_objective_eur` for the EMS LP.
5. Monthly overview: `month_index`, `days` and `net_eur` per strategy (indices, no dates).
6. Solve times and forecast quality: not part of the route output; taken from the shadow-mode diagnostics.
7. Twin vs. realized: optional `--realized <path>` (the ledger's realized monthly results: `schema_version` 1 and
   `months` rows of `month_index`, `days`, `realized_eur`). Per month: `days`, deviation % (twin minus realized,
   relative to the absolute realized value, omitted as n/a below 0.01 €) and whether it is within the inclusive 15 %
   margin; then MAPE and bias as plain figures, with no verdict. Months are matched by `month_index`, months present
   on one side only and months with fewer than 5 days are omitted. Without the option: a "not provided" line.
8. Caveats.
9. Sign-off: reviewer and owner, decision, signature.

An input fingerprints list (the four recorded `input_sha256` values) closes the report.

## Example (synthetic)

| Reference | SoC-adj. total reference € | SoC-adj. total EMS LP € | delta_eur | delta_pct % |
|---|---:|---:|---:|---:|
| Current version (DP) | 425.7500 | 405.1234 | -20.63 | -4.8 |
| Self-consumption | 489.1000 | 405.1234 | -83.98 | -17.2 |
