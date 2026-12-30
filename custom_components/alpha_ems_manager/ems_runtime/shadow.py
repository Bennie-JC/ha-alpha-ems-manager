"""Shadow run, live-target selection and fallback repair issues."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from homeassistant.helpers import issue_registry as ir

from ..const import (
    CONF_STEERING,
    DEFAULT_ALLOW_GRID_CHARGING,
    DEFAULT_STEERING,
    DOMAIN,
    PLAN_CYCLE_MINUTES,
    RELOAD_TOKEN_DATA_KEY,
    STEERING_EMS_LP,
)
from ..economic_snapshot import execution_revision
from ..ems.emergency_reserve.runtime import emergency_enabled
from ..ems.planner.fallback import RECOVERY_MAX_CYCLES
from ..ems.planner.restart_marker import (
    RECOVERY_STALE_FACTOR,
    build_marker,
    build_plan_snapshot,
    marker_valid,
    options_hash,
    plan_snapshot_valid,
    recovery_record_valid,
    recovery_streak_valid,
)
from ..ems_restart_marker_store import RestartMarkerStore
from ..ems_runner import (
    LP_STALE_MINUTES,
    SOURCE_LP,
    apply_strategy,
    export_campaign_min,
    lp_suspended_now,
    plan_snapshot_columns,
)
from .manual_floor import manual_floor_percent
from .registry_notice import resolve_supplier

_LOGGER = logging.getLogger(__name__)

#: A fresh marker is written at most this often (well inside one plan cycle).
_MARKER_SAVE_EVERY = timedelta(minutes=1)


def _marker_keys(coord: Any) -> tuple[str, str, int | None]:
    """Release version, options hash and active supplier profile version."""
    resolution = resolve_supplier(coord.config)
    profile = None if resolution is None else resolution.profile
    version = None if profile is None else int(profile.version)
    return (
        str(coord._restart_release_version),
        options_hash(coord.entry.options),
        version,
    )


def _consume_reload_token(coord: Any, now: datetime, max_age: timedelta) -> bool:
    """Pop the in-process unload token; True when it is younger than max_age."""
    try:
        tokens = coord.hass.data.get(RELOAD_TOKEN_DATA_KEY)
        if not isinstance(tokens, dict):
            return False
        stamp = tokens.pop(coord.entry.entry_id, None)
        if not isinstance(stamp, datetime) or stamp.tzinfo is None:
            return False
        return timedelta(0) <= now - stamp <= max_age
    except Exception:
        return False


def marker_invalid_reason(
    raw: Any,
    now: datetime,
    opts: str,
    profile: int | None,
    max_age: timedelta,
    ignore_options_hash: bool = False,
) -> str | None:
    """Why ``marker_valid`` would refuse ``raw``; None when it would honour it.

    Same comparisons and order as ``marker_valid``. Reasons: ``absent``,
    ``options_hash_mismatch``, ``profile_mismatch``, ``expired`` and the
    catch-all ``malformed``. Never exposes option values or hashes.
    """
    if not raw:
        return "absent"
    try:
        if not isinstance(raw, Mapping):
            return "malformed"
        if not ignore_options_hash and raw.get("options_hash") != opts:
            return "options_hash_mismatch"
        if raw.get("profile_version") != profile:
            return "profile_mismatch"
        stamp = datetime.fromisoformat(raw["last_ok_at"])
        if stamp.tzinfo is None or now.tzinfo is None:
            return "malformed"
        if timedelta(0) <= now - stamp <= max_age:
            return None
        return "expired"
    except Exception:
        return "malformed"


async def _arm_restart(coord: Any, now: datetime) -> None:
    """Load the marker once per start and arm the first-action gate; never raises."""
    live = coord.ems_live
    if getattr(coord, "_restart_armed", False):
        return
    coord._restart_armed = True
    valid = False
    present = False
    restored: tuple[Any, tuple[Any, Any, Any]] | None = None
    reason: str | None = "malformed"
    recovery: tuple[datetime, int] | None = None
    extra_recovery: dict[str, int] = {}
    try:
        from homeassistant.loader import async_get_integration

        integration = await async_get_integration(coord.hass, DOMAIN)
        coord._restart_release_version = str(integration.version)
        store = RestartMarkerStore(coord.hass, coord.entry.entry_id)
        coord._restart_marker_store = store
        raw = await store.async_load()
        release, opts, profile = _marker_keys(coord)
        present = bool(raw)
        cycle = timedelta(minutes=PLAN_CYCLE_MINUTES)
        ignore_hash = _consume_reload_token(coord, now, cycle)
        valid = marker_valid(
            raw,
            now,
            release,
            opts,
            profile,
            cycle,
            ignore_options_hash=ignore_hash,
        )
        reason = (
            None
            if valid
            else marker_invalid_reason(raw, now, opts, profile, cycle, ignore_hash)
            or "malformed"
        )
        if valid and plan_snapshot_valid(
            raw, now, release, opts, profile, timedelta(minutes=LP_STALE_MINUTES)
        ):
            restored = (raw, (release, opts, profile))
            coord._restart_plan_snapshot = dict(raw)
        raw_recovery = await store.async_load_recovery()
        recovery = recovery_record_valid(
            raw_recovery,
            now,
            RECOVERY_STALE_FACTOR
            * RECOVERY_MAX_CYCLES
            * timedelta(minutes=PLAN_CYCLE_MINUTES),
        )
        coord._restart_recovery_saved = recovery
        if recovery is not None:
            # A fresh streak stamp restores the ok streak (never past
            # RECOVERY_CYCLES - 1; the gate guards are still checked live).
            streak = recovery_streak_valid(
                raw_recovery, now, timedelta(minutes=LP_STALE_MINUTES)
            )
            extra_recovery = {"restored_streak": streak} if streak else {}
            coord._restart_recovery_saved = (*recovery, streak)
    except Exception:
        _LOGGER.debug("restart marker check failed; cold start", exc_info=True)
    _LOGGER.info(
        "Restart marker %s (reason: %s); start is %s",
        "honoured" if valid else "not honoured",
        reason or "none",
        "warm" if valid else "cold",
    )
    try:
        # Extra keyword only when a marker existed but was not valid.
        extra: dict[str, Any] = (
            {"marker_present": True} if present and not valid else {}
        )
        extra["marker_invalid_reason"] = reason
        if recovery is None:
            live.arm_restart(valid, **extra)
        else:
            live.arm_restart(valid, recovery, **extra, **extra_recovery)
    except Exception:
        _LOGGER.debug("arming the restart gate failed", exc_info=True)
    if restored is not None:
        try:
            live.restore_plan(*restored)
        except Exception:
            _LOGGER.debug("restoring the stored plan failed", exc_info=True)


def _plan_snapshot(
    coord: Any, now: datetime, release: str, opts: str, profile: int | None
) -> dict[str, Any] | None:
    """A snapshot of the last fresh solve, once per solve quarter; else None."""
    solve = coord.ems_live.fresh_solve()
    if solve is None or solve[0].plan is None:
        return None
    outcome, solved_at = solve
    quarter = solved_at.replace(
        minute=solved_at.minute // 15 * 15, second=0, microsecond=0
    )
    if getattr(coord, "_restart_plan_saved_quarter", None) == quarter:
        return None
    steps = outcome.plan.steps
    battery, grid = plan_snapshot_columns(outcome.plan, len(steps))
    coord._restart_plan_saved_quarter = quarter
    return build_plan_snapshot(
        now, release, opts, profile, quarter, solved_at, battery, grid
    )


async def _save_marker(coord: Any, now: datetime) -> None:
    """Write the marker after a cycle in which the LP steered; never raises."""
    live = coord.ems_live
    store = getattr(coord, "_restart_marker_store", None)
    if store is None or live.source != SOURCE_LP or live.gate_pending:
        return
    last = getattr(coord, "_restart_marker_saved_at", None)
    if last is not None and now - last < _MARKER_SAVE_EVERY:
        return
    try:
        release, opts, profile = _marker_keys(coord)
        marker = build_marker(now, release, opts, profile)
        snapshot = _plan_snapshot(coord, now, release, opts, profile)
        if snapshot is not None:
            coord._restart_plan_snapshot = snapshot
        kept = getattr(coord, "_restart_plan_snapshot", None)
        if kept:
            # One store, one document: the marker refresh keeps the plan.
            await store.async_save_plan({**kept, **marker})
        else:
            await store.async_save_marker(marker)
        coord._restart_marker_saved_at = now
    except Exception:
        _LOGGER.debug("restart marker not written", exc_info=True)


async def _refresh_marker(coord: Any, now: datetime) -> None:
    """Re-stamp the marker on the 60 s safety tick; never raises.

    A refresh runs only at a quarter boundary, so without this the marker can
    be older than one plan cycle when a restart crosses the next boundary. This
    writes no plan snapshot (it keeps the stored one) and only while the LP
    steers, so a stale plan never gets a fresh stamp.
    """
    live = coord.ems_live
    store = getattr(coord, "_restart_marker_store", None)
    if store is None or live.source != SOURCE_LP or live.gate_pending:
        return
    last = getattr(coord, "_restart_marker_saved_at", None)
    if last is not None and now - last < _MARKER_SAVE_EVERY:
        return
    try:
        marker = build_marker(now, *_marker_keys(coord))
        kept = getattr(coord, "_restart_plan_snapshot", None)
        if kept:
            await store.async_save_plan({**kept, **marker})
        else:
            await store.async_save_marker(marker)
        coord._restart_marker_saved_at = now
    except Exception:
        _LOGGER.debug("restart marker not refreshed", exc_info=True)


async def _save_recovery(coord: Any, now: datetime) -> None:
    """Persist the recovery start and reload count; never raises.

    Saved when a recovery opens or its reload count changes (at most once a
    minute); cleared once the chain is back at ``lp_ok``.
    """
    store = getattr(coord, "_restart_marker_store", None)
    if store is None:
        return
    try:
        chain = coord.ems_live.chain
        started = chain.recovery_started_at
        saved = getattr(coord, "_restart_recovery_saved", None)
        if started is None:
            if saved is None:
                return
            await store.async_save_recovery(None)
            coord._restart_recovery_saved = None
            return
        streak = int(chain.ok_streak)
        current = (started, int(chain.reloads), streak)
        if saved == current:
            return
        last = getattr(coord, "_restart_recovery_saved_at", None)
        # A lower streak (a failed solve) is written at once: a stale higher
        # stamp must never be restored by a restart inside the throttle window.
        lowered = isinstance(saved, tuple) and len(saved) > 2 and streak < saved[2]
        if not lowered and last is not None and now - last < _MARKER_SAVE_EVERY:
            return
        await store.async_save_recovery(
            {
                "started_at": started.isoformat(),
                "reloads": current[1],
                "ok_streak": streak,
                "streak_at": now.isoformat(),
            }
        )
        coord._restart_recovery_saved = current
        coord._restart_recovery_saved_at = now
    except Exception:
        _LOGGER.debug("recovery record not written", exc_info=True)


def _reserve_ready(coord: Any) -> bool:
    """Guard 1: the floor is known and an enabled emergency reserve has a source."""
    plan = getattr(coord, "battery_plan", None)
    if getattr(plan, "state", None) is None:
        return False
    if emergency_enabled(coord.entry.options):
        runtime = getattr(coord.ems_shadow, "_emergency", None)
        return getattr(runtime, "reserve_source", None) is not None
    return True


async def run_shadow(coord: Any, now: datetime, view: Any) -> Any:
    """Run the shadow LP planner; a failure is logged and changes nothing.

    Returns this run's outcome, ``None`` when there was none.
    """
    try:
        return await coord.ems_shadow.async_run(coord, now, view)
    except Exception:
        _LOGGER.debug("shadow planner failed", exc_info=True)
        return None


async def live_targets(
    coord: Any,
    now: datetime,
    view: Any,
    published_before: tuple[dict[str, Any], ...] = (),
) -> tuple[dict[str, Any], ...]:
    """Return the targets to publish: the LP's under ``ems_lp``, else none.

    Only data: the result goes through ``parse_target``, ``admit_plan`` and
    ``_async_dispatch`` like any other target. Any failure runs the native mode.
    """
    coord._lp_ran_this_refresh = False
    coord._lp_cycle_completed = False
    try:
        steering = coord.entry.options.get(CONF_STEERING, DEFAULT_STEERING)
        if steering != STEERING_EMS_LP:
            targets = coord.ems_live.select(steering, None, now)
            apply_strategy(coord)
            coord._sync_fallback_issues(steering)
            return targets
        suspended = lp_suspended_now(coord)
        if suspended or getattr(coord.ems_shadow, "suspended", False):
            coord.ems_shadow.sync_suspension(coord)
        if suspended:
            # An outage holds the LP back: no plan, no target, no write.
            return ()
        # The LP must plan before the targets are published, so it runs here
        # and the later shadow call is skipped for this refresh.
        coord._lp_ran_this_refresh = True
        try:
            outcome = await coord.ems_shadow.async_run(coord, now, view)
        except Exception:
            _LOGGER.debug("live LP planner failed", exc_info=True)
            targets = coord.ems_live.select(steering, None, now)
            apply_strategy(coord, "native", "runner_error")
            coord._sync_fallback_issues(steering)
            return targets
        await _arm_restart(coord, now)
        try:
            outcome = coord.ems_live.restored_outcome(
                outcome, now, getattr(coord.ems_shadow, "measured_soc_kwh", None)
            )
        except Exception:
            _LOGGER.debug("restored plan not offered", exc_info=True)
        previous = dict(coord._execution_revisions)
        previous.update({i.get("plan_id"): i for i in published_before})
        floor = _current_step_floor_kwh(coord)
        targets = coord.ems_live.select(
            steering,
            outcome,
            now,
            reserve_floor_kwh=floor,
            previous=previous,
            revision=execution_revision,
            allow_grid_charging=bool(
                getattr(
                    coord.config, "allow_grid_charging", DEFAULT_ALLOW_GRID_CHARGING
                )
            ),
            guard=getattr(coord.ems_shadow, "input_guard", None),
            tariffs=getattr(coord.ems_shadow, "tariff_assessment", None),
            measured_soc_kwh=getattr(coord.ems_shadow, "measured_soc_kwh", None),
            reserve_ready=_reserve_ready(coord),
            hold_executable=_hold_executable(coord, now),
            dwell_run_shift=bool(getattr(coord.config, "dwell_run_shift", False)),
            export_campaign_min_kwh=export_campaign_min(
                getattr(coord.config, "export_campaign_min_kwh", 0.0)
            ),
            suppress_charge_near_full=bool(
                getattr(coord.config, "plan_rows_suppress_charge_near_full", False)
            ),
        )
        # #4400: a completed LP cycle is a publication, also one without a target
        # (no row for any quarter). A failed or own-mode cycle is not.
        coord._lp_cycle_completed = (
            getattr(coord.ems_live, "own_mode_active", False) is False
        )
        await _save_marker(coord, now)
        await _save_recovery(coord, now)
        try:
            coord.ems_shadow.plan_execution.command(
                now, coord.ems_live.commanded_battery_kw
            )
        except Exception:
            _LOGGER.debug("plan-execution command failed", exc_info=True)
        fill = getattr(coord.ems_shadow, "price_fill", None)
        if isinstance(fill, dict):
            # Counts blocked charge, discharge and export rows.
            fill["skipped_modelled_price_quarters"] = (
                coord.ems_live.skipped_modelled_quarters
            )
        apply_strategy(coord)
        coord._sync_fallback_issues(steering)
        return targets
    except Exception:
        _LOGGER.debug("live steering failed; native mode runs", exc_info=True)
        return coord.ems_live.select(STEERING_EMS_LP, None, now)


def sync_fallback_issues(coord: Any, steering: str) -> None:
    """Raise one repair issue per fallback reason; delete after 3 healthy cycles.

    Notification only: it writes nothing to the device, in any control mode.
    """
    live = coord.ems_live
    create, delete = coord.ems_fallback_notices.update(
        live.own_mode_active,
        live.reason,
        steering == STEERING_EMS_LP and live.source == "lp",
    )
    for reason in create:
        ir.async_create_issue(
            coord.hass,
            DOMAIN,
            f"ems_fallback_{reason}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="ems_fallback",
            translation_placeholders={"reason": reason.replace("_", " ")},
        )
    for reason in delete:
        ir.async_delete_issue(coord.hass, DOMAIN, f"ems_fallback_{reason}")


def _hold_executable(coord: Any, now: datetime) -> bool:
    """Whether the coordinator could write an explicit hold now; else False."""
    check = getattr(coord, "hold_executable", None)
    try:
        return callable(check) and check(now) is True
    except Exception:
        return False


def _current_step_floor_kwh(coord: Any) -> float:
    """Economic floor (kWh) of the current step from the snapshot's problem.

    Falls back to the write floor when the snapshot carries none.
    """
    status = getattr(coord.ems_shadow, "recovery_status", None)
    floor = status.get("floor_kwh") if isinstance(status, dict) else None
    if isinstance(floor, (int, float)) and not isinstance(floor, bool):
        return float(floor)
    return _write_floor_kwh(coord)


def _write_floor_kwh(coord: Any) -> float:
    """The current write floor in kWh: protection or reserve, whichever rules.

    Uses the rounded write floor (where the device really stops). Falls back to
    the corrected manual floor when no battery plan exists yet.
    """
    plan = getattr(coord, "battery_plan", None)
    state = getattr(plan, "state", None)
    if plan is not None and state is not None:
        try:
            return float(
                state.limits.energy_for_soc(plan.reserve.rounded_write_floor_percent)
            )
        except Exception:
            _LOGGER.debug("write floor unavailable; manual minimum", exc_info=True)
    return coord.config.battery_capacity_kwh * (manual_floor_percent(coord) / 100.0)
