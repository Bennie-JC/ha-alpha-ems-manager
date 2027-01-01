# Boiler input: main plan versus shadow joint (trace for P-2716)

Paths are relative to `custom_components/alpha_ems_manager`. Line numbers
are those of the branch this trace was written on.

## Verdict

| Plan | Boiler as flexible load | Boiler/EV ordering |
| --- | --- | --- |
| Main plan (executed solve) | **present** (when `boiler_planning_enabled`, default off) | **absent** |
| Shadow joint (`ev_shadow_joint_enabled`, default off) | **present** (the main plan's boiler load, reused) | **present** |

The comments at `ems_bridge.py:171` and `ems_bridge.py:278` call the boiler
input "shadow-only". That is stale: the same `BoilerInputs` feeds the main
plan. What is shadow-only is the EV load and the boiler-before-EV ordering.

## Path, hop by hop

1. `const.py:1584` / `:1590`: `boiler_planning_enabled`, default `False`.
2. `ems_runner.py:1065`: `_boiler_build` returns no boiler unless that option
   is `True` (and the options and a real temperature reading are valid).
3. `ems_runner.py:1330`: `boiler_from_options` wraps it.
4. `ems_runner.py:3792`: the runner puts the result in
   `BridgeSnapshot.boiler` (`ems_bridge.py:279`) for the main solve.
5. `ems_bridge.py:1163`: `_build` calls `snapshot_devices`, which builds the
   `BoilerBufferLoad` (`ems_bridge.py:1482`, `_boiler_load` at `:1315`).
6. `ems_bridge.py:1205`: `Problem(loads=...)` carries the boiler. **Main plan:
   present.** Its columns share the one LP with the battery, PV and grid
   (`ems/optimizer/model.py:192`, `:354`). `Problem.boiler_before_ev` stays
   `False` (`ems/optimizer/model.py:275`) and there is no EV load: **absent**.
7. `ems_runner.py:5261`: that same problem is kept as `shadow_base`.
8. `ems_runner.py:5317`: only with `ev_shadow_joint_enabled`
   (`const.py:886-887`, default off) the runner calls `_async_shadow_joint`
   (`ems_runner.py:9640`).
9. `ems_runner.py:9674`: `shadow_joint_problem` (`ems_bridge.py:1248`) adds the
   shadow EV to `base` and reuses the boiler load as built for the main plan.
   Passing `boiler_before_ev=True` sets the flag at `ems_bridge.py:1581-1584`,
   only when the boiler and the EV are both present. **Shadow joint: present.**
10. `ems/optimizer/model.py:997-1180`: the exclusivity and ordering rows and
    binaries exist only when that flag (or `all_in_import_price`) is set.

## Consequence for P-2716

Joint optimisation of the boiler **with the battery** is already done by the
main plan: close that part as documentation only. Nothing needs implementing.

What does not exist in the main plan is the boiler **with the EV** (EV load,
exclusivity, boiler-before-EV ordering). That is shadow-only and behind a
default-off option. If P-2716 means this, scope it as a promotion of the
shadow joint into the main solve, not as adding the boiler. Fix the stale
"shadow-only" comments in that follow-up.

## Pinned by tests

`tests/test_ems_bridge_boiler.py`:
`test_trace_verdict_main_plan_has_the_boiler_without_ev_or_ordering` and
`test_trace_verdict_shadow_joint_reuses_the_main_boiler_and_adds_ev`. Both go
through `build_problem_inputs` and `shadow_joint_problem`.
