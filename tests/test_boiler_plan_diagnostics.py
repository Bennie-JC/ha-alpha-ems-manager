"""``boiler_plan`` diagnostics: why the plan holds no boiler row (#3847)."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
)
from custom_components.alpha_ems_manager.diagnostics import _boiler_plan_report
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_ems_shadow_runner import (  # noqa: F401
    NOW,
    _coordinator,
    _view,
    no_registry_cache,
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs", "no_registry_cache")

ON = {CONF_BOILER_PLANNING_ENABLED: True}
SIGNAL = {**ON, CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank"}
INVALID = {**ON, r.CONF_BOILER_T_MIN_C: 80.0, r.CONF_BOILER_T_MAX_C: 40.0}
UNREACHABLE = {
    **SIGNAL,
    r.CONF_BOILER_POWER_MAX_KW: r.MIN_BOILER_POWER_MAX_KW,
    CONF_BOILER_VOLUME_L: r.MAX_BOILER_VOLUME_L,
}
NUMERIC = ("rows", "first_quarter", "last_quarter", "planned_kwh")


def _plan(count: int, boiler: list[float] | None) -> SimpleNamespace:
    step = SimpleNamespace(import_kwh=0.0, export_kwh=0.0)
    loads = {} if boiler is None else {"boiler_buffer": boiler}
    return SimpleNamespace(steps=(step,) * count, loads=loads)


def _coord(options: dict, boiler=None, solver=None):
    coord = _coordinator(solver or (lambda p, s: _plan(p.steps, boiler)))
    coord.entry.options = options
    coord.hass.states = SimpleNamespace(
        get=lambda eid: (
            SimpleNamespace(state="30.0", attributes={})
            if eid == "sensor.tank"
            else None
        )
    )
    return coord


def _solve(coord) -> None:
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))


@pytest.fixture(autouse=True)
def _fresh_tracker(monkeypatch):
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )

    monkeypatch.setattr(r, "_legionella_tracker", LegionellaTracker())


@pytest.mark.parametrize(
    ("options", "state", "reason"),
    [
        ({}, "off", "planning_off"),
        (INVALID, "invalid_options", "invalid_options"),
        (ON, "no_temperature_signal", "no_temperature_signal"),
        (UNREACHABLE, "active", "no_solve_yet"),  # never unreachable any more
        (SIGNAL, "active", "no_solve_yet"),
    ],
)
def test_each_planning_state_gives_its_own_state_and_reason(
    options, state, reason
) -> None:
    block = _boiler_plan_report(_coord(options))
    assert block["state"] == state
    assert block["reason"] == reason
    assert all(block[k] is None for k in NUMERIC)
    assert block["solver_status"] is None


def test_active_plan_with_rows_is_planned_through_the_real_solve() -> None:
    coord = _coord(SIGNAL, boiler=[0.0, 2.0, 2.0, 0.0] + [0.0] * 92)
    _solve(coord)
    block = _boiler_plan_report(coord)
    # The writer never ran, so the plan is not executed (#5685).
    assert block["state"] == "not_executed"
    assert block["reason"] == "writer_never_ran"
    assert block["plan_reason"] == "planned"
    assert block["rows"] == 2
    assert block["planned_kwh"] == pytest.approx(1.0)
    assert block["solver_status"] == "ok"
    assert block["first_quarter"] < block["last_quarter"]
    json.dumps(block)


def test_boiler_in_plan_with_no_row_is_zero_rows_with_none_numbers() -> None:
    coord = _coord(SIGNAL, boiler=[0.0] * 96)
    _solve(coord)
    assert coord.ems_shadow.last_boiler_plan_summary()["rows"] == 0
    block = _boiler_plan_report(coord)
    assert block["reason"] == "zero_rows"
    assert block["solver_status"] == "ok"
    assert all(block[k] is None for k in NUMERIC)
    comfort = block["comfort"]
    assert comfort["comfort_penalty_eur_per_c"] == pytest.approx(1.0)
    assert comfort["t_comfort_c"] is None  # default boiler has no comfort target
    assert comfort["slack_per_quarter"] is None
    json.dumps(block)


def test_zero_rows_comfort_reports_stored_summary_values() -> None:
    coord = _coord(SIGNAL, boiler=[0.0] * 96)
    _solve(coord)
    stored = coord.ems_shadow.last_boiler_plan_summary()
    stored.update(comfort_penalty_eur_per_c=1.0, t_comfort_c=55.0)
    coord.ems_shadow.last_boiler_plan_summary = lambda: stored
    comfort = _boiler_plan_report(coord)["comfort"]
    assert comfort == {
        "comfort_penalty_eur_per_c": 1.0,
        "t_comfort_c": 55.0,
        "slack_per_quarter": None,
    }


def test_comfort_is_none_outside_zero_rows() -> None:
    coord = _coord(SIGNAL, boiler=[0.0, 2.0] + [0.0] * 94)
    _solve(coord)
    block = _boiler_plan_report(coord)
    assert block["plan_reason"] == "planned"
    assert block["comfort"] is None
    assert _boiler_plan_report(_coord(SIGNAL))["comfort"] is None


def test_boiler_missing_from_plan_is_boiler_not_modelled() -> None:
    coord = _coord(SIGNAL, boiler=None)
    _solve(coord)
    assert coord.ems_shadow.last_boiler_plan_summary()["rows"] is None
    block = _boiler_plan_report(coord)
    assert block["reason"] == "boiler_not_modelled"
    assert block["solver_status"] == "ok"
    assert all(block[k] is None for k in NUMERIC)
    json.dumps(block)


def test_blocked_state_wins_over_boiler_not_modelled() -> None:
    coord = _coord(SIGNAL, boiler=None)
    _solve(coord)
    coord.entry.options = {}
    assert _boiler_plan_report(coord)["reason"] == "planning_off"


def test_failed_solve_is_solver_failed_with_none_numbers() -> None:
    def boom(problem, seconds):
        raise RuntimeError("no solution")

    coord = _coord(SIGNAL, solver=boom)
    _solve(coord)
    block = _boiler_plan_report(coord)
    assert block["reason"] == "solver_failed"
    assert block["solver_status"] not in (None, "ok")
    assert all(block[k] is None for k in NUMERIC)


def test_planning_state_wins_over_a_stored_summary() -> None:
    coord = _coord(SIGNAL, boiler=[2.0] * 96)
    _solve(coord)
    coord.entry.options = {}
    assert _boiler_plan_report(coord)["reason"] == "planning_off"
    assert _boiler_plan_report(coord)["rows"] is None


def test_accessor_returns_a_copy_and_block_has_no_entity_id() -> None:
    coord = _coord(SIGNAL, boiler=[2.0] * 96)
    _solve(coord)
    copy = coord.ems_shadow.last_boiler_plan_summary()
    copy["rows"] = -1
    assert coord.ems_shadow.last_boiler_plan_summary()["rows"] == 96
    assert r.ShadowRunner().last_boiler_plan_summary() == {}
    text = json.dumps(_boiler_plan_report(coord))
    assert "sensor." not in text and "tank" not in text


def test_runner_without_solve_loop_is_no_solve_yet() -> None:
    coord = _coord(SIGNAL)
    coord.ems_shadow = None
    assert _boiler_plan_report(coord)["reason"] == "no_solve_yet"


def _settlement(planned: float, measured: float) -> dict:
    return {
        "planned_kwh": planned,
        "measured_kwh": measured,
        "planned_eur": planned * 0.2,
        "measured_eur": measured * 0.2,
        "delta_kwh": measured - planned,
        "delta_eur": (measured - planned) * 0.2,
        "overlap_kwh": min(planned, measured),
        "coverage": 1.0,
        "reference": "reference_measured",
    }


def _with_store(coord, rows: dict):
    days = sorted(rows)
    coord.finance_day_store = SimpleNamespace(
        days=lambda: days, get_row=lambda d: rows.get(d)
    )
    return coord


def test_settlement_7d_averages_only_days_with_coverage() -> None:
    rows = {
        f"2026-12-0{i}": {"boiler_settlement": _settlement(2.0, 3.0)} for i in (1, 2)
    }
    rows["2026-12-03"] = {"boiler_settlement": None}
    rows["2026-12-04"] = {}
    coord = _with_store(_coord(SIGNAL), rows)
    block = _boiler_plan_report(coord)["settlement_7d"]
    assert block["days_with_coverage"] == 2
    assert block["planned_kwh_avg"] == pytest.approx(2.0)
    assert block["measured_kwh_avg"] == pytest.approx(3.0)
    assert block["delta_eur_avg"] == pytest.approx(0.2)
    assert block["overlap_kwh_avg"] == pytest.approx(2.0)
    assert "saving" not in json.dumps(block)


def test_settlement_7d_window_is_last_seven_days_and_none_without_data() -> None:
    rows = {
        f"2026-12-{i:02d}": {"boiler_settlement": _settlement(1.0 + i, 1.0)}
        for i in range(1, 10)
    }
    block = _boiler_plan_report(_with_store(_coord(SIGNAL), rows))["settlement_7d"]
    assert block["days_with_coverage"] == 7
    assert block["planned_kwh_avg"] == pytest.approx(1.0 + 6.0)
    empty = _boiler_plan_report(_coord(SIGNAL))["settlement_7d"]
    assert empty["days_with_coverage"] == 0
    assert empty["planned_kwh_avg"] is None and empty["delta_eur_avg"] is None


def test_settlement_7d_reasons_count_days_and_keep_averages_none() -> None:
    rows = {
        "2026-12-01": {"boiler_settlement": {"coverage": None, "reason": "no_plan"}},
        "2026-12-02": {"boiler_settlement": {"coverage": None, "reason": "no_plan"}},
        "2026-12-03": {"boiler_settlement": {"coverage": None, "reason": "no_prices"}},
        "2026-12-04": {"boiler_settlement": None},
    }
    block = _boiler_plan_report(_with_store(_coord(SIGNAL), rows))["settlement_7d"]
    assert block["days_with_coverage"] == 0
    assert block["reasons"] == {"no_plan": 2, "no_prices": 1}
    assert block["last_reason"] == "no_prices"
    assert block["planned_kwh_avg"] is None and block["delta_eur_avg"] is None
    rows["2026-12-05"] = {"boiler_settlement": _settlement(2.0, 3.0)}
    mixed = _boiler_plan_report(_with_store(_coord(SIGNAL), rows))["settlement_7d"]
    assert mixed["days_with_coverage"] == 1
    assert mixed["planned_kwh_avg"] == pytest.approx(2.0)
    assert mixed["reasons"] == {"no_plan": 2, "no_prices": 1}
    empty = _boiler_plan_report(_coord(SIGNAL))["settlement_7d"]
    assert empty["reasons"] == {} and empty["last_reason"] is None


def test_settlement_7d_days_lists_every_window_day_with_reason() -> None:
    rows = {
        "2026-12-01": {"boiler_settlement": _settlement(2.0, 3.0)},
        "2026-12-02": {
            "boiler_settlement": {"coverage": None, "reason": "no_coverage"}
        },
        "2026-12-03": {},
    }
    block = _boiler_plan_report(_with_store(_coord(SIGNAL), rows))["settlement_7d"]
    d1, d2, d3 = block["days"]
    assert [d1["day"], d2["day"], d3["day"]] == list(rows)
    assert d1 == {
        "day": "2026-12-01",
        "planned_kwh": 2.0,
        "measured_kwh": 3.0,
        "planned_eur": 0.4,
        "measured_eur": 0.6,
        "delta_eur": 0.2,
        "coverage": 1.0,
        "reason": None,
        "components": None,
        "kwh_by_kind": None,
        "ratio": 0.67,
        "dominant_component": None,
        "draw_basis": None,
    }
    for day, reason in ((d2, "no_coverage"), (d3, "not_settled")):
        assert day["reason"] == reason
        for key in ("planned_kwh", "measured_kwh", "planned_eur", "measured_eur"):
            assert day[key] is None
        assert day["delta_eur"] is None
    assert d2["coverage"] is None and d3["coverage"] is None
    # Existing keys keep their values.
    assert block["days_with_coverage"] == 1
    assert block["reasons"] == {"no_coverage": 1} and block["last_reason"] == (
        "no_coverage"
    )
    assert block["planned_kwh_avg"] == pytest.approx(2.0)


def _runner_with(coord, kept: dict):
    coord.ems_shadow.boiler_decomposition_for_day = lambda d: kept.get(d)


def test_settlement_7d_ratio_dominant_component_and_mean_not_pooled() -> None:
    rows = {
        "2026-12-01": {"boiler_settlement": _settlement(5.0, 2.0)},
        "2026-12-02": {"boiler_settlement": _settlement(3.0, 3.0)},
        "2026-12-03": {"boiler_settlement": _settlement(4.0, 0.0)},
        "2026-12-04": {},
    }
    basis = {
        "basis": "learned",
        "basis_days": 5,
        "confident": True,
        "conversion": 0.9,
        "extra": 1,
    }
    kept = {
        "2026-12-01": {
            "draw_kwh_el": 1.0,
            "losses_kwh_el": 0.5,
            "heat_up_kwh_el": 3.0,
            "legionella_extra_kwh_el": 0.2,
            "draw_basis": basis,
        },
        "2026-12-02": {"draw_kwh_el": 2.0, "losses_kwh_el": 1.0},
    }
    coord = _with_store(_coord(SIGNAL), rows)
    _runner_with(coord, kept)
    block = _boiler_plan_report(coord)["settlement_7d"]
    d1, d2, d3, d4 = block["days"]
    assert [d["ratio"] for d in (d1, d2, d3, d4)] == [2.5, 1.0, None, None]
    assert block["ratio_mean"] == 1.75  # pooled would be 1.6
    assert d1["dominant_component"] == "heat_up"
    assert d1["draw_basis"] == {
        "basis": "learned",
        "basis_days": 5,
        "confident": True,
        "conversion": 0.9,
    }
    assert d2["dominant_component"] == "draw" and d2["draw_basis"] is None
    assert d3["dominant_component"] is None and d3["draw_basis"] is None


def test_settlement_7d_ratio_none_without_usable_day_and_runner_error() -> None:
    rows = {
        "2026-12-01": {"boiler_settlement": _settlement(2.0, 0.0)},
        "2026-12-02": {},
    }
    coord = _with_store(_coord(SIGNAL), rows)

    def boom(_d):
        raise RuntimeError("x")

    coord.ems_shadow.boiler_decomposition_for_day = boom
    block = _boiler_plan_report(coord)["settlement_7d"]
    assert block["ratio_mean"] is None
    assert all(d["ratio"] is None for d in block["days"])
    assert all(d["dominant_component"] is None for d in block["days"])
    assert _boiler_plan_report(_coord(SIGNAL))["settlement_7d"]["ratio_mean"] is None


def test_settlement_7d_days_bounded_and_empty_without_store_or_on_error() -> None:
    rows = {
        f"2026-12-{i:02d}": {"boiler_settlement": _settlement(1.0, 1.0)}
        for i in range(1, 11)
    }
    block = _boiler_plan_report(_with_store(_coord(SIGNAL), rows))["settlement_7d"]
    assert [d["day"] for d in block["days"]] == sorted(rows)[-7:]
    assert _boiler_plan_report(_coord(SIGNAL))["settlement_7d"]["days"] == []
    coord = _coord(SIGNAL)

    def boom(_d):
        raise RuntimeError("x")

    coord.finance_day_store = SimpleNamespace(days=lambda: ["2026-12-01"], get_row=boom)
    assert _boiler_plan_report(coord)["settlement_7d"]["days"] == []


def test_boiler_dropped_keeps_solver_failed_and_exposes_the_marker() -> None:
    coord = _coord(SIGNAL, boiler=None)
    _solve(coord)
    block = _boiler_plan_report(coord)
    assert block["boiler_dropped"] is False
    assert block["boiler_dropped_reason"] is None
    assert block["dropped_devices"] == []
    assert block["dropped_reasons"] == {}
    assert block["input_build_failed"] == []

    coord.ems_shadow._note_boiler_plan(
        NOW,
        SimpleNamespace(problem=SimpleNamespace(step_h=0.25)),
        SimpleNamespace(
            status="ok",
            plan=_plan(96, None),
            boiler_dropped=True,
            boiler_dropped_reason="boiler_infeasible",
            dropped_devices=("boiler", "airco"),
            dropped_reasons={
                "boiler": "boiler_infeasible",
                "airco": "airco_infeasible",
            },
        ),
    )
    block = _boiler_plan_report(coord)
    assert block["dropped_devices"] == ["boiler", "airco"]
    assert block["dropped_reasons"]["airco"] == "airco_infeasible"
    assert block["input_build_failed"] == []

    assert block["reason"] == "solver_failed"
    assert block["solver_status"] == "infeasible"
    assert block["boiler_dropped"] is True
    assert block["boiler_dropped_reason"] == "boiler_infeasible"
    assert all(block[k] is None for k in NUMERIC)
    json.dumps(block)


def test_plan_report_still_carries_peak_cap_dropped_reason() -> None:
    coord = SimpleNamespace(_boiler_peak_cap_dropped=True)
    assert _boiler_plan_report(coord)["element_peak_cap_dropped_reason"] == (
        "legionella_unreachable"
    )


def test_input_build_failed_is_a_serialisable_copy_of_the_summary_list() -> None:
    import json

    coord = _coord(SIGNAL, boiler=None)
    assert _boiler_plan_report(coord)["input_build_failed"] == []
    runner = coord.ems_shadow
    runner._ev_build_failed = True
    runner._bridge_build_failed = ("boiler",)
    runner._note_boiler_plan(
        NOW,
        SimpleNamespace(problem=SimpleNamespace(step_h=0.25)),
        SimpleNamespace(status="ok", plan=_plan(96, None)),
    )
    block = _boiler_plan_report(coord)
    assert block["input_build_failed"] == ["boiler", "ev"]
    block["input_build_failed"].append("x")
    assert _boiler_plan_report(coord)["input_build_failed"] == ["boiler", "ev"]
    json.dumps(block["input_build_failed"])


def test_settlement_7d_days_export_components_and_legacy_day_is_null() -> None:
    """#4900 AC-2/AC-4: fixed numeric key set per day; a legacy day gives None."""
    from custom_components.alpha_ems_manager.storage import BOILER_COMPONENT_KEYS

    comps = dict.fromkeys(BOILER_COMPONENT_KEYS, 0.5)
    rows = {
        "2026-12-01": {
            "boiler_settlement": {
                **_settlement(2.0, 3.0),
                "components": {**comps, "extra": 7.0, "draw": "x"},
            }
        },
        "2026-12-02": {"boiler_settlement": _settlement(2.0, 3.0)},
        "2026-12-03": {"boiler_settlement": {"coverage": None, "reason": "no_plan"}},
    }
    block = _boiler_plan_report(_with_store(_coord(SIGNAL), rows))["settlement_7d"]
    d1, d2, d3 = block["days"]
    assert set(d1["components"]) == set(BOILER_COMPONENT_KEYS)
    assert d1["components"]["heat_pump"] == 0.5
    assert d1["components"]["draw"] is None  # non-numeric becomes None
    assert d2["components"] is None and d3["components"] is None
    assert block["planned_kwh_avg"] == pytest.approx(2.0)  # totals unchanged


def _readback_coord(*, service: bool, attrs, last_result=None):
    coord = _coord(SIGNAL)
    coord.entry.options = {**SIGNAL, "boiler_device": "water_heater.boiler"}
    coord.hass.services = SimpleNamespace(has_service=lambda d, s: service)
    coord.hass.states = SimpleNamespace(
        get=lambda eid: (
            None
            if attrs is None or eid != "water_heater.boiler"
            else SimpleNamespace(state="heat", attributes=attrs)
        )
    )
    coord.ems_shadow.boiler_write.last_result = last_result
    return coord


def test_readback_capability_is_shown_before_any_write() -> None:
    coord = _readback_coord(service=True, attrs={"temperature": 45.0})
    assert coord.ems_shadow.boiler_write.last_written_c is None
    block = _boiler_plan_report(coord)["readback_capability"]
    assert block == {
        "service_available": True,
        "temperature_attribute_readable": True,
        "last_read_c": 45.0,
        "last_verify_status": None,
    }
    json.dumps(block)


def test_readback_capability_reports_missing_service_or_attribute() -> None:
    block = _boiler_plan_report(_readback_coord(service=False, attrs={}))[
        "readback_capability"
    ]
    assert block["service_available"] is False
    assert block["temperature_attribute_readable"] is False
    assert block["last_read_c"] is None
    gone = _boiler_plan_report(_readback_coord(service=True, attrs=None))
    assert gone["readback_capability"]["temperature_attribute_readable"] is False


def test_readback_capability_shows_the_last_verify_status() -> None:
    last = SimpleNamespace(status="verify_failed")
    coord = _readback_coord(service=True, attrs={"temperature": 40}, last_result=last)
    assert _boiler_plan_report(coord)["readback_capability"]["last_verify_status"] == (
        "verify_failed"
    )


def test_readback_capability_never_raises_on_a_bare_coordinator() -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        _boiler_readback_capability,
    )

    assert _boiler_readback_capability(SimpleNamespace()) == {
        "service_available": None,
        "temperature_attribute_readable": None,
        "last_read_c": None,
        "last_verify_status": None,
    }


def test_other_writer_seen_and_yield_windows_exported_to_the_check() -> None:
    """#4905 AC-4: the check gets a real count; the block shows other_writer_seen."""
    from homeassistant.util import dt as dt_util

    from custom_components.alpha_ems_manager.diagnostics import (
        _boiler_other_writer,
        _boiler_shadow_exit_checks,
    )
    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

    shadow = ShadowRunner()
    block = _boiler_other_writer(shadow)
    assert block == {"yield_windows_7d": 0, "other_writer_seen": False}
    check = {
        c["name"]: c for c in _boiler_shadow_exit_checks(_coord(SIGNAL), shadow, {})
    }["other_writer"]
    assert check["status"] == "ok" and check["evidence"]["yield_windows_7d"] == 0

    now = dt_util.utcnow()
    shadow.boiler_write.note_yield_open(now - timedelta(days=1))
    shadow.boiler_write.note_yield_close(now - timedelta(hours=20))
    block = _boiler_other_writer(shadow)
    assert block == {"yield_windows_7d": 1, "other_writer_seen": True}
    check = {
        c["name"]: c for c in _boiler_shadow_exit_checks(_coord(SIGNAL), shadow, {})
    }["other_writer"]
    assert check["status"] == "missing" and check["evidence"]["yield_windows_7d"] == 1
    json.dumps(block)
    assert _boiler_other_writer(None) == {
        "yield_windows_7d": None,
        "other_writer_seen": None,
    }


def test_expected_legionella_energy_appears_in_the_decomposition() -> None:
    """Learned first, default fallback, on the due-day steps only (AC-3)."""
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState

    from .test_ems_bridge_boiler import (
        _DUE_TOMORROW,
        T0,
        _legionella_coord,
    )

    def _parts(extra):
        coord = _legionella_coord(_DUE_TOMORROW)
        if extra is not None:
            coord.ems_learned = LearnedState(
                extra={r.BOILER_LEGIONELLA_LEARNED_KEY: {"kwh": extra, "cycles": 3}}
            )
        inp = r.boiler_from_options(coord, SIGNAL, now=T0)
        return inp, r.boiler_energy_decomposition(inp, [0.0] * 192, 0.25, steps=192)

    inp, default = _parts(None)
    assert default["legionella_expected_source"] == "default"
    assert default["legionella_extra_kwh_el"] == pytest.approx(1.6, abs=1e-3)
    inp, learned = _parts(3.0)
    assert learned["legionella_expected_source"] == "learned"
    assert learned["legionella_extra_kwh_el"] == pytest.approx(3.0, abs=1e-3)
    due = [i for i, v in enumerate(inp.legionella_expected_kwh) if v > 0]
    assert due and due == list(range(due[0], due[-1] + 1))
    assert inp.legionella_by_step is None and not inp.element_steps
