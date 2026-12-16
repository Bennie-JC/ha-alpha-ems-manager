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
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.const import (
    CAMPAIGN_BOUNDARY_BATTERY,
    CAMPAIGN_BOUNDARY_METER,
    CONF_STEERING,
    EVENT_CAMPAIGN_LIFECYCLE,
    EXECUTION_COMPLETION_STOP_REASONS,
    EXECUTION_FAILED_STOP_REASONS,
    EXECUTION_OWNER_STOP_REASONS,
    EXECUTION_STOP_CAMPAIGN_COMPLETE,
    EXECUTION_STOP_EXECUTION_ERROR,
    EXECUTION_STOP_PLAN_REPLACED,
    EXECUTION_STOP_WINDOW_ENDED,
    EXECUTION_WITHDRAWAL_STOP_REASONS,
    LIFECYCLE_CLASS_ECONOMIC_BUY,
    LIFECYCLE_CLASS_ECONOMIC_EXPORT,
    LIFECYCLE_CLASS_UNKNOWN,
    LIFECYCLE_KIND_CREATED,
    LIFECYCLE_KIND_REMOVED,
    LIFECYCLE_KIND_STARTED,
    LIFECYCLE_KIND_STOPPED,
)
from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec
from custom_components.alpha_ems_manager.ems_runner import (
    SOURCE_LP,
    lp_campaign_id,
    lp_target,
)
from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator
from custom_components.alpha_ems_manager.sensor import SENSORS

#: The retired option value, spelled out for these tests.
STEERING_LEGACY_DP = "legacy_dp"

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


def _export_target() -> dict[str, Any]:
    return {**_target(), "intent": "net_export", "grid_target_kwh": 1.2}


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
    assert removed["economic_buy_kwh"] == 0.0
    assert removed["buy_basis"] == "realised"
    assert removed["coverage_buy_kwh"] == 0.0
    # Once the campaign is closed the held entry is dropped.
    coordinator._apply_lp_campaign_classifications()
    assert coordinator._lp_campaign_classifications == {}


async def test_lp_export_campaign_fires_created_started_with_economic_export(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator = await _coordinator(hass, config_data)
    events = _capture(hass)
    target = _export_target()
    coordinator.execution_targets = (target,)
    coordinator._apply_lp_campaign_classifications()
    coordinator._quarter = _quarter(target)

    coordinator._note_campaign_progress(START, None)
    coordinator._note_campaign_started(START)
    await hass.async_block_till_done()

    assert _kinds(events) == [LIFECYCLE_KIND_CREATED, LIFECYCLE_KIND_STARTED]
    created, started = events
    assert created["classification"] == LIFECYCLE_CLASS_ECONOMIC_EXPORT
    assert started["classification"] == LIFECYCLE_CLASS_ECONOMIC_EXPORT
    assert created["planned_kwh"] == pytest.approx(1.2)
    entry = coordinator._campaign_classification(target["campaign_id"])
    assert entry["grid_export_kwh"] == 1.2


async def test_lp_target_with_unmapped_intent_stays_unclassified(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator = await _coordinator(hass, config_data)
    target = {**_target(), "intent": "serve_load"}
    coordinator.execution_targets = (target,)
    coordinator._campaign_classifications = {}
    coordinator._apply_lp_campaign_classifications()

    assert (
        coordinator._campaign_classification(target["campaign_id"])["classification"]
        == LIFECYCLE_CLASS_UNKNOWN
    )


async def test_a_removed_lp_export_target_fires_removed_with_the_export_class(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator = await _coordinator(hass, config_data)
    events = _capture(hass)
    target = _export_target()
    coordinator.execution_targets = (target,)
    coordinator._apply_lp_campaign_classifications()
    coordinator._quarter = _quarter(target)
    coordinator._note_campaign_progress(START, None)
    coordinator._note_campaign_started(START)

    coordinator.execution_targets = ()
    coordinator._quarter = None
    coordinator._campaign_classifications = {}
    coordinator._apply_lp_campaign_classifications()
    coordinator._note_campaign_progress(START + timedelta(minutes=5), None)
    await hass.async_block_till_done()

    assert _kinds(events)[-1] == LIFECYCLE_KIND_REMOVED
    assert events[-1]["classification"] == LIFECYCLE_CLASS_ECONOMIC_EXPORT


# --- intent and the buy energy on the lifecycle payloads ----------------------

_NEW_KEYS = {"intent", "economic_buy_kwh", "buy_basis"}


async def _started_campaign(hass: HomeAssistant, config_data: dict):
    """Drive one LP campaign to ``started``; return the coordinator and events."""
    coordinator = await _coordinator(hass, config_data)
    events = _capture(hass)
    target = _target(3, 0.5)
    coordinator.execution_targets = (target,)
    coordinator._apply_lp_campaign_classifications()
    coordinator._quarter = _quarter(target)
    coordinator._note_campaign_progress(START, None)
    coordinator._note_campaign_started(START)
    await hass.async_block_till_done()
    return coordinator, events


async def test_created_has_intent_and_unknown_buy(
    hass: HomeAssistant, config_data: dict
) -> None:
    _, events = await _started_campaign(hass, config_data)

    created = events[0]
    assert created["kind"] == LIFECYCLE_KIND_CREATED
    assert created["intent"] == "grid_charge"
    assert created["economic_buy_kwh"] is None
    assert created["buy_basis"] is None


async def test_started_carries_intent_and_planned_buy(
    hass: HomeAssistant, config_data: dict
) -> None:
    _, events = await _started_campaign(hass, config_data)

    started = events[1]
    assert started["kind"] == LIFECYCLE_KIND_STARTED
    assert started["intent"] == "grid_charge"
    assert started["economic_buy_kwh"] == pytest.approx(1.5)
    assert started["buy_basis"] == "planned"


async def test_stopped_and_removed_read_the_mark(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator, events = await _started_campaign(hass, config_data)
    # The attributes the started kind read are gone by the time of the later kinds.
    coordinator._campaign_frozen_target_kwh = None
    coordinator._campaign_classification_at_start = None

    coordinator._lifecycle_stopped(START + timedelta(minutes=45), "window_ended")
    await hass.async_block_till_done()

    stopped = events[-1]
    assert stopped["kind"] == LIFECYCLE_KIND_STOPPED
    assert stopped["intent"] == "grid_charge"
    assert stopped["economic_buy_kwh"] == pytest.approx(1.5)
    assert stopped["buy_basis"] == "planned"

    coordinator.execution_targets = ()
    coordinator._quarter = None
    coordinator._campaign_classifications = {}
    coordinator._lp_campaign_classifications = {}
    coordinator._note_campaign_progress(START + timedelta(minutes=50), None)
    await hass.async_block_till_done()

    removed = events[-1]
    assert removed["kind"] == LIFECYCLE_KIND_REMOVED
    assert removed["intent"] == "grid_charge"
    assert removed["economic_buy_kwh"] == pytest.approx(1.5)
    assert removed["buy_basis"] == "planned"


async def _start_with(
    hass: HomeAssistant, config_data: dict, classification, frozen
) -> dict[str, Any]:
    coordinator, events = await _started_campaign(hass, config_data)
    mark = coordinator.store.campaign_lifecycle
    mark["marks"].remove(LIFECYCLE_KIND_STARTED)
    coordinator._campaign_classification_at_start = classification
    coordinator._campaign_frozen_target_kwh = frozen
    coordinator._lifecycle_started(START)
    await hass.async_block_till_done()
    return events[-1]


async def test_unknown_target_gives_none(
    hass: HomeAssistant, config_data: dict
) -> None:
    started = await _start_with(hass, config_data, LIFECYCLE_CLASS_ECONOMIC_BUY, None)

    assert started["economic_buy_kwh"] is None
    assert started["buy_basis"] is None


async def test_other_classification_gives_zero(
    hass: HomeAssistant, config_data: dict
) -> None:
    started = await _start_with(hass, config_data, "serve_load", 1.5)

    assert started["economic_buy_kwh"] == 0.0
    assert started["buy_basis"] is None


async def test_legacy_started_payload(hass: HomeAssistant, config_data: dict) -> None:
    config_data[CONF_STEERING] = STEERING_LEGACY_DP
    started = await _start_with(hass, config_data, None, None)

    assert started["intent"] == started["purpose"]
    assert started["economic_buy_kwh"] == 0.0
    assert started["buy_basis"] is None


async def test_intent_mirrors_none_purpose(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator, _ = await _started_campaign(hass, config_data)
    coordinator.store.campaign_lifecycle["purpose"] = None

    common = coordinator._lifecycle_common()

    assert common["purpose"] is None
    assert common["intent"] is None


async def test_existing_keys_unchanged(hass: HomeAssistant, config_data: dict) -> None:
    _, events = await _started_campaign(hass, config_data)
    common_keys = {
        "campaign_id",
        "campaign_instance_id",
        "purpose",
        "classification",
        "classification_at_creation",
        "objective_boundary",
        "planned_kwh",
        "window_start",
        "window_end",
        "revision",
    }
    created, started = events
    assert set(created) - _NEW_KEYS == {"kind"} | common_keys
    assert (
        set(started) - _NEW_KEYS
        == {
            "kind",
            "started_at",
            "frozen_target_kwh",
            "classification_at_start",
        }
        | common_keys
    )
    assert created["purpose"] == created["intent"] == "grid_charge"
    assert started["frozen_target_kwh"] == pytest.approx(1.5)
    assert started["classification_at_start"] == LIFECYCLE_CLASS_ECONOMIC_BUY


def _terminal(realised: float) -> dict[str, Any]:
    return {
        "objective_realized_kwh": realised,
        "objective_tracking_error_kwh": 0.0,
        "objective_measurable": True,
        "success_tolerance_kwh": 0.1,
    }


async def _removed_with(
    hass: HomeAssistant, config_data: dict, terminal, result: str = "partial"
) -> dict[str, Any]:
    coordinator, events = await _started_campaign(hass, config_data)
    coordinator._lifecycle_removed(
        START + timedelta(minutes=50),
        result=result,
        completion_reason=None,
        terminal=terminal,
    )
    await hass.async_block_till_done()
    return events[-1]


async def test_removed_publishes_realised_buy(
    hass: HomeAssistant, config_data: dict
) -> None:
    removed = await _removed_with(hass, config_data, _terminal(0.6))

    assert removed["kind"] == LIFECYCLE_KIND_REMOVED
    assert removed["economic_buy_kwh"] == pytest.approx(0.6)
    assert removed["buy_basis"] == "realised"
    assert removed["result"] == "partial"


async def test_removed_realised_buy_is_capped(
    hass: HomeAssistant, config_data: dict
) -> None:
    removed = await _removed_with(hass, config_data, _terminal(2.0))

    assert removed["economic_buy_kwh"] == pytest.approx(1.5)
    assert removed["buy_basis"] == "realised"


async def test_removed_without_terminal_is_zero(
    hass: HomeAssistant, config_data: dict
) -> None:
    removed = await _removed_with(hass, config_data, None)

    assert removed["economic_buy_kwh"] == 0.0
    assert removed["buy_basis"] == "realised"


async def test_legacy_removed_keeps_planned_buy(
    hass: HomeAssistant, config_data: dict
) -> None:
    config_data[CONF_STEERING] = STEERING_LEGACY_DP
    coordinator, events = await _started_campaign(hass, config_data)
    campaign_id = coordinator._campaign_id
    coordinator._lp_campaign_classifications = {}
    coordinator._campaign_classifications = {
        campaign_id: {
            "classification": LIFECYCLE_CLASS_ECONOMIC_BUY,
            "coverage_buy_kwh": 0.0,
            "economic_buy_kwh": 1.5,
        }
    }
    coordinator._lifecycle_removed(
        START + timedelta(minutes=50),
        result="partial",
        completion_reason=None,
        terminal=_terminal(0.6),
    )
    await hass.async_block_till_done()

    assert events[-1]["economic_buy_kwh"] == pytest.approx(1.5)
    assert events[-1]["buy_basis"] == "planned"


async def test_takeover_mid_lp_campaign_removed_event_fields(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator, events = await _started_campaign(hass, config_data)
    coordinator.battery_owner.start_manual(hass.loop.time(), 3600)

    coordinator._lifecycle_stopped(START + timedelta(minutes=20), "manual_takeover")
    coordinator._lifecycle_removed(
        START + timedelta(minutes=21),
        result="partial",
        completion_reason="manual_takeover",
        terminal=_terminal(0.4),
    )
    await hass.async_block_till_done()

    removed = events[-1]
    assert removed["kind"] == LIFECYCLE_KIND_REMOVED
    assert removed["result"] == "partial"
    assert removed["interruption"] == "manual_takeover"
    assert isinstance(removed["owner_state"], str)


async def test_removed_without_a_stopped_mark_has_no_interruption(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator, events = await _started_campaign(hass, config_data)
    # Never fired ``stopped``: the mark has no stop_reason, or there is no mark.
    for mark in (None, "no_stop_reason"):
        del events[:]
        coordinator._campaign_instance_id = "feedfacefeedface"
        coordinator.store.campaign_lifecycle = (
            None if mark is None else {"instance_id": "feedfacefeedface", "marks": []}
        )
        coordinator._lifecycle_removed(
            START + timedelta(minutes=50),
            result="partial",
            completion_reason=None,
            terminal=None,
        )
        await hass.async_block_till_done()

        removed = events[-1]
        assert removed["kind"] == LIFECYCLE_KIND_REMOVED
        assert removed["interruption"] is None
        coordinator.store.closed_lifecycle.clear()


async def test_a_never_started_campaign_closed_publishes_no_interruption(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator, events = await _started_campaign(hass, config_data)
    coordinator._campaign_started_at = None  # the early-return branch
    coordinator.store.campaign_lifecycle = None
    del events[:]

    coordinator._close_campaign(START + timedelta(minutes=50), None)
    await hass.async_block_till_done()

    assert [event["kind"] for event in events] == [LIFECYCLE_KIND_REMOVED]
    assert events[0]["interruption"] is None


# --- the terminal results of an LP campaign (#744) ---------------------------


async def _closed_with(
    hass: HomeAssistant,
    config_data: dict,
    *,
    target: float,
    realised: float,
    stop_reason: str,
    measurable: bool = True,
    soc: float | None = None,
    measured: float | None = None,
    boundary: str = CAMPAIGN_BOUNDARY_BATTERY,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Close the started LP campaign; return its latched terminal and event."""
    coordinator, events = await _started_campaign(hass, config_data)
    coordinator._campaign_frozen_target_kwh = target
    coordinator._campaign_realized_kwh = realised
    coordinator._campaign_quarters_admitted = 3
    coordinator._campaign_objective_rows = 3
    coordinator._campaign_measurable = measurable
    coordinator._campaign_boundary = boundary
    coordinator._read_soc_percent = lambda: soc  # type: ignore[method-assign]
    if measured is not None:
        # Only ``realized_battery_kwh`` of the rows naming the campaign is read.
        coordinator._completed_quarters.clear()
        coordinator._completed_quarters.append(
            {
                "quarter_start": START.isoformat(),
                "campaign_id": coordinator._campaign_id,
                "realized_battery_kwh": measured,
            }
        )
    coordinator._close_campaign(START + timedelta(minutes=50), stop_reason)
    await hass.async_block_till_done()

    assert coordinator._closed_campaign is not None
    return coordinator._closed_campaign, events[-1]


async def test_a_replaced_lp_campaign_is_superseded_and_not_canceled(
    hass: HomeAssistant, config_data: dict
) -> None:
    """A different plan overtook the campaign: ``superseded``, never ``canceled``.

    *Mutation: delete the ``EXECUTION_STOP_PLAN_REPLACED`` rung in
    ``_close_campaign`` and this fails with ``canceled``.*
    """
    terminal, removed = await _closed_with(
        hass,
        config_data,
        target=1.5,
        realised=0.6,
        stop_reason=EXECUTION_STOP_PLAN_REPLACED,
    )

    assert terminal["outcome"] == "superseded"
    assert terminal["reason"] == EXECUTION_STOP_PLAN_REPLACED
    assert removed["kind"] == LIFECYCLE_KIND_REMOVED
    assert removed["result"] == "superseded"


async def test_a_completed_lp_campaign_reads_as_a_success(
    hass: HomeAssistant, config_data: dict
) -> None:
    terminal, removed = await _closed_with(
        hass,
        config_data,
        target=1.5,
        realised=1.5,
        stop_reason=EXECUTION_STOP_CAMPAIGN_COMPLETE,
    )

    assert terminal["outcome"] == "success"
    assert removed["result"] == "success"


async def test_an_unmeasurable_lp_campaign_outranks_a_withdrawal(
    hass: HomeAssistant, config_data: dict
) -> None:
    """A total that is not a measurement cannot prove a campaign was superseded."""
    terminal, removed = await _closed_with(
        hass,
        config_data,
        target=1.5,
        realised=0.6,
        stop_reason=EXECUTION_STOP_PLAN_REPLACED,
        measurable=False,
    )

    assert terminal["outcome"] == "failed"
    assert removed["result"] == "failed"


async def test_a_window_that_ended_short_is_partial_and_never_canceled(
    hass: HomeAssistant, config_data: dict
) -> None:
    terminal, removed = await _closed_with(
        hass,
        config_data,
        target=1.5,
        realised=0.6,
        stop_reason=EXECUTION_STOP_WINDOW_ENDED,
    )

    assert terminal["outcome"] == "partial"
    assert removed["result"] == "partial"


async def test_a_real_lp_failure_is_still_a_failure(
    hass: HomeAssistant, config_data: dict
) -> None:
    terminal, _ = await _closed_with(
        hass,
        config_data,
        target=1.5,
        realised=0.6,
        stop_reason=EXECUTION_STOP_EXECUTION_ERROR,
        soc=100.0,
        measured=0.6,
    )

    assert terminal["outcome"] == "failed"


@pytest.mark.parametrize(
    "stop_reason",
    sorted(
        {
            *EXECUTION_FAILED_STOP_REASONS,
            *EXECUTION_OWNER_STOP_REASONS,
            *EXECUTION_COMPLETION_STOP_REASONS,
            *EXECUTION_WITHDRAWAL_STOP_REASONS,
        }
    ),
)
async def test_the_live_and_recovered_ladders_agree_for_every_reason(
    hass: HomeAssistant, config_data: dict, stop_reason: str
) -> None:
    """One piece of evidence closes the same way live and after a restart."""
    for realised, measurable in ((0.6, True), (0.6, False), (1.5, True)):
        coordinator, _ = await _started_campaign(hass, config_data)
        coordinator._campaign_frozen_target_kwh = 1.5
        coordinator._campaign_realized_kwh = realised
        coordinator._campaign_quarters_admitted = 3
        coordinator._campaign_objective_rows = 3
        coordinator._campaign_measurable = measurable
        coordinator._close_campaign(START + timedelta(minutes=50), stop_reason)
        live = coordinator._closed_campaign
        assert live is not None
        recovered = coordinator._recovered_outcome(
            measurable=measurable,
            target_kwh=1.5,
            realised_kwh=realised,
            tolerance_kwh=live["success_tolerance_kwh"],
            stop_reason=stop_reason,
        )
        assert live["outcome"] == recovered, (stop_reason, realised, measurable)


async def test_the_closing_total_equals_the_live_battery_figure_unchanged(
    hass: HomeAssistant, config_data: dict
) -> None:
    """#2576/AC-7: the live figure and the closing figures agree and stay put."""
    coordinator, _ = await _started_campaign(hass, config_data)
    coordinator._campaign_frozen_target_kwh = 1.5
    coordinator._campaign_realized_kwh = 1.0
    coordinator._campaign_quarters_admitted = 3
    coordinator._campaign_objective_rows = 3
    coordinator._campaign_measurable = True
    coordinator._read_soc_percent = lambda: 100.0  # type: ignore[method-assign]
    coordinator._completed_quarters.clear()
    coordinator._completed_quarters.append(
        {
            "quarter_start": START.isoformat(),
            "campaign_id": coordinator._campaign_id,
            "realized_battery_kwh": 1.6,  # above the 1.0 the objective holds
        }
    )
    live = coordinator._open_campaign_block()
    coordinator._close_campaign(START + timedelta(minutes=50), "window_ended")
    terminal = coordinator._closed_campaign
    assert terminal is not None

    assert live["campaign_battery_kwh"] == pytest.approx(1.6)
    assert live["campaign_realized_kwh"] == pytest.approx(1.0)
    assert terminal["battery_measured_total_kwh"] == pytest.approx(1.6)
    assert terminal["objective_realized_kwh"] == pytest.approx(1.0)


async def test_a_short_campaign_on_a_full_pack_says_so(
    hass: HomeAssistant, config_data: dict
) -> None:
    """The shortfall is absorbed sun, and the pack finished full: both published."""
    terminal, _ = await _closed_with(
        hass,
        config_data,
        target=1.5,
        realised=1.0,
        stop_reason=EXECUTION_STOP_WINDOW_ENDED,
        soc=100.0,
        measured=1.6,
    )

    assert terminal["outcome"] == "partial"
    assert terminal["battery_full_at_close"] is True
    assert terminal["battery_measured_total_kwh"] == pytest.approx(1.6)
    assert terminal["absorbed_extra_kwh"] == pytest.approx(0.6)


async def test_an_unreadable_pack_publishes_absence_and_not_a_denial(
    hass: HomeAssistant, config_data: dict
) -> None:
    terminal, _ = await _closed_with(
        hass,
        config_data,
        target=1.5,
        realised=1.0,
        stop_reason=EXECUTION_STOP_WINDOW_ENDED,
        soc=None,
        measured=1.6,
    )

    assert terminal["battery_full_at_close"] is None
    assert terminal["headroom_at_close_kwh"] is None


async def test_a_meter_bound_objective_withholds_the_absorbed_figure(
    hass: HomeAssistant, config_data: dict
) -> None:
    terminal, _ = await _closed_with(
        hass,
        config_data,
        target=1.5,
        realised=1.0,
        stop_reason=EXECUTION_STOP_WINDOW_ENDED,
        soc=100.0,
        measured=1.6,
        boundary=CAMPAIGN_BOUNDARY_METER,
    )

    assert terminal["absorbed_extra_kwh"] is None
    assert terminal["battery_measured_total_kwh"] == pytest.approx(1.6)


# --- trade_result_eur on the terminal event ------------------------------------

_TRADING = SimpleNamespace(
    house_load_w=0.0,
    pv_w=0.0,
    grid_import_w=2000.0,
    grid_export_w=1000.0,
    battery_charge_w=0.0,
    battery_discharge_w=0.0,
)


def _feed(coordinator, minutes: int, price=(0.3, 0.1), skip: range = range(0)):
    """Five-minute refreshes from five minutes before START.

    Starts from a fresh accumulator: the coordinator's own setup refresh has
    already fed the live one at the real clock, and the days between that
    sample and START would count as incomplete, which (by design) makes the
    trade result unknown.
    """
    tz = dt_util.get_default_time_zone()
    coordinator.ems_shadow.net_return = NetReturnAccumulator()
    for i in range(-1, minutes // 5 + 1):
        at = START + timedelta(minutes=5 * i)
        if i in skip:
            continue
        coordinator.ems_shadow.net_return.add(at, _TRADING, 5.0, price, tz, 0.0)


async def test_removed_carries_the_trade_result(
    hass: HomeAssistant, config_data: dict
) -> None:
    coordinator, events = await _started_campaign(hass, config_data)
    _feed(coordinator, 50)
    before = dict(events[-1])
    coordinator._lifecycle_removed(
        START + timedelta(minutes=45),
        result="partial",
        completion_reason=None,
        terminal=_terminal(0.6),
    )
    await hass.async_block_till_done()
    removed = events[-1]
    # 0.75 h: export 0.75 kWh at 0.1, import 1.5 kWh at 0.3
    assert removed["trade_result_eur"] == pytest.approx(0.075 - 0.45, abs=1e-9)
    assert before["kind"] == LIFECYCLE_KIND_STARTED
    attrs = SENSOR_BY_KEY["ng_net_return_month"].attributes_fn(coordinator)
    assert attrs["last_campaign_trade_result_eur"] == removed["trade_result_eur"]
    assert attrs["last_campaign_ended_at"] == removed["finished_at"]
    assert block_of(coordinator)["last_campaign_trade_result_eur"] == pytest.approx(
        0.075 - 0.45, abs=1e-9
    )
    assert "plan_source" not in removed and "basis" not in removed
    assert removed["economic_buy_kwh"] == pytest.approx(0.6)


async def test_trade_result_is_none_without_a_ledger_or_with_a_gap(
    hass: HomeAssistant, config_data: dict
) -> None:
    removed = await _removed_with(hass, config_data, _terminal(0.6))
    assert removed["trade_result_eur"] is None

    coordinator, events = await _started_campaign(hass, config_data)
    _feed(coordinator, 50, skip=range(2, 9))  # a gap beyond the integration limit
    coordinator._lifecycle_removed(
        START + timedelta(minutes=45),
        result="partial",
        completion_reason=None,
        terminal=_terminal(0.6),
    )
    await hass.async_block_till_done()
    assert events[-1]["trade_result_eur"] is None


def block_of(coordinator) -> dict[str, Any]:
    from custom_components.alpha_ems_manager.diagnostics import _insight_report

    return _insight_report(coordinator)


SENSOR_BY_KEY = {d.key: d for d in SENSORS}
