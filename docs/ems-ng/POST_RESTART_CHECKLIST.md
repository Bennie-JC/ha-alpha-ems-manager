# Post-restart checklist

What must be correct after a full Home Assistant restart. Gate 11 of
`RELEASE_READINESS.md` points here. The restart-cycle run in
`scripts/restart_cycle/` checks the same items and writes the result JSON.

## Scope

Every item applies to a restart of the whole Home Assistant process with the
integration configured. Product keys only: no entity ids or data of a real
installation belong in this document.

## Plan cycles bound

Plan cycle bound: 3

The integration resumes or recomputes its plan and steers the battery within
this many plan cycles after the restart. A longer wait is a failure.
`tests/test_docs_post_restart_checklist.py` compares the number with the
constant in `scripts/restart_cycle/checks.py`.

## Entities (must have a value or a reason)

- Every entity of the integration exists in the state machine.
- A state of `unknown` or `unavailable` is allowed only when the entity
  carries an `unavailable_reason` (or `reason`) attribute that explains it.
- The options flow, the config flow and the generated dashboard still load.

## Statuses (plan source, recovery state)

- `plan_source` shows where the plan came from: a stored plan while it is
  still valid, otherwise a fresh solve.
- `restart_source` (diagnostics) names how the runner resumed after the
  restart. `ok_streak` (diagnostics) shows the recovery streak.
- `lp_missing` and `plan_missing` are gone once the bound has passed, and no
  plan is still in `lp_recovering` or `recovery_timeout`.
- When a plan status carries a `fallback_reason`, it names the cause.

## Repair notices (expected per scenario)

- After a clean restart (install, upgrade, core update, warm restart) no
  repair notice of the integration is open.
- A notice such as `tariff_registry_invalid` is expected only in a
  scenario that sets it up on purpose, never after a clean restart.

## Migrations

A config-entry migration that changes the options must not make the first
start cold: `restart_gate.restart_source` is `marker` and `marker_honoured` is
true when the stored marker is younger than one plan cycle. When it is not
honoured, `restart_gate.marker_invalid_reason` says why (`absent`,
`options_hash_mismatch`, `profile_mismatch`, `expired`, `malformed`) and one
INFO line names the same reason.

## Log

No ERROR or WARNING line from the integration's loggers during the restart
and the bound that follows it.

## Evidence (the result JSON)

Attach the restart-cycle result JSON to the release evidence. Every check in it
must be green. Check it with
`python scripts/programme_health.py --restart-result <result.json>`.

## Fix-and-rerun rule

When a problem is found, fix it, then rerun the full cycle including the
restart. A partial rerun or a manual correction of the state does not count.
