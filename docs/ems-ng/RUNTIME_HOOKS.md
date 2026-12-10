# EMS-NG runtime hooks

New EMS-NG coordinator code goes into `custom_components/alpha_ems_manager/ems_runtime/`
and attaches to the coordinator through the two registries below. It does not
edit `coordinator.py`, which only delegates to this package.

Layout:

- `learned.py`: learned-state persistence and daily battery learning.
- `shadow.py`: the shadow run, live-target selection and fallback repair issues.
- `hooks.py`: the registries (`EmsHooks`, `register_*`, `fire_*`).

The coordinator owns one registry, `coordinator.ems_hooks`. Listeners run in
registration order. A listener that raises is logged and stops neither the
other listeners nor the coordinator. Without listeners nothing happens.

## Finalised-quarter listeners

`register_finalised_quarter(coordinator.ems_hooks, listener)`

- Signature: `listener(coordinator, quarters)`.
- `quarters` is a tuple of `(day_key, index)` pairs, one for every quarter that
  one `_ingest` batch stored, in storage order. Rejected quarters are not in it.
- Fired once per batch, only when the batch stored something, after
  `store.schedule_save()`, `_ems_persist()` and `_schedule_battery_learning()`.
- There is no day-close hook. A consumer that needs a day boundary detects the
  local-date change inside this listener.

## Refresh listeners

`register_refresh(coordinator.ems_hooks, listener)`

- Signature: `listener(coordinator, view)`, with `view` the `RefreshView` of the
  refresh.
- Fired once per refresh, unconditionally, right after the shadow run and the
  `_lp_ran_this_refresh` reset. It also fires when the LP already ran this
  refresh and the shadow run was skipped.
