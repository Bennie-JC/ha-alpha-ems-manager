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
- Set the tariff rules date (`tariff_rules_from`) before the 2027 rules start;
  while it is empty the supplier prices stay as they are, and the diagnostics
  `price.tariff_rules.missing` flag and a daily log warning say so.
- The evidence comes from the weekly shadow ledger and the solve-time
  statistics in the diagnostics download. The figures stay with the director.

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
