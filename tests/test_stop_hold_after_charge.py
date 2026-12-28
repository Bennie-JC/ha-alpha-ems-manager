"""Option ``execution_hold_after_charge_stop`` and shadow ``execution.stop_hold_gap`` (#4693).

Synthetic values only. The stop runs through the real ``_async_stop_dispatch`` and
``_async_pending_stop_cleanup``; only the send site is a recorder. The gap sampler
tests drive ``_note_post_stop_peak`` on a fixed, injected clock.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_POWER,
    SENSOR_DISPATCH_START,
    plan_dispatch_cleanup,
    plan_dispatch_stop,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    MAX_STOP_HOLD_GAPS_REMEMBERED,
    OWNERSHIP_OWNED,
    STOP_SCOPE_ABORT,
    STOP_SCOPE_CAMPAIGN,
    STOP_SCOPE_ROW,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface, owned_live_charge

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

# Mid-quarter, so the gap has a quarter end 14 min later (the 28-12 pattern).
NOW = datetime(2026, 12, 28, 5, 46, 20, tzinfo=UTC)
QUARTER_START = datetime(2026, 12, 28, 5, 45, tzinfo=UTC)
CUTOFF = 40
STOP = plan_dispatch_stop()
FULL_CLEANUP = plan_dispatch_cleanup(CUTOFF)
FORBIDDEN_REGISTERS = ("0x0850", "0x0712", "0x084f", "backup_reserve")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


async def _rig(
    hass,
    config_data,
    frank,
    live_surface,
    *,
    option=True,
    two_phase=False,
    shadow=True,
    soc="79.2",
    cutoff_readback=10,
    floor=20,
    hold_follows=True,
):
    """Return an owning coordinator whose send site records the step lists."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator.config = replace(
        coordinator.config,
        execution_hold_after_charge_stop=option,
        execution_stop_wait_dispatch_inactive=two_phase,
        execution_post_stop_peak_shadow=shadow,
    )
    coordinator._ownership_now = lambda *_: OWNERSHIP_OWNED
    coordinator._resting_cutoff = lambda *_: CUTOFF
    coordinator._applied_setpoint_kw = -2.0
    coordinator._stop_hold_follows = lambda now: hold_follows
    coordinator._deadman_confirmed_short = lambda *_: True
    coordinator._discharge_cutoff_readback = lambda: cutoff_readback
    coordinator._floor_hold_percent = lambda: floor
    coordinator._known_inverter_cutoff = lambda: (cutoff_readback, "test")
    coordinator._outage_active = False
    coordinator._outage_confirmed = False
    hass.states.async_set("sensor.alphaess_battery_soc", soc)
    sent: list[tuple] = []

    async def record(steps, *, now, verify, intent=None):
        sent.append((tuple(steps), verify))
        return True

    coordinator._async_send_locked = record
    return coordinator, sent


def _steps(sent):
    return [steps for steps, _ in sent]


def _arm_values(steps):
    return {s.entity_id: s.value for s in steps if hasattr(s, "value")}


async def _stop(coordinator, hass, now=NOW, scope=STOP_SCOPE_ROW):
    return await coordinator._async_stop_dispatch(
        now,
        read_snapshot(hass),
        EXECUTION_STOP_TIMER_NOT_REFRESHED,
        scope=scope,
    )


async def test_option_off_sends_stop_and_cleanup_only(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """AC-2: with the option off the step lists are today's, no hold, gap shadow on."""
    c, sent = await _rig(hass, config_data, frank, live_surface, option=False)
    assert await _stop(c, hass)
    assert _steps(sent) == [STOP, FULL_CLEANUP]
    [gap] = c._stop_hold_gaps if c._stop_hold_gap_pending is None else [None]
    assert gap is None or gap["option_on"] is False
    assert c._stop_hold_gap_pending is not None  # still open: no hold written
    assert c._stop_hold_gap_pending["quarter_start"] == QUARTER_START.isoformat()


async def test_option_on_arms_hold_after_cleanup(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """AC-3: stop, full cleanup, then one mode 2 / power 0 hold, verified."""
    c, sent = await _rig(hass, config_data, frank, live_surface)
    assert await _stop(c, hass)
    assert _steps(sent)[:2] == [STOP, FULL_CLEANUP]
    claim, arm = sent[2], sent[3]
    assert len(sent) == 4
    assert claim[1] == coord_mod.EXECUTION_VERIFY_MARKER_ON
    assert arm[1] == coord_mod.EXECUTION_VERIFY_DISPATCH_FIELDS
    values = _arm_values(arm[0])
    assert values[DISPATCH_POWER] == 0.0
    assert values[DISPATCH_CUTOFF_SOC] >= max(79.2, 20, 10)
    ids = [s.entity_id for s in arm[0]]
    assert ids[-1] == DISPATCH_ENABLE
    written = [s.entity_id.lower() for steps in _steps(sent) for s in steps]
    assert not any(any(f in w for f in FORBIDDEN_REGISTERS) for w in written)
    assert BOOLEAN_EXECUTION_OWNER in [s.entity_id for s in claim[0]]
    [gap] = c._stop_hold_gaps
    assert gap["hold_written"] is True and gap["option_on"] is True
    assert c._stop_hold_gap_pending is None


async def test_guard_no_cutoff_below_soc_between_stop_and_hold(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """AC-4: nothing after the stop writes a power or cutoff below the SoC.

    The rig's inverter cutoff (read back) is the bound, not a hardcoded value:
    two read-backs give two different bounds.
    """
    for readback in (10, 85):
        c, sent = await _rig(
            hass, config_data, frank, live_surface, cutoff_readback=readback, floor=0
        )
        assert await _stop(c, hass)
        after_stop = [s for steps in _steps(sent)[2:] for s in steps]
        cutoffs = [s.value for s in after_stop if s.entity_id == DISPATCH_CUTOFF_SOC]
        assert cutoffs, "the hold arm writes a cutoff"
        # The cleanup (index 1) restores the resting cutoff, the arm follows.
        assert all(v >= max(79.2, readback) for v in cutoffs)
        powers = [s.value for s in after_stop if s.entity_id == DISPATCH_POWER]
        assert powers == [0.0]


@pytest.mark.parametrize(
    "case",
    [
        "not_hold",
        "campaign",
        "abort",
        "outage_active",
        "outage_confirmed",
        "deadman_not_short",
        "soc_unreadable",
        "cutoff_unreadable",
        "record_present",
        "not_charge",
    ],
)
async def test_no_hold_is_armed_when_a_refusal_applies(
    hass, config_data, source_entities, frank, live_surface, case
) -> None:
    """AC-5: every refusal leaves the stop as it is today (stop + cleanup)."""
    c, sent = await _rig(
        hass,
        config_data,
        frank,
        live_surface,
        hold_follows=case != "not_hold",
        soc="unavailable" if case == "soc_unreadable" else "79.2",
        cutoff_readback=None if case == "cutoff_unreadable" else 10,
    )
    scope = {"campaign": STOP_SCOPE_CAMPAIGN, "abort": STOP_SCOPE_ABORT}.get(
        case, STOP_SCOPE_ROW
    )
    if case == "outage_active":
        c._outage_active = True
    if case == "outage_confirmed":
        c._outage_confirmed = True
    if case == "deadman_not_short":
        c._deadman_confirmed_short = lambda *_: False
    if case == "not_charge":
        c._applied_setpoint_kw = 2.0
    if case == "record_present":
        c.store.execution_record = {"x": 1}
    assert await _stop(c, hass, scope=scope)
    assert _steps(sent) == [STOP, FULL_CLEANUP]


async def test_ownership_lost_arms_no_hold(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """AC-5: a foreign dispatch is never stopped nor held."""
    c, sent = await _rig(hass, config_data, frank, live_surface)
    c._ownership_now = lambda *_: coord_mod.OWNERSHIP_FOREIGN
    assert await _stop(c, hass)
    assert not any(
        DISPATCH_ENABLE == s.entity_id
        for steps in _steps(sent)
        for s in steps
        if getattr(s, "value", None) is None and s.service.endswith("turn_on")
    )


async def test_two_phase_arms_after_full_cleanup_not_after_timeout(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """AC-3/AC-5: with the two-phase option the hold follows the full cleanup only."""
    hass.states.async_set(SENSOR_DISPATCH_START, "40500")
    c, sent = await _rig(hass, config_data, frank, live_surface, two_phase=True)
    assert await _stop(c, hass, now=datetime(2020, 1, 1, 3, 0, tzinfo=UTC))
    assert _steps(sent) == [STOP]
    assert c._pending_cleanup["hold_follows"] is True

    # Register zero: full cleanup, then the hold.
    hass.states.async_set(SENSOR_DISPATCH_START, "0")
    await c._async_pending_stop_cleanup(
        datetime(2020, 1, 1, 3, 0, 5, tzinfo=UTC), read_snapshot(hass)
    )
    assert _steps(sent)[1] == FULL_CLEANUP and len(sent) == 4
    assert _arm_values(sent[3][0])[DISPATCH_POWER] == 0.0

    # Timeout path: reduced cleanup, no hold.
    hass.states.async_set(SENSOR_DISPATCH_START, "40500")
    c2, sent2 = await _rig(hass, config_data, frank, live_surface, two_phase=True)
    t0 = datetime(2020, 1, 1, 3, 0, tzinfo=UTC)
    assert await _stop(c2, hass, now=t0)
    await c2._async_pending_stop_cleanup(t0 + timedelta(hours=1), read_snapshot(hass))
    assert len(sent2) == 2
    assert [s.entity_id for s in sent2[1][0]] == [
        DISPATCH_DURATION,
        coord_mod.DISPATCH_PV_SWITCH,
        BOOLEAN_EXECUTION_OWNER,
    ]


async def test_real_next_quarter_decision_is_read(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """The next quarter's frozen decision decides (not a patched helper)."""
    c, sent = await _rig(hass, config_data, frank, live_surface)
    del c._stop_hold_follows  # back to the real method
    c._decision_hold_stops = lambda now: False
    hold = SimpleNamespace(action="hold")
    nxt = QUARTER_START + timedelta(minutes=15)
    monkey = coord_mod
    c.__dict__["ems_live"] = SimpleNamespace(
        source=monkey.SOURCE_LP, quarter_decisions=(hold,)
    )
    seen = []
    real = coord_mod.decision_at

    def fake_decision_at(decisions, at):
        seen.append(at)
        return hold

    coord_mod.decision_at = fake_decision_at
    try:
        assert c._stop_hold_follows(NOW) is True
    finally:
        coord_mod.decision_at = real
    assert seen == [nxt]


# -- shadow sampler ---------------------------------------------------------------


def make_shadow(option_on=False, price=0.25, load_kw=0.4):
    c = object.__new__(AlphaEmsCoordinator)
    c.config = SimpleNamespace(
        execution_post_stop_peak_shadow=True,
        execution_hold_after_charge_stop=option_on,
        grid_power_sign="positive_import",
    )
    c.hass = MagicMock()
    c._live_hold_conflicts = []
    c._post_stop_pending = None
    c._post_stop_peaks = []
    c._post_stop_unsub = None
    c._stop_hold_gap_pending = None
    c._stop_hold_gaps = []
    c.series = {"battery": 0.0, "grid": 0.0}
    c._canonical_battery_power_w = lambda: -c.series["battery"]
    c._read_power = lambda entity: c.series["grid"]
    c.resolved_entity = lambda name: name
    c.current_prices = lambda now: (price, None)
    c.price_rows_unconfirmed = lambda: price is None
    c.load_kw = load_kw
    return c


@pytest.fixture
def unsub(monkeypatch):
    unsub = MagicMock()
    track = MagicMock(return_value=unsub)
    monkeypatch.setattr(coord_mod, "async_track_time_interval", track)
    return SimpleNamespace(unsub=unsub, track=track)


def open_both(c, at=NOW, load_kw=0.4):
    c._open_post_stop_peak(at, "r", "row", -2.0, load_kw)
    c._open_stop_hold_gap(at, "r", True, load_kw)


def tick(c, second, battery, grid):
    c.series["battery"] = battery
    c.series["grid"] = grid
    c._note_post_stop_peak(NOW + timedelta(seconds=second))


def test_long_gap_integrals_cover_the_whole_gap(unsub) -> None:
    """AC-7: 120 s of constant power: gap integrals cover 120 s, peak only 30 s."""
    c = make_shadow()
    open_both(c)
    assert unsub.track.call_count == 1  # one timer for both records
    for s in range(0, 121):
        tick(c, s, 1000.0, 200.0)
        if s == 31:
            assert c._post_stop_pending is None  # 30 s record closed
            assert c._stop_hold_gap_pending is not None
            unsub.unsub.assert_not_called()  # timer alive for the gap
    [peak] = c.post_stop_peak
    assert peak["window_s"] == 30
    assert peak["export_wh"] == 0.0
    assert peak["discharge_wh_over_load"] == pytest.approx(
        (1000 - 400) * 30 / 3600, rel=0.05
    )
    c._close_stop_hold_gap(NOW + timedelta(seconds=120), hold_written=True)
    [gap] = c.stop_hold_gap
    assert gap["gap_s"] == 120.0 and gap["hold_written"] is True
    assert gap["discharge_wh_over_load"] == pytest.approx(
        (1000 - 400) * 120 / 3600, rel=0.02
    )
    assert gap["grid_import_wh"] == pytest.approx(200 * 120 / 3600, rel=0.02)
    assert gap["export_wh"] == 0.0
    assert set(gap) == {
        "stop_at",
        "quarter_start",
        "reason",
        "option_on",
        "gap_s",
        "hold_written",
        "discharge_wh_over_load",
        "export_wh",
        "grid_import_wh",
        "price_eur_per_kwh",
        "cost_eur",
    }
    assert gap["price_eur_per_kwh"] == 0.25
    assert gap["cost_eur"] == pytest.approx(
        gap["discharge_wh_over_load"] / 1000 * 0.25, abs=1e-3
    )
    # Closed: the next tick cancels the timer (both records are closed).
    tick(c, 121, 0.0, 0.0)
    unsub.unsub.assert_called_once()
    assert c._post_stop_unsub is None


def test_quarter_end_closes_without_a_hold_write(unsub) -> None:
    """AC-7: no hold write: the gap is capped at the quarter end, timer cancelled."""
    c = make_shadow()
    open_both(c)
    end_s = (QUARTER_START + timedelta(minutes=15) - NOW).total_seconds()
    for s in range(0, int(end_s) + 5):
        tick(c, s, 450.0, 0.0)
    [gap] = c.stop_hold_gap
    assert gap["hold_written"] is False
    assert gap["gap_s"] == end_s
    assert gap["discharge_wh_over_load"] == pytest.approx(
        (450 - 400) * end_s / 3600, rel=0.05
    )
    unsub.unsub.assert_called_once()
    assert c._stop_hold_gap_pending is None


def test_no_eur_without_confirmed_tariffs(unsub) -> None:
    """AC-6: EUR fields are None without confirmed tariffs."""
    c = make_shadow(price=None)
    open_both(c)
    tick(c, 1, 800.0, 0.0)
    c._close_stop_hold_gap(NOW + timedelta(seconds=60), hold_written=True)
    [gap] = c.stop_hold_gap
    assert gap["price_eur_per_kwh"] is None and gap["cost_eur"] is None


def test_gap_records_are_bounded(unsub) -> None:
    """AC-6: 21 gaps keep the newest 20."""
    c = make_shadow()
    for i in range(MAX_STOP_HOLD_GAPS_REMEMBERED + 1):
        at = NOW + timedelta(seconds=i)
        c._open_stop_hold_gap(at, f"r{i}", True)
        c._close_stop_hold_gap(at, hold_written=False)
    gaps = c.stop_hold_gap
    assert len(gaps) == MAX_STOP_HOLD_GAPS_REMEMBERED == 20
    assert gaps[0]["reason"] == "r1" and gaps[-1]["reason"] == "r20"


def test_gap_not_recorded_without_shadow_option_or_hold(unsub) -> None:
    """AC-6: gated by the post-stop shadow option and by a hold following."""
    c = make_shadow()
    c.config.execution_post_stop_peak_shadow = False
    c._open_stop_hold_gap(NOW, "r", True)
    assert c._stop_hold_gap_pending is None and c._post_stop_unsub is None
    c.config.execution_post_stop_peak_shadow = True
    c._open_stop_hold_gap(NOW, "r", False)
    assert c._stop_hold_gap_pending is None


def test_new_stop_force_closes_the_open_gap_and_unload_cancels(unsub) -> None:
    """A new gap closes the old one; the 30 s force close never closes the gap."""
    c = make_shadow()
    open_both(c)
    open_both(c, at=NOW + timedelta(seconds=10))
    assert len(c.stop_hold_gap) == 1 and c._stop_hold_gap_pending is not None
    assert c.stop_hold_gap[0]["hold_written"] is False
    c._cancel_post_stop_peak_timer()
    assert c._post_stop_unsub is None


def test_d0498_replay_gap_recorded(unsub) -> None:
    """D-0498: ~450 W into the house for ~830 s until the hold write."""
    c = make_shadow(option_on=False)
    open_both(c, load_kw=0.0)
    for s in range(0, 831):
        tick(c, s, 450.0, 0.0)
    c._close_stop_hold_gap(NOW + timedelta(seconds=830), hold_written=True)
    [gap] = c.stop_hold_gap
    assert gap["gap_s"] == 830.0 and gap["option_on"] is False
    assert gap["discharge_wh_over_load"] == pytest.approx(450 * 830 / 3600, rel=0.02)
