# Read-only verification plan for a live installation

Run this plan after installing a release and after a full Home Assistant
restart. Every step only observes. No step changes an option, presses a
button, calls a service, writes to the inverter or edits a dashboard. If a
check needs a change to be provable, it is not part of this plan.

The plan uses generic entity roles only (for example "the battery state of
charge sensor"), never entity ids. Map each role to the entity configured on
your own installation. Record results outside the repository.

Related documents:

- The guard test `tests/test_decision_layer_guard.py` (P-988) pins the
  decision layer in code. This plan checks the same agreement on a live system.
  The file arrives with that work item; until it is on the branch, the name is
  the contract.
- The mode table (P-990) defines which actual mode each plan action must give.
  Use it as the lookup for checks 1 and 9. It arrives with that work item.
- [Safety checklist](SAFETY_CHECKLIST.md) lists every write site; this plan
  needs none of them.

## How to read a check

Each check has: what to observe, the proving sensor role or inverter
read-back, the expected value (pass) and the failing signal (fail). A check
whose proof depends on vendor behaviour that is not confirmed is marked
**unconfirmed**; report it as "not verifiable" rather than as pass or fail.

## Checks

### 1. Actual mode matches the plan action

- Observe: the planned action for the current quarter and the mode the
  inverter is actually in.
- Proof: the next-planned-action sensor, the control state sensor, and the
  inverter's work-mode read-back.
- Pass: the actual mode is the one the mode table gives for that action.
- Fail: the read-back mode differs from the table for the current action for
  more than one refresh cycle.

### 2. Battery power agrees with the plan direction

- Observe: charging, discharging or idle over several consecutive quarters.
- Proof: the battery power sensor (signed) against the planned battery power
  sensor.
- Pass: the sign agrees with the plan, and the magnitude is within the
  inverter's rated limit and the plan's requested power.
- Fail: opposite sign, or sustained power while the plan says idle.

### 3. State of charge stays inside the allowed window

- Observe: the SoC across at least one charge and one discharge phase.
- Proof: the battery SoC sensor, the dynamic battery reserve sensor, and the
  maximum SoC setting as shown by the inverter read-back.
- Pass: SoC never goes below the active reserve floor, nor above the maximum.
- Fail: any sample below the floor or above the maximum.

### 4. Inverter cutoff equals the floor

- Observe: the inverter's own discharge cutoff value.
- Proof: the inverter read-back of the minimum-SoC / cutoff register, against
  the reserve floor shown by the dynamic battery reserve sensor.
- Pass: the read-back cutoff equals the floor, so the inverter itself stops
  at the floor even if Home Assistant is unavailable.
- Fail: a cutoff lower than the floor. Note that cutoff register semantics
  differ per inverter generation: **unconfirmed** where the vendor does not
  document the register.

### 5. Behaviour around dispatch expiry

- Observe: the quarter in which a timed dispatch ends, and the one after it.
- Proof: the inverter's remaining dispatch time read-back, the control state
  sensor, and the actual mode.
- Pass: a fresh dispatch is in place before the previous one runs out, or the
  inverter returns to its safe default mode; no gap with an undefined mode.
- Fail: the remaining time reaches zero while the plan still wants a
  non-default mode and the mode silently changes. Whether the inverter ends a
  dispatch exactly at zero is **unconfirmed** vendor behaviour.

### 6. Stopping at the floor

- Observe: a discharge phase that reaches the reserve floor.
- Proof: the battery SoC sensor, the battery power sensor, and the actual mode.
- Pass: discharge power goes to about zero when SoC reaches the floor and the
  mode leaves discharge.
- Fail: discharge continues below the floor, or power oscillates around it.

### 7. Hold when discharging does not pay

- Observe: a quarter where the plan's economic action is hold because the
  price spread does not cover the battery's cost per kWh.
- Proof: the economic action sensor, the price sensors for the quarter, and
  the battery power sensor.
- Pass: battery power is about zero and the house is served from the grid or
  solar; the economic action sensor says hold.
- Fail: the battery discharges (or charges from the grid) in a quarter whose
  economic action says hold.

### 8. No purchase without a stated reason

- Observe: any quarter where grid import charges the battery.
- Proof: the grid power sensor, the battery power sensor, and the plan
  reason in the next-planned-action sensor attributes.
- Pass: every grid-to-battery quarter has a reason (a cheaper-later spread, a
  required reserve, or an outage target) visible in the plan.
- Fail: grid import into the battery with no reason, or a reason that
  contradicts the price sensors.

### 9. Plan, dashboard and control agree

- Observe: the same quarter in three places.
- Proof: the plan sensors (action and planned power), the shipped dashboard
  cards for the same quarter, and the control state sensor with the actual mode.
- Pass: all three show the same action, and the actual mode matches the mode
  table.
- Fail: any pair disagrees for more than one refresh cycle. This is the
  disagreement the guard test is meant to prevent; capture the diagnostics
  download as evidence.

### 10. Restart leaves no stale control

- Observe: the first few minutes after the full restart.
- Proof: the control state sensor, the plan source attribute, the inverter
  mode read-back.
- Pass: the plan source is a valid stored or fresh plan, or the system is in
  its documented fallback; the inverter is never left in a mode the plan does
  not call for.
- Fail: a mode held from before the restart that no current plan supports.

## Recovery-mode scenarios

These scenarios check the recovery mode on the decision sensor. All of them
only read. Do not force a risk level, change an option or restart anything to
provoke a scenario: wait for it to occur, or report it as "not observed".
The values below are synthetic examples.

Attributes read from the decision sensor:

- `recovery_mode`: one of `normal`, `elevated_risk`, `outage_imminent`.
- `reserve_level`: the active reserve level, one of `normal`, `winter`,
  `elevated`, `storm`, `announced`.
- `level_source`: where the level came from. It is shown for display only and
  never changes the mode.
- The reason list in the decision sensor attributes, and the planned charge
  power of the current quarter from the plan sensors.

The mode follows the active level only, through a fixed table: `normal` and
`winter` give `normal`; `elevated` and `storm` give `elevated_risk`;
`announced` gives `outage_imminent`. The automated side of each scenario is
`tests/test_recovery_mode.py` (the table and the source independence) and
`tests/test_lp_recovery_charge.py` (the recovery charge plan). The live check
is the read below.

### R1. Normal

- Observe: a period with no outage warning, with the state of charge at or
  above the floor.
- Proof: `recovery_mode`, `reserve_level`, `level_source`, the reason and the
  planned charge power.
- Pass: `recovery_mode` is `normal` and `reserve_level` is `normal` or
  `winter`. Example: SoC 60 % with floor 20 % gives planned charge power 0 kW
  for recovery.
- Fail: another mode with these levels; a recovery charge planned while SoC is
  at or above the floor; the attributes missing while a level is known.

### R2. Elevated

- Observe: a period in which the reserve level is `elevated` or `storm`.
- Proof: the same five reads.
- Pass: `recovery_mode` is `elevated_risk`; the reserve floor is not below the
  one in R1; if SoC is below the floor, the planned charge power is positive
  and stays within the inverter's rated limit; the reason names the raised
  level.
- Fail: `normal` or `outage_imminent` with these levels; discharge below the
  raised floor; a recovery charge with no reason.

### R3. Imminent

- Observe: a period in which the level is `announced`.
- Proof: the same five reads.
- Pass: `recovery_mode` is `outage_imminent`; the floor is the highest of the
  three scenarios; the plan keeps or restores SoC up to that floor by grid
  charging only, at a planned power that is positive when SoC is below it.
- Fail: any other mode with this level; discharge to the grid or the house
  below the floor; no planned charge while SoC is below the floor.

### R4. Level transition during a recovery

- Observe: a level change while a recovery charge is running, in both
  directions (rising and falling), over several refresh cycles.
- Proof: the same five reads, sampled each refresh cycle.
- Pass: `recovery_mode` changes in the same cycle as `reserve_level`, and
  always as the table gives; on a rise the floor and the planned charge power
  follow the new level; on a fall the plan stops charging for the old level
  within one cycle after SoC reaches the new floor; a change of
  `level_source` alone never changes `recovery_mode`.
- Fail: mode and level disagree for more than one cycle; the mode flips with
  only a source change; the planned power keeps the old level's target.

### R5. Home Assistant restart mid-recovery

- Observe: a full restart while a recovery is running, then the first
  minutes and the following refresh cycles.
- Proof: the same five reads, the control state sensor, and the inverter
  read-back.
- Pass: the level and mode are present again after the first plan, and equal
  the values before the restart unless the level really changed; the recovery
  deadline continues from the stored start and is not reset by the restart or
  by a reload; the inverter is never left in a mode no plan calls for.
- Fail: the attributes stay empty after the first plan; the mode drops to
  `normal` while the level is still raised; the recovery restarts from zero
  after a reload.

A fail in R3, R4 or R5 blocks the release. R1 and R2 are reported and
triaged.

### D1. Dispatch expiry after a non-executable quarter

- Observe: a quarter whose plan row cannot be executed (for example because
  its action is not allowed at that moment), directly after a quarter in
  which a timed dispatch was running. Watch the boundary between the two.
- Proof: the inverter's remaining dispatch time read-back, the control state
  sensor, the actual mode, and the inverter read-back of the active
  dispatch power and mode.
- Pass: at the boundary the previous quarter's dispatch is ended or replaced
  by the safe default mode; the inverter read-back shows no dispatch power
  from the previous quarter in the non-executable quarter.
- Fail: the previous dispatch keeps running into the non-executable quarter
  (read-back still shows its power and mode), or the remaining time reaches
  zero with the mode left undefined. Whether the inverter ends a dispatch
  exactly at zero is **unconfirmed** vendor behaviour.
- Covered before install by: none yet (pending until #1890 merges).

## Final validation matrix

Run after installation and a full Home Assistant restart. The matrix shows
the seven points of the final validation (directive D-0306). It only
observes: every entry reads a sensor role or an inverter read-back. A
`Covered before install by:` line names an automated gate under `tests/` or
`scripts/`, or `none yet` when that gate is not merged; a gate that is not
merged is marked "pending until #n merges".

### F1. Automatic emergency reserve

- Observe: the three reserve states, one at a time as they occur: reserve off;
  reserve on and not raised; reserve on and raised. Read the reserve state and
  the floor sensors in each.
- Proof: the emergency reserve sensor roles (state, raised flag, reserve
  floor), the dynamic battery reserve sensor, and the inverter cutoff
  read-back.
- Pass: reserve off: the effective floor is the other floor only. Reserve on
  and not raised: the planner works as normal and the reserve floor is shown
  without lifting the effective floor. Reserve on and raised: the effective
  floor equals the higher of the reserve floor and the other floor (the higher
  floor wins).
- Fail: reserve off but a reserve floor still applies; reserve on and not
  raised but the plan behaves as raised; reserve on and raised but discharge
  goes below the higher floor.
- Covered before install by: `tests/ems/test_emergency_reserve_runtime.py`,
  `tests/ems/test_emergency_reserve_safety.py`,
  `tests/test_reserve_rule_matrix.py`. The recovery gate of #1845 is pending
  until #1845 merges.

### F2. Battery protection

- Observe: the three reserve states (reserve off; reserve on and not raised;
  reserve on and raised) against the battery state of charge and the
  inverter's own discharge cutoff.
- Proof: the battery state of charge sensor, the battery power sensor and the
  inverter cutoff read-back.
- Pass: reserve off, and reserve on and not raised: the state of charge does
  not go below the other floor and the read-back cutoff equals it. Reserve on
  and raised: the higher floor wins, so the effective floor equals the higher
  of the reserve floor and the other floor, and the read-back cutoff equals
  it.
- Fail: reserve off, or reserve on and not raised: discharge below the other
  floor. Reserve on and raised: discharge below the higher floor, or a cutoff
  lower than the effective floor.
- Covered before install by: `tests/test_floor_enforcement_own_mode.py`,
  `tests/test_floor_derivations_agree.py`,
  `tests/ems/test_discharge_floor_reserve.py`.

### F3. Financial optimisation

- Observe: the plan over the coming quarters against the prices and the stated
  reason for each purchase, sale or hold.
- Proof: the plan and cost sensor roles, the reason attributes, and the tariff
  confirmation state.
- Pass: every grid purchase has a stated reason; the plan only trades on
  confirmed tariffs; holding is chosen when discharging does not pay.
- Fail: a purchase without a reason; trading on unconfirmed tariffs; a plan
  action that contradicts the prices without a reason.
- Covered before install by: `tests/test_docs_financial_release_validation.py`.

### F4. Configuration

- Observe: the stored configuration and options after the restart.
- Proof: the configuration and diagnostics read-back, compared with the values
  before the restart.
- Pass: every option keeps its value; no option is reset to a default and no
  option from an older release is left over.
- Fail: an option lost or changed by the restart or the upgrade; a leftover
  option from an earlier release.
- Covered before install by: `tests/test_config_flow.py`,
  `tests/test_docs_release_readiness.py`. The upgrade gate of #1845 is pending
  until #1845 merges.

### F5. Sensors

- Observe: every sensor of the integration after the restart.
- Proof: the state of every sensor role, read after the first plan.
- Pass: every sensor exists and none is `unknown` or `unavailable` without a
  stated reason.
- Fail: a missing sensor, or an `unknown` or `unavailable` state without a
  reason.
- Covered before install by: `tests/test_verify_dashboard_entities.py`.

### F6. Dashboard

- Observe: the dashboard cards after the restart.
- Proof: the entities each card refers to, and the card values against the
  sensor roles they show.
- Pass: every card entity exists and is not unknown; plan, dashboard and
  control agree.
- Fail: a card that refers to a missing entity; a card value that disagrees
  with its sensor.
- Covered before install by: `tests/test_verify_dashboard_entities.py`,
  `scripts/restart_cycle`.

### F7. Preservation of historical data and learned data

- Observe: the history and the learned data (learned load, forecast error and
  battery behaviour) before and after the restart and the upgrade.
- Proof: the learned-data sensors and diagnostics blocks, read before and after.
- Pass: the history is complete and the learned data is present and in use;
  nothing is reset to a seed value.
- Fail: history gone or truncated; learned data reset or not used after the
  restart.
- Covered before install by: `tests/test_learned_data_guard.py`,
  `tests/test_learned_data_upgrade.py`, `tests/test_learned_data_in_use.py`.
  The release gate of #1873 is pending until #1873 merges.

## Reporting

Report each check, recovery scenario, final validation point (F1 to F7) and
D1 as pass, fail or not verifiable, with the role-level
observation and no entity ids, personal data or timestamps. A fail in checks
1, 3, 4, 6 or 9 blocks the release; the others are reported and triaged.
In the final validation matrix, a fail in F1 (automatic emergency reserve),
F2 (battery protection), F3 (financial optimisation) or F7 (preservation of
historical data and learned data) blocks the release, and so does a fail in
D1. F4 (configuration), F5 (sensors) and F6 (dashboard) are reported and
triaged.
