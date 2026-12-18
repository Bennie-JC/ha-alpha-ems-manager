"""The own power-0 floor hold is released while SoC is well above the floor (#2417).

Synthetic values only. A hold that nothing executes behind (own mode, a mode-1
row at its floor, a refused or inhibited action) blocks the battery while the
house imports, so above ``floor + release margin`` the hold is released (stop and
resting cleanup, no discharge-capable dispatch) and written again at or below
``floor + re-arm margin``. In between the current state is kept (hysteresis).
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.ems.execution.lp_floor_hold import (
    FLOOR_HOLD_REARM_MARGIN_PERCENT,
    FLOOR_HOLD_RELEASE_MARGIN_PERCENT,
    floor_hold_needed,
)

from .test_floor_enforcement_lp_steering import _lp
from .test_floor_enforcement_own_mode import (
    _STATES,
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)
from .test_floor_hold_restart_plan_floor import _active, _recording, _stop_coordinator

READBACK = 10  # the synthetic read-back inverter cutoff of the fake
FAR_ABOVE = 72.0


def _branch(hass, reserve, soc, branch):
    """Return a coordinator in the given execution branch at ``soc``."""
    if branch == "own_mode":
        coord = _coordinator(hass, reserve)
        coord._read_soc_percent = lambda: soc
        return coord
    coord = _lp(hass, reserve, kw=-3.0, soc=soc)
    if branch == "mode1_at_floor":
        coord._quarter = SimpleNamespace(intent="discharge")
        coord._mode1_send_refusal = lambda intent: "refused"
    return coord


def _cutoff_writes(written) -> list[float]:
    return [
        step.value
        for steps in written
        for step in steps
        if step.entity_id == DISPATCH_CUTOFF_SOC
    ]


def _touches_inverter_cutoff(written) -> bool:
    return any(
        step.entity_id == NUMBER_DISCHARGE_CUTOFF_SOC
        for steps in written
        for step in steps
    )


@pytest.mark.parametrize("branch", ["own_mode", "mode1_at_floor"])
@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_no_hold_is_written_far_above_the_floor(
    hass: HomeAssistant, branch, reserve, floor
) -> None:
    """AC-1, AC-6: the own_mode and mode1_at_floor branches no longer skip the check."""
    fake = _fake(hass)
    coord = _branch(hass, reserve, FAR_ABOVE, branch)
    written = _recording(coord)
    writes = fake.total_writes
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_ABOVE_FLOOR
    assert fake.total_writes == writes
    assert written == []
    assert coord._floor_hold is None
    assert fake.inverter_mode() != "dispatch"


@pytest.mark.parametrize("branch", ["own_mode", "mode1_at_floor"])
@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_the_hold_is_written_at_the_floor(
    hass: HomeAssistant, branch, reserve, floor
) -> None:
    """AC-3, AC-6: at the floor the volatile hold carries the floor, never below."""
    fake = _fake(hass)
    coord = _branch(hass, reserve, float(floor), branch)
    written = _recording(coord)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    registers = fake.read_back()
    assert registers[DISPATCH_POWER] == 0.0
    assert registers[DISPATCH_CUTOFF_SOC] >= max(floor, READBACK)
    assert min(_cutoff_writes(written)) >= max(floor, READBACK)
    assert not _touches_inverter_cutoff(written)


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_an_existing_hold_is_released_within_one_tick(
    hass: HomeAssistant, reserve, floor
) -> None:
    """AC-1, AC-2, AC-5, AC-6: hold at the floor, SoC 72 %: one renewal releases it."""
    fake = _fake(hass)
    coord = _branch(hass, reserve, float(floor), "own_mode")
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    assert fake.inverter_mode() == "dispatch"
    coord._read_soc_percent = lambda: FAR_ABOVE
    written = _recording(coord)
    await coord._async_renew_floor_hold(NOW + timedelta(seconds=10), _snapshot(hass))
    # Outcome 1 of AC-2: no dispatch of ours is active.
    assert fake.inverter_mode() != "dispatch"
    assert coord._floor_hold is None
    # And whatever cutoff was written is never below the read-back.
    assert min(_cutoff_writes(written)) >= coord._discharge_cutoff_readback()
    assert not _touches_inverter_cutoff(written)
    # The next tick does not write the hold again.
    writes = fake.total_writes
    assert (
        await coord._async_enforce_floor_hold(NOW + timedelta(seconds=20), None)
        == const.FLOOR_ENFORCE_ABOVE_FLOOR
    )
    assert fake.total_writes == writes


async def test_the_hold_is_rearmed_when_the_soc_comes_back_to_the_floor(
    hass: HomeAssistant,
) -> None:
    """AC-3: after the release the approach to the floor writes the hold again."""
    fake = _fake(hass)
    reserve = _reserve(10, 30)
    coord = _branch(hass, reserve, 31.0, "own_mode")
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    coord._read_soc_percent = lambda: FAR_ABOVE
    await coord._async_renew_floor_hold(NOW + timedelta(seconds=10), _snapshot(hass))
    assert coord._floor_hold is None
    coord._read_soc_percent = lambda: 31.0 + FLOOR_HOLD_REARM_MARGIN_PERCENT
    result = await coord._async_enforce_floor_hold(
        NOW + timedelta(seconds=20), _snapshot(hass)
    )
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert fake.inverter_mode() == "dispatch"
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] >= 31.0


async def test_a_soc_sweep_flaps_at_most_once_each_way(hass: HomeAssistant) -> None:
    """AC-4: oscillation between the re-arm and release thresholds writes nothing."""
    _fake(hass)
    floor = 31  # _reserve(10, 30) holds at 31
    coord = _branch(hass, _reserve(10, 30), float(floor), "own_mode")
    mid_low = floor + FLOOR_HOLD_REARM_MARGIN_PERCENT + 0.5
    mid_high = floor + FLOOR_HOLD_RELEASE_MARGIN_PERCENT
    rearm = floor + FLOOR_HOLD_REARM_MARGIN_PERCENT
    release = floor + FLOOR_HOLD_RELEASE_MARGIN_PERCENT + 1.0
    sweep = [floor, mid_low, mid_high, mid_low, mid_high, release, mid_high, mid_low]
    sweep += [mid_high, mid_low, mid_high, rearm, mid_low, mid_high, mid_low]
    holds = releases = 0
    for index, soc in enumerate(sweep):
        coord._read_soc_percent = lambda soc=soc: soc
        now = NOW + timedelta(seconds=10 * index)
        before = coord._floor_hold
        await coord._async_renew_floor_hold(now, _snapshot(hass))
        if before is not None and coord._floor_hold is None:
            releases += 1
        before = coord._floor_hold
        await coord._async_enforce_floor_hold(now, _snapshot(hass))
        if before is None and coord._floor_hold is not None:
            holds += 1
    # One initial arm, one release, one re-arm; every other tick wrote nothing new.
    assert (holds, releases) == (2, 1)
    assert coord._floor_hold is not None


async def test_the_cutoff_and_duration_alternation_causes_no_rewrite(
    hass: HomeAssistant,
) -> None:
    """AC-4: an unchanged floor inside the margins is not re-sent before it is due."""
    _fake(hass)
    coord = _branch(hass, _reserve(10, 30), 31.0, "own_mode")
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    sends = coord.sends
    for index in range(1, 6):
        await coord._async_renew_floor_hold(
            NOW + timedelta(seconds=10 * index), _snapshot(hass)
        )
    assert coord.sends == sends


@pytest.mark.parametrize(
    ("soc", "holding", "expected"),
    [
        (None, False, True),
        (None, True, True),
        (31.0, False, True),
        (33.0, False, True),
        (33.5, False, False),
        (33.5, True, True),
        (36.0, True, True),
        (36.1, True, False),
        (72.0, True, False),
    ],
)
def test_floor_hold_needed_hysteresis(soc, holding, expected) -> None:
    assert (
        floor_hold_needed(soc_percent=soc, floor_percent=31, holding=holding)
        is expected
    )


def test_the_margins_form_a_hysteresis_band() -> None:
    assert 0 < FLOOR_HOLD_REARM_MARGIN_PERCENT < FLOOR_HOLD_RELEASE_MARGIN_PERCENT


@pytest.mark.parametrize("scope", [const.STOP_SCOPE_ROW, const.STOP_SCOPE_CAMPAIGN])
async def test_stop_cleanup_hold_sequence_ends_without_a_hold_at_72(scope) -> None:
    """AC-7: stop -> cleanup, no power-0 floor hold after it, at 72 % SoC."""
    from custom_components.alpha_ems_manager.alphaess_device import (
        plan_dispatch_cleanup,
        plan_dispatch_stop,
    )

    coord = _stop_coordinator([])
    coord.data = {"battery_plan": SimpleNamespace(reserve=_reserve(10, 30))}
    coord._read_soc_percent = lambda: FAR_ABOVE
    written = _recording(coord)
    await coord._async_stop_dispatch(NOW, _active(31.0), "row", scope=scope)
    assert written[0] == plan_dispatch_stop()
    assert written[1] == plan_dispatch_cleanup(READBACK)
    assert len(written) == 2
    assert coord._floor_hold is None
    assert min(_cutoff_writes(written)) >= coord._discharge_cutoff_readback()


async def test_a_stop_near_the_floor_still_holds_it() -> None:
    from custom_components.alpha_ems_manager.alphaess_device import (
        plan_dispatch_floor_hold,
    )

    coord = _stop_coordinator([])
    coord.data = {"battery_plan": SimpleNamespace(reserve=_reserve(10, 30))}
    coord._read_soc_percent = lambda: 31.5
    written = _recording(coord)
    await coord._async_stop_dispatch(
        NOW, _active(31.0), "row", scope=const.STOP_SCOPE_ROW
    )
    # beta.77.1: a legacy 20-minute reading alternates to the first current
    # dead-man (3 min, 180 s), no longer to 25 minutes.
    assert written[1] == plan_dispatch_floor_hold(31, 3.0)
    assert coord._floor_hold is not None and coord._floor_hold[0] == 31


_BAND_FLOORS = [
    pytest.param(11, id="off"),
    pytest.param(11, id="on-not-raised"),
    pytest.param(31, id="on-raised"),
]


@pytest.mark.parametrize(
    ("soc_offset", "kw", "holding", "expected"),
    [
        (1.0, -0.4, True, False),  # discharge (1 pt), end SoC above the floor
        (1.0, -2.0, False, True),  # not holding: rearm band unchanged
        (4.0, -0.4, True, False),  # inside the release band, still released
        (1.0, -0.01, True, True),  # a hold step keeps the hysteresis
        (1.0, None, True, True),  # unknown command keeps the hold
        (1.0, 2.0, True, True),  # a known charge keeps the hold
        (1.0, -3.0, True, True),  # +1 pt, 3 kW over 10 kWh = -7.5 pt: below floor
    ],
)
@pytest.mark.parametrize("floor", [11, 31])
def test_floor_hold_needed_known_discharge_step(
    floor, soc_offset, kw, holding, expected
) -> None:
    """AC-1, AC-2, AC-3: the commanded step decides inside the hysteresis band."""
    assert (
        floor_hold_needed(
            soc_percent=floor + soc_offset,
            floor_percent=floor,
            holding=holding,
            commanded_battery_kw=kw,
            capacity_kwh=10.0,
        )
        is expected
    )


def test_floor_hold_needed_end_soc_boundary_and_unknown_capacity() -> None:
    kw = {"commanded_battery_kw": -0.4, "horizon_hours": 0.25}
    # 0.4 kW * 0.25 h / 10 kWh = 1 pt: end SoC exactly at the floor releases.
    base = {"floor_percent": 31, "holding": True, "capacity_kwh": 10.0, **kw}
    assert floor_hold_needed(soc_percent=32.0, **base) is False
    assert floor_hold_needed(soc_percent=31.9, **base) is True
    for cap in (None, 0.0):
        assert (
            floor_hold_needed(soc_percent=32.0, **{**base, "capacity_kwh": cap}) is True
        )


@pytest.mark.parametrize("floor", _BAND_FLOORS)
async def test_hold_written_on_unknown_command_is_released_on_known_discharge(
    hass: HomeAssistant, floor
) -> None:
    """AC-4..AC-7: unknown command -> hold at floor+margin; known discharge frees it."""
    reserve = _reserve(10, None if floor == 11 else 30)
    fake = _fake(hass)
    soc = float(floor) + 1.0
    coord = _branch(hass, reserve, soc, "own_mode")
    coord.config = SimpleNamespace(
        control_execution_enabled=True, dry_run=False, battery_capacity_kwh=10.0
    )
    coord.ems_live = SimpleNamespace(own_mode_active=True, commanded_battery_kw=None)
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    assert coord._floor_hold is not None
    # Still unknown: the renewal keeps the hold.
    await coord._async_renew_floor_hold(NOW + timedelta(seconds=10), _snapshot(hass))
    assert coord._floor_hold is not None
    # The step becomes a known self-consume discharge that stays above the floor.
    coord.ems_live.commanded_battery_kw = -0.4
    written = _recording(coord)
    await coord._async_renew_floor_hold(NOW + timedelta(seconds=20), _snapshot(hass))
    assert coord._floor_hold is None
    assert fake.inverter_mode() != "dispatch"
    assert min(_cutoff_writes(written)) >= coord._discharge_cutoff_readback()
    assert not _touches_inverter_cutoff(written)
