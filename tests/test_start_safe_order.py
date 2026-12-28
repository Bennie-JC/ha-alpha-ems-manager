# ruff: noqa: F811
"""Option ``execution_safe_start_order``: the safe write order at a start (#4746).

The proven mechanism is the hold site (``_async_arm_hold_after_stop``) over an
already enabled dispatch whose ``DISPATCH_POWER`` is stale: the beta.113 order
writes the mode first, so the new mode meets the old power until the power write
follows. With the option on, the power is first set to the row's value (0 for the
hold), never larger and never of the opposite sign, then mode, rest, enable last.
The arm and sustain sites write nothing over a dispatch they do not own (see the
seed tests of ``test_start_write_list_guard``), so they are left unchanged.
All data is synthetic.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    plan_dispatch_arm,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
    owned_live_charge,
)
from .test_start_write_list_guard import _hold, _idx, check_start_list

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


def _entities(calls):
    return [d["entity_id"] for _, _, d in calls]


def test_plan_dispatch_arm_default_is_the_beta113_order() -> None:
    steps = plan_dispatch_arm(
        mode=2, power_kw=0.0, cutoff_soc_percent=30, duration_minutes=3
    )
    assert steps[0].entity_id == DISPATCH_MODE_SELECT
    assert [s.entity_id for s in steps].count(DISPATCH_POWER) == 1
    assert steps[-1].entity_id == DISPATCH_ENABLE


def test_plan_dispatch_arm_interim_power_comes_first() -> None:
    steps = plan_dispatch_arm(
        mode=2,
        power_kw=0.0,
        cutoff_soc_percent=30,
        duration_minutes=3,
        interim_power_kw=0.0,
    )
    ids = [s.entity_id for s in steps]
    assert ids[0] == DISPATCH_POWER
    assert ids[1] == DISPATCH_MODE_SELECT
    assert ids[-1] == DISPATCH_ENABLE
    assert ids.count(DISPATCH_ENABLE) == 1


async def test_option_on_hold_over_enabled_dispatch_writes_power_first(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """AC-1, AC-2: interim 0 before the mode, nothing above the row, enable last."""
    c = await owned_live_charge(hass, config_data, frank, live_surface)
    c.config = replace(c.config, execution_safe_start_order=True)
    rec = await _hold(hass, c, live_surface, monkeypatch, seeded=True)
    calls = rec.calls
    first = calls[_idx(calls, DISPATCH_POWER)[0]]
    mode_at = _idx(calls, DISPATCH_MODE_SELECT)[0]
    assert _idx(calls, DISPATCH_POWER)[0] < mode_at, calls
    # Interim write: the new row's value (0), no larger magnitude, no other sign.
    assert float(first[2]["value"]) == 0.0
    assert all(float(calls[i][2]["value"]) == 0.0 for i in _idx(calls, DISPATCH_POWER))
    assert calls[-1][2]["entity_id"] == DISPATCH_ENABLE
    assert calls[-1][1] == "turn_on"
    assert (
        max(_idx(calls, DISPATCH_CUTOFF_SOC) + _idx(calls, DISPATCH_DURATION))
        < len(calls) - 1
    )
    check_start_list(calls, 0.0, rec.before, safe_order=True)


async def test_option_on_hold_over_idle_dispatch_adds_no_interim_write(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """Dispatch off: there is no mode/power meeting, the list is the beta.113 one."""
    c = await owned_live_charge(hass, config_data, frank, live_surface)
    c.config = replace(c.config, execution_safe_start_order=True)
    rec = await _hold(hass, c, live_surface, monkeypatch, seeded=False)
    assert len(_idx(rec.calls, DISPATCH_POWER)) == 1
    check_start_list(rec.calls, 0.0, rec.before)


@pytest.mark.parametrize("seeded", [False, True])
async def test_option_off_write_list_is_the_beta113_list(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    seeded,
):
    """AC-3: default off, mode first, exactly one power write, enable last."""
    c = await owned_live_charge(hass, config_data, frank, live_surface)
    assert c.config.execution_safe_start_order is False
    rec = await _hold(hass, c, live_surface, monkeypatch, seeded=seeded)
    order = [
        e
        for e in _entities(rec.calls)
        if e
        in (
            DISPATCH_MODE_SELECT,
            DISPATCH_POWER,
            DISPATCH_CUTOFF_SOC,
            DISPATCH_DURATION,
            DISPATCH_ENABLE,
        )
    ]
    assert order == [
        DISPATCH_MODE_SELECT,
        DISPATCH_POWER,
        DISPATCH_CUTOFF_SOC,
        DISPATCH_DURATION,
        DISPATCH_ENABLE,
    ]


async def test_mechanism_option_off_mode_meets_stale_power(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """AC-5: the old order fails the mode-meets-power check, the new one passes."""
    c = await owned_live_charge(hass, config_data, frank, live_surface)
    rec = await _hold(hass, c, live_surface, monkeypatch, seeded=True)
    with pytest.raises(AssertionError):
        check_start_list(rec.calls, 0.0, rec.before)
