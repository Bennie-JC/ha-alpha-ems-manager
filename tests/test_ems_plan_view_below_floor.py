"""Plan view with a measured start below the reserve floor."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.const import (
    PROJECTION_FLOOR_REACHED_TOLERANCE_KWH,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    lp_plan_projection,
)

ANCHOR = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
FLOOR = 2.0


class _Limits:
    capacity_kwh = 10.0

    def soc_for_energy(self, energy_kwh: float) -> float:
        return energy_kwh / self.capacity_kwh * 100.0


def _view(soc0: float, socs: tuple[float, ...]) -> LpPlanView:
    steps = tuple(
        SimpleNamespace(step=i, import_kwh=0.0, export_kwh=0.0, soc_kwh=s)
        for i, s in enumerate(socs)
    )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps),
        import_price=(),
        export_price=(),
        load_kwh=(),
        pv_kwh=(),
        soc0_kwh=soc0,
    )


def _reached(view: LpPlanView) -> dict:
    return lp_plan_projection(view, (), _Limits(), FLOOR, ANCHOR)


def test_start_below_the_floor_is_reached_at_the_first_step_at_or_above_it():
    payload = _reached(_view(1.0, (1.5, 2.0, 3.0)))
    assert (
        payload["reserve_floor_reached_at"]
        == (ANCHOR + timedelta(minutes=30)).isoformat()
    )
    assert payload["minutes_until_reserve_floor"] == 30


def test_start_below_the_floor_never_recovering_is_not_reached():
    payload = _reached(_view(1.0, (1.2, 1.4)))
    assert payload["reserve_floor_reached_at"] is None
    assert payload["reserve_floor_reason"] == "not_reached_within_horizon"


@pytest.mark.parametrize("soc0", [2.0, 1.9999999])
def test_start_at_the_floor_is_reached_at_the_anchor(soc0):
    payload = _reached(_view(soc0, (3.0, 4.0)))
    assert payload["reserve_floor_reached_at"] == ANCHOR.isoformat()


def test_start_above_the_floor_is_reached_when_a_step_drops_to_it():
    payload = _reached(_view(5.0, (4.0, 2.0, 3.0)))
    assert (
        payload["reserve_floor_reached_at"]
        == (ANCHOR + timedelta(minutes=30)).isoformat()
    )


def test_committed_baseline_runs_from_a_start_below_the_floor():
    from custom_components.alpha_ems_manager.ems.planner.committed import (
        CommittedInputs,
        baseline_committed,
    )

    inputs = CommittedInputs(
        slot_start=ANCHOR,
        dt_h=0.25,
        load_kwh=0.5,
        pv_kwh=0.0,
        import_price_eur_kwh=0.3,
        export_price_eur_kwh=0.05,
        wear_eur_per_dc_kwh=0.0,
        capacity_kwh=10.0,
        soc_min_kwh=2.0,
        soc_max_kwh=9.0,
        max_charge_kw=5.0,
        max_discharge_kw=5.0,
        eta_charge=0.95,
        eta_discharge=0.95,
        soc_start_kwh=1.0,
        soc_value_eur_per_kwh=0.1,
    )
    step = baseline_committed(inputs)
    # No discharge below the minimum; the SoC stays at the measured value.
    assert step.soc_end_kwh == pytest.approx(1.0)


# The floor is an input of the pure plan view (FLOOR below), not read from the
# emergency-reserve state, so no reserve-state parametrisation applies here.
TOL = PROJECTION_FLOOR_REACHED_TOLERANCE_KWH


def test_plan_holding_just_above_the_write_floor_is_reached():
    payload = _reached(_view(5.0, (4.0, FLOOR + 0.023, FLOOR + 0.023)))
    assert (
        payload["reserve_floor_reached_at"]
        == (ANCHOR + timedelta(minutes=30)).isoformat()
    )
    assert payload["minutes_until_reserve_floor"] == 30
    assert payload["reserve_floor_reason"] is None


def test_plan_well_above_the_floor_is_not_reached():
    payload = _reached(_view(5.0, (4.0, FLOOR + 0.5, FLOOR + 0.5)))
    assert payload["reserve_floor_reached_at"] is None
    assert payload["reserve_floor_reason"] == "not_reached_within_horizon"


def test_step_at_the_tolerance_is_reached_and_beyond_it_is_not():
    hit = _reached(_view(5.0, (4.0, FLOOR + TOL)))
    assert hit["reserve_floor_reached_at"] is not None
    miss = _reached(_view(5.0, (4.0, FLOOR + 0.06)))
    assert miss["reserve_floor_reached_at"] is None
    assert miss["reserve_floor_reason"] == "not_reached_within_horizon"


def test_start_within_the_tolerance_is_reached_at_the_anchor():
    near = _reached(_view(FLOOR + 0.02, (3.0, 4.0)))
    assert near["reserve_floor_reached_at"] == ANCHOR.isoformat()
    far = _reached(_view(FLOOR + 0.06, (3.0, 4.0)))
    assert far["reserve_floor_reached_at"] is None


# --- #2950: a hold row on the executed floor shows no modelled discharge -----------

from custom_components.alpha_ems_manager import sensor as sensor_module  # noqa: E402
from custom_components.alpha_ems_manager.battery import (  # noqa: E402
    BatteryReserve,
    rounded_cutoff_percent,
)
from custom_components.alpha_ems_manager.const import (  # noqa: E402
    FLOOR_HOLD_REARM_MARGIN_PERCENT,
)
from custom_components.alpha_ems_manager.ems_plan_view import (  # noqa: E402
    REASON_RESERVE_FLOOR_HOLD,
    HoldExecutionRecord,
    lp_series_rows,
)

_START0 = ANCHOR.isoformat()
CAP = 10.0


class _EnergyLimits(_Limits):
    def energy_for_soc(self, soc_percent: float) -> float:
        return soc_percent / 100.0 * self.capacity_kwh


def _reserve(discharge_floor: float | None, effective: float = 15.0) -> BatteryReserve:
    # Policy floor 15 (configured/effective) vs a different real write floor.
    return BatteryReserve(
        configured_min_soc_percent=15.0,
        effective_min_soc_percent=effective,
        source="reserve",
        discharge_floor_percent=discharge_floor,
    )


#: emergency reserve off / on-not-raised / on-raised (policy floor stays 15).
_RESERVES = [
    pytest.param(_reserve(None), id="reserve-off"),
    pytest.param(_reserve(30.0), id="reserve-on-not-raised"),
    pytest.param(_reserve(30.0, effective=40.0), id="reserve-on-raised"),
]


def _hold_view(start_soc_pct: float, load_kwh: float = 0.5) -> LpPlanView:
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=0.0,
            export_kwh=0.0,
            charge_ac_kwh=0.0,
            discharge_ac_kwh=0.0,
            pv_used_kwh=0.0,
            grid_charge_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=start_soc_pct / 100.0 * CAP,
            stored_energy_value_eur_kwh=0.1,
        )
        for i in range(3)
    )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=[0.3] * 3,
        export_price=[0.05] * 3,
        load_kwh=[load_kwh] * 3,
        pv_kwh=[0.0] * 3,
        soc0_kwh=start_soc_pct / 100.0 * CAP,
    )


def _record() -> HoldExecutionRecord:
    return HoldExecutionRecord(
        quarter_start=_START0, decision="model_self_consume", reason="r"
    )


def _rows(view, reserve, *, floor=True):
    return lp_series_rows(
        view,
        _EnergyLimits(),
        hold_execution=_record(),
        max_discharge_kw=3.0,
        executed_floor_percent=(
            float(reserve.rounded_write_floor_percent) if floor else None
        ),
    )


@pytest.mark.parametrize("reserve", _RESERVES)
def test_reserve_plus_one_percent_shows_no_discharge_row(reserve):
    """AC-1/AC-2/AC-5: at floor + 1 % the row stays hold with a reason."""
    real = reserve.rounded_write_floor_percent
    assert real == rounded_cutoff_percent(reserve.write_floor_percent)
    row = _rows(_hold_view(real + 1.0), reserve)[0]
    assert row["action"] == "hold"
    assert row["battery_kw"] == 0.0
    assert row["reason"] == REASON_RESERVE_FLOOR_HOLD


@pytest.mark.parametrize("reserve", _RESERVES)
def test_rearm_band_edge_is_hold_and_above_it_is_self_consume(reserve):
    real = reserve.rounded_write_floor_percent
    edge = real + FLOOR_HOLD_REARM_MARGIN_PERCENT
    assert _rows(_hold_view(edge), reserve)[0]["action"] == "hold"
    row = _rows(_hold_view(edge + 0.5), reserve)[0]
    assert row["action"] == "self_consume"
    assert row["reason"] != REASON_RESERVE_FLOOR_HOLD


@pytest.mark.parametrize("reserve", _RESERVES)
def test_discharge_is_capped_to_the_energy_above_the_executed_floor(reserve):
    """Just above the band: 0.5 % of 10 kWh above band edge; load wants 2 kW."""
    real = reserve.rounded_write_floor_percent
    soc = real + FLOOR_HOLD_REARM_MARGIN_PERCENT + 0.5
    row = _rows(_hold_view(soc, load_kwh=0.5), reserve)[0]
    usable_kwh = (soc - real) / 100.0 * CAP
    assert -row["battery_kw"] * 0.25 <= usable_kwh + 1e-3
    # A tiny usable energy caps a large load.
    row = _rows(_hold_view(soc, load_kwh=2.0), reserve)[0]
    assert row["battery_kw"] == pytest.approx(-min(3.0, usable_kwh / 0.25), abs=1e-3)


@pytest.mark.parametrize("reserve", _RESERVES)
def test_well_above_the_floor_keeps_todays_behaviour(reserve):
    real = reserve.rounded_write_floor_percent
    view = _hold_view(real + 40.0)
    with_floor = _rows(view, reserve)
    without = _rows(view, reserve, floor=False)
    assert with_floor == without
    assert with_floor[0]["action"] == "self_consume"
    assert with_floor[0]["battery_kw"] == -2.0


def test_without_limits_or_floor_nothing_changes():
    view = _hold_view(20.0)
    rows = lp_series_rows(
        view,
        None,
        hold_execution=_record(),
        max_discharge_kw=3.0,
        executed_floor_percent=17.0,
    )
    assert rows[0]["action"] == "self_consume"
    assert rows[0]["battery_kw"] == -2.0


def _coord(view, reserve, *, plan=True):
    plan_obj = (
        SimpleNamespace(state=SimpleNamespace(limits=_EnergyLimits()), reserve=reserve)
        if plan
        else None
    )
    return SimpleNamespace(
        display_plan_view=lambda: view,
        battery_plan=plan_obj,
        hold_execution_record=_record(),
        config=SimpleNamespace(allow_grid_charging=True, battery_max_discharge_kw=3.0),
    )


@pytest.mark.parametrize("reserve", _RESERVES)
def test_sensor_series_and_current_quarter_use_the_executed_floor(reserve, monkeypatch):
    """AC-4/AC-7: both call sites pass limits and the rounded write floor."""
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    real = reserve.rounded_write_floor_percent
    coord = _coord(_hold_view(real + 1.0), reserve)
    assert sensor_module._lp_series(coord)[0]["action"] == "hold"
    assert sensor_module._self_consume_power_kw(coord) is None
    coord = _coord(_hold_view(real + 40.0), reserve)
    assert sensor_module._lp_series(coord)[0]["action"] == "self_consume"
    assert sensor_module._self_consume_power_kw(coord) == -2.0


def test_sensor_without_a_plan_behaves_as_before(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    coord = _coord(_hold_view(20.0), None, plan=False)
    assert sensor_module._self_consume_power_kw(coord) == -2.0
    assert sensor_module._lp_series(coord)[0]["action"] == "self_consume"
    assert sensor_module._plan_limits_and_executed_floor(coord) == (None, None)


def test_executed_floor_is_the_rounded_write_floor_not_the_policy_floor():
    reserve = _reserve(30.0, effective=15.0)
    coord = _coord(_hold_view(50.0), reserve)
    _, floor = sensor_module._plan_limits_and_executed_floor(coord)
    assert floor == float(rounded_cutoff_percent(30.0)) != 15.0


def _capped_coord(view, *, available=False, readback=15.0, target=86.0, record=True):
    coord = _coord(view, _reserve(None))
    coord.hold_execution_record = _record() if record else None
    coord.backup_reserve = SimpleNamespace(
        target_pct=target,
        readback_pct=readback,
        _real=SimpleNamespace(last_level=readback),
        financial_hold_available=available,
    )
    return coord


def test_capped_financial_hold_is_not_shown_as_hold(monkeypatch):
    """AC-1/AC-5: writes exhausted, target above read-back: no hold rows."""
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    coord = _capped_coord(_hold_view(60.0))
    rows = sensor_module._lp_series(coord)
    assert [r["action"] for r in rows] == ["self_consume"] * 3
    assert {r["reason"] for r in rows} == {"financial_cap"}
    assert rows[0]["battery_kw"] < 0
    # Same without a per-quarter record: the cap alone decides.
    coord = _capped_coord(_hold_view(60.0), record=False)
    assert sensor_module._lp_series(coord)[0]["reason"] == "financial_cap"


def test_capped_hold_at_the_realised_reserve_stays_hold(monkeypatch):
    """The inverter really holds when the SoC is at the realised reserve."""
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    coord = _capped_coord(_hold_view(60.0), readback=60.0)
    row = sensor_module._lp_series(coord)[0]
    assert row["action"] == "hold"
    assert row["reason"] == "reserve_hold"


def test_uncapped_overlay_is_unchanged(monkeypatch):
    """AC-3: budget available and read-back at target: same rows as before."""
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    for kwargs in (
        {"available": True},
        {"available": False, "readback": 86.0},
    ):
        coord = _capped_coord(_hold_view(60.0), **kwargs)
        rows = sensor_module._lp_series(coord)
        reason = "reserve_hold" if kwargs.get("readback") else "self_consume_estimate"
        assert rows[0]["reason"] == reason
        assert rows[0]["action"] == (
            "hold" if kwargs.get("readback") else "self_consume"
        )
    # budget left, read-back below target: the writer can still raise it
    coord = _capped_coord(_hold_view(60.0), available=True)
    assert sensor_module._lp_series(coord)[0]["reason"] == "self_consume_estimate"


def test_financial_cap_follows_the_cap_input_not_the_series_memo(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    coord = _capped_coord(_hold_view(60.0))
    assert sensor_module._lp_series(coord)[0]["reason"] == "financial_cap"
    coord.backup_reserve.financial_hold_available = True
    assert sensor_module._lp_series(coord)[0]["reason"] == "self_consume_estimate"


# --- #3197: the shifted SoC series is clamped to the executed floor ----------------


def _shift_view(socs: tuple[float, ...], soc0: float) -> LpPlanView:
    view = _hold_view(50.0, load_kwh=2.0)
    steps = tuple(
        SimpleNamespace(**{**vars(step), "soc_kwh": soc})
        for step, soc in zip(view.plan.steps, socs, strict=True)
    )
    return LpPlanView(
        anchor=view.anchor,
        step_h=view.step_h,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=view.import_price,
        export_price=view.export_price,
        load_kwh=view.load_kwh,
        pv_kwh=view.pv_kwh,
        soc0_kwh=soc0,
    )


def test_shifted_series_ends_at_the_floor_not_below_it():
    # Row 0 discharges 3 kW (0.75 kWh): the later LP rows (4.2 kWh) shift to
    # 3.45 kWh, below the 4.0 kWh (40 %) floor: they are not clamped but carry
    # 0 kW, so the SoC stays at the row-0 end (#3300).
    view = _shift_view((5.0, 4.2, 4.2), 5.0)
    rows = lp_series_rows(
        view,
        _EnergyLimits(),
        hold_execution=_record(),
        max_discharge_kw=3.0,
        executed_floor_percent=40.0,
    )
    assert rows[0]["battery_kw"] == -3.0
    assert min(r["soc_kwh"] for r in rows) >= 4.0 - 1e-9
    assert [r["soc_kwh"] for r in rows[1:]] == pytest.approx([4.25, 4.25])
    # AC-3: the first row is the start SoC plus its own battery energy.
    assert rows[0]["soc_kwh"] == pytest.approx(5.0 + rows[0]["battery_kw"] * 0.25)


def test_shifted_series_without_a_floor_keeps_the_zero_clamp():
    view = _shift_view((5.0, 4.2, 4.2), 5.0)
    rows = lp_series_rows(
        view,
        _EnergyLimits(),
        hold_execution=_record(),
        max_discharge_kw=3.0,
        executed_floor_percent=None,
    )
    assert rows[-1]["soc_kwh"] == pytest.approx(3.45)
