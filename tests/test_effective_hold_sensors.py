"""Each ``decision_view`` call site shows the same ``effective_hold``."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import HOLD_NOT_EXECUTABLE
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision

T0 = datetime(2027, 1, 5, 2, 0, tzinfo=UTC)


def _coordinator(readback, soc, hold_reason=HOLD_NOT_EXECUTABLE):
    decision = QuarterDecision(
        T0, "hold", 0.0, "plan_hold", None, 0.0, None, hold_reason=hold_reason
    )
    return SimpleNamespace(
        current_quarter_decision=lambda: decision,
        backup_reserve=SimpleNamespace(fresh_readback_pct=lambda: readback),
        read_soc_percent=lambda: soc,
        decision_explanation=None,
    )


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    monkeypatch.setattr(sensor_module, "_plan_meta", lambda _c: {})
    monkeypatch.setattr(sensor_module, "_display_only_meta", lambda _c: {})
    monkeypatch.setattr(sensor_module, "_self_consume_power_kw", lambda _c: None)


def _planned(coord):
    return sensor_module._planned_power_attributes(coord)["decision"]


def _explanation(coord, monkeypatch):
    monkeypatch.setattr(
        sensor_module,
        "_decision_explanation",
        lambda _c: SimpleNamespace(
            action="hold",
            benefit_eur=None,
            alternative=None,
            tariffs_confirmed=True,
            reasons=(),
            chosen_cost_eur=None,
            alternative_cost_eur=None,
            display_alternative=None,
            display_alternative_cost_eur=None,
            best_alternative=None,
            best_alternative_benefit_eur=None,
            best_alternative_cost_eur=None,
            best_alternative_reason=None,
            display_benefit_eur=None,
            display_chosen_cost_eur=None,
            display_reasons=None,
            text_full_en="",
            text_full_nl="",
            text_en="",
            text_nl="",
            recovery_mode="auto",
            reserve_level=None,
            level_source=None,
            held_at_reserve=False,
        ),
    )
    monkeypatch.setattr(sensor_module, "purchase_value_view", lambda _c: {})
    monkeypatch.setattr(sensor_module, "_lp_row_attributes", lambda _c: {})
    monkeypatch.setattr(
        sensor_module, "_gate_attributes", lambda *_a: {}, raising=False
    )
    return sensor_module._ng_decision_explanation_attributes(coord)["decision"]


@pytest.mark.parametrize(
    ("readback", "soc", "expected"),
    [(50.0, 50.0, "hold_by_reserve"), (40.0, 50.0, None), (None, 50.0, None)],
)
def test_planned_power_site(readback, soc, expected):
    assert _planned(_coordinator(readback, soc))["effective_hold"] == expected


@pytest.mark.parametrize(
    ("readback", "soc", "expected"),
    [(50.0, 50.0, "hold_by_reserve"), (40.0, 50.0, None), (None, 50.0, None)],
)
def test_decision_explanation_site(monkeypatch, readback, soc, expected):
    view = _explanation(_coordinator(readback, soc), monkeypatch)
    assert view["effective_hold"] == expected


def test_both_sensor_sites_agree(monkeypatch):
    coord = _coordinator(55.0, 50.0)
    assert (
        _planned(coord)["effective_hold"]
        == _explanation(coord, monkeypatch)["effective_hold"]
        == "hold_by_reserve"
    )


# (policy floor %, write floor %, read-back %, SoC %) per emergency-reserve state.
RESERVE_STATES = {
    "off": (20.0, 20.0, 35.0, 30.0),
    "on_not_raised": (20.0, 25.0, 45.0, 30.0),
    "on_raised": (20.0, 60.0, 40.0, 50.0),
}


@pytest.mark.parametrize("state", RESERVE_STATES)
def test_label_reads_only_the_readback_never_a_floor(state):
    policy, write, readback, soc = RESERVE_STATES[state]
    assert len({policy, write, readback}) == 3 or state == "off"
    coord = _coordinator(readback, soc)
    coord.effective_min_soc_percent = policy
    coord.reserve = SimpleNamespace(
        write_floor_percent=write, effective_min_soc_percent=policy
    )
    # Held: the read-back is at or above the SoC, whatever the floors say.
    assert _planned(coord)["effective_hold"] == (
        "hold_by_reserve" if readback >= soc else None
    )
    # The floors alone (read-back missing) never produce the label ...
    coord.backup_reserve = SimpleNamespace(fresh_readback_pct=lambda: None)
    assert _planned(coord)["effective_hold"] is None
    # ... and a read-back below the SoC stays None even above both floors.
    coord.backup_reserve = SimpleNamespace(fresh_readback_pct=lambda: soc - 1.0)
    assert _planned(coord)["effective_hold"] is None


def _held_coordinator(readback, soc, at_floor):
    coord = _coordinator(readback, soc)
    coord.battery_held_at_floor = lambda: at_floor
    return coord


@pytest.mark.parametrize(
    ("readback", "soc", "at_floor", "expected"),
    [
        (46.0, 46.4, False, True),  # AC-1: hold above a lower floor
        (45.0, 46.4, True, False),  # AC-2: read-back below floor(SoC)
        (None, 46.4, True, True),  # AC-3: unknown falls back to the floor
        (None, 46.4, False, False),
    ],
)
def test_held_at_reserve_is_one_decision_for_both_sensors(
    monkeypatch, readback, soc, at_floor, expected
):
    coord = _held_coordinator(readback, soc, at_floor)
    row = SimpleNamespace(action="discharge")
    monkeypatch.setattr(sensor_module, "_lp_not_steering", lambda _c: False)
    monkeypatch.setattr(sensor_module, "_lp_current_row", lambda *_a: row)
    monkeypatch.setattr(sensor_module, "_modelled_display_action", lambda _c: None)
    monkeypatch.setattr(sensor_module, "advice_action", lambda _a: "discharge")
    assert sensor_module._ng_next_action_held(coord) is expected
    assert (
        sensor_module._reason_held_at_reserve(coord, "discharge_high_price") is expected
    )
