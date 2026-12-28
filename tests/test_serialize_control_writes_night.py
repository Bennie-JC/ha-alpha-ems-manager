"""Option ``serialize_control_writes`` (#4780, on by default): the night is unchanged.

The option lives in the send path only. On one synthetic night (cheap charge,
evening discharge, hold) a real ``solve_joint_gated`` gives the same charge,
discharge and hold rows and the same reserve whether the option is absent (on)
or at its default, and the write list that ``async_execute`` sends for those rows
is identical with the guard off and with the guard on (the default) when nothing
overlaps.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_adapter import (
    ControlWriteGuard,
    async_execute,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_MODE_SELECT,
    PERMITTED_SERVICES,
    plan_dispatch_arm,
)
from custom_components.alpha_ems_manager.const import (
    CONF_SERIALIZE_CONTROL_WRITES,
    DEFAULT_SERIALIZE_CONTROL_WRITES,
    EXECUTION_INTENT_GRID_CHARGE,
)
from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator,
    SourceConfig,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    plan_to_quarter_rows,
)
from custom_components.alpha_ems_manager.ems_bridge import solve_joint_gated
from tests.dispatch_labels import STANDARD_MODE_LABELS, STANDARD_OPTIONS

from .ems.lp_scenario_helpers import STEPS_PER_DAY as N
from .ems.lp_scenario_helpers import battery, make_problem


def _night_problem():
    price = []
    for q in range(N):
        hour = (18 + q // 4) % 24
        price.append(0.40 if hour in (18, 19, 20) else 0.06 if 1 <= hour < 5 else 0.18)
    export = [max(0.0, x - 0.03) for x in price]
    return make_problem(
        price, export, [0.15] * N, [0.0] * N, battery(capacity_kwh=8.0, wear=0.0), 6.0
    )


def _fingerprint(problem):
    plan = solve_joint_gated(problem, time_limit_s=10.0)
    rows = plan_to_quarter_rows(plan, datetime(2027, 1, 5, 18, 0, tzinfo=UTC))
    return (
        plan,
        rows,
        {
            "rows": [
                (r.start.isoformat(), r.action, round(r.battery_kwh, 6)) for r in rows
            ],
            "reserve_min_soc_frac": problem.battery.min_soc_frac,
            "end_soc_kwh": round(plan.end_soc_kwh, 6),
        },
    )


async def _write_list(hass, rows, guard) -> list:
    calls: list = []

    async def record(call) -> None:
        calls.append((call.domain, call.service, call.data.get("entity_id"), call.data))

    for domain, service in PERMITTED_SERVICES:
        hass.services.async_register(domain, service, record)
    for row in rows:
        if row.action != "charge":
            continue
        steps = plan_dispatch_arm(
            mode=2,
            mode_labels=STANDARD_MODE_LABELS,
            power_kw=-round(row.battery_kwh * 4, 3),
            cutoff_soc_percent=95,
            duration_minutes=20,
        )
        await async_execute(
            hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
        )
    return calls


def test_option_is_default_on_and_absent_key_reads_as_default() -> None:
    assert DEFAULT_SERIALIZE_CONTROL_WRITES is True
    assert CONF_SERIALIZE_CONTROL_WRITES == "serialize_control_writes"
    assert SourceConfig.__dataclass_fields__["serialize_control_writes"].default is True


async def test_night_rows_reserve_and_write_list_equal_for_absent_default_and_on(
    hass: HomeAssistant,
) -> None:
    hass.states.async_set(
        DISPATCH_MODE_SELECT,
        STANDARD_OPTIONS[1],
        {"options": list(STANDARD_OPTIONS)},
    )
    _, rows_a, absent = _fingerprint(_night_problem())
    _, rows_d, default = _fingerprint(_night_problem())
    actions = {action for _, action, _ in absent["rows"]}
    assert {"charge", "export", "hold"} <= actions
    assert absent == default
    assert absent["reserve_min_soc_frac"] == 0.0

    # Default config (option on): the coordinator hands the guard to the send path.
    shell = SimpleNamespace(
        config=SourceConfig.from_entry(SimpleNamespace(data={}, options={})),
        control_write_guard=ControlWriteGuard(),
    )
    assert shell.config.serialize_control_writes is DEFAULT_SERIALIZE_CONTROL_WRITES
    assert AlphaEmsCoordinator._control_write_guard(shell) is shell.control_write_guard

    writes_absent = await _write_list(hass, rows_a, None)
    assert writes_absent, "the night has charge rows, so writes are sent"
    default_guard = AlphaEmsCoordinator._control_write_guard(shell)
    assert await _write_list(hass, rows_d, default_guard) == writes_absent
    # Option on, writes one after the other: nothing overlaps, nothing is skipped.
    guard = ControlWriteGuard()
    assert await _write_list(hass, rows_d, guard) == writes_absent
    assert guard.skipped == 0 and guard.in_flight == set()


async def test_night_write_list_is_equal_with_idle_helper_automations(
    hass: HomeAssistant,
) -> None:
    """Option on and the helper automations present but idle: same write list.

    The rows are a quarter apart, so every hold is over before the next row; the
    hold sleeps are instant here, the automations never run.
    """
    import asyncio

    from custom_components.alpha_ems_manager.alphaess_adapter import (
        HELPER_TRIGGERED_AUTOMATIONS,
    )

    hass.states.async_set(
        DISPATCH_MODE_SELECT,
        STANDARD_OPTIONS[1],
        {"options": list(STANDARD_OPTIONS)},
    )
    _, rows, _ = _fingerprint(_night_problem())
    writes_off = await _write_list(hass, rows, None)
    for automation in HELPER_TRIGGERED_AUTOMATIONS.values():
        hass.states.async_set(automation, "on", {"current": 0})

    async def instant(_seconds: float) -> None:
        await asyncio.sleep(0)

    guard = ControlWriteGuard(sleep=instant)
    calls: list = []

    async def record(call) -> None:
        calls.append((call.domain, call.service, call.data.get("entity_id"), call.data))

    for domain, service in PERMITTED_SERVICES:
        hass.services.async_remove(domain, service)
        hass.services.async_register(domain, service, record)
    for row in rows:
        if row.action != "charge":
            continue
        steps = plan_dispatch_arm(
            mode=2,
            mode_labels=STANDARD_MODE_LABELS,
            power_kw=-round(row.battery_kwh * 4, 3),
            cutoff_soc_percent=95,
            duration_minutes=20,
        )
        await async_execute(
            hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
        )
        await asyncio.gather(*guard.tasks)
    assert calls == writes_off
    assert guard.skipped == 0 and guard.held == set()
