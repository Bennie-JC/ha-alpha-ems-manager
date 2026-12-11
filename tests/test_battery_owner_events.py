"""``interruption`` and ``owner_state`` on the closing campaign events.

``interruption`` is derived from the stop reason the mark already persists, so it
needs no key of its own and cannot disagree after a restart. ``owner_state`` is the
battery owner's state at fire time, and ``None`` for a recovered terminal.
"""

from __future__ import annotations

from datetime import timedelta

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    BATTERY_OWNER_MANUAL,
    EXECUTION_ABORT_STOP_REASONS,
    EXECUTION_STOP_EXTERNAL_WRITER,
    EXECUTION_STOP_MANUAL_TAKEOVER,
    EXECUTION_STOP_WINDOW_ENDED,
    INTERRUPTION_BY_STOP_REASON,
    LIFECYCLE_KIND_REMOVED,
    LIFECYCLE_KIND_STOPPED,
    OUTCOME_PARTIAL,
)

from .test_ems_lp_campaign_events import START, _started_campaign


def test_the_mapping_uses_the_constants() -> None:
    assert set(INTERRUPTION_BY_STOP_REASON) == {
        EXECUTION_STOP_MANUAL_TAKEOVER,
        EXECUTION_STOP_EXTERNAL_WRITER,
    }
    assert set(INTERRUPTION_BY_STOP_REASON) <= set(EXECUTION_ABORT_STOP_REASONS)


async def test_interruption_is_derived_from_the_stop_reason(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator, _ = await _started_campaign(hass, config_data)

    for reason, name in INTERRUPTION_BY_STOP_REASON.items():
        assert coordinator._owner_fields(reason)["interruption"] == name
    for other in (EXECUTION_STOP_WINDOW_ENDED, "something_else", None):
        assert coordinator._owner_fields(other)["interruption"] is None


async def test_stopped_carries_interruption_and_owner_state(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator, events = await _started_campaign(hass, config_data)
    coordinator.battery_owner.start_manual(hass.loop.time(), 3600)

    coordinator._lifecycle_stopped(
        START + timedelta(minutes=20), EXECUTION_STOP_MANUAL_TAKEOVER
    )
    await hass.async_block_till_done()

    stopped = events[-1]
    assert stopped["kind"] == LIFECYCLE_KIND_STOPPED
    assert stopped["interruption"] == "manual_takeover"
    assert stopped["owner_state"] == BATTERY_OWNER_MANUAL
    assert isinstance(stopped["owner_state"], str)


async def test_a_recovered_terminal_keeps_interruption_and_drops_owner_state(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator, events = await _started_campaign(hass, config_data)
    # The owner is not automatic in this process, yet a recovered event must not
    # report it: a fresh process knows nothing of the owner at the time of the stop.
    coordinator.battery_owner.start_manual(hass.loop.time(), 3600)
    mark = coordinator.store.campaign_lifecycle
    mark["stop_reason"] = EXECUTION_STOP_EXTERNAL_WRITER
    del events[:]

    coordinator._publish_recovered_terminal(
        mark,
        START + timedelta(minutes=30),
        result=OUTCOME_PARTIAL,
        completion_reason=EXECUTION_STOP_EXTERNAL_WRITER,
        realised_kwh=0.2,
        shortfall_kwh=None,
        measurable=True,
        emit_stopped=True,
    )
    await hass.async_block_till_done()

    assert [event["kind"] for event in events] == [
        LIFECYCLE_KIND_STOPPED,
        LIFECYCLE_KIND_REMOVED,
    ]
    for event in events:
        assert event["interruption"] == "external_writer"
        assert event["owner_state"] is None


async def test_no_new_persisted_key(hass: HomeAssistant, config_data: dict) -> None:
    coordinator, _ = await _started_campaign(hass, config_data)
    coordinator._lifecycle_stopped(
        START + timedelta(minutes=20), EXECUTION_STOP_MANUAL_TAKEOVER
    )

    mark = coordinator.store.campaign_lifecycle
    assert mark["stop_reason"] == EXECUTION_STOP_MANUAL_TAKEOVER
    assert "interruption" not in mark
    assert "owner_state" not in mark
