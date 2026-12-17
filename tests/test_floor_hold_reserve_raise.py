"""The bounded learned reserve raise in the volatile floor hold (synthetic values).

The hold floor is ``max(plan floor + raise, emergency reserve, read-back
cutoff)``; the raise reads ``write_floor_percent`` (never the policy floor) and
nothing is ever written to the inverter cutoff setting.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from freezegun import freeze_time
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_CUTOFF_SOC
from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.ems.insight import reserve_raise as rr
from custom_components.alpha_ems_manager.ems.insight.advice import (
    CONFIRMATIONS,
    MIN_DAYS,
    TTL,
)
from custom_components.alpha_ems_manager.ems.insight.reserve_raise import (
    CAP_PERCENT,
    ReserveRaiseState,
)
from custom_components.alpha_ems_manager.ems_runtime_store import _validate

from .test_floor_enforcement_own_mode import NOW, _coordinator, _reserve
from .test_floor_enforcement_own_mode import _snapshot as _own_snapshot
from .test_floor_hold_reserve_floor import RESERVE_FLOOR, _decision, _fake_at_readback
from .test_floor_hold_restart_plan_floor import _cutoffs, _recording

T0 = datetime(2026, 6, 1, 6, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _frozen_clock():
    # The coordinator judges the raise's expiry against the real clock
    # (dt_util.utcnow), while the states below expire NOW + 3 days. Without a
    # frozen clock every raise lapsed once the wall clock passed that date.
    with freeze_time(NOW):
        yield


def _state(raise_percent=2, evidence_days=MIN_DAYS, expires=None) -> ReserveRaiseState:
    return ReserveRaiseState(
        raise_percent=raise_percent,
        evidence_days=evidence_days,
        expires=(expires or (NOW + timedelta(days=3))).isoformat(),
    )


def _with_raise(coord, state):
    coord.reserve_raise = state
    return coord


# ---------------------------------------------------------------- pure state


def _feed(state, days, *, warranted=True, evidence_days=MIN_DAYS, start=0):
    for i in range(start, start + days):
        day = (T0 + timedelta(days=i)).date().isoformat()
        state.update(warranted, evidence_days, day, T0 + timedelta(days=i))
    return state


def test_no_raise_before_the_confirmations() -> None:
    state = _feed(ReserveRaiseState(), CONFIRMATIONS - 1)
    assert state.raise_percent == 0
    assert _feed(state, 1, start=CONFIRMATIONS - 1).raise_percent == 1


def test_the_raise_is_capped_and_steps_once_per_day() -> None:
    state = _feed(ReserveRaiseState(), CONFIRMATIONS + 20)
    assert state.raise_percent == CAP_PERCENT
    again = ReserveRaiseState()
    _feed(again, CONFIRMATIONS)
    day = again.last_day
    assert not again.update(True, MIN_DAYS, day, T0 + timedelta(days=9))
    assert again.raise_percent == 1  # same day: no second step


def test_one_missing_day_resets_the_streak_but_keeps_the_raise() -> None:
    state = _feed(ReserveRaiseState(), CONFIRMATIONS)
    assert state.raise_percent == 1
    _feed(state, 1, warranted=False, start=CONFIRMATIONS)
    assert (state.streak, state.raise_percent) == (0, 1)


def test_below_the_minimum_evidence_nothing_is_raised_or_applied() -> None:
    state = _feed(ReserveRaiseState(), 10, evidence_days=MIN_DAYS - 1)
    assert state.raise_percent == 0
    held = _state(2, evidence_days=MIN_DAYS - 1)
    assert held.active_percent(NOW) == 0


def test_the_raise_expires_without_fresh_evidence() -> None:
    state = _feed(ReserveRaiseState(), CONFIRMATIONS)
    last = T0 + timedelta(days=CONFIRMATIONS - 1)
    assert state.active_percent(last + TTL - timedelta(seconds=1)) == 1
    assert state.active_percent(last + TTL) == 0
    day = (last + TTL).date().isoformat()
    state.update(False, MIN_DAYS, day, last + TTL)
    assert state.raise_percent == 0 and state.expires is None


def test_evidence_needs_days_findings_and_a_forecast_dominant_share() -> None:
    def regret(n, loss=0.0):
        return [
            {
                "split": "computed",
                "components": {"model_threshold": {"value": loss}},
            }
            for _ in range(n)
        ]

    def findings(n, reason="dominant_forecast"):
        return [{"day": {"regret_eur": 1.0, "reason": reason}} for _ in range(n)]

    assert rr.evidence(regret(MIN_DAYS), findings(3)) == (True, MIN_DAYS)
    assert rr.evidence(regret(MIN_DAYS - 1), findings(3)) == (False, MIN_DAYS - 1)
    assert rr.evidence(regret(MIN_DAYS), findings(2))[0] is False
    assert (
        rr.evidence(regret(MIN_DAYS), findings(3, "dominant_model_threshold"))[0]
        is False
    )
    assert rr.evidence(regret(MIN_DAYS, loss=5.0), findings(3))[0] is False


def test_round_trip_and_malformed_state() -> None:
    state = _state(2)
    assert ReserveRaiseState.from_dict(state.to_dict()) == state
    for bad in (
        None,
        "x",
        {"raise_percent": "9", "evidence_days": True},
        {"raise_percent": 99},
    ):
        loaded = ReserveRaiseState.from_dict(bad)
        assert 0 <= loaded.raise_percent <= CAP_PERCENT
    assert ReserveRaiseState.from_dict({"raise_percent": "9"}).raise_percent == 0


def test_the_runtime_validation_keeps_only_a_dict_section() -> None:
    assert _validate({"reserve_raise": {"v": 1}, "cursor": {}})["reserve_raise"] == {
        "v": 1
    }
    assert "reserve_raise" not in _validate({"reserve_raise": "bad", "cursor": {}})
    assert "reserve_raise" not in _validate({"cursor": {}})


# --------------------------------------------------------- the hold floor

_EMERGENCY = [
    pytest.param(None, 41, id="emergency-off"),
    pytest.param(_decision(0.15), 41, id="on-not-raised"),
    pytest.param(_decision(0.50), 51, id="on-raised"),
]


@pytest.mark.parametrize(("decision", "expected"), _EMERGENCY)
def test_the_raise_applies_on_the_write_floor_not_the_policy_floor(
    hass: HomeAssistant, decision, expected
) -> None:
    _fake_at_readback(hass)
    # Policy floor 70 differs from the written floor 38 (+1 rounding = 39).
    reserve = BatteryReserve(
        configured_min_soc_percent=5,
        effective_min_soc_percent=70,
        source=const.RESERVE_CONFIGURED,
        discharge_floor_percent=38.0,
    )
    coord = _with_raise(_coordinator(hass, reserve), _state(2))
    coord.emergency_reserve = decision
    assert coord._floor_hold_percent() == expected
    assert coord._held_floor_percent() == expected


def test_the_hold_is_never_below_the_readback_and_the_raise_is_added_once(
    hass: HomeAssistant,
) -> None:
    _fake_at_readback(hass)
    coord = _with_raise(_coordinator(hass, _reserve(5, 20.0)), _state(3))
    coord.emergency_reserve = _decision(0.15)
    assert coord._floor_hold_percent() == 21 + 3
    coord.reserve_raise = _state(0)
    assert coord._floor_hold_percent() == max(21, RESERVE_FLOOR)


def test_no_plan_floor_no_reserve_and_no_raise_starts_no_hold(
    hass: HomeAssistant,
) -> None:
    _fake_at_readback(hass)
    coord = _with_raise(_coordinator(hass, _reserve(0, None)), _state(0))
    coord.emergency_reserve = None
    assert coord._plan_floor_percent() is None
    assert coord._floor_hold_percent() is None
    coord.reserve_raise = _state(3)  # a raise alone never starts a hold
    assert coord._plan_floor_percent() is None
    assert coord._floor_hold_percent() is None


def test_an_expired_or_thin_raise_is_not_applied(hass: HomeAssistant) -> None:
    _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(5, 20.0))
    coord.reserve_raise = _state(2, expires=NOW - timedelta(days=30))
    assert coord._floor_hold_percent() == 21
    coord.reserve_raise = _state(2, evidence_days=MIN_DAYS - 1)
    assert coord._floor_hold_percent() == 21


async def test_enforcement_renewal_and_verification_use_the_same_floor(
    hass: HomeAssistant,
) -> None:
    fake = _fake_at_readback(hass)
    coord = _with_raise(_coordinator(hass, _reserve(5, 40.0)), _state(2))
    combined = coord._floor_hold_percent()
    assert combined == 43
    written = _recording(coord)
    later = NOW + timedelta(minutes=1)
    await coord._async_enforce_floor_hold(later, _own_snapshot(hass))
    assert _cutoffs(written) and set(_cutoffs(written)) == {float(combined)}
    assert coord._floor_hold is not None and coord._floor_hold[0] == combined
    # Verification (read-back equals the combined floor) passed inside the send.
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == combined
    # Renewal: the same combined floor, no lower write.
    renewed = _recording(coord)
    await coord._async_renew_floor_hold(
        later + timedelta(minutes=10), _own_snapshot(hass)
    )
    assert all(c == float(combined) for c in _cutoffs(renewed))
    assert coord._held_floor_percent() == combined
    # Nothing but the volatile dispatch cutoff was written.
    assert fake.inverter_cutoff == 10.0


async def test_a_restart_in_the_middle_of_a_hold_keeps_the_combined_floor(
    hass: HomeAssistant,
) -> None:
    _fake_at_readback(hass)
    first = _with_raise(_coordinator(hass, _reserve(5, 40.0)), _state(2))
    before = first._floor_hold_percent()
    # The restart: the state comes back from the runtime document.
    restored = ReserveRaiseState.from_dict(
        _validate({"reserve_raise": first.reserve_raise.to_dict(), "cursor": {}})[
            "reserve_raise"
        ]
    )
    second = _with_raise(_coordinator(hass, _reserve(5, 40.0)), restored)
    second._floor_hold = (before, NOW)
    assert second._floor_hold_percent() == before == 43
    assert second._held_floor_percent() == before


def test_the_diagnostics_show_the_raise_and_its_source() -> None:
    block = _state(2).diagnostics(NOW)
    assert block["applied_percent"] == 2
    assert block["source"] == "reserve_raise"
    assert block["cap_percent"] == CAP_PERCENT


def test_the_runner_advances_the_raise_once_per_day_and_saves_it() -> None:
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner as EmsRunner

    regret = [
        {"split": "computed", "components": {"model_threshold": {"value": 0.0}}}
    ] * MIN_DAYS
    findings = [{"day": {"regret_eur": 1.0, "reason": "dominant_forecast"}}] * 3
    saved: dict = {}
    coord = SimpleNamespace(
        reserve_raise=ReserveRaiseState(),
        evidence_store=SimpleNamespace(
            section_payloads=lambda name: regret if name == "regret" else findings
        ),
        runtime_store=SimpleNamespace(
            set_section=lambda key, doc: saved.__setitem__(key, doc)
        ),
    )
    for i in range(CONFIRMATIONS):
        trace = SimpleNamespace(slot_start=T0 + timedelta(days=i))
        EmsRunner._update_reserve_raise(
            coord, trace, ZoneInfo("UTC"), T0 + timedelta(days=i)
        )
        EmsRunner._update_reserve_raise(  # a second call the same day: no step
            coord, trace, ZoneInfo("UTC"), T0 + timedelta(days=i)
        )
    assert coord.reserve_raise.raise_percent == 1
    assert saved["reserve_raise"]["raise_percent"] == 1


@pytest.fixture(autouse=True)
def _soc_unknown(monkeypatch):
    """These tests pin the hold's floor and writes, not the release margins.

    An unreadable SoC keeps the protection (the hold is never dropped blind);
    the release and re-arm margins are pinned in test_floor_hold_release_above_floor.
    """
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    monkeypatch.setattr(AlphaEmsCoordinator, "_read_soc_percent", lambda self: None)
