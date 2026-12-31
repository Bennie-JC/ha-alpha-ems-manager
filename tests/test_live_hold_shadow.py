# ruff: noqa: F811, PT006
"""Shadow diagnostic ``execution.live_hold_conflicts`` and ``is_hold_decision`` (#4666).

Mode: shadow. ``execution_stop_on_live_hold`` is declared and nothing reads it for
behaviour. Real coordinator, refresh and 60 s tick against a simulated inverter;
all data is synthetic.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import diagnostics as diagnostics_module
from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_ENABLE
from custom_components.alpha_ems_manager.const import (
    HOLD_NOT_EXECUTABLE,
    MAX_ABORTED_CAMPAIGNS_REMEMBERED,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.execution.decision import (
    QuarterDecision,
    is_hold_decision,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ACTION_HOLD,
    ACTION_SELF_CONSUME,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .frank_capture import synthetic_day  # noqa: F401
from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    charge_now_price,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import (
    pub,
    refresh,
    setup,
    t,
    tick,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

FIELDS = {
    "kind",
    "quarter_start",
    "detected_at",
    "latched_action",
    "live_decision",
    "hold_reason",
    "would_stop",
    "stop_route",
    "post_stop_peak_ref",
}


def _decision(action, hold_reason=None):
    return QuarterDecision(
        start=t(10, 0),
        action=action,
        power_kw=0.0,
        reason=None,
        purchase_class=None,
        floor_kwh=1.0,
        plan_id="x",
        hold_reason=hold_reason,
    )


@pytest.mark.parametrize(
    "decision,expected",
    [
        (_decision(ACTION_HOLD), True),
        (_decision(ACTION_SELF_CONSUME, HOLD_NOT_EXECUTABLE), True),
        (_decision(ACTION_SELF_CONSUME), False),
        (_decision(ACTION_CHARGE), False),
        (_decision(ACTION_DISCHARGE), False),
        (None, False),
    ],
)
def test_is_hold_decision(decision, expected) -> None:
    """AC-3: hold and not-executable self_consume are holds; nothing else is."""
    assert is_hold_decision(decision) is expected


def _flip(at, hold):
    """Charge until ``at``, then the live decision is ``hold`` (action, power, ...)."""

    def decide(now):
        return ("charge", 6.5) if now < at else hold

    return decide


async def _run(hass, config_data, frank, surface, hold, option=False, extra=()):
    c, box = await setup(hass, config_data, frank, surface, _flip(t(10, 3), hold))
    c.config = replace(c.config, execution_stop_on_live_hold=option)
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(12, 0): 2.0}),)
    await refresh(hass, c, surface, t(9, 45, 5))
    await refresh(hass, c, surface, t(10, 0, 5))
    states = [await tick(hass, c, surface, t(10, 1, 10))]
    for moment in (t(10, 4, 13), t(10, 5, 13), *extra):
        states.append(await tick(hass, c, surface, moment))
    return c, states


@pytest.mark.parametrize("option", [False, True])
async def test_flip_to_hold_under_an_open_run_is_recorded_once(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    option,
):
    """AC-4/AC-5: one entry with six fields, option on or off; repeats add none."""
    c, states = await _run(
        hass, config_data, frank, live_surface, ("hold", 0.0), option
    )
    assert states[0] == "on"
    entries = c.live_hold_conflicts
    assert len(entries) == 1
    entry = entries[0]
    assert set(entry) == FIELDS
    assert entry["kind"] == "live_hold_flip"
    assert entry["quarter_start"] == t(10, 0).isoformat()
    assert entry["detected_at"] == t(10, 4, 13).isoformat()
    assert entry["latched_action"] == "charge"
    assert entry["live_decision"] == "hold"
    assert entry["hold_reason"] is None
    assert entry["would_stop"] is True
    # #4678 AC-6: the route the option takes, and no stop landed yet.
    assert entry["stop_route"] == ("live_hold_stop" if option else "none")
    # D-0497: the post-stop peak shadow is on by default, so a stop that lands
    # (option on) stamps the entry with its stop time; without a stop it stays None.
    assert entry["post_stop_peak_ref"] == (t(10, 4, 13).isoformat() if option else None)
    # Option off: the stale latch still governs. Option on (#4673): the hold stops it.
    assert states[1:] == (["off", "off"] if option else ["on", "on"])


async def test_not_executable_hold_records_its_reason(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    c, box = await setup(
        hass, config_data, frank, live_surface, _flip(t(10, 3), ("self_consume", 0.0))
    )
    orig = c.current_quarter_decision

    def decision(now=None):
        d = orig(now)
        if d is not None and d.action == ACTION_SELF_CONSUME:
            return replace(d, hold_reason=HOLD_NOT_EXECUTABLE)
        return d

    c.current_quarter_decision = decision
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(12, 0): 2.0}),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    await tick(hass, c, live_surface, t(10, 1, 10))
    await tick(hass, c, live_surface, t(10, 4, 13))
    [entry] = c.live_hold_conflicts
    assert entry["live_decision"] == "self_consume"
    assert entry["hold_reason"] == HOLD_NOT_EXECUTABLE


async def test_plain_self_consume_is_not_a_conflict(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    c, _ = await _run(hass, config_data, frank, live_surface, ("self_consume", 0.0))
    assert c.live_hold_conflicts == []


async def test_list_is_capped(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    """AC-5: the list keeps the newest MAX_ABORTED_CAMPAIGNS_REMEMBERED entries."""
    c, _ = await _run(hass, config_data, frank, live_surface, ("hold", 0.0))
    c._live_hold_conflicts = [
        {"kind": "live_hold_flip", "quarter_start": f"q{i}"}
        for i in range(MAX_ABORTED_CAMPAIGNS_REMEMBERED)
    ]
    await tick(hass, c, live_surface, t(10, 6, 13))
    assert len(c.live_hold_conflicts) == MAX_ABORTED_CAMPAIGNS_REMEMBERED
    assert c.live_hold_conflicts[-1]["quarter_start"] == t(10, 0).isoformat()
    assert c.live_hold_conflicts[0]["quarter_start"] == "q1"


async def test_diagnostics_execution_block_publishes_the_list(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    """AC-6: the key is in the execution block and its entries keep the shape."""
    c, _ = await _run(hass, config_data, frank, live_surface, ("hold", 0.0))
    block = diagnostics_module._execution_block(c)
    assert "live_hold_conflicts" in block
    assert len(block["live_hold_conflicts"]) == 1
    assert set(block["live_hold_conflicts"][0]) == FIELDS
    # An object without the attribute still publishes an empty list.
    shell = object.__new__(AlphaEmsCoordinator)
    shell.data = {}
    block = diagnostics_module._execution_block(shell)
    assert block["live_hold_conflicts"] == []


def _plan_view(c):
    plan = c._plan
    return None if plan is None else (plan.plan_id, plan.rows)


async def test_default_configuration_behaviour_is_unchanged_by_the_shadow(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
):
    """AC-7: with the default option the live-hold flip changes no stop, write or plan.

    The synthetic night is the incident: a charge latched at 10:00, a live hold
    from 10:03. Before this change the stale latch kept the run going, no stop was
    filed and the plan stayed A; the shadow record must leave exactly that.
    """
    c, states = await _run(
        hass, config_data, frank, live_surface, ("hold", 0.0), extra=(t(10, 16, 10),)
    )
    assert c.config.execution_stop_on_live_hold is False
    assert c.live_hold_conflicts  # the shadow saw it ...
    assert states[:3] == ["on", "on", "on"]  # ... and the run was left alone
    assert list(c._recent_stops) == []
    assert _plan_view(c)[0] == "A"
    turned_off = [
        call
        for call in live_surface.calls
        if call.data["entity_id"] == DISPATCH_ENABLE
        and call.service == "turn_off"
        and call.context is not None
    ]
    # No stop write while the stale latch (a charge) governs: unchanged behaviour.
    assert not turned_off


class _FakeLedger:
    def __init__(self) -> None:
        self.write_log: list[dict] = []


class _FakeWriter:
    """Stands in for the backup reserve writer: its step logs a hold raise."""

    def __init__(self) -> None:
        self._real = _FakeLedger()
        self.has_restored_hold = False


async def test_hold_reserve_write_during_a_running_charge_is_recorded(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """AC-8: a boundary refresh keeps the charge row and writes a hold reserve.

    Only the writer is synthetic; the running own charge is the real one. The
    write is neither changed nor suppressed, and a later step adds nothing twice.
    """
    c, box = await setup(hass, config_data, frank, live_surface, _flip(t(11, 0), None))
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(10, 15): 2.0}),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    await tick(hass, c, live_surface, t(10, 1, 10))
    assert live_surface.hass.states.get(DISPATCH_ENABLE).state == "on"

    writer = _FakeWriter()
    stepped = []

    async def step(self, w, now, **financial):
        stepped.append(now)
        w._real.write_log.append(
            {"at": now.isoformat(), "level": 72, "kind": "financial", "reason": None}
        )

    monkeypatch.setattr(
        AlphaEmsCoordinator, "_bind_backup_reserve_writer", lambda s: writer
    )
    monkeypatch.setattr(AlphaEmsCoordinator, "_async_run_backup_reserve_step", step)
    now = t(10, 15, 5)
    await c._async_backup_reserve_step(now)
    assert len(stepped) == 1
    assert writer._real.write_log[0]["level"] == 72  # the write itself is untouched
    [entry] = c.live_hold_conflicts
    assert set(entry) == {
        "kind",
        "quarter_start",
        "detected_at",
        "reserve_pct",
        "written_at",
    }
    assert entry["kind"] == "reserve_hold_during_charge"
    assert entry["reserve_pct"] == 72
    assert entry["written_at"] == now.isoformat()
    assert entry["quarter_start"] == t(10, 15).isoformat()

    # A step that writes nothing new records nothing more.
    async def quiet(self, w, now, **financial):
        return None

    monkeypatch.setattr(AlphaEmsCoordinator, "_async_run_backup_reserve_step", quiet)
    await c._async_backup_reserve_step(t(10, 16, 5))
    assert len(c.live_hold_conflicts) == 1


async def test_hold_reserve_write_without_an_own_run_is_not_recorded(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    c, _ = await setup(hass, config_data, frank, live_surface, _flip(t(11, 0), None))
    writer = _FakeWriter()

    async def step(self, w, now, **financial):
        w._real.write_log.append(
            {"at": now.isoformat(), "level": 72, "kind": "financial", "reason": None}
        )

    monkeypatch.setattr(
        AlphaEmsCoordinator, "_bind_backup_reserve_writer", lambda s: writer
    )
    monkeypatch.setattr(AlphaEmsCoordinator, "_async_run_backup_reserve_step", step)
    await c._async_backup_reserve_step(t(10, 15, 5))
    assert c.live_hold_conflicts == []


@pytest.mark.parametrize("option", [False, True], ids=["option_off", "option_on"])
async def test_late_hold_value_above_price_flip_stops_a_running_charge(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    option,
):
    """#5370: a charge running since the quarter start, the live decision turns
    ``hold_value_above_price`` about 80 s in. Option on: the first tick after the
    flip stops it (reason ``quarter_decision_hold``, row scope). Option off (the
    default): the charge keeps running and no stop is written.
    """
    c, box = await setup(
        hass, config_data, frank, live_surface, _flip(t(10, 1, 20), ("hold", 0.0))
    )
    c.config = replace(c.config, execution_stop_on_live_hold=option)
    orig = c.current_quarter_decision

    def decision(now=None):
        d = orig(now)
        if d is not None and d.action == ACTION_HOLD:
            return replace(d, hold_reason="hold_value_above_price")
        return d

    c.current_quarter_decision = decision
    box["targets"] = (pub(t(10, 0), t(14, 0), {t(10, 0): 2.0, t(12, 0): 2.0}),)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert await tick(hass, c, live_surface, t(10, 1, 10)) == "on"
    state = await tick(hass, c, live_surface, t(10, 1, 25))
    if option:
        assert state == "off"
        [stop] = list(c._recent_stops)
        assert stop["reason"] == "quarter_decision_hold"
        assert stop["scope"] == "row"
    else:
        assert state == "on"
        assert list(c._recent_stops) == []
    assert c.config.execution_stop_on_live_hold is option
