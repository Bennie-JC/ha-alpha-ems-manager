"""#2232: why a tick left a running dispatch alone, and why booking skipped energy."""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.alphaess_device import BOOLEAN_EXECUTION_OWNER
from custom_components.alpha_ems_manager.const import (
    BOOKING_SKIP_NO_OPEN_QUARTER,
    BOOKING_SKIP_NO_OWNERSHIP,
    BOOKING_SKIP_NOT_MEASURABLE,
    CHARGE_NOT_STARTED_EXPLANATION,
    MAX_CONTROL_EVENTS_REPORTED,
    QUARTER_END_EXPIRED,
    QUARTER_END_NEVER_OPENED,
    QUARTER_EXPIRED_MIN_AGE_S,
    SHORTFALL_QUARTER_EXPIRED,
    TICK_RETURN_NO_OPEN_QUARTER,
    TICK_RETURN_NO_OWNERSHIP,
    TICK_SKIPPED_NO_QUARTER,
    TICK_SKIPPED_OWNERSHIP,
    TICK_STOPPED_QUARTER_EXPIRED,
)
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface, owned_live_charge, step_once
from .test_beta27_quarter_execution import install, quarter_at

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def _reasons(coordinator, kind: str) -> list[str]:
    return [r["reason"] for r in coordinator.dispatch_gap_report if r["kind"] == kind]


async def test_tick_without_ownership_records_reason_and_deadman(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    monkeypatch,
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    hass.states.async_set(BOOLEAN_EXECUTION_OWNER, "off")
    await hass.async_block_till_done()
    install(coordinator, quarter_at(10, 45, battery=2.0, authorised=2.0))
    tick = local(NORMAL, 10, 46)
    real = coordinator_module.read_snapshot

    def with_timer(*args, **kwargs):
        return dataclasses.replace(
            real(*args, **kwargs),
            dispatch_timer_finishes_at=tick + timedelta(seconds=754),
        )

    monkeypatch.setattr(coordinator_module, "read_snapshot", with_timer)
    writes = len(live_surface.calls)

    await coordinator._async_physical_tick(tick)

    assert coordinator._tick_outcome.reason == TICK_SKIPPED_OWNERSHIP
    assert _reasons(coordinator, "tick_return") == [TICK_RETURN_NO_OWNERSHIP]
    assert coordinator.dispatch_gap_report[0]["deadman_remaining_seconds"] == 754.0
    assert len(live_surface.calls) == writes


async def test_deadman_remaining_is_none_without_a_timer_reading(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    now = local(NORMAL, 10, 46)
    finishes = now + timedelta(minutes=12, seconds=34.5)
    coordinator._note_tick_return(
        now, SimpleNamespace(dispatch_timer_finishes_at=finishes), "x"
    )
    coordinator._note_tick_return(
        now, SimpleNamespace(dispatch_timer_finishes_at=None), "x"
    )
    newest, oldest = coordinator.dispatch_gap_report[:2]
    assert newest["deadman_remaining_seconds"] is None
    assert oldest["deadman_remaining_seconds"] == 754.5


async def test_tick_without_open_quarter_records_reason(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    # Not owned and no authority: the carrier and quarter are gone, the marker off.
    hass.states.async_set(BOOLEAN_EXECUTION_OWNER, "off")
    await hass.async_block_till_done()
    coordinator._plan = None
    coordinator._quarter = None
    coordinator._carried = None

    await coordinator._async_physical_tick(local(NORMAL, 10, 46))

    assert coordinator._tick_outcome.reason == TICK_SKIPPED_NO_QUARTER
    assert _reasons(coordinator, "tick_return") == [TICK_RETURN_NO_OPEN_QUARTER]


async def _tick_with_rows(coordinator, hass, tick, *, row_offset_minutes: int):
    """Tick at ``tick`` with a plan whose only row sits ``row_offset_minutes`` away."""
    plan = coordinator._plan
    assert plan is not None and plan.rows
    row = dataclasses.replace(
        plan.rows[0],
        start=tick + timedelta(minutes=row_offset_minutes),
        end=tick + timedelta(minutes=row_offset_minutes + 15),
    )
    coordinator._plan = dataclasses.replace(plan, rows=(row,))
    coordinator._quarter = None
    await coordinator._async_physical_tick(tick)
    await hass.async_block_till_done()


async def test_young_run_is_not_stopped_for_a_row_that_has_not_ended(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-3 and AC-5: no ``quarter_expired`` stop seconds after the start."""
    from custom_components.alpha_ems_manager.const import (
        GAP_REASON_EARLY_STOP_QUARTER_EXPIRED,
    )

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    tick = local(NORMAL, 10, 46)
    coordinator._last_start_write = tick - timedelta(seconds=30)
    carried = coordinator._carried
    writes = len(live_surface.calls)

    await _tick_with_rows(coordinator, hass, tick, row_offset_minutes=14)

    assert coordinator._carried is carried
    assert coordinator._tick_outcome.reason == TICK_SKIPPED_NO_QUARTER
    assert len(live_surface.calls) == writes
    assert _reasons(coordinator, "early_stop") == [
        GAP_REASON_EARLY_STOP_QUARTER_EXPIRED
    ]
    assert coordinator.dispatch_gap_report[0]["prevented"] is True


async def test_old_run_with_no_row_is_still_stopped_without_an_early_record(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    tick = local(NORMAL, 10, 46)
    coordinator._last_start_write = tick - timedelta(seconds=QUARTER_EXPIRED_MIN_AGE_S)

    await _tick_with_rows(coordinator, hass, tick, row_offset_minutes=14)

    assert _reasons(coordinator, "early_stop") == []
    assert coordinator._tick_outcome.reason == TICK_STOPPED_QUARTER_EXPIRED


async def test_row_end_stop_records_an_early_expiry_at_end_row(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """``_async_end_row`` records a young ``quarter_expired`` stop."""
    from custom_components.alpha_ems_manager.const import (
        GAP_REASON_EARLY_STOP_QUARTER_EXPIRED,
    )

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    now = local(NORMAL, 11, 0)  # the row's own quarter has ended (#3331)
    snapshot = coordinator_module.read_snapshot(
        hass, options=coordinator._schedule_options
    )
    quarter = quarter_at(10, 45, battery=2.0, authorised=2.0)
    install(coordinator, quarter)
    coordinator._last_start_write = now - timedelta(seconds=20)

    await coordinator._async_end_row(quarter, now, snapshot, stop=True)

    records = [r for r in coordinator.dispatch_gap_report if r["kind"] == "early_stop"]
    assert [r["reason"] for r in records] == [GAP_REASON_EARLY_STOP_QUARTER_EXPIRED]
    assert records[0]["site"] == "end_row"
    assert records[0]["prevented"] is False


async def test_end_quarter_records_an_early_expiry_young_or_old_before_row_end(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """``_async_end_quarter`` records a young expiry, and not an old one."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    now = local(NORMAL, 10, 46)
    snapshot = coordinator_module.read_snapshot(
        hass, options=coordinator._schedule_options
    )
    install(coordinator, quarter_at(10, 45, battery=2.0, authorised=2.0))
    coordinator._last_start_write = now - timedelta(seconds=20)

    await coordinator._async_end_quarter(
        now, snapshot, QUARTER_END_EXPIRED, SHORTFALL_QUARTER_EXPIRED
    )

    records = [r for r in coordinator.dispatch_gap_report if r["kind"] == "early_stop"]
    assert [r["site"] for r in records] == ["end_quarter"]

    # #4402: an old run is recorded too while its row is still running.
    coordinator._dispatch_gap_records.clear()
    install(coordinator, quarter_at(10, 45, battery=2.0, authorised=2.0))
    coordinator._last_start_write = now - timedelta(seconds=QUARTER_EXPIRED_MIN_AGE_S)
    await coordinator._async_end_quarter(
        now, snapshot, QUARTER_END_EXPIRED, SHORTFALL_QUARTER_EXPIRED
    )
    assert [r["site"] for r in coordinator.dispatch_gap_report] == ["end_quarter"]


async def test_start_refused_within_a_tick_of_a_campaign_end_records_it(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    from custom_components.alpha_ems_manager.const import (
        CAMPAIGN_RESTART_MAX_S,
        GAP_REASON_CAMPAIGN_ENDED_NO_START,
    )

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    end = local(NORMAL, 10, 45, 5)
    coordinator._last_campaign_end_at = end
    coordinator._note_campaign_ended_no_start(
        end + timedelta(seconds=CAMPAIGN_RESTART_MAX_S), "cooldown"
    )
    assert _reasons(coordinator, "campaign_end") == [GAP_REASON_CAMPAIGN_ENDED_NO_START]
    assert coordinator.dispatch_gap_report[0]["refusal"] == "cooldown"
    # Later than one tick, or before the end, it is not this reason.
    coordinator._note_campaign_ended_no_start(
        end + timedelta(seconds=CAMPAIGN_RESTART_MAX_S + 1), "cooldown"
    )
    coordinator._note_campaign_ended_no_start(end - timedelta(seconds=1), "cooldown")
    assert len(_reasons(coordinator, "campaign_end")) == 1


async def test_booking_skips_are_recorded_without_changing_the_totals(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator._campaign_id = "c1"
    quarter = quarter_at(10, 45, battery=2.0, authorised=2.0)
    object.__setattr__(quarter, "campaign_id", "c1")

    # No open quarter.
    before = coordinator._campaign_realized_kwh
    coordinator._accrue_campaign_progress(None, 0.7)
    assert coordinator._campaign_realized_kwh == before
    assert _reasons(coordinator, "booking_skip") == [BOOKING_SKIP_NO_OPEN_QUARTER]
    assert coordinator.dispatch_gap_report[0]["energy_kwh"] == 0.7
    assert coordinator.dispatch_gap_report[0]["booked_in_total"] is False

    # No claim: energy still booked, reason recorded.
    coordinator.store.execution_record = None
    coordinator._accrue_campaign_progress(quarter, 0.5)
    assert coordinator._campaign_realized_kwh == before + 0.5
    assert BOOKING_SKIP_NO_OWNERSHIP in _reasons(coordinator, "booking_skip")

    # After a restart: not measurable.
    coordinator._campaign_accrued_row = None
    coordinator._quarter_progress_unknown = True
    coordinator._accrue_campaign_progress(quarter, 0.25)
    assert coordinator._campaign_measurable is False
    assert coordinator._campaign_realized_kwh == before + 0.75
    assert BOOKING_SKIP_NOT_MEASURABLE in _reasons(coordinator, "booking_skip")


async def test_records_are_bounded_and_in_diagnostics(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    for _ in range(MAX_CONTROL_EVENTS_REPORTED + 5):
        coordinator._accrue_campaign_progress(None, 0.1)
    assert len(coordinator.dispatch_gap_report) == MAX_CONTROL_EVENTS_REPORTED

    payload = await async_get_config_entry_diagnostics(hass, coordinator.config_entry)
    assert len(payload["dispatch_gap_records"]) == MAX_CONTROL_EVENTS_REPORTED


async def test_never_opened_grid_charge_row_records_never_opened(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-1: no arm and no refusal on a planned charge row names why."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    quarter = quarter_at(10, 45)
    install(coordinator, quarter)
    coordinator._admission_refusal = None

    coordinator._record_completed_quarter(quarter, QUARTER_END_EXPIRED)

    row = list(coordinator._completed_quarters)[-1]
    assert row["armed"] is False
    assert row["refusals"] == [QUARTER_END_NEVER_OPENED] == ["never_opened"]


async def test_never_opened_row_records_the_admission_refusal_instead(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-2: a set admission refusal replaces the generic reason."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    quarter = quarter_at(10, 45)
    install(coordinator, quarter)
    coordinator._admission_refusal = "admission_abandoned"

    coordinator._record_completed_quarter(quarter, QUARTER_END_EXPIRED)

    row = list(coordinator._completed_quarters)[-1]
    assert row["armed"] is False
    assert row["refusals"] == ["admission_abandoned"]


async def test_armed_or_refused_rows_keep_their_refusals(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-3: a row that armed, or was refused with a reason, is unchanged."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator._admission_refusal = "admission_abandoned"
    armed = quarter_at(10, 45)
    install(coordinator, armed)
    coordinator._quarter_provenance.clear()
    coordinator._row_provenance(armed.quarter_start)["arm_attempts"] = 1
    coordinator._record_completed_quarter(armed, QUARTER_END_EXPIRED)
    row = list(coordinator._completed_quarters)[-1]
    assert row["armed"] is True
    assert row["refusals"] == []

    refused = quarter_at(11, 0)
    install(coordinator, refused)
    coordinator._row_provenance(refused.quarter_start)["refusals"].append("no_command")
    coordinator._record_completed_quarter(refused, QUARTER_END_EXPIRED)
    row = list(coordinator._completed_quarters)[-1]
    assert row["armed"] is False
    assert row["refusals"] == ["no_command"]


async def test_restored_run_that_does_not_start_records_its_reason(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
) -> None:
    from custom_components.alpha_ems_manager.const import (
        GAP_REASON_RESTORED_RUN_NOT_STARTED,
    )
    from custom_components.alpha_ems_manager.execution import carry_forward

    from .test_beta27_quarter_execution import _restored_inputs, _restored_run
    from .test_stage_b_carry_forward import published

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    start, end = _restored_inputs()
    run = _restored_run(start, end, end)
    other = published(end + timedelta(hours=3), end + timedelta(hours=4))
    now = start + timedelta(minutes=5)
    outcome = carry_forward(run, (other,), now, restored=True)

    coordinator._adopted_this_refresh = False
    coordinator._note_restored_run_not_started(outcome, now)
    assert _reasons(coordinator, "restored_run") == []

    coordinator._adopted_this_refresh = True
    coordinator._note_restored_run_not_started(outcome, now)
    assert _reasons(coordinator, "restored_run") == [
        GAP_REASON_RESTORED_RUN_NOT_STARTED
    ]
    assert GAP_REASON_RESTORED_RUN_NOT_STARTED == "restored_run_not_started"


async def test_orphan_stop_of_a_young_run_after_a_row_end_is_recorded_and_stops(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """The tick's orphan stop records a young expiry once a row has ended."""
    from custom_components.alpha_ems_manager.const import (
        GAP_REASON_EARLY_STOP_QUARTER_EXPIRED,
    )

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    tick = local(NORMAL, 10, 46)
    coordinator._last_start_write = tick - timedelta(seconds=30)

    await _tick_with_rows(coordinator, hass, tick, row_offset_minutes=-15)

    records = [r for r in coordinator.dispatch_gap_report if r["kind"] == "early_stop"]
    assert [r["reason"] for r in records] == [GAP_REASON_EARLY_STOP_QUARTER_EXPIRED]
    assert records[0]["site"] == "tick_orphan"
    assert records[0]["prevented"] is False
    assert coordinator._tick_outcome.reason == TICK_STOPPED_QUARTER_EXPIRED


async def test_charge_not_started_records_are_deduped_per_quarter_and_reason(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    q1 = quarter_at(10, 45, battery=2.0, authorised=2.0).quarter_start
    q2 = q1 + timedelta(minutes=15)

    def records() -> list[dict]:
        return [
            r
            for r in coordinator.dispatch_gap_report
            if r["kind"] == "charge_not_started"
        ]

    for _ in range(3):
        coordinator._note_charge_not_started("no_soc_headroom", q1, 96.4)
    assert len(records()) == 1
    assert records()[0]["reason"] == "no_soc_headroom"
    assert records()[0]["quarter_start"] == q1.isoformat()
    assert records()[0]["soc_pct"] == 96.4
    coordinator._note_charge_not_started("no_soc_headroom", q2, 96.4)
    coordinator._note_charge_not_started("no_ownership", q1, 96.4)
    assert len(records()) == 3

    # Bounded and in the diagnostics dump.
    for k in range(MAX_CONTROL_EVENTS_REPORTED + 5):
        coordinator._note_charge_not_started(
            "no_ownership", q1 + timedelta(minutes=15 * (k + 5)), None
        )
    assert len(coordinator.dispatch_gap_report) == MAX_CONTROL_EVENTS_REPORTED
    payload = await async_get_config_entry_diagnostics(hass, coordinator.config_entry)
    assert len(payload["dispatch_gap_records"]) == MAX_CONTROL_EVENTS_REPORTED
    assert payload["dispatch_gap_records"][0]["kind"] == "charge_not_started"


async def test_not_started_charge_stays_in_the_decision_log_after_the_ring_rolls(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    q1 = quarter_at(10, 45, battery=2.0, authorised=2.0).quarter_start
    coordinator._note_charge_not_started("no_soc_headroom", q1, 96.4)
    for k in range(MAX_CONTROL_EVENTS_REPORTED + 5):
        coordinator._note_charge_not_started(
            "no_ownership", q1 + timedelta(minutes=15 * (k + 1)), None
        )
    assert not [
        r
        for r in coordinator.dispatch_gap_report
        if r.get("quarter_start") == q1.isoformat()
    ]
    payload = await async_get_config_entry_diagnostics(hass, coordinator.config_entry)
    kept = [
        e
        for e in payload["reserve_decision_log"]
        if e["kind"] == "charge_not_started" and e["quarter_start"] == q1.isoformat()
    ]
    assert [e["reason"] for e in kept] == ["no_soc_headroom"]
    assert kept[0]["value"] == 96.4


async def test_booking_without_ownership_adds_one_no_ownership_record(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator._campaign_id = "c1"
    quarter = quarter_at(10, 45, battery=2.0, authorised=2.0)
    object.__setattr__(quarter, "campaign_id", "c1")
    coordinator.store.execution_record = None
    coordinator._accrue_campaign_progress(quarter, 0.5)
    coordinator._accrue_campaign_progress(quarter, 0.5)  # same row: not booked twice
    found = [
        r for r in coordinator.dispatch_gap_report if r["kind"] == "charge_not_started"
    ]
    assert len(found) == 1
    assert found[0]["reason"] == "no_ownership"
    assert found[0]["quarter_start"] == quarter.quarter_start.isoformat()


async def _book_without_ownership(coordinator, intent: str):
    coordinator._campaign_id = "c1"
    base = (
        coordinator._campaign_realized_kwh,
        coordinator._campaign_quarters_admitted,
    )
    quarter = quarter_at(10, 45, intent=intent, battery=2.0, authorised=2.0)
    object.__setattr__(quarter, "campaign_id", "c1")
    coordinator.store.execution_record = None
    coordinator._accrue_campaign_progress(quarter, 0.5)
    skips = [
        r["reason"]
        for r in coordinator.dispatch_gap_report
        if r["kind"] == "booking_skip"
    ]
    gaps = [
        r for r in coordinator.dispatch_gap_report if r["kind"] == "charge_not_started"
    ]
    return (
        coordinator._campaign_realized_kwh - base[0],
        coordinator._campaign_quarters_admitted - base[1],
        skips,
        gaps,
    )


@pytest.mark.parametrize(("intent", "records"), [("net_export", 0), ("grid_charge", 1)])
async def test_no_ownership_charge_record_only_for_grid_charge(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    intent: str,
    records: int,
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    realised, admitted, skips, gaps = await _book_without_ownership(coordinator, intent)
    assert len(gaps) == records
    if records:
        assert gaps[0]["reason"] == "no_ownership"
    # Booking is identical for both intents.
    assert realised == 0.5
    assert admitted == 1
    assert skips == [BOOKING_SKIP_NO_OWNERSHIP]


# --- #4402: every early stop is recorded, also after a restart at lower power ---


async def _stop_at(coordinator, hass, live_surface, now, reason):
    snapshot = coordinator_module.read_snapshot(
        hass, options=coordinator._schedule_options
    )
    live_surface.at(now)
    landed = await coordinator._async_stop_dispatch(now, snapshot, reason, scope="row")
    await hass.async_block_till_done()
    assert landed
    return [r for r in coordinator.dispatch_gap_report if r["kind"] == "early_stop"]


async def _restarted_at_lower_power(hass, coordinator, live_surface):
    """Stop the run, remember a higher previous power, then start it again."""
    await _stop_at(
        coordinator, hass, live_surface, local(NORMAL, 11, 10), "quarter_decision_hold"
    )
    coordinator._dispatch_gap_records.clear()
    # A tick stop leaves the previous run's power behind (#4402).
    coordinator._last_control_power_kw = 9.0
    await step_once(hass, coordinator, live_surface, hour=11, minute=30)


async def test_restart_at_lower_power_records_the_start(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-1 and AC-5: the start is recorded, the cooldown input is untouched."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    first = coordinator._last_start_write
    assert first == local(NORMAL, 10, 30)

    await _restarted_at_lower_power(hass, coordinator, live_surface)

    assert coordinator._last_start_write == local(NORMAL, 11, 30)
    # Not an authorised start or increase: the cooldown counts from the old start.
    assert coordinator._last_cooldown_start == first
    assert coordinator._start_cooldown_seconds(
        local(NORMAL, 11, 45), None
    ) == pytest.approx((local(NORMAL, 11, 45) - first).total_seconds())


async def test_stop_60s_after_a_restart_at_lower_power_is_one_record(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-2: plan id, row start and end, age and reason, exactly once."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    await _restarted_at_lower_power(hass, coordinator, live_surface)
    row = coordinator._quarter
    assert row is not None
    stop_at = local(NORMAL, 11, 30) + timedelta(seconds=60)
    assert stop_at < row.quarter_end

    records = await _stop_at(
        coordinator, hass, live_surface, stop_at, "quarter_decision_hold"
    )

    assert len(records) == 1
    record = records[0]
    assert record["plan_id"] == row.plan_id
    assert record["row_start"] == row.quarter_start.isoformat()
    assert record["row_end"] == row.quarter_end.isoformat()
    assert record["age_seconds"] == 60.0
    assert record["stop_reason"] == "quarter_decision_hold"
    assert record["prevented"] is False


async def test_old_run_hold_stop_before_row_end_is_recorded_once(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-3: a hold stop on an old run has its own reason."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    now = local(NORMAL, 11, 10)
    assert now - coordinator._last_start_write > timedelta(
        seconds=QUARTER_EXPIRED_MIN_AGE_S
    )

    records = await _stop_at(
        coordinator, hass, live_surface, now, "quarter_decision_hold"
    )

    assert [r["reason"] for r in records] == ["early_stop_quarter_decision_hold"]
    assert records[0]["stop_reason"] == "quarter_decision_hold"
    assert records[0]["age_seconds"] > QUARTER_EXPIRED_MIN_AGE_S


@pytest.mark.parametrize(
    "reason", ["target_reached", "quarter_target_reached", "campaign_objective_reached"]
)
async def test_target_reached_stop_is_a_completion_and_records_nothing(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    reason: str,
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)

    records = await _stop_at(
        coordinator, hass, live_surface, local(NORMAL, 11, 10), reason
    )

    assert records == []


async def test_old_run_stopped_at_or_after_the_row_end_records_nothing(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    row = coordinator._quarter
    assert row is not None

    records = await _stop_at(
        coordinator, hass, live_surface, row.quarter_end, "quarter_decision_hold"
    )

    assert records == []


async def test_power_correction_of_a_running_dispatch_is_not_a_start(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-4: re-arms and power writes of a running dispatch keep the start time."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    first = coordinator._last_start_write
    for power in (-3.0, -1.0):
        coordinator._applied_setpoint_kw = power
        await step_once(hass, coordinator, live_surface, hour=11, minute=15)
        assert coordinator._applied_setpoint_kw is not None
        assert coordinator._last_start_write == first


def _gap_records(coordinator) -> list[dict]:
    return [
        r for r in coordinator.dispatch_gap_report if r["kind"] == "charge_not_started"
    ]


def test_every_charge_not_started_reason_has_an_explanation() -> None:
    assert set(CHARGE_NOT_STARTED_EXPLANATION) == {
        "no_soc_headroom",
        "no_ownership",
        "no_schedule_row",
        "nothing_to_command",
    }
    assert all(text.strip() for text in CHARGE_NOT_STARTED_EXPLANATION.values())


async def test_every_record_carries_its_explanation_and_the_ring_stays_bounded(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    q1 = quarter_at(10, 45, battery=2.0, authorised=2.0).quarter_start
    for reason in CHARGE_NOT_STARTED_EXPLANATION:
        coordinator._note_charge_not_started(reason, q1, 50.0)
        coordinator._note_charge_not_started(reason, q1, 50.0)  # deduped
    found = _gap_records(coordinator)
    assert sorted(r["reason"] for r in found) == sorted(CHARGE_NOT_STARTED_EXPLANATION)
    for record in found:
        assert record["explanation"] == CHARGE_NOT_STARTED_EXPLANATION[record["reason"]]
    for k in range(MAX_CONTROL_EVENTS_REPORTED + 5):
        coordinator._note_charge_not_started(
            "nothing_to_command", q1 + timedelta(minutes=15 * (k + 1)), None
        )
    assert len(coordinator.dispatch_gap_report) == MAX_CONTROL_EVENTS_REPORTED


@pytest.mark.parametrize(
    ("intent", "expected"),
    [("grid_charge", 1), ("net_export", 0)],
)
async def test_nothing_to_command_on_a_planned_quarter_adds_one_record(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    monkeypatch,
    intent: str,
    expected: int,
) -> None:
    from custom_components.alpha_ems_manager.const import INHIBIT_NOTHING_TO_COMMAND
    from custom_components.alpha_ems_manager.safety import SafetyVerdict

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(coordinator, quarter_at(10, 45, intent=intent, battery=2.0, authorised=2.0))
    monkeypatch.setattr(
        coordinator_module,
        "evaluate",
        lambda *_a, **_k: SafetyVerdict(False, INHIBIT_NOTHING_TO_COMMAND, ()),
    )
    await step_once(hass, coordinator, live_surface, hour=10, minute=45)
    await step_once(hass, coordinator, live_surface, hour=10, minute=45)
    found = [
        r for r in _gap_records(coordinator) if r["reason"] == "nothing_to_command"
    ]
    assert len(found) == expected
    if expected:
        assert (
            found[0]["explanation"]
            == (CHARGE_NOT_STARTED_EXPLANATION["nothing_to_command"])
        )


def _lp_view_with_row(monkeypatch, coordinator, action: str, not_executable=None):
    start = quarter_at(10, 45).quarter_start
    row = SimpleNamespace(
        start=start,
        end=start + timedelta(minutes=15),
        action=action,
        not_executable=not_executable,
    )
    view = SimpleNamespace(plan=SimpleNamespace(steps=(object(),)), anchor=start)
    monkeypatch.setattr(coordinator, "lp_plan_view", lambda: view)
    monkeypatch.setattr(
        coordinator_module, "plan_to_quarter_rows", lambda *_a, **_k: (row,)
    )
    return start


@pytest.mark.parametrize(
    ("action", "not_executable", "expected"),
    [
        ("charge", None, 1),
        ("hold", None, 0),
        ("discharge", None, 0),
        ("charge", "x", 0),
    ],
)
async def test_planned_charge_without_schedule_row_adds_one_record(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    monkeypatch,
    action: str,
    not_executable,
    expected: int,
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    start = _lp_view_with_row(monkeypatch, coordinator, action, not_executable)
    coordinator._plan = None
    now = start + timedelta(minutes=3)
    coordinator._refresh_executing_quarter(now)
    coordinator._refresh_executing_quarter(now)
    found = [r for r in _gap_records(coordinator) if r["reason"] == "no_schedule_row"]
    assert len(found) == expected
    if expected:
        assert found[0]["quarter_start"] == start.isoformat()
        assert (
            found[0]["explanation"]
            == (CHARGE_NOT_STARTED_EXPLANATION["no_schedule_row"])
        )


async def test_no_schedule_row_record_needs_no_row_to_be_missing(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    monkeypatch,
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    quarter = quarter_at(10, 45, battery=2.0, authorised=2.0)
    install(coordinator, quarter)
    _lp_view_with_row(monkeypatch, coordinator, "charge")
    coordinator._refresh_executing_quarter(quarter.quarter_start + timedelta(minutes=3))
    assert coordinator._quarter is not None
    assert not [
        r for r in _gap_records(coordinator) if r["reason"] == "no_schedule_row"
    ]
