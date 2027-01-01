# EMS-NG release readiness

This document lists the gates that must hold before the director may switch the
default steering from the legacy DP to the EMS LP.

## Rules

- The default stays the legacy DP. Switching the default is the director's
  decision. It is not automated, and no code path changes it on its own.
- This document is generic. No live timings, ledger figures or installation
  specs are committed, here or anywhere else in the repository. For each gate
  record only pass or fail and the date.
- Before installing the program build, take a backup; the steps and the way
  back to beta.58 are in BACKUP_AND_ROLLBACK.md.
- The tariff rules date (`tariff_rules_from`) may stay empty: empty means
  automatic (the statutory end of netting, 2027-01-01); a stored date is an
  override.
- The evidence comes from the weekly shadow ledger and the solve-time
  statistics in the diagnostics download. The figures stay with the director.

## Programme health

The programme branch has no CI. The programme health run happens once per
release candidate on the programme branch, preferably as a manually dispatched
CI run on that branch, otherwise by one reviewer just before the release. It
runs `python scripts/programme_health.py`: `tests/ems` and the guard tests of
`tests/guard_tests.txt`, and ends with `programme health: pass` or
`programme health: fail`. Record only that word. Builders and reviewers do not
run it per round; per round they run only the project's fixed check command
and the affected tests.

## Benchmark history

This is not a numbered gate: the release workflow checks the release notes only
for gates 7 to 11. Once per release candidate the manager runs
`scripts/benchmark_fixed.py run` for the candidate and attaches the output of
`scripts/benchmark_fixed.py compare --from <previous release> --to <candidate>
--planner-repo <repo>`. See [BENCHMARK.md](BENCHMARK.md). A release without a
history row needs a stated exemption with a reason in the release notes. Record
only `pass`, `fail` or `exempt` plus the date, never figures.

Wording: the benchmark figure is net energy cost including wear (EUR/yr, lower
is better). `compare` shows the advantage versus no battery and versus
self-consumption separately.

## Gates

Each gate has a result line and a sign-off line. Fill them in outside the
repository, or commit only `pass` or `fail` and the date.

### 1. Shadow history

At least 8 weeks of shadow mode: the `weekly_ledger` block of the insight
diagnostics holds 8 or more consecutive weeks.

- Result: pass / fail
- Sign-off (name, date):

### 2. Weekly result

On the SoC-adjusted weekly ledger, the LP is at least as good as the legacy DP
and as the self-consumption baseline in the 8-week total, and it is not worse
than the DP in more than 1 week. This is a decision rule, not a guarantee: the
director may weigh other evidence.

- Result: pass / fail
- Sign-off (name, date):

### 3. Solve time

The p95 solve time is below a budget of 2000 ms, and the maximum is below the
hard limit of 10 s (the `time_limit_s` default in `ems/planner/loop.py`).
The 2000 ms budget is a proposal for the director to confirm. Both values are
read from the solve-time statistics (`p95_ms` and `max_ms`).

- Budget confirmed by the director: yes / no
- Result: pass / fail
- Sign-off (name, date):

### 4. HiGHS on the target platform

`highspy` imports and solves on HAOS aarch64: the smoke test and its CI job
pass, and a manual run on the real host is confirmed.

- Result: pass / fail
- Sign-off (name, date):

### 5. Safety checklist

The safety checklist in [`SAFETY_CHECKLIST.md`](SAFETY_CHECKLIST.md) is signed.

- Result: pass / fail
- Sign-off (name, date):

### 6. Soak test

The 7-day shadow soak test is green.

- Result: pass / fail
- Sign-off (name, date):

### 7. Financial validation

The financial release validation in
[`FINANCIAL_RELEASE_VALIDATION.md`](FINANCIAL_RELEASE_VALIDATION.md) is done and
its result is green. Evidence: that document.

- Result: pass / fail
- Sign-off (name, date):

### 8. Reserve protection

The emergency reserve is protected: the planner never discharges below it and
the reserve tests are green. Evidence: `tests/ems/test_emergency_reserve_*.py`.

- Result: pass / fail
- Sign-off (name, date):

### 9. Sensor values

The sensors show correct values, not only that they exist. Evidence: the
dashboard e2e value checks (`value_problems` in
`scripts/dashboard_e2e/expect.py`) and `tests/test_expectation_sensors.py`.

Expected unknown values: an unknown state passes when it carries one of two
agreed reasons. The forecast reliability sensor (`forecast_reliability`) with
reason `too_few_samples` (fewer measured quarters than needed), and the EV
sensors (`ev_charge_plan`, `ev_expected_soc_at_departure`, `ev_expected_cost`,
`expected_ev_need`) with reason `not_connected` (no car connected). Any other
unknown, or an unknown without a reason, still fails.

- Result: pass / fail
- Sign-off (name, date):

### 10. Practice-based regression tests

The regression tests built from real-life situations are green. Evidence:
`tests/test_release_regressions.py`.

- Result: pass / fail
- Sign-off (name, date):

### 11. Passes after a full HA restart

The integration comes back correctly after a full Home Assistant restart.
Evidence: the restart-cycle result JSON (`scripts/restart_cycle/`; check it with
`python scripts/programme_health.py --restart-result <result.json>`) and the
[POST_RESTART_CHECKLIST](POST_RESTART_CHECKLIST.md) document.

- Step: the integration passes after a full HA restart (full cycle).
- Rule: a problem found means fix, then rerun the full cycle including the
  restart.

- Result: pass / fail
- Sign-off (name, date):

The release workflow refuses to run when the release notes of the version lack,
for each of gates 7 to 11, a line `Gate N: pass` or `Gate N: evidence <reference>`.

## Log check

Count the WARNING lines of the integration in the Home Assistant log during the
acceptance run. An external price-source warning (for example energy-charts
HTTP 502, 503 or 504) while the fallback source works, and that does not keep
repeating, is not a new warning. The client logs one WARNING at the start of an
outage episode, DEBUG while it keeps failing, and one INFO on recovery. It logs
another WARNING when all price sources are down, or when one source has been
down for more than 6 hours.

## Diagnostics keys the gates read

Every key below must occur as a string literal in `diagnostics.py`,
`ems/insight/report.py`, `ems/insight/ledger.py` or `ems/planner/timing.py`;
`tests/test_docs_release_readiness.py` checks it.

```diagnostics-keys
insight
weekly_ledger
comparison
ems_shadow
p95_ms
max_ms
```
