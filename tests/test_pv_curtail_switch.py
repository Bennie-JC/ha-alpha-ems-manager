"""PV off (curtail) only for the LP's own curtail row at a negative export value.

Pure decision tests, the persisted claim, and a real coordinator driven against a
control surface that answers its writes. Floors and limits are synthetic and
deliberately unequal (lessons 9f4c9193, 7f243f0f).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import (
    GateResult,
    read_snapshot,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_ENABLE,
    DISPATCH_PV_SWITCH,
    NUMBER_DISCHARGE_CUTOFF_SOC,
    SENSOR_DISCHARGE_CUTOFF_SOC,
    plan_dispatch_cleanup,
)
from custom_components.alpha_ems_manager.ems.execution.pv_curtail import (
    PV_OFF_REFUSE_BATTERY_CAN_TAKE,
    PV_OFF_REFUSE_BATTERY_UNREADABLE,
    PV_OFF_REFUSE_EXPORT_NOT_NEGATIVE,
    PV_OFF_REFUSE_FIRST_USE_FAILED,
    PV_OFF_REFUSE_FLAG_CLOSED,
    PV_OFF_REFUSE_NO_CURTAIL_ROW,
    battery_unable_to_take,
    pv_off_refusal,
)
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP
from custom_components.alpha_ems_manager.storage import LearningStore
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface
from .test_mode1_live_action import (
    CUTOFFS,
    RESERVES,
    World,
    _drive,
    _start,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

# -- the pure decision ---------------------------------------------------------


@pytest.mark.parametrize(
    ("soc", "ceiling", "limit", "surplus", "expected"),
    [
        (60.0, 97.0, 5.0, 2.0, False),  # room and power: able
        (97.0, 97.0, 5.0, 2.0, True),  # at the readable maximum SoC
        (99.0, 97.0, 5.0, 2.0, True),  # above it
        (60.0, 97.0, 2.0, 2.0, True),  # charge limit equal to the surplus
        (60.0, 97.0, 1.5, 2.0, True),  # charge limit below the surplus
        (None, 97.0, 5.0, 2.0, None),
        (60.0, None, 5.0, 2.0, None),
        (60.0, 97.0, None, 2.0, None),
        (60.0, 97.0, 5.0, None, None),
        (float("nan"), 97.0, 5.0, 2.0, None),
        (60.0, 97.0, float("inf"), 2.0, None),
    ],
)
def test_battery_unable_to_take(soc, ceiling, limit, surplus, expected) -> None:
    assert battery_unable_to_take(soc, ceiling, limit, surplus) is expected


def _refusal(**kwargs):
    base = {
        "flag_open": True,
        "curtail_row": True,
        "export_value_eur_kwh": -0.03,
        "unable": True,
    }
    return pv_off_refusal(**{**base, **kwargs})


def test_pv_off_refusal_names_each_condition() -> None:
    assert _refusal() is None
    assert _refusal(flag_open=False) == PV_OFF_REFUSE_FLAG_CLOSED
    assert _refusal(curtail_row=False) == PV_OFF_REFUSE_NO_CURTAIL_ROW
    assert _refusal(export_value_eur_kwh=0.0) == PV_OFF_REFUSE_EXPORT_NOT_NEGATIVE
    assert _refusal(export_value_eur_kwh=0.05) == PV_OFF_REFUSE_EXPORT_NOT_NEGATIVE
    assert _refusal(export_value_eur_kwh=None) == PV_OFF_REFUSE_EXPORT_NOT_NEGATIVE
    assert _refusal(unable=False) == PV_OFF_REFUSE_BATTERY_CAN_TAKE
    assert _refusal(unable=None) == PV_OFF_REFUSE_BATTERY_UNREADABLE
    assert _refusal(first_use_failed=True) == PV_OFF_REFUSE_FIRST_USE_FAILED


# -- the persisted claim -------------------------------------------------------


async def test_the_pv_off_claim_survives_a_save_and_load_and_only_true_counts(
    hass,
) -> None:
    store = LearningStore(hass, "e1")
    assert store.pv_off is False
    assert "pv_off" not in store.to_dict().get("execution", {})
    store.pv_off = True
    saved = store.to_dict()
    assert saved["execution"]["pv_off"] is True
    for raw, expected in (
        (saved, True),
        ({**saved, "execution": {"pv_off": 1}}, False),
    ):
        loaded = LearningStore(hass, "e1")
        with patch.object(
            type(loaded._store), "async_load", AsyncMock(return_value=raw)
        ):
            await loaded.async_load("Europe/Amsterdam")
        assert loaded.pv_off is expected


# -- the real coordinator ------------------------------------------------------

#: Synthetic read-back limits (kW, percent) and curtail row (EUR/kWh, kW).
LIMITS = SimpleNamespace(max_soc_percent=97.0, max_charge_kw=3.0)
CURTAIL = (-0.04, 4.0)


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def set_plan(coordinator, reserve, limits) -> None:
    """Put the synthetic reserve and read-back limits into the published plan."""
    plan = coordinator.data["battery_plan"]
    coordinator.data["battery_plan"] = replace(
        plan, reserve=reserve, state=replace(plan.state, limits=limits)
    )


class Rig:
    """A coordinator with a curtail row at the current quarter."""

    def __init__(self, hass, coordinator, surface, world, now):
        self.hass, self.coordinator, self.surface = hass, coordinator, surface
        self.world, self.now = world, now

    def set_limits(self, limits) -> None:
        set_plan(self.coordinator, self.world.reserve, limits)

    def row(self, value=CURTAIL) -> None:
        start = self.now.replace(
            minute=self.now.minute // 15 * 15, second=0, microsecond=0
        )
        live = self.coordinator.ems_live
        live.source = SOURCE_LP
        live.curtail_rows = {} if value is None else {start: value}

    async def tick(self) -> None:
        coordinator = self.coordinator
        snapshot = read_snapshot(self.hass, options=coordinator._schedule_options)
        async with coordinator._execution_lock:
            await coordinator._async_pv_switch(self.now, snapshot)
        self.now += timedelta(seconds=60)

    def pv_calls(self, service: str | None = None) -> list:
        return [
            c
            for c in self.surface.calls
            if c.data["entity_id"] == DISPATCH_PV_SWITCH
            and (service is None or c.service == service)
        ]


async def _rig(
    hass, config_data, frank, surface, monkeypatch, *, flag=True, reserve="reserve-off"
):
    from .forecast_helpers import NORMAL, local

    world = World(RESERVES[reserve], CUTOFFS["cutoff-mid"], soc=98.0)
    cls = coord_mod.AlphaEmsCoordinator
    gate = GateResult(True, "open") if flag else GateResult(False, "not_recognised")
    monkeypatch.setattr(cls, "_mode1_gate", lambda self, snapshot: gate)
    monkeypatch.setattr(cls, "_read_soc_percent", lambda self: world.soc)
    monkeypatch.setattr(
        coord_mod, "read_discharge_cutoff_percent", lambda hass: world.cutoff
    )

    coordinator = await _start(hass, config_data, frank)
    await _drive(hass, coordinator, surface, range(1))
    set_plan(coordinator, world.reserve, LIMITS)
    hass.states.async_set(DISPATCH_PV_SWITCH, "on")
    surface.calls.clear()
    now = local(NORMAL, 10, 20)
    surface.at(now)
    rig = Rig(hass, coordinator, surface, world, now)
    rig.row()
    return rig


def _written(rig, entity_id) -> list[float]:
    return [
        float(c.data["value"])
        for c in rig.surface.calls
        if c.data["entity_id"] == entity_id
    ]


async def test_flag_closed_sends_no_pv_off(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch, flag=False)
    await rig.tick()
    assert rig.pv_calls() == []
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "on"


@pytest.mark.parametrize(
    "value", [None, (0.0, 4.0), (0.05, 4.0)], ids=["no-row", "zero", "positive"]
)
async def test_no_curtail_row_or_a_non_negative_export_value_sends_no_pv_off(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, value
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    rig.row(value)
    await rig.tick()
    assert rig.pv_calls() == []


async def test_a_row_of_another_quarter_or_a_non_lp_source_sends_no_pv_off(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    rig.now += timedelta(minutes=15)  # the row is for the previous quarter
    await rig.tick()
    assert rig.pv_calls() == []
    rig.now -= timedelta(minutes=15)
    rig.coordinator.ems_live.source = "alphaess_own"
    await rig.tick()
    assert rig.pv_calls() == []


@pytest.mark.parametrize(
    ("soc", "limits"),
    [
        (60.0, LIMITS),  # room, and 3.0 kW above the 2.0 kW surplus: able
        (None, LIMITS),  # unreadable SoC
        (98.0, SimpleNamespace(max_soc_percent=None, max_charge_kw=3.0)),
        (98.0, SimpleNamespace(max_soc_percent=97.0, max_charge_kw=None)),
    ],
    ids=[
        "battery-can-take",
        "soc-unreadable",
        "max-soc-unreadable",
        "limit-unreadable",
    ],
)
async def test_pv_off_is_refused_when_the_battery_can_take_it_or_data_is_unreadable(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, soc, limits
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    rig.world.soc = soc
    rig.set_limits(limits)
    rig.row((-0.04, 2.0))
    await rig.tick()
    assert rig.pv_calls() == []


@pytest.mark.parametrize("cutoff", list(CUTOFFS.values()), ids=list(CUTOFFS))
@pytest.mark.parametrize("reserve", list(RESERVES), ids=list(RESERVES))
async def test_the_first_pv_off_is_recorded_only_with_a_matching_read_back(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,
    monkeypatch,
    reserve,
    cutoff,
) -> None:
    rig = await _rig(
        hass, config_data, frank, live_surface, monkeypatch, reserve=reserve
    )
    rig.world.cutoff = cutoff
    coordinator = rig.coordinator
    assert coordinator._last_pv_command is None
    await rig.tick()
    assert [c.service for c in rig.pv_calls()] == ["turn_off"]
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "off"
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    assert coordinator._last_pv_command is False
    assert coordinator._holds_pv_off_claim() is True
    assert coordinator.store.pv_off is True
    # The cutoff written is the higher of the write floor and the read-back cutoff,
    # and the cutoff entity itself is never written.
    assert _written(rig, DISPATCH_CUTOFF_SOC) == [rig.world.floor]
    written = {c.data["entity_id"] for c in rig.surface.calls}
    assert NUMBER_DISCHARGE_CUTOFF_SOC not in written
    assert SENSOR_DISCHARGE_CUTOFF_SOC not in written


async def test_a_first_pv_off_that_does_not_read_back_restores_pv_and_stops(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    real_apply = live_surface._apply

    def ignore_pv_off(call, value):
        if call.data["entity_id"] == DISPATCH_PV_SWITCH and value == "off":
            live_surface.calls.append(call)  # accepted, but the state stays on
            return
        real_apply(call, value)

    monkeypatch.setattr(live_surface, "_apply", ignore_pv_off)
    coordinator = rig.coordinator
    await rig.tick()
    assert coordinator._last_pv_command is not False
    assert coordinator._pv_first_use_failed is True
    assert [c.service for c in rig.pv_calls()][-1] == "turn_on"
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "on"
    assert coordinator._holds_pv_off_claim() is False
    # No further PV-off, however many ticks the curtail row lasts.
    live_surface.calls.clear()
    for _ in range(3):
        await rig.tick()
    assert [c for c in rig.pv_calls() if c.service == "turn_off"] == []


async def test_after_a_restart_with_the_record_pv_is_switched_on_before_anything_else(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    coordinator = rig.coordinator
    await rig.tick()
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "off"
    # A restart: in-memory state gone, the persisted claim stays, PV still off.
    coordinator._last_pv_command = None
    coordinator._pv_restore_pending = False
    coordinator._restore_pv_off_claim()
    assert coordinator._pv_restore_pending is True
    live_surface.calls.clear()
    # The very first write of the new run is some other command.
    other = plan_dispatch_cleanup(21)
    assert await coordinator._async_send_locked(other, now=rig.now, verify=None)
    assert live_surface.calls[0].data["entity_id"] == DISPATCH_PV_SWITCH
    assert live_surface.calls[0].service == "turn_on"
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "on"
    assert coordinator._holds_pv_off_claim() is False
    assert coordinator._pv_restore_pending is False


async def test_a_restart_without_the_record_restores_nothing(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    coordinator = rig.coordinator
    coordinator._restore_pv_off_claim()
    assert coordinator._pv_restore_pending is False
    assert await coordinator._async_send_locked(
        (plan_dispatch_cleanup(21)[0],), now=rig.now, verify=None
    )
    assert rig.pv_calls() == []


async def test_a_restart_tick_sends_pv_on_while_the_row_still_asks_for_off(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    await rig.tick()
    coordinator = rig.coordinator
    coordinator._last_pv_command = None
    coordinator._restore_pv_off_claim()
    live_surface.calls.clear()
    await rig.tick()
    assert next(c.service for c in rig.pv_calls()) == "turn_on"
    assert live_surface.calls[0].data["entity_id"] == DISPATCH_PV_SWITCH


async def test_a_missing_plan_or_the_end_of_the_window_ends_in_pv_on(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    await rig.tick()
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "off"
    rig.coordinator.ems_live.source = "alphaess_own"  # missing plan: own mode
    await rig.tick()
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "on"
    assert rig.coordinator._holds_pv_off_claim() is False
    # End of the window: a new quarter without a curtail row.
    rig.row()
    rig.coordinator._pv_first_use_failed = False
    await rig.tick()
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "off"
    rig.row(None)
    await rig.tick()
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "on"
    assert rig.coordinator._holds_pv_off_claim() is False


async def test_the_existing_cleanup_clears_the_claim_with_pv_on(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """A connection loss ends in the existing cleanup, whose PV-on step ends it."""
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    await rig.tick()
    coordinator = rig.coordinator
    assert coordinator._holds_pv_off_claim() is True
    assert await coordinator._async_send_locked(
        plan_dispatch_cleanup(21), now=rig.now, verify=None
    )
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "on"
    assert coordinator._holds_pv_off_claim() is False
    assert coordinator._last_pv_command is True


async def test_a_pv_on_that_does_not_read_back_keeps_the_claim(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    await rig.tick()
    real_apply = live_surface._apply

    def ignore_pv_on(call, value):
        if call.data["entity_id"] == DISPATCH_PV_SWITCH and value == "on":
            live_surface.calls.append(call)
            return
        real_apply(call, value)

    monkeypatch.setattr(live_surface, "_apply", ignore_pv_on)
    rig.row(None)
    await rig.tick()
    assert rig.coordinator._holds_pv_off_claim() is True
    # The restore is retried on the next tick.
    live_surface.calls.clear()
    await rig.tick()
    assert [c.service for c in rig.pv_calls()] == ["turn_on"]


async def test_a_dry_run_sends_and_records_no_pv_off(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    object.__setattr__(rig.coordinator.config, "dry_run", True)
    await rig.tick()
    assert rig.pv_calls() == []
    assert rig.coordinator._holds_pv_off_claim() is False
    assert rig.coordinator._last_pv_command is None


def test_the_pv_flag_closes_when_the_read_back_differs_from_the_record() -> None:
    from custom_components.alpha_ems_manager.alphaess_adapter import pv_switch_gate

    snap = SimpleNamespace(dispatch_pv_enabled=True)
    assert pv_switch_gate(GateResult(True, "open"), snap, None).open is True
    assert pv_switch_gate(GateResult(True, "open"), snap, False).open is False


def test_the_pv_flag_stays_closed_for_a_recognised_install_without_shadow() -> None:
    from custom_components.alpha_ems_manager.alphaess_adapter import (
        mode1_gate,
        pv_switch_gate,
    )
    from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_ENTITIES
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        RecognitionInputs,
        recognise,
    )

    report = recognise(
        RecognitionInputs(
            None,
            None,
            {},
            tuple(f"Mode ({n})" for n in (1, 2, 3, 4, 5, 6, 7, 19)),
            dict.fromkeys(DISPATCH_ENTITIES, True),
        )
    )
    assert report.recognised is True
    snap = SimpleNamespace(
        dispatch_pv_enabled=True,
        dispatch_enabled=False,
        dispatch_selected_mode="x",
        owner_marker="x",
    )
    mode1 = mode1_gate(report, snap)
    assert mode1.open is False
    assert pv_switch_gate(mode1, snap, None).open is False


# -- the LP's curtail rows, the bridge flag and the send site -------------------


def _step(index: int, **kwargs):
    from custom_components.alpha_ems_manager.ems.optimizer.result import StepPlan

    values = {
        "import_kwh": 0.0,
        "export_kwh": 0.0,
        "charge_ac_kwh": 0.0,
        "discharge_ac_kwh": 0.0,
        "pv_used_kwh": 0.0,
        "curtailed_kwh": 0.0,
        "spill_kwh": 0.0,
        "soc_kwh": 5.0,
        "stored_energy_value_eur_kwh": 0.0,
    }
    return StepPlan(step=index, **{**values, **kwargs})


def test_the_selector_publishes_only_the_lp_curtail_rows_with_value_and_surplus() -> (
    None
):
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        plan_to_quarter_rows,
    )

    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    plan = SimpleNamespace(
        steps=(_step(0, curtailed_kwh=1.0), _step(1), _step(2, curtailed_kwh=0.5)),
        simultaneous_steps=(),
    )
    rows = plan_to_quarter_rows(plan, now)
    selector = ems_runner.LiveSelector()
    assert selector.curtail_rows == {}
    selector.problem = SimpleNamespace(export_price=[-0.04, 0.10, 0.02])
    found = selector._curtail_rows_of(plan, rows)
    assert found == {
        now: (-0.04, 4.0),  # 1.0 kWh in a quarter hour is 4.0 kW
        now + timedelta(minutes=30): (0.02, 2.0),  # a non-negative value is kept
    }
    selector.curtail_rows = found
    selector._own_mode("test")
    assert selector.curtail_rows == {}
    selector.problem = None
    assert selector._curtail_rows_of(plan, rows) == {}


@pytest.mark.parametrize(
    ("flag", "allowed", "reason"),
    [
        (False, False, "steering_ems_lp_no_executable_command"),
        (True, True, "allowed"),
    ],
)
def test_the_lp_may_plan_a_curtail_under_live_steering_only_with_the_pv_flag(
    flag, allowed, reason
) -> None:
    from custom_components.alpha_ems_manager import ems_bridge as bridge

    snap = SimpleNamespace(
        pv_curtail_supported=True, steering="ems_lp", pv_switch_open=flag
    )
    assert bridge.curtail_decision(snap) == (allowed, reason)
    off = SimpleNamespace(
        pv_curtail_supported=False, steering="ems_lp", pv_switch_open=flag
    )
    assert bridge.curtail_decision(off) == (False, "pv_curtail_not_supported")


async def test_the_send_site_passes_the_pv_flag_to_the_adapter(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch)
    seen: list[bool] = []
    real = coord_mod.async_execute

    async def spy(*args, **kwargs):
        seen.append(kwargs.get("pv_switch_open"))
        return await real(*args, **kwargs)

    monkeypatch.setattr(coord_mod, "async_execute", spy)
    await rig.tick()
    assert seen and all(flag is True for flag in seen)
    # A flag that is closed at the moment of the send refuses the PV-off there.
    rig.coordinator._pv_first_use_failed = False
    rig.row(None)
    await rig.tick()
    assert hass.states.get(DISPATCH_PV_SWITCH).state == "on"


async def test_a_closed_flag_is_refused_at_the_send_site_too(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    from custom_components.alpha_ems_manager.alphaess_device import (
        plan_dispatch_floor_hold,
    )

    rig = await _rig(hass, config_data, frank, live_surface, monkeypatch, flag=False)
    coordinator = rig.coordinator
    steps = plan_dispatch_floor_hold(21, 20, None, pv_enabled=False)
    coordinator._pv_switch_open = False
    assert not await coordinator._async_send_locked(steps, now=rig.now, verify=None)
    assert rig.pv_calls() == []
