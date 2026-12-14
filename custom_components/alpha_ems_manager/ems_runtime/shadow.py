"""Shadow run, live-target selection and fallback repair issues."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from homeassistant.helpers import issue_registry as ir

from ..const import (
    CONF_STEERING,
    DEFAULT_ALLOW_GRID_CHARGING,
    DEFAULT_STEERING,
    DOMAIN,
    STEERING_EMS_LP,
)
from ..economic_snapshot import execution_revision
from ..ems_runner import apply_strategy, lp_suspended_now

_LOGGER = logging.getLogger(__name__)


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
        previous = dict(coord._execution_revisions)
        previous.update({i.get("plan_id"): i for i in published_before})
        floor = _write_floor_kwh(coord)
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
        )
        try:
            coord.ems_shadow.plan_execution.command(
                now, coord.ems_live.commanded_battery_kw
            )
        except Exception:
            _LOGGER.debug("plan-execution command failed", exc_info=True)
        fill = getattr(coord.ems_shadow, "price_fill", None)
        if isinstance(fill, dict):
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


def _write_floor_kwh(coord: Any) -> float:
    """The current write floor in kWh: protection or reserve, whichever rules.

    Falls back to the raw manual minimum when no battery plan exists yet.
    """
    plan = getattr(coord, "battery_plan", None)
    state = getattr(plan, "state", None)
    if plan is not None and state is not None:
        try:
            return float(state.limits.energy_for_soc(plan.reserve.write_floor_percent))
        except Exception:
            _LOGGER.debug("write floor unavailable; manual minimum", exc_info=True)
    return coord.config.battery_capacity_kwh * (
        coord.config.battery_min_soc_percent / 100.0
    )
