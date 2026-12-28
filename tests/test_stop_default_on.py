"""Stop cleanup order and post-stop peak on the DEFAULT configuration (D-0497).

The coordinator decision D-0497 ships the two-phase own stop
(``execution_stop_wait_dispatch_inactive``) and the ``post_stop_peak``
measurement (``execution_post_stop_peak_shadow``) on by default. Nothing here
sets either option: the rig keeps the configuration the coordinator was built
with. Synthetic values only; only the send site is a recorder.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_STOP_QUARTER_DECISION_HOLD,
    POST_STOP_PEAK_WINDOW_S,
    SIGN_BATTERY_NEGATIVE_IS_CHARGE,
    SIGN_GRID_POSITIVE_IS_IMPORT,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_stop_transient_replay import (
    BATTERY_ENTITY,
    GRID_ENTITY,
    PLAN_KW,
    SOC_ENTITY,
    _cutoffs,
    _late_stop,
)
from .test_stop_wait_dispatch_inactive import (  # noqa: F401
    FULL_CLEANUP,
    PAST,
    REDUCED,
    STOP,
    _flat,
    _ids,
    _register,
    _rig,
    live_surface,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


async def _default_rig(hass, config_data, frank, live_surface):  # noqa: F811
    """Return the rig with the options exactly as the default configuration."""
    coordinator, sent = await _rig(hass, config_data, frank, live_surface, option=True)
    # ``_rig`` forces the option; put the configuration back to its defaults.
    from custom_components.alpha_ems_manager.const import (
        DEFAULT_EXECUTION_POST_STOP_PEAK_SHADOW,
        DEFAULT_EXECUTION_STOP_WAIT_DISPATCH_INACTIVE,
    )

    coordinator.config = replace(
        coordinator.config,
        execution_stop_wait_dispatch_inactive=(
            DEFAULT_EXECUTION_STOP_WAIT_DISPATCH_INACTIVE
        ),
        execution_post_stop_peak_shadow=DEFAULT_EXECUTION_POST_STOP_PEAK_SHADOW,
    )
    return coordinator, sent


def test_defaults_are_on_and_the_other_stop_options_stay_off() -> None:
    from custom_components.alpha_ems_manager import const

    assert const.DEFAULT_EXECUTION_STOP_WAIT_DISPATCH_INACTIVE is True
    assert const.DEFAULT_EXECUTION_POST_STOP_PEAK_SHADOW is True
    assert const.DEFAULT_EXECUTION_HOLD_AFTER_CHARGE_STOP is False
    assert const.DEFAULT_EXECUTION_SAFE_START_ORDER is False


def test_an_entry_without_the_keys_gets_true_and_an_explicit_value_stays() -> None:
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    class _Entry:
        def __init__(self, options):
            self.data = {}
            self.options = options

    bare = SourceConfig.from_entry(_Entry({}))
    assert bare.execution_stop_wait_dispatch_inactive is True
    assert bare.execution_post_stop_peak_shadow is True
    off = SourceConfig.from_entry(
        _Entry(
            {
                "execution_stop_wait_dispatch_inactive": False,
                "execution_post_stop_peak_shadow": False,
            }
        )
    )
    assert off.execution_stop_wait_dispatch_inactive is False
    assert off.execution_post_stop_peak_shadow is False


async def test_default_stop_with_lagging_register_waits_then_cleans_up(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """(a) Bounded wait; the cleanup is written only after 'no dispatch'."""
    coordinator, sent = await _default_rig(hass, config_data, frank, live_surface)
    assert coordinator.config.execution_stop_wait_dispatch_inactive is True

    await _late_stop(coordinator, hass)
    assert sent == [STOP]
    assert coordinator._pending_cleanup is not None

    for second in (1, 2, 3):  # register still lagging, before the deadline
        await coordinator._async_pending_stop_cleanup(
            PAST + timedelta(seconds=second), read_snapshot(hass)
        )
    assert sent == [STOP]

    _register(hass, "0")
    await coordinator._async_pending_stop_cleanup(
        PAST + timedelta(seconds=4), read_snapshot(hass)
    )
    assert sent == [STOP, FULL_CLEANUP]
    assert coordinator._pending_cleanup is None


async def test_default_stop_with_register_never_inactive_ends_reduced(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """(a) The wait is bounded: at the deadline only the reduced cleanup runs."""
    coordinator, sent = await _default_rig(hass, config_data, frank, live_surface)
    await _late_stop(coordinator, hass)
    await coordinator._async_pending_stop_cleanup(
        PAST + timedelta(seconds=10), read_snapshot(hass)
    )
    assert sent == [STOP, REDUCED]
    assert _cutoffs(sent) == []


async def test_default_stop_never_writes_a_cutoff_below_soc_while_active(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """(b) With an active dispatch no cutoff or power write happens at all."""
    coordinator, sent = await _default_rig(hass, config_data, frank, live_surface)
    await _late_stop(coordinator, hass)  # SoC 100 %, register active
    for second in range(0, 10):
        await coordinator._async_pending_stop_cleanup(
            PAST + timedelta(seconds=second), read_snapshot(hass)
        )
    soc = float(hass.states.get(SOC_ENTITY).state)
    assert _cutoffs(sent) == []
    assert all(value >= soc for value in _cutoffs(sent))
    assert DISPATCH_POWER not in _ids(_flat(sent))
    assert DISPATCH_CUTOFF_SOC not in _ids(_flat(sent))


async def test_default_configuration_records_post_stop_peak(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,  # noqa: F811
) -> None:
    """(c) The measurement runs without the owner turning it on."""
    coordinator, _sent = await _default_rig(hass, config_data, frank, live_surface)
    coordinator.config = replace(
        coordinator.config,
        battery_power_entity=BATTERY_ENTITY,
        battery_power_sign=SIGN_BATTERY_NEGATIVE_IS_CHARGE,
        grid_power_entity=GRID_ENTITY,
        grid_power_sign=SIGN_GRID_POSITIVE_IS_IMPORT,
    )
    coordinator.source_resolution = {}
    assert coordinator.config.execution_post_stop_peak_shadow is True
    assert coordinator.post_stop_peak == []

    await _late_stop(coordinator, hass)
    assert coordinator._post_stop_pending is not None
    assert coordinator._post_stop_pending["reason"] == (
        EXECUTION_STOP_QUARTER_DECISION_HOLD
    )
    for second in range(POST_STOP_PEAK_WINDOW_S + 5):
        battery = 11000.0 if 3 <= second < 13 else 0.0
        hass.states.async_set(
            BATTERY_ENTITY, str(battery), {"unit_of_measurement": "W"}
        )
        hass.states.async_set(GRID_ENTITY, "300.0", {"unit_of_measurement": "W"})
        coordinator._note_post_stop_peak(PAST + timedelta(seconds=second))

    [record] = coordinator.post_stop_peak
    assert record["max_battery_discharge_w"] == pytest.approx(11000, abs=1)
    assert record["applied_kw_before"] == PLAN_KW
