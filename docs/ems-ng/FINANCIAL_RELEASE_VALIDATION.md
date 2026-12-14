# Financial release validation

Every release completes this checklist step before it ships. Money decisions
(what a supplier pays for feed-in, what a term costs) must be backed by evidence
outside the code, and the tests below keep the catalogue honest.

Definitions of every money figure: [FINANCIAL_DEFINITIONS.md](FINANCIAL_DEFINITIONS.md).

## Rules

- This document is generic. No installation data, household figures, measured
  profiles or personal names are committed, here or anywhere in the repository.
  Private data used for a replay stays outside the repository and is never
  copied into a commit, issue or pull request.
- Record only pass or fail, the date and a link to public evidence.
- Steps marked `planned` in the block below are not built yet. Complete them by
  hand until they exist; the docs test lets only planned steps point at paths
  that do not exist yet.

## Steps

### 1. Evidence review of the catalogue

Review every tariff and term in `registry.json` independently against official
supplier sources. For each one record the link, the date and the quoted figure.
A component stays `confirmed: false` until the page states figure, unit and VAT
basis.

Regenerate `registry_index.json` (its `sha256` and `data_version`) in the same
commit as any change to `registry.json`; `test_shipped_index_matches_the_bundled_file` fails otherwise.

### 2. Sign and type test

Run the sign and type test: every component kind must match its sign and
meaning (cost, compensation, bonus), and every supplier needs a sign class. A
confirmed component with an open type question fails it.

### 3. Net-metering tests for 2026 and 2027

Run the netting tests for the year with netting (2026) and the year without it
(2027), so the statutory end of netting is exercised in both directions.

### 4. Replay harness

Replay recorded market and load data through the planner and compare cost with
the expected tariffs. The data comes from outside the repository and never
enters it. The entry point is `experiments/twin/twin/replay_private_run.py`,
run as a module (`python -m twin.replay_private_run`, see
`RELEASE_VALIDATION_BETA63.md`). The CI gate workflow stays planned: the
programme branch has no CI.

### 5. Dashboard verify

Verify the dashboard against a live registry export. Every value shown as
unknown needs a written explanation (unconfirmed component, missing source,
unsupported unit).

## Machine-checked steps

```release-validation-steps
evidence-review | built | tests/test_registry_source.py
sign-and-type | built | tests/ems/test_registry_sign_and_type.py
net-metering | built | tests/ems/test_comparison_netting.py, tests/ems/test_tariffs_automatic_rules.py
replay-harness | built | experiments/twin/twin/replay_private_run.py
dashboard-verify | built | scripts/dashboard_registry_check.py
workflow-gate | planned | .github/workflows/financial-release-gate.yml
```

## Sign-off

Copy this table into the release record outside the repository and fill it in.
Use a role, never a personal name.

| Step | Result (pass / fail) | Date | Evidence link | Role signing off |
| --- | --- | --- | --- | --- |
| 1. Evidence review | | | | |
| 2. Sign and type test | | | | |
| 3. Net-metering tests | | | | |
| 4. Replay harness | | | | |
| 5. Dashboard verify | | | | |
