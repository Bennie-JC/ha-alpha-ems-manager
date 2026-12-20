# strategy_sim: offline battery strategy comparison

`tools/strategy_sim.py` replays recorded Home Assistant long-term statistics
through the integration's own LP (`ems.optimizer`) and compares four strategies:

| Strategy | How it is built |
| --- | --- |
| `self_consumption` | PV-only charging, only PV surplus is exported |
| `current_plan` | today's LP, no hold threshold |
| `hold_via_reserve` | today's LP with a constant raised SoC floor (`--reserve-frac`) |
| `self_consumption_led` | today's LP with `--export-margin` and `--hold-threshold` (`Problem.hold_threshold_eur_kwh`) |

Per strategy it reports `net_eur` (export revenue minus import cost minus wear),
`cycles` (AC discharge / capacity), `wear_eur` and `losses_kwh` (AC in minus AC
out minus the change in stored energy). Each day is one 24 h LP with hourly steps
and no terminal value; the SoC carries over from day to day. Only complete days
(24 hourly values for every role) are used. It never writes to Home Assistant or
the inverter.

## Running on real data (outside the repo)

Keep the exported statistics, the roles file and the report **outside any git
checkout**. The repository is public; no installation data is ever committed.

1. Export hourly long-term statistics for the entities you need as JSON
   (`{"statistics": {"<entity>": [{"start": ..., "change": ...}]}}`; energy
   entities use `change` or `sum`, prices use `mean`).
2. Write a roles file next to it, mapping roles to entity ids:
   `{"load": "...", "pv": "...", "import_price": "...", "export_price": "..."}`.
   `load` and `pv` are kWh per hour and required. The price roles are optional;
   without them `--import-price`, `--export-price`, `--offpeak-import-price` and
   `--offpeak-hours` give the tariff.
3. Run, from the repo root with `numpy` and `highspy` installed:

```
python tools/strategy_sim.py --stats ~/private/stats.json --roles ~/private/roles.json \
    --capacity-kwh 10 --tz Europe/Amsterdam --out ~/private/report.json
```

The table goes to stdout, the JSON to `--out`. Two runs on the same input give the
same output.

## Privacy guards

* Output uses allow-listed keys only; any string shaped like an entity id
  (`domain.object`) aborts the run with an error and nothing is written.
* `--out` is refused when it lies inside a git tree.
* Months with fewer than `--min-days` days (default 3) are hidden; the count of
  hidden groups is reported.
* The sha256 of the statistics and roles files is recorded in the output.

The synthetic fixture in `tests/fixtures/strategy_sim/` drives the tests; it is not
a real installation.
