"""Under steering ``ems_lp`` the campaign lifecycle events fire (issue #254).

``lp_target`` used to publish ``campaign_id=None`` and ``campaign_end=None``, so
``_note_campaign_progress`` never opened a campaign and no ``alpha_ems_campaign``
event followed. The LP target now names its own campaign, planned end and energy,
and the LP charge campaign is classified ``economic_buy``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, callback

from custom_components.alpha_ems_manager.const import (
    EVENT_CAMPAIGN_LIFECYCLE,
    LIFECYCLE_CLASS_ECONOMIC_BUY,
    LIFECYCLE_CLASS_UNKNOWN,
    LIFECYCLE_KIND_CREATED,
    LIFECYCLE_KIND_REMOVED,
    LIFECYCLE_KIND_STARTED,
)
from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec
from custom_components.alpha_ems_manager.ems_runner import (
    SOURCE_LP,
    lp_campaign_id,
    lp_target,
)

pytestmark = pytest.mark.usefixtures("control_surface")

START = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)
NOW = START - timedelta(minutes=7)


def _rows(count: int = 3, kwh: float = 0.5) -> list[RowSpec]:
    return [
        RowSpec(
            start=START + timedelta(minutes=15 * index),
            end=START + timedelta(minutes=15 * (index + 1)),
            action="charge",
            battery_kwh=kwh,
            grid_authorised_kwh=kwh,
            grid_export_target_kwh=0.0,
            grid_export_caused_kwh=0.0,
            desired_grid_kw=2.0,
        )
        for index in range(count)
    ]


def _target(count: int = 3, kwh: float = 0.5) -> dict[str, Any]:
    target = lp_target(_rows(count, kwh), NOW, 0.0)
    assert target is not None
    return target


def _quarter(target: dict[str, Any], index: int = 0) -> SimpleNamespace:
    begins = START + timedelta(minutes=15 * index)
    return SimpleNamespace(
        campaign_id=target["campaign_id"],
        quarter_start=begins,
        quarter_end=begins + timedelta(minutes=15),
        intent=target["intent"],
        run_id="run-lp",
        revision=1,
        battery_allowance_kwh=lambda: 0.5,
    )


async def _coordinator(hass: HomeAssistant, config_data: dict):
    from .test_beta24_live_charge import live_coordinator

    return await live_coordinator(hass, config_data)


def _capture(hass: HomeAssistant) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []

    @callback
    def _on(event) -> None:
        events.append(dict(event.data))

    hass.bus.async_listen(EVENT_CAMPAIGN_LIFECYCLE, _on)
    return events


def _kinds(events: list[dict[str, Any]]) -> list[str]:
    return [event["kind"] for event in events]


# --- the target itself -------------------------------------------------------


def test_the_lp_target_names_its_campaign_end_and_energy() -> None:
    target = _target()

    assert target["campaign_id"] == lp_campaign_id(START)
    assert target["campaign_end"] == (START + timedelta(minutes=45)).isoformat()
    assert target["battery_target_kwh"] == pytest.approx(1.5)
    assert target["plan_source"] == SOURCE_LP


def test_the_id_is_stable_for_the_same_first_quarter_and_differs_by_start() -> None:
    assert _target(3, 0.5)["campaign_id"] == _target(3, 0.7)["campaign_id"]
    assert _target(2)["campaign_id"] == _target(3)["campaign_id"]
    assert lp_campaign_id(START) != lp_campaign_id(START + timedelta(minutes=15))


# --- the gap, then the fix ---------------------------------------------------


async def test_a_target_without_identity_fires_nothing(
    hass: HomeAssistant, config_data: dict
) -> None:
    """The pre-fix shape: ``campaign_id`` and ``campaign_end`` of ``None``."""
    coordinator = await _coordinator(hass, config_data)
    events = _capture(hass)
    target = {**_target(), "campaign_id": None, "campaign_end": None}
    coordinator.execution_targets = (target,)
    coordinator._quarter = _quarter(target)

    coordinator._note_campaign_progress(NOW, None)
    coordinator._note_campaign_started(START)
    await hass.async_block_till_done()

    assert events == []
    assert coordinator._campaign_id is None


async def test_created_and_started_fire_with_the_economic_buy_class(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator = await _coordinator(hass, config_data)
    events = _capture(hass)
    target = _target()
    coordinator.execution_targets = (target,)
    coordinator._apply_lp_campaign_classifications()
    coordinator._quarter = _quarter(target)

    coordinator._note_campaign_progress(START, None)
    coordinator._note_campaign_started(START)
    await hass.async_block_till_done()

    assert _kinds(events) == [LIFECYCLE_KIND_CREATED, LIFECYCLE_KIND_STARTED]
    created, started = events
    assert created["campaign_id"] == target["campaign_id"]
    assert created["classification"] == LIFECYCLE_CLASS_ECONOMIC_BUY
    assert created["classification_at_creation"] == LIFECYCLE_CLASS_ECONOMIC_BUY
    assert created["planned_kwh"] == pytest.approx(1.5)
    assert started["classification"] == LIFECYCLE_CLASS_ECONOMIC_BUY
    assert started["classification_at_start"] == LIFECYCLE_CLASS_ECONOMIC_BUY
    # No step skipped for want of a planned end.
    assert coordinator._campaign_planned_end_utc == START + timedelta(minutes=45)
    assert created["window_end"] == (START + timedelta(minutes=45)).isoformat()


async def test_a_replan_with_the_same_window_keeps_one_campaign(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator = await _coordinator(hass, config_data)
    events = _capture(hass)
    first = _target(3, 0.5)
    coordinator.execution_targets = (first,)
    coordinator._apply_lp_campaign_classifications()
    coordinator._quarter = _quarter(first)
    coordinator._note_campaign_progress(START, None)
    instance = coordinator._campaign_instance_id

    replanned = _target(3, 0.4)
    assert replanned["plan_id"] == first["plan_id"]
    coordinator.execution_targets = (replanned,)
    coordinator._apply_lp_campaign_classifications()
    coordinator._quarter = _quarter(replanned, 1)
    coordinator._note_campaign_progress(START + timedelta(minutes=15), None)
    await hass.async_block_till_done()

    assert _kinds(events) == [LIFECYCLE_KIND_CREATED]
    assert coordinator._campaign_instance_id == instance
    assert coordinator._campaign_id == first["campaign_id"]


async def test_the_lp_class_survives_the_legacy_replacement(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator = await _coordinator(hass, config_data)
    target = _target()
    coordinator.execution_targets = (target,)
    # What ``:11207`` does every refresh: replace the whole dict from legacy.
    coordinator._campaign_classifications = {}
    assert (
        coordinator._campaign_classification(target["campaign_id"])["classification"]
        == LIFECYCLE_CLASS_UNKNOWN
    )

    coordinator._apply_lp_campaign_classifications()

    entry = coordinator._campaign_classification(target["campaign_id"])
    assert entry["classification"] == LIFECYCLE_CLASS_ECONOMIC_BUY
    assert entry["economic_buy_kwh"] == pytest.approx(1.5)
    assert entry["safety_buy_kwh"] == 0.0
    assert entry["coverage_buy_kwh"] == 0.0
    # And again after a second legacy replacement, in the next cycle.
    coordinator._campaign_classifications = {}
    coordinator._apply_lp_campaign_classifications()
    assert (
        coordinator._campaign_classification(target["campaign_id"])["classification"]
        == LIFECYCLE_CLASS_ECONOMIC_BUY
    )


async def test_a_removed_lp_target_fires_removed_with_the_buy_energy(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator = await _coordinator(hass, config_data)
    events = _capture(hass)
    target = _target()
    coordinator.execution_targets = (target,)
    coordinator._apply_lp_campaign_classifications()
    coordinator._quarter = _quarter(target)
    coordinator._note_campaign_progress(START, None)
    coordinator._note_campaign_started(START)

    # The LP stops steering: the target and the quarter are gone.
    coordinator.execution_targets = ()
    coordinator._quarter = None
    coordinator._campaign_classifications = {}
    coordinator._apply_lp_campaign_classifications()
    coordinator._note_campaign_progress(START + timedelta(minutes=5), None)
    await hass.async_block_till_done()

    assert _kinds(events) == [
        LIFECYCLE_KIND_CREATED,
        LIFECYCLE_KIND_STARTED,
        LIFECYCLE_KIND_REMOVED,
    ]
    removed = events[-1]
    assert removed["classification"] == LIFECYCLE_CLASS_ECONOMIC_BUY
    assert removed["economic_buy_kwh"] == pytest.approx(1.5)
    assert removed["safety_buy_kwh"] == 0.0
    assert removed["coverage_buy_kwh"] == 0.0
    # Once the campaign is closed the held entry is dropped.
    coordinator._apply_lp_campaign_classifications()
    assert coordinator._lp_campaign_classifications == {}
