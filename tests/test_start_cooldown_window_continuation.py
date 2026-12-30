"""A run carried into the next window is not refused by the start cooldown (#2113).

Synthetic values only. The start cooldown refuses a start or a power increase
within a quarter of the previous own start. A planned run that starts late in its
quarter window, runs to the window end (``window_ended``) and is followed by the
same direction in the next window starts again within that quarter, so the next
window lost up to most of its time to a ``cooldown`` refusal.

A start in the immediately following window, in the same direction, after the
previous own run stopped with ``window_ended``, is a continuation and is exempt.
Two starts in one window, a direction reversal and a start after any other stop
stay under the cooldown, and the continuation itself re-arms the cooldown.

Driven end to end: the real coordinator, the real authorisation and the real
staged send, against a control surface that answers what is written to it.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.const import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    CAMPAIGN_RESTART_MAX_S,
    CONTROL_COOLDOWN_SECONDS,
    CONTROL_STATE_EXECUTING,
    EXECUTION_STOP_CAMPAIGN_COMPLETE,
    EXECUTION_STOP_QUARTER_EXPIRED,
    EXECUTION_STOP_SAFETY,
    EXECUTION_STOP_STAGE_A_HOLD,
    EXECUTION_STOP_WINDOW_ENDED,
    OWNERSHIP_FOREIGN,
    REFUSE_COOLDOWN,
    STOP_SCOPE_CAMPAIGN,
    STOP_SCOPE_ROW,
)
from custom_components.alpha_ems_manager.safety import (
    quarter_window,
    start_continues_previous_window,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, history_before, local, refresh_at, seed
from .frank_capture import synthetic_day
from .test_beta24_live_charge import LiveSurface, charge_now_price, live_coordinator
from .test_economic_published import allow_trading

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


async def _coordinator(hass, config_data, frank, monkeypatch):
    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    return coordinator


def _snapshot(hass, coordinator):
    return coord_mod.read_snapshot(hass, options=coordinator._schedule_options)


async def _refresh(hass, coordinator, surface: LiveSurface, moment) -> dict:
    surface.at(moment)
    await refresh_at(coordinator, moment)
    await hass.async_block_till_done()
    return coordinator.control_report or {}


def _charge_writes(surface: LiveSurface, since: int) -> list[float]:
    return [
        float(call.data["value"])
        for call in surface.calls[since:]
        if call.data["entity_id"] == DISPATCH_POWER and float(call.data["value"]) < 0.0
    ]


def _assert_started(hass, report: dict, surface: LiveSurface, since: int) -> None:
    authorization = report.get("authorization") or {}
    assert authorization.get("refusal") != REFUSE_COOLDOWN, authorization
    assert authorization.get("authorized") is True, authorization
    assert hass.states.get(BOOLEAN_EXECUTION_OWNER).state == "on"
    assert _charge_writes(surface, since), surface.calls[since:]
    assert report.get("state") == CONTROL_STATE_EXECUTING
    execution = report.get("execution") or {}
    assert (execution.get("ownership") or {}).get("state") != OWNERSHIP_FOREIGN


async def _admitted(hass, coordinator, surface: LiveSurface) -> None:
    """The two refreshes before the campaign's charge quarter: nothing armed."""
    for minute in (0, 15):
        report = await _refresh(hass, coordinator, surface, local(NORMAL, 10, minute))
        assert (report.get("authorization") or {}).get("authorized") is False
    assert coordinator.store.execution_record is None


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


#: A start late in the 10:30 window, as the live run that started at minute 11.
LATE_START = local(NORMAL, 10, 41)
#: The first refresh of the next window, one minute in.
NEXT_START = local(NORMAL, 10, 46)


def _refusal(report: dict) -> str | None:
    return (report.get("authorization") or {}).get("refusal")


async def _started(hass, coordinator, surface: LiveSurface, moment) -> None:
    report = await _refresh(hass, coordinator, surface, moment)
    assert (report.get("authorization") or {}).get("authorized") is True, report
    assert coordinator._last_start_write == moment
    assert coordinator._last_start_action == ACTION_CHARGE


async def _stop(hass, coordinator, surface: LiveSurface, moment, reason, scope):
    """Stop the own run at ``moment`` the way the tick does at a row end."""
    surface.at(moment)
    assert await coordinator._async_stop_dispatch(
        moment, _snapshot(hass, coordinator), reason, scope=scope
    )
    assert coordinator._last_own_stop == (reason, moment)
    # The next charge is a start rather than a continuation of a known power: the
    # refresh reset that files ``window_ended`` writes no power, and after a
    # restart the previous power is unknown (it is kept in memory only).
    coordinator._last_control_power_kw = None


async def test_a_run_ended_by_its_window_continues_into_the_next_window(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """The live shape: the refresh resets the run at its window end, then restarts.

    The carried run's window is narrowed to the one quarter it started in, as a
    reserve-recovery run is planned per quarter. The refresh after the window end
    resets it with ``window_ended`` (and leaves no power behind), and the next
    refresh admits the next window's run and must start it. Red on main:
    ``cooldown`` until 900 s after the late start.
    """
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    await _started(hass, coordinator, live_surface, LATE_START)
    carried = coordinator._carried
    assert carried is not None
    window_end = local(NORMAL, 10, 45)
    coordinator._carried = dataclasses.replace(
        carried, target=dataclasses.replace(carried.target, window_end=window_end)
    )
    ended = local(NORMAL, 10, 45, 5)
    await _refresh(hass, coordinator, live_surface, ended)
    assert coordinator._last_own_stop == (EXECUTION_STOP_WINDOW_ENDED, ended)
    assert coordinator._last_control_power_kw is None
    assert (NEXT_START - LATE_START).total_seconds() < CONTROL_COOLDOWN_SECONDS
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, NEXT_START)
    _assert_started(hass, report, live_surface, since)
    # The continuation re-arms the cooldown from its own start.
    assert coordinator._last_start_write == NEXT_START


@pytest.mark.parametrize("scope", [STOP_SCOPE_ROW, STOP_SCOPE_CAMPAIGN])
async def test_a_row_end_window_ended_stop_continues_into_the_next_window(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    scope: str,
) -> None:
    """The tick stops the run at its row end with ``window_ended``; next window starts.

    Then the continuation is itself the anchor: a second start inside the new
    window is refused again.
    """
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    await _started(hass, coordinator, live_surface, LATE_START)
    await _stop(
        hass,
        coordinator,
        live_surface,
        local(NORMAL, 10, 45, 5),
        EXECUTION_STOP_WINDOW_ENDED,
        scope,
    )
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, NEXT_START)
    _assert_started(hass, report, live_surface, since)
    assert coordinator._last_start_write == NEXT_START

    # Counter-proof inside the new window: stop again and start again.
    await _stop(
        hass,
        coordinator,
        live_surface,
        local(NORMAL, 10, 50),
        EXECUTION_STOP_WINDOW_ENDED,
        STOP_SCOPE_ROW,
    )
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, local(NORMAL, 10, 55))
    assert _refusal(report) == REFUSE_COOLDOWN
    assert not _charge_writes(live_surface, since)


@pytest.mark.parametrize(
    "jitter_seconds", [0, 1, 3], ids=["exactly-900s", "899s", "897s"]
)
async def test_on_time_starts_a_quarter_apart_with_jitter_are_not_refused(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    jitter_seconds: int,
) -> None:
    """On-time starts sit 900 s apart; a few seconds earlier is still a new window.

    ``exactly-900s`` is allowed on main as well and guards the boundary; the
    jittered starts were refused ``cooldown`` on main.
    """
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    first = local(NORMAL, 10, 30, 5)
    await _started(hass, coordinator, live_surface, first)
    await _stop(
        hass,
        coordinator,
        live_surface,
        local(NORMAL, 10, 45, 0),
        EXECUTION_STOP_WINDOW_ENDED,
        STOP_SCOPE_ROW,
    )
    nxt = first + timedelta(seconds=CONTROL_COOLDOWN_SECONDS - jitter_seconds)
    assert nxt >= local(NORMAL, 10, 45, 0)
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, nxt)
    _assert_started(hass, report, live_surface, since)


async def test_two_starts_in_one_window_are_still_refused(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """Counter-proof: a ``window_ended`` stop does not exempt a start in its window."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    first = local(NORMAL, 10, 30, 5)
    await _started(hass, coordinator, live_surface, first)
    await _stop(
        hass,
        coordinator,
        live_surface,
        local(NORMAL, 10, 35),
        EXECUTION_STOP_WINDOW_ENDED,
        STOP_SCOPE_ROW,
    )
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, local(NORMAL, 10, 40))
    assert _refusal(report) == REFUSE_COOLDOWN
    assert not _charge_writes(live_surface, since)
    assert coordinator._last_start_write == first


async def test_a_direction_reversal_in_the_next_window_is_still_refused(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """Counter-proof: a charge after a discharge window is a reversal, not a carry."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    await _started(hass, coordinator, live_surface, LATE_START)
    # The previous own start moved the battery the other way.
    coordinator._last_start_action = ACTION_DISCHARGE
    await _stop(
        hass,
        coordinator,
        live_surface,
        local(NORMAL, 10, 45, 5),
        EXECUTION_STOP_WINDOW_ENDED,
        STOP_SCOPE_ROW,
    )
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, NEXT_START)
    assert _refusal(report) == REFUSE_COOLDOWN
    assert not _charge_writes(live_surface, since)


@pytest.mark.parametrize(
    "reason", [EXECUTION_STOP_QUARTER_EXPIRED, EXECUTION_STOP_SAFETY]
)
async def test_a_start_after_any_other_stop_is_still_refused(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    reason: str,
) -> None:
    """Counter-proof: only ``window_ended`` marks a run that ran to its window end."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    await _started(hass, coordinator, live_surface, LATE_START)
    await _stop(
        hass,
        coordinator,
        live_surface,
        local(NORMAL, 10, 45, 5),
        reason,
        STOP_SCOPE_ROW,
    )
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, NEXT_START)
    assert _refusal(report) == REFUSE_COOLDOWN
    assert not _charge_writes(live_surface, since)


# -- the predicate on its own ------------------------------------------------

_T0 = datetime(2026, 1, 5, 9, 41, tzinfo=UTC)
_WINDOW_END = datetime(2026, 1, 5, 9, 45, tzinfo=UTC)


def _continues(**overrides) -> bool:
    arguments = {
        "action": ACTION_CHARGE,
        "now": datetime(2026, 1, 5, 9, 46, tzinfo=UTC),
        "last_start_action": ACTION_CHARGE,
        "last_start_at": _T0,
        "last_start_window_end": _WINDOW_END,
        "last_stop_reason": EXECUTION_STOP_WINDOW_ENDED,
        "last_stop_at": datetime(2026, 1, 5, 9, 45, 5, tzinfo=UTC),
    }
    arguments.update(overrides)
    return start_continues_previous_window(**arguments)


def test_the_predicate_accepts_a_same_direction_start_in_the_next_window() -> None:
    assert _continues()
    assert _continues(action=ACTION_DISCHARGE, last_start_action=ACTION_DISCHARGE)
    # The first and the last second of the next window.
    assert _continues(now=_WINDOW_END)
    assert _continues(now=_WINDOW_END + timedelta(minutes=14, seconds=59))


@pytest.mark.parametrize(
    "overrides",
    [
        # Same window: a second start or an increase inside the window.
        {"now": datetime(2026, 1, 5, 9, 44, tzinfo=UTC)},
        # Not the immediately following window.
        {"now": _WINDOW_END + timedelta(minutes=15)},
        # Direction reversal, either way, and an unnamed direction.
        {"action": ACTION_DISCHARGE},
        {"last_start_action": ACTION_DISCHARGE},
        {"action": None, "last_start_action": None},
        # Any other stop reason, or no stop at all.
        {"last_stop_reason": EXECUTION_STOP_QUARTER_EXPIRED},
        {"last_stop_reason": EXECUTION_STOP_SAFETY},
        {"last_stop_reason": None},
        {"last_stop_reason": None, "last_stop_at": None},
        # A stop older than the last start belongs to an earlier run.
        {"last_stop_at": _T0 - timedelta(seconds=1)},
        # Nothing recorded about the last start.
        {"last_start_at": None},
        {"last_start_window_end": None},
    ],
    ids=[
        "same-window",
        "window-after-next",
        "charge-after-discharge",
        "discharge-after-charge",
        "no-direction",
        "quarter-expired",
        "safety",
        "no-reason",
        "no-stop",
        "stop-before-start",
        "no-start",
        "no-window",
    ],
)
def test_the_predicate_keeps_every_other_start_under_the_cooldown(
    overrides: dict,
) -> None:
    assert not _continues(**overrides)


def test_quarter_window_contains_the_moment() -> None:
    moment = datetime(2026, 1, 5, 9, 44, 59, 999_999, tzinfo=UTC)
    assert quarter_window(moment) == (
        datetime(2026, 1, 5, 9, 30, tzinfo=UTC),
        datetime(2026, 1, 5, 9, 45, tzinfo=UTC),
    )
    boundary = datetime(2026, 1, 5, 9, 45, tzinfo=UTC)
    assert quarter_window(boundary)[0] == boundary
    # A local time with a whole-hour offset has the same quarter instants.
    local_moment = local(NORMAL, 10, 41)
    start, end = quarter_window(local_moment)
    assert (start, end) == (local(NORMAL, 10, 30), local(NORMAL, 10, 45))


# -- a campaign that ended, followed by the next campaign's row (#3084) ------


@pytest.mark.parametrize(
    ("end_reason", "end_at", "start_at"),
    [
        # The closed campaign's window is not the new row's window: same window.
        (
            EXECUTION_STOP_CAMPAIGN_COMPLETE,
            local(NORMAL, 10, 43),
            local(NORMAL, 10, 44),
        ),
        # The next window, after an objective-reached end.
        (
            EXECUTION_STOP_CAMPAIGN_COMPLETE,
            local(NORMAL, 10, 45, 5),
            local(NORMAL, 10, 46),
        ),
        (
            EXECUTION_STOP_QUARTER_EXPIRED,
            local(NORMAL, 10, 45, 5),
            local(NORMAL, 10, 46),
        ),
    ],
)
async def test_the_next_campaign_row_starts_at_once_after_a_campaign_ends(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    end_reason: str,
    end_at,
    start_at,
) -> None:
    """AC-1/AC-2: red on the old code with ``cooldown`` until 900 s after the start."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    await _started(hass, coordinator, live_surface, LATE_START)
    await _stop(
        hass, coordinator, live_surface, end_at, end_reason, STOP_SCOPE_CAMPAIGN
    )
    assert coordinator._last_campaign_end_at == end_at
    assert (start_at - end_at).total_seconds() <= CAMPAIGN_RESTART_MAX_S
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, start_at)
    _assert_started(hass, report, live_surface, since)


async def test_a_row_scope_stop_is_not_a_campaign_end(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """Counter-proof: a row-scoped stop does not lift the cooldown."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    await _started(hass, coordinator, live_surface, LATE_START)
    await _stop(
        hass,
        coordinator,
        live_surface,
        local(NORMAL, 10, 43),
        EXECUTION_STOP_CAMPAIGN_COMPLETE,
        STOP_SCOPE_ROW,
    )
    assert coordinator._last_campaign_end_at is None
    report = await _refresh(hass, coordinator, live_surface, local(NORMAL, 10, 44))
    assert _refusal(report) == REFUSE_COOLDOWN


def test_the_predicate_accepts_the_next_row_after_a_campaign_end() -> None:
    end = datetime(2026, 1, 5, 9, 43, tzinfo=UTC)
    now = datetime(2026, 1, 5, 9, 44, tzinfo=UTC)
    common = {
        "last_stop_reason": EXECUTION_STOP_CAMPAIGN_COMPLETE,
        "last_stop_at": end,
        "last_campaign_end_at": end,
        "now": now,
    }
    assert _continues(**common)
    assert not _continues(**{**common, "last_campaign_end_at": None})
    assert not _continues(
        **{**common, "last_campaign_end_at": _T0 - timedelta(seconds=1)}
    )
    assert not _continues(
        **{**common, "last_campaign_end_at": now + timedelta(seconds=1)}
    )
    assert not _continues(**{**common, "action": ACTION_DISCHARGE})


async def test_a_refused_start_within_a_tick_of_a_campaign_end_is_recorded(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """AC-4 through the refresh: the refusal path files ``campaign_ended_no_start``."""
    from custom_components.alpha_ems_manager.const import (
        GAP_REASON_CAMPAIGN_ENDED_NO_START,
    )

    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    await _started(hass, coordinator, live_surface, LATE_START)
    await _stop(
        hass,
        coordinator,
        live_surface,
        local(NORMAL, 10, 43),
        EXECUTION_STOP_QUARTER_EXPIRED,
        STOP_SCOPE_ROW,
    )
    # A campaign end older than the last start does not lift the cooldown.
    coordinator._last_campaign_end_at = local(NORMAL, 10, 43, 30)
    coordinator._last_cooldown_start = local(NORMAL, 10, 43, 45)
    report = await _refresh(hass, coordinator, live_surface, local(NORMAL, 10, 44))
    assert _refusal(report) == REFUSE_COOLDOWN
    records = [
        r for r in coordinator.dispatch_gap_report if r["kind"] == "campaign_end"
    ]
    assert records and records[0]["reason"] == GAP_REASON_CAMPAIGN_ENDED_NO_START


# -- P-2529: option start_cooldown_after_stage_a_hold_exempt ------------------

_HOLD_STOP_AT = datetime(2026, 1, 5, 9, 42, tzinfo=UTC)
_HOLD_NOW = datetime(2026, 1, 5, 9, 43, tzinfo=UTC)


def test_the_predicate_after_stage_a_hold_is_off_by_default() -> None:
    """AC-1: without the keyword a ``stage_a_hold`` stop is never a continuation."""
    assert not _continues(
        now=_HOLD_NOW,
        last_stop_reason=EXECUTION_STOP_STAGE_A_HOLD,
        last_stop_at=_HOLD_STOP_AT,
    )
    assert not _continues(
        now=_HOLD_NOW,
        last_stop_reason=EXECUTION_STOP_STAGE_A_HOLD,
        last_stop_at=_HOLD_STOP_AT,
        allow_after_stage_a_hold=False,
    )


def test_the_predicate_accepts_a_same_window_restart_after_stage_a_hold() -> None:
    """AC-3: same direction, same window, ``stage_a_hold`` after the last start."""
    hold = {
        "last_stop_reason": EXECUTION_STOP_STAGE_A_HOLD,
        "last_stop_at": _HOLD_STOP_AT,
        "allow_after_stage_a_hold": True,
    }
    assert _continues(now=_HOLD_NOW, **hold)
    assert _continues(
        now=_HOLD_NOW,
        action=ACTION_DISCHARGE,
        last_start_action=ACTION_DISCHARGE,
        **hold,
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"action": ACTION_DISCHARGE},
        {"action": None},
        {"last_stop_reason": EXECUTION_STOP_QUARTER_EXPIRED},
        {"last_stop_reason": EXECUTION_STOP_SAFETY},
        {"last_stop_reason": None},
        {"last_stop_at": _T0 - timedelta(seconds=1)},
        {"last_stop_at": None},
        {"last_start_at": None},
        {"last_start_window_end": None},
        {"now": datetime(2026, 1, 5, 9, 46, tzinfo=UTC)},
        {"now": datetime(2026, 1, 5, 9, 20, tzinfo=UTC)},
    ],
    ids=[
        "reversal",
        "no-direction",
        "quarter-expired",
        "safety",
        "no-reason",
        "stop-before-start",
        "no-stop",
        "no-start",
        "no-window",
        "next-window",
        "earlier-window",
    ],
)
def test_the_predicate_after_stage_a_hold_keeps_the_rest_under_the_cooldown(
    overrides: dict,
) -> None:
    """AC-4: the option is narrow, everything else stays refused."""
    arguments = {
        "now": _HOLD_NOW,
        "last_stop_reason": EXECUTION_STOP_STAGE_A_HOLD,
        "last_stop_at": _HOLD_STOP_AT,
        "allow_after_stage_a_hold": True,
    }
    arguments.update(overrides)
    assert not _continues(**arguments)


def _hold_option(coordinator, enabled: bool) -> None:
    coordinator.config = dataclasses.replace(
        coordinator.config, start_cooldown_after_stage_a_hold_exempt=enabled
    )


async def _after_stage_a_hold(hass, coordinator, live_surface, reason=None):
    await _admitted(hass, coordinator, live_surface)
    await _started(hass, coordinator, live_surface, LATE_START)
    await _stop(
        hass,
        coordinator,
        live_surface,
        local(NORMAL, 10, 42),
        reason or EXECUTION_STOP_STAGE_A_HOLD,
        STOP_SCOPE_ROW,
    )


def _cooldown(coordinator, action=ACTION_CHARGE):
    return coordinator._start_cooldown_seconds(
        local(NORMAL, 10, 43), SimpleNamespace(action=action)
    )


async def test_cooldown_seconds_after_stage_a_hold_option_off_keeps_the_count(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """AC-2: option off, the same-quarter restart is still counted, and refused."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    assert coordinator.config.start_cooldown_after_stage_a_hold_exempt is False
    await _after_stage_a_hold(hass, coordinator, live_surface)
    assert (
        _cooldown(coordinator)
        == (local(NORMAL, 10, 43) - coordinator._last_cooldown_start).total_seconds()
    )
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, local(NORMAL, 10, 43))
    assert _refusal(report) == REFUSE_COOLDOWN
    assert not _charge_writes(live_surface, since)


async def test_cooldown_seconds_after_stage_a_hold_option_on_is_exempt(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """AC-3: option on, no cooldown count for the same-direction restart."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    _hold_option(coordinator, True)
    await _after_stage_a_hold(hass, coordinator, live_surface)
    assert _cooldown(coordinator) is None


async def test_cooldown_seconds_after_stage_a_hold_option_on_keeps_a_reversal(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """AC-4: option on, the opposite direction is still counted."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    _hold_option(coordinator, True)
    await _after_stage_a_hold(hass, coordinator, live_surface)
    assert _cooldown(coordinator, ACTION_DISCHARGE) is not None


@pytest.mark.parametrize(
    "reason", [EXECUTION_STOP_QUARTER_EXPIRED, EXECUTION_STOP_SAFETY]
)
async def test_cooldown_seconds_option_on_keeps_other_stop_reasons(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    reason: str,
) -> None:
    """AC-4: option on, only ``stage_a_hold`` is exempt."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    _hold_option(coordinator, True)
    await _after_stage_a_hold(hass, coordinator, live_surface, reason)
    assert _cooldown(coordinator) is not None
