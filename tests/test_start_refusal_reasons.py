"""A start that arms nothing always records why, and never writes differently.

Synthetic values only. Driven through the real refresh (the same rig as the
cutoff path tests); each case patches one input of the start branch and asserts
the control event trail and that no dispatch write happened.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_ENABLE
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .beta36_trace import charging_site, publishing, step_clock
from .forecast_helpers import NORMAL as NORMAL_DAY
from .forecast_helpers import history_before, seed
from .frank_capture import synthetic_day
from .test_beta24_live_charge import (
    LiveSurface,
    charge_now_price,
    live_coordinator,
    step_once,
)
from .test_economic_published import allow_trading
from .test_safe_dispatch_cutoff_paths import _cutoffs, _record

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    return LiveSurface(hass)


async def _step_at_start(hass, config_data, frank, live_surface, monkeypatch, patch):
    seen = _record(hass)
    coord = await live_coordinator(hass, config_data)
    seed(coord, history_before(NORMAL_DAY))
    frank.publish(
        today=synthetic_day(NORMAL_DAY, price_at=charge_now_price), tomorrow=None
    )
    allow_trading(coord, allow_grid_charging=True, allow_battery_export=True)
    publishing(coord, monkeypatch)
    charging_site(hass)
    patch(coord, monkeypatch)
    seen.clear()
    await step_once(hass, coord, live_surface, **step_clock(0))
    return coord, seen


def _setpoint(**changes):
    def patch(coord, monkeypatch):
        real = coord._dispatch_setpoint

        def fake(now):
            point = real(now)
            if point is None:
                return None
            if changes.get("applied_kw") == "flip":
                return replace(point, applied_kw=-point.applied_kw or 3.0)
            return replace(point, **changes)

        monkeypatch.setattr(coord, "_dispatch_setpoint", fake)

    return patch


def _no_setpoint(coord, monkeypatch):
    monkeypatch.setattr(coord, "_dispatch_setpoint", lambda now: None)


def _cutoff_guard(coord, monkeypatch):
    monkeypatch.setattr(coord, "_start_cutoff_below_inverter", lambda command: True)


def _reasons(coord) -> list[str]:
    return [e["refusal"] for e in coord._control_events if e.get("branch") == "start"]


def test_the_reason_keys_are_the_five_agreed_ones() -> None:
    assert const.START_REFUSAL_REASONS == (
        "cutoff_below_inverter",
        "no_readback",
        "sign_mismatch",
        "zero_setpoint",
        "no_setpoint",
    )


async def test_an_arming_start_records_no_refusal(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coord, seen = await _step_at_start(
        hass, config_data, frank, live_surface, monkeypatch, lambda c, m: None
    )
    assert DISPATCH_ENABLE in [c.get("entity_id") for c in seen]
    assert _reasons(coord) == []


@pytest.mark.parametrize(
    ("patch", "reason"),
    [
        (_cutoff_guard, "cutoff_below_inverter"),
        (_setpoint(applied_kw=0.0), "zero_setpoint"),
        (_setpoint(applied_kw="flip"), "sign_mismatch"),
        (_no_setpoint, "no_setpoint"),
    ],
    ids=["cutoff_below_inverter", "zero_setpoint", "sign_mismatch", "no_setpoint"],
)
async def test_a_start_that_arms_nothing_records_why_and_writes_nothing(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, patch, reason
) -> None:
    coord, seen = await _step_at_start(
        hass, config_data, frank, live_surface, monkeypatch, patch
    )
    assert reason in const.START_REFUSAL_REASONS
    assert _reasons(coord) == [reason]
    event = next(e for e in coord._control_events if e.get("branch") == "start")
    assert event["state"] == reason
    assert event["refusal"] or event["inhibit_reason"]
    assert DISPATCH_ENABLE not in [c.get("entity_id") for c in seen]
    assert _cutoffs(seen) == []
