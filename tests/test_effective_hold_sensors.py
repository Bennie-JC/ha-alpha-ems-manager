"""Each ``decision_view`` call site shows the same ``effective_hold``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.const import HOLD_NOT_EXECUTABLE
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision

T0 = datetime(2027, 1, 5, 2, 0, tzinfo=UTC)


def _coordinator(readback, soc, hold_reason=HOLD_NOT_EXECUTABLE, charge_kw=None):
    decision = QuarterDecision(
        T0, "hold", 0.0, "plan_hold", None, 0.0, None, hold_reason=hold_reason
    )
    return SimpleNamespace(
        current_quarter_decision=lambda: decision,
        backup_reserve=SimpleNamespace(fresh_readback_pct=lambda: readback),
        read_soc_percent=lambda: soc,
        read_battery_charge_kw=lambda: charge_kw,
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
    _stub_explanation(monkeypatch)
    return sensor_module._ng_decision_explanation_attributes(coord)["decision"]


def _stub_explanation(monkeypatch):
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


@pytest.mark.parametrize(
    ("readback", "charge_kw", "expected"),
    [
        (50.0, 2.27, "charge_tail_running"),
        (None, 2.27, "charge_tail_running"),
        (50.0, 0.0, "hold_by_reserve"),
        (50.0, None, "hold_by_reserve"),
    ],
)
def test_charge_tail_at_both_sensor_sites(monkeypatch, readback, charge_kw, expected):
    coord = _coordinator(readback, 50.0, charge_kw=charge_kw)
    assert _planned(coord)["effective_hold"] == expected
    assert _explanation(coord, monkeypatch)["effective_hold"] == expected


def test_charge_tail_not_for_other_hold_reason(monkeypatch):
    coord = _coordinator(50.0, 50.0, hold_reason=None, charge_kw=2.27)
    assert _planned(coord)["effective_hold"] is None
    assert _explanation(coord, monkeypatch)["effective_hold"] is None


@pytest.mark.parametrize(
    ("raw_w", "positive_is_charge", "expected"),
    [
        (2270.0, True, 2.27),
        (-2270.0, False, 2.27),
        (-2270.0, True, 0.0),
        (2270.0, False, 0.0),
        (0.0, True, 0.0),
        (None, True, None),
    ],
)
def test_read_battery_charge_kw_converts_watts(raw_w, positive_is_charge, expected):
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
    from custom_components.alpha_ems_manager.normalization import (
        SIGN_BATTERY_NEGATIVE_IS_CHARGE,
        SIGN_BATTERY_POSITIVE_IS_CHARGE,
    )

    sign = (
        SIGN_BATTERY_POSITIVE_IS_CHARGE
        if positive_is_charge
        else SIGN_BATTERY_NEGATIVE_IS_CHARGE
    )
    coord = SimpleNamespace(
        config=SimpleNamespace(
            battery_power_entity="sensor.bat", battery_power_sign=sign
        ),
        _read_power=lambda _e: raw_w,
    )
    result = AlphaEmsCoordinator.read_battery_charge_kw(coord)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected)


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


def _display(coord):
    decision = coord.current_quarter_decision()
    return sensor_module._decision_display(coord, decision)


def _frozen_hold_not_executable(readback, soc):
    coord = _coordinator(readback, soc)
    decision = QuarterDecision(
        T0,
        "self_consume",
        0.0,
        HOLD_NOT_EXECUTABLE,
        None,
        0.0,
        None,
        hold_reason=HOLD_NOT_EXECUTABLE,
    )
    coord.current_quarter_decision = lambda: decision
    return coord


def test_display_action_shown_for_a_held_reserve(monkeypatch):
    monkeypatch.setattr(
        sensor_module, "_plan_limits_and_executed_floor", lambda _c: (None, 41.0)
    )
    view = _display(_frozen_hold_not_executable(45.0, 45.2))
    assert view["display_action"] == "hold"
    assert view["display_reason"] == "hold_by_reserve"
    assert view["action"] == "self_consume"
    assert view["reason"] == HOLD_NOT_EXECUTABLE
    assert view["effective_hold"] == "hold_by_reserve"


@pytest.mark.parametrize(("readback", "soc"), [(44.0, 45.2), (40.0, 50.0)])
def test_no_display_attributes_without_a_holding_readback(monkeypatch, readback, soc):
    monkeypatch.setattr(
        sensor_module, "_plan_limits_and_executed_floor", lambda _c: (None, None)
    )
    view = _display(_frozen_hold_not_executable(readback, soc))
    assert "display_action" not in view
    assert "display_reason" not in view


def test_no_display_attributes_for_another_reason(monkeypatch):
    monkeypatch.setattr(
        sensor_module, "_plan_limits_and_executed_floor", lambda _c: (None, None)
    )
    view = _display(_coordinator(50.0, 50.0, hold_reason="plan_hold"))
    assert "display_action" not in view


def test_no_backup_reserve_writer(monkeypatch):
    monkeypatch.setattr(
        sensor_module, "_plan_limits_and_executed_floor", lambda _c: (None, None)
    )
    coord = _frozen_hold_not_executable(50.0, 50.0)
    coord.backup_reserve = None
    assert "display_action" not in _display(coord)


def test_not_executed_record_shape_adds_no_display_attributes(monkeypatch):
    """29-12 shape through the real ``display_quarter_decision`` with a record."""
    from custom_components.alpha_ems_manager.const import (
        HOLD_NOT_EXECUTED_NO_BENEFIT,
    )
    from custom_components.alpha_ems_manager.coordinator import (
        AlphaEmsCoordinator,
    )
    from custom_components.alpha_ems_manager.ems_plan_view import (
        HoldExecutionRecord,
        iso_utc,
    )

    monkeypatch.setattr(
        sensor_module, "_plan_limits_and_executed_floor", lambda _c: (None, 41.0)
    )
    coord = _frozen_hold_not_executable(45.0, 45.2)  # fresh holding read-back
    frozen = coord.current_quarter_decision()
    coord.hold_not_executed_record = HoldExecutionRecord(
        quarter_start=iso_utc(frozen.start),
        decision="model_self_consume",
        reason=HOLD_NOT_EXECUTED_NO_BENEFIT,
        window_end=iso_utc(frozen.start + timedelta(hours=1)),
    )
    shown = AlphaEmsCoordinator.display_quarter_decision(coord)
    assert shown.action == "self_consume"
    assert shown.reason == HOLD_NOT_EXECUTED_NO_BENEFIT
    assert coord.current_quarter_decision() == frozen  # frozen decision untouched
    # The read-back alone would hold; the record keeps the view free of display_*.
    assert sensor_module._effective_hold(coord, frozen) == "hold_by_reserve"
    view = sensor_module._decision_display(coord, shown)
    assert view["action"] == "self_consume"
    assert view["reason"] == HOLD_NOT_EXECUTED_NO_BENEFIT
    assert "display_action" not in view
    assert "display_reason" not in view


# --- #5060: executed and planned action as display fields ---------------------


def _explanation_attrs(coord, monkeypatch, plan_action="hold"):
    _stub_explanation(monkeypatch)
    found = sensor_module._decision_explanation(coord)
    found.action = plan_action
    found.benefit_eur = 1.59
    found.reasons = ("r1",)
    monkeypatch.setattr(sensor_module, "_decision_explanation", lambda _c: found)
    return sensor_module._ng_decision_explanation_attributes(coord)


def _self_consume_coord(readback, soc, charge_kw=None, reason="plan_hold"):
    decision = QuarterDecision(
        T0,
        "self_consume",
        0.0,
        reason,
        None,
        0.0,
        None,
        hold_reason=HOLD_NOT_EXECUTABLE,
    )
    coord = _coordinator(readback, soc, charge_kw=charge_kw)
    coord.current_quarter_decision = lambda: decision
    return coord


def test_snapshot_shape_executed_self_consume_planned_hold(monkeypatch):
    # Read-back below floor(SoC): no hold_by_reserve; derived values only.
    attrs = _explanation_attrs(_self_consume_coord(45.0, 59.6), monkeypatch)
    assert attrs["executed_action"] == "self_consume"
    assert attrs["executed_reason"] == HOLD_NOT_EXECUTABLE
    assert attrs["planned_action"] == "hold"
    assert attrs["plan_differs"] is True
    # The plan's own attributes keep their values.
    assert attrs["action"] == "hold"
    assert attrs["benefit_eur"] == 1.59
    assert attrs["reasons"] == ["r1"]


def test_charge_tail_is_the_executed_reason(monkeypatch):
    attrs = _explanation_attrs(
        _self_consume_coord(45.0, 59.6, charge_kw=2.27), monkeypatch
    )
    assert attrs["executed_reason"] == "charge_tail_running"
    assert attrs["plan_differs"] is True


def test_plan_equals_executed_does_not_differ(monkeypatch):
    attrs = _explanation_attrs(
        _self_consume_coord(45.0, 59.6), monkeypatch, plan_action="self_consume"
    )
    assert attrs["plan_differs"] is False
    assert attrs["action"] == "self_consume"


def test_hold_by_reserve_keeps_hold_as_executed_action(monkeypatch):
    attrs = _explanation_attrs(
        _self_consume_coord(60.0, 59.6, reason=HOLD_NOT_EXECUTABLE), monkeypatch
    )
    assert attrs["executed_action"] == "hold"
    assert attrs["executed_reason"] == "hold_by_reserve"
    assert attrs["plan_differs"] is False
    assert attrs["decision"]["display_action"] == "hold"


def test_explanation_without_decision_has_no_executed_fields(monkeypatch):
    coord = _self_consume_coord(45.0, 59.6)
    coord.current_quarter_decision = lambda: None
    attrs = _explanation_attrs(coord, monkeypatch)
    assert attrs["executed_action"] is None
    assert attrs["plan_differs"] is False
    assert "decision" not in attrs
    assert attrs["action"] == "hold"


# --- #5062: inverter read-back and write floor on the explanation sensor ------


def _with_plan(coord, write_floor, min_soc):
    coord.battery_plan = SimpleNamespace(
        reserve=SimpleNamespace(
            write_floor_percent=write_floor, effective_min_soc_percent=min_soc
        )
    )
    return coord


def test_explanation_publishes_the_fresh_readback_and_write_floor(monkeypatch):
    coord = _with_plan(_coordinator(45.0, 59.6), 41.0, 10.0)
    attrs = _explanation_attrs(coord, monkeypatch)
    assert attrs["reserve_readback_pct"] == 45.0
    assert attrs["write_floor_pct"] == 41.0
    # Existing attributes keep their names and values (AC-7).
    assert attrs["action"] == "hold"
    assert attrs["reasons"] == ["r1"]


@pytest.mark.parametrize("stale", [None])
def test_stale_readback_is_none_even_with_a_last_written_level(monkeypatch, stale):
    coord = _coordinator(stale, 59.6)
    coord.backup_reserve.last_written_pct = 40.0
    coord.backup_reserve.target_pct = 40.0
    assert _explanation_attrs(coord, monkeypatch)["reserve_readback_pct"] is None


def test_write_floor_is_write_floor_percent_not_effective_min_soc(monkeypatch):
    for min_soc in (10.0, 55.0):
        coord = _with_plan(_coordinator(45.0, 59.6), 41.0, min_soc)
        assert _explanation_attrs(coord, monkeypatch)["write_floor_pct"] == 41.0


def test_no_writer_and_no_plan_give_none(monkeypatch):
    coord = _coordinator(45.0, 59.6)
    coord.backup_reserve = None
    attrs = _explanation_attrs(coord, monkeypatch)
    assert attrs["reserve_readback_pct"] is None
    assert attrs["write_floor_pct"] is None


@pytest.mark.parametrize(
    ("readback", "soc", "code", "display_action"),
    [
        (98.0, 98.4, "hold_by_reserve", "hold"),
        (None, 98.4, "hold_readback_unconfirmed", None),
        (40.0, 50.0, HOLD_NOT_EXECUTABLE, None),
    ],
)
def test_readback_state_picks_the_executed_reason(
    monkeypatch, readback, soc, code, display_action
):
    monkeypatch.setattr(
        sensor_module, "_plan_limits_and_executed_floor", lambda _c: (None, None)
    )
    coord = _frozen_hold_not_executable(readback, soc)
    view = _display(coord)
    assert view.get("display_action") == display_action
    assert view["action"] == "self_consume"
    assert view["reason"] == HOLD_NOT_EXECUTABLE
    attrs = sensor_module._executed_display_attributes("hold", view)
    assert attrs["executed_reason"] == code
    if readback is None:
        assert attrs["executed_action"] == "self_consume"
