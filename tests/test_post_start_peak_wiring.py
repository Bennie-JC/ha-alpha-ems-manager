"""#4747: the post-start peak shadow through the real write path.

Mode: shadow, default off (``execution_post_stop_peak_shadow``). The tests drive
the live dispatch harness: a restart of the own dispatch is a start, a power
correction of a running dispatch is not, and the option adds no write.
"""

from __future__ import annotations

import dataclasses

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coordinator_module

from .forecast_helpers import NORMAL, local
from .tariff_fixtures import confirmed_tariffs  # noqa: F401
from .test_beta24_live_charge import LiveSurface, owned_live_charge, step_once

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: Writes (domain, service, entity) of the restart scenario, per option value.
_WRITES: dict[bool, list[tuple[str, str, str]]] = {}


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def _option(coordinator, value: bool) -> None:
    coordinator.config = dataclasses.replace(
        coordinator.config, execution_post_stop_peak_shadow=value
    )
    # D-0497: the option is on by default, so the setup start may have opened
    # records already; each test starts from a clean slate.
    coordinator._post_start_pending = None
    coordinator._post_stop_pending = None
    coordinator._post_stop_peaks = []


async def _restart(hass, coordinator, live_surface) -> None:
    """Stop the own run, then let the 11:30 refresh start it again."""
    snapshot = coordinator_module.read_snapshot(
        hass, options=coordinator._schedule_options
    )
    live_surface.at(local(NORMAL, 11, 10))
    assert await coordinator._async_stop_dispatch(
        local(NORMAL, 11, 10), snapshot, "quarter_decision_hold", scope="row"
    )
    await hass.async_block_till_done()
    coordinator._last_control_power_kw = 9.0
    await step_once(hass, coordinator, live_surface, hour=11, minute=30)


@pytest.mark.parametrize("option", [True, False])
async def test_restart_opens_a_start_record_only_with_the_option(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    option: bool,
) -> None:
    """AC-1/AC-6 through ``_async_dispatch``; the write list does not change."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    _option(coordinator, option)
    live_surface.calls.clear()

    await _restart(hass, coordinator, live_surface)

    started = local(NORMAL, 11, 30).isoformat()
    pending = coordinator._post_start_pending
    if option:
        assert pending is not None
        assert pending["kind"] == "start" and pending["start_at"] == started
        assert pending["applied_kw"] == coordinator._applied_setpoint_kw
        assert "stop_at" not in pending
        assert coordinator._post_stop_pending is not None  # the stop's own record
    else:
        assert pending is None and coordinator._post_stop_pending is None
        assert coordinator.post_stop_peak == []
    _WRITES[option] = [
        (c.domain, c.service, c.data["entity_id"]) for c in live_surface.calls
    ]
    assert _WRITES[option]
    if True in _WRITES and False in _WRITES:
        assert _WRITES[True] == _WRITES[False]
    coordinator._cancel_post_stop_peak_timer()


async def test_power_correction_of_a_running_dispatch_opens_no_start_record(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """A re-arm or power change of a running dispatch is not a start."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    _option(coordinator, True)
    for power in (-3.0, -1.0):
        coordinator._applied_setpoint_kw = power
        await step_once(hass, coordinator, live_surface, hour=11, minute=15)
        assert coordinator._applied_setpoint_kw is not None
    assert getattr(coordinator, "_post_start_pending", None) is None
    assert coordinator.post_stop_peak == []


async def test_a_failing_start_hook_never_breaks_the_write_path(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    monkeypatch,
) -> None:
    """The ``try/except`` at the hook site: the start still lands."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    _option(coordinator, True)

    def boom(*args, **kwargs):
        raise RuntimeError("shadow fault")

    monkeypatch.setattr(coordinator, "_open_post_start_peak", boom)
    await _restart(hass, coordinator, live_surface)
    assert coordinator._last_start_write == local(NORMAL, 11, 30)
    coordinator._cancel_post_stop_peak_timer()
