"""Advice from learned behaviour: reserve and derating (pure, diagnostics only)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.insight import advice as adv

NOW = datetime(2026, 3, 1, 12, tzinfo=UTC)


def _regret(loss: float = 0.3, n: int = adv.MIN_DAYS) -> list[dict]:
    return [
        {"split": "computed", "components": {"model_threshold": {"value": loss}}}
        for _ in range(n)
    ]


def _findings(model: int = 4, other: int = 0) -> list[dict]:
    row = lambda reason: {"day": {"regret_eur": 1.0, "reason": reason}}  # noqa: E731
    return [row("dominant_model_threshold")] * model + [
        row("dominant_execution")
    ] * other


def _inputs(floor=20.0, cutoff=10.0, protection=10.0, state=adv.EMERGENCY_OFF):
    return adv.FloorInputs(floor, cutoff, protection, state)


def test_insufficient_days_not_computed_with_reason() -> None:
    entry = adv.reserve_candidate(_regret(n=adv.MIN_DAYS - 1), _findings(), _inputs())
    assert entry["value"] == "not computed (insufficient_evidence)"
    assert entry["reason"] == adv.REASON_INSUFFICIENT
    assert entry["evidence_days"] == adv.MIN_DAYS - 1


def test_lower_floor_advised_one_step() -> None:
    entry = adv.reserve_candidate(_regret(), _findings(), _inputs())
    assert entry["value"]["action"] == adv.ACTION_LOWER
    assert entry["value"]["suggested_floor_percent"] == 19.0
    assert "Advice only" in entry["value"]["note"]


def test_no_advice_for_other_dominant_losses() -> None:
    entry = adv.reserve_candidate(_regret(), _findings(1, 5), _inputs())
    assert entry["value"]["action"] == adv.ACTION_HOLD
    assert entry["value"]["suggested_floor_percent"] == 20.0
    low = adv.reserve_candidate(_regret(loss=0.01), _findings(), _inputs())
    assert low["value"]["action"] == adv.ACTION_HOLD


@pytest.mark.parametrize(
    ("state", "write_floor", "policy_floor", "expected_current"),
    [
        (adv.EMERGENCY_OFF, 20.0, 35.0, 20.0),
        (adv.EMERGENCY_ON_NOT_RAISED, 20.0, 35.0, 20.0),
        (adv.EMERGENCY_ON_RAISED, 40.0, 25.0, 40.0),
    ],
)
def test_current_floor_is_write_floor_not_policy_floor(
    state, write_floor, policy_floor, expected_current
) -> None:
    reserve = SimpleNamespace(
        write_floor_percent=write_floor,
        effective_min_soc_percent=policy_floor,
        configured_min_soc_percent=20.0,
    )
    options = {} if state == adv.EMERGENCY_OFF else {"emergency_reserve_enabled": True}
    inputs = adv.floor_inputs(reserve, options, 10.0, 10.0)
    assert inputs.emergency_state == state
    entry = adv.reserve_candidate(_regret(), _findings(), inputs)
    assert entry["value"]["current_floor_percent"] == expected_current
    assert entry["value"]["current_floor_percent"] != policy_floor
    if state == adv.EMERGENCY_ON_RAISED:  # raised reserve is the lowest allowed
        assert entry["value"]["action"] == adv.ACTION_HOLD
        assert entry["value"]["suggested_floor_percent"] == 40.0


@pytest.mark.parametrize(
    ("floor", "cutoff", "protection"),
    [(10.5, 10.0, 10.0), (12.0, 10.0, 12.0), (10.0, 10.0, 10.0), (15.0, 14.0, 11.0)],
)
def test_never_below_cutoff_or_protection(floor, cutoff, protection) -> None:
    entry = adv.reserve_candidate(
        _regret(), _findings(), _inputs(floor, cutoff, protection)
    )
    value = entry["value"]
    assert value["suggested_floor_percent"] >= max(cutoff, protection)
    assert value["suggested_floor_percent"] <= floor


def test_unreadable_cutoff_gives_no_advice() -> None:
    entry = adv.reserve_candidate(_regret(), _findings(), _inputs(cutoff=None))
    assert entry["value"] == "not computed (cutoff_unreadable)"


def test_derating_quotes_limit_per_band() -> None:
    bands = {
        "charge_0_50": {"limit_kw": 3.2, "status": "ok", "confirmations": 6},
        "discharge_0_50": {"limit_kw": None, "status": "not computed"},
    }
    out = adv.derating_candidates(bands)
    assert out["derating:charge_0_50"]["value"]["limit_kw"] == 3.2
    assert out["derating:discharge_0_50"]["value"].startswith("not computed")


def test_no_profit_or_margin_topics() -> None:
    state = adv.AdviceState()
    adv.update_advice(
        state,
        regret_days=_regret(),
        finding_days=_findings(),
        inputs=_inputs(),
        bands={"charge_0_50": {"limit_kw": 3.0, "status": "ok"}},
        day="2026-03-01",
        now=NOW,
    )
    text = repr(state.diagnostics(NOW)).lower()
    assert "margin" not in text.replace("advice only", "")
    assert all(t == "reserve" or t.startswith("derating:") for t in state.topics)


def _feed(state, day_offset, now, **kw):
    day = (datetime(2026, 3, 1, tzinfo=UTC) + timedelta(days=day_offset)).date()
    return adv.update_advice(
        state,
        regret_days=kw.get("regret", _regret()),
        finding_days=_findings(),
        inputs=_inputs(),
        bands=None,
        day=day.isoformat(),
        now=now,
    )


def test_hysteresis_needs_confirmations_and_is_idempotent_per_day() -> None:
    state = adv.AdviceState()
    for i in range(adv.CONFIRMATIONS - 1):
        _feed(state, i, NOW)
        assert state.entry("reserve", NOW)["reason"] == adv.REASON_NO_CONFIRMED
    assert _feed(state, adv.CONFIRMATIONS - 2, NOW) is False  # same day again
    _feed(state, adv.CONFIRMATIONS - 1, NOW)
    assert state.entry("reserve", NOW)["value"]["action"] == adv.ACTION_LOWER


def test_flapping_candidate_resets_the_streak() -> None:
    state = adv.AdviceState()
    _feed(state, 0, NOW)
    _feed(state, 1, NOW, regret=_regret(loss=0.0))
    _feed(state, 2, NOW)
    assert state.entry("reserve", NOW)["reason"] == adv.REASON_NO_CONFIRMED


def test_advice_expires_and_round_trips() -> None:
    state = adv.AdviceState()
    for i in range(adv.CONFIRMATIONS):
        _feed(state, i, NOW)
    shown = state.entry("reserve", NOW)
    assert shown["expires"] == (NOW + adv.TTL).isoformat()
    restored = adv.AdviceState.from_dict(state.to_dict())
    assert restored.entry("reserve", NOW) == shown
    late = NOW + adv.TTL + timedelta(seconds=1)
    assert restored.entry("reserve", late)["reason"] == adv.REASON_EXPIRED


def test_lost_evidence_clears_shown_advice() -> None:
    state = adv.AdviceState()
    for i in range(adv.CONFIRMATIONS):
        _feed(state, i, NOW)
    _feed(state, 9, NOW, regret=_regret(n=1))
    assert state.entry("reserve", NOW)["value"].startswith("not computed")


@pytest.mark.parametrize("raw", [None, "x", {"topics": "x"}, {"topics": {"a": 1}}])
def test_from_dict_malformed_is_empty(raw) -> None:
    assert adv.AdviceState.from_dict(raw).topics == {}


def test_runner_hook_updates_state_and_saves_only_its_section() -> None:
    from unittest.mock import MagicMock, patch

    from custom_components.alpha_ems_manager import ems_runner

    evidence = MagicMock()
    evidence.section_payloads.side_effect = lambda name: (
        _regret() if name == "regret" else _findings()
    )
    store = MagicMock()
    coordinator = SimpleNamespace(
        advice_state=adv.AdviceState(),
        evidence_store=evidence,
        runtime_store=store,
        achievable_power=None,
        hass=None,
        config=SimpleNamespace(battery_min_soc_percent=10.0),
        data={
            "battery_plan": SimpleNamespace(
                reserve=SimpleNamespace(
                    write_floor_percent=20.0, configured_min_soc_percent=20.0
                )
            )
        },
    )
    trace = SimpleNamespace(slot_start=NOW)
    with (
        patch.object(ems_runner, "entry_options", return_value={}),
        patch.object(ems_runner, "read_discharge_cutoff_percent", return_value=10.0),
    ):
        ems_ = ems_runner.ShadowRunner
        ems_._update_advice(coordinator, trace, UTC, NOW)
    store.set_section.assert_called_once()
    assert store.set_section.call_args.args[0] == "advice_state"
    assert "reserve" in coordinator.advice_state.topics
