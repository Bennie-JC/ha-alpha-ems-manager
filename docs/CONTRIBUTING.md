# Contributing

## Simulations and backtests

**Rule.** Every simulation, replay or backtest whose result is quoted (in an
issue, PR, release notes or report) must be reproducible. Keep all four of
these, in the repository or as a CI artifact:

1. **Script**: the code that produced the result, not an ad-hoc snippet in a
   temporary directory.
2. **Assumptions record**: a machine-readable file (JSON or YAML) next to the
   result.
3. **Exact command line**: the full command, including every flag and seed.
4. **Input sha256**: the sha256 of each input file, so a re-run can prove it
   used the same data.

A result without these four items must not be quoted.

### What the assumptions record contains

- tariff regime
- wear cost (EUR/kWh)
- efficiency
- reserve rule
- horizon
- forecast source
- seed
- end-of-run SoC

The owner's 10 % discharge cutoff in the inverter is a permanent hard limit.
It is never an assumption to vary in a simulation.

### Where scripts live

Put scripts in `tools/simulation/` once that directory exists. Until then,
keep the script next to the tool it extends. Existing material:

- [`tools/strategy_sim.py`](../tools/strategy_sim.py) with its
  [README](../tools/strategy_sim_README.md)
- [`experiments/twin/`](../experiments/twin/README.md)
- [`scripts/wear_scenario_matrix.py`](../scripts/wear_scenario_matrix.py)

### Privacy

The repository is public.

- Input data is never committed. Pass it as a path argument or fetch it as a
  CI artifact.
- Write output with `--out` to a location outside git.
- Fixtures committed for tests must be synthetic only.
- Do not quote real household values or entity names in docs, issues or PRs.
