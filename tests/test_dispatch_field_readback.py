"""The dispatch field read-back: all four fields, one retry, never a false success.

Synthetic values only. The real ``_async_send_locked`` is driven against the
FakeAlphaEss registers, with ``async_execute`` replaced by a writer that can drop
one field, so the real read-back (``_staged_write_landed``) decides the result.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_MODE_SELECT,
    DISPATCH_MODE_SOC_CONTROL,
    DISPATCH_POWER,
    plan_dispatch_arm,
)

from .fakes import FakeAlphaEss

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
FIELDS = (DISPATCH_MODE_SELECT, DISPATCH_POWER, DISPATCH_CUTOFF_SOC, DISPATCH_DURATION)


def _steps():
    return plan_dispatch_arm(
        mode=DISPATCH_MODE_SOC_CONTROL,
        power_kw=-3.0,
        cutoff_soc_percent=40,
        duration_minutes=20,
    )


def _rig(hass: HomeAssistant, monkeypatch, *, drop: str | None, drops: int):
    """Return a bare coordinator whose writer drops ``drop`` ``drops`` times."""
    FakeAlphaEss(hass)
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord.hass = hass
    coord._schedule_options = None
    coord.config = SimpleNamespace(dry_run=False)
    coord.own_contexts = None
    coord._executing_intent = lambda: None
    coord._send_failure = None
    state = {"sends": 0, "dropped": 0}

    async def write(hass_, steps, **_kwargs):
        state["sends"] += 1
        lose = drop is not None and state["dropped"] < drops
        if lose:
            state["dropped"] += 1
        for step in steps:
            if lose and step.entity_id == drop:
                continue
            data = {"entity_id": step.entity_id}
            if step.option is not None:
                data["option"] = step.option
            elif step.value is not None:
                data["value"] = step.value
            await hass_.services.async_call(
                step.domain, step.service, data, blocking=True
            )

    monkeypatch.setattr(coord_mod, "async_execute", write)
    return coord, state


async def test_a_healthy_write_passes_with_no_retry(hass, monkeypatch) -> None:
    coord, state = _rig(hass, monkeypatch, drop=None, drops=0)
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is True
    assert state["sends"] == 1


@pytest.mark.parametrize("field", FIELDS)
async def test_a_missing_field_is_retried_once_and_then_lands(
    hass, monkeypatch, field
) -> None:
    coord, state = _rig(hass, monkeypatch, drop=field, drops=1)
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is True
    assert state["sends"] == 2


@pytest.mark.parametrize("field", FIELDS)
async def test_a_second_failed_readback_is_not_a_success(
    hass, monkeypatch, field
) -> None:
    coord, state = _rig(hass, monkeypatch, drop=field, drops=5)
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is False
    assert state["sends"] == 2
    assert coord._send_failure is not None


async def test_the_expectation_comes_from_the_steps(hass) -> None:
    expected = coord_mod.AlphaEmsCoordinator._expected_dispatch_fields(_steps())
    assert expected == {
        "mode": DISPATCH_MODE_SOC_CONTROL,
        "power": -3.0,
        "cutoff": 40.0,
        "duration": 20.0,
    }
