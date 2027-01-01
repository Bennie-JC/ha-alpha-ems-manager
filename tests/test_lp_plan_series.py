"""The per-quarter LP plan series sensor (#530). Invented data only."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.optimizer.natural import natural_quarter
from custom_components.alpha_ems_manager.ems_plan_view import (
    LP_SERIES_KEYS,
    LpPlanView,
    lp_series_rows,
)
from custom_components.alpha_ems_manager.sensor import (
    SENSORS,
    UNRECORDED_ATTRIBUTES,
    AlphaEmsSensor,
    AlphaEmsUnrecordedSensor,
)

ANCHOR = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
ACTIONS = {"charge", "export", "curtail", "hold", "self_consume"}


class _Limits:
    def soc_for_energy(self, energy_kwh: float) -> float:
        return 100.0 * energy_kwh / 10.0

    def energy_for_soc(self, soc_percent: float) -> float:
        return soc_percent * 10.0 / 100.0


def _step(i: int) -> SimpleNamespace:
    charge = 1.0 if i % 4 == 0 else 0.0
    discharge = 0.8 if i % 4 == 2 else 0.0
    return SimpleNamespace(
        step=i,
        import_kwh=1.2 if charge else 0.1,
        export_kwh=0.0,
        charge_ac_kwh=charge,
        discharge_ac_kwh=discharge,
        pv_used_kwh=0.0,
        grid_charge_kwh=charge,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=2.0 + (i % 7) * 0.5,
        stored_energy_value_eur_kwh=0.1,
    )


def make_view(count: int) -> LpPlanView:
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(
            steps=tuple(_step(i) for i in range(count)), simultaneous_steps=()
        ),
        import_price=tuple(0.2512345 + 0.001 * (i % 9) for i in range(count)),
        export_price=tuple(0.0512345 + 0.001 * (i % 5) for i in range(count)),
        load_kwh=tuple(0.15 + 0.01 * (i % 6) for i in range(count)),
        pv_kwh=tuple(0.3 if 30 < i % 96 < 60 else 0.0 for i in range(count)),
        soc0_kwh=3.0,
    )


def fake_coordinator(view: LpPlanView | None) -> MagicMock:
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.lp_plan_view.return_value = view
    coord.display_plan_view.return_value = view
    coord.hold_not_executed_record = None
    coord.battery_plan = SimpleNamespace(state=SimpleNamespace(limits=_Limits()))
    coord.config = SimpleNamespace(allow_grid_charging=True)
    return coord


def description():
    return next(d for d in SENSORS if d.key == "lp_plan_series")


def attrs(view: LpPlanView | None) -> dict:
    return description().attributes_fn(fake_coordinator(view))


def test_a_192_step_plan_gives_192_rows_with_exactly_the_nineteen_keys():
    rows = lp_series_rows(make_view(192), _Limits())
    assert len(rows) == 192
    assert all(tuple(r) == LP_SERIES_KEYS and len(r) == 19 for r in rows)
    assert datetime.fromisoformat(rows[0]["start"]) == ANCHOR
    assert rows[0]["start"].endswith("+00:00")
    assert rows[1]["start"] == "2030-01-10T00:15:00+00:00"


def test_battery_kw_is_signed_and_action_is_a_rowspec_word():
    rows = lp_series_rows(make_view(8), _Limits())
    assert rows[0]["battery_kw"] == 4.0  # charging 1.0 kWh in 15 minutes
    assert rows[2]["action"] == "self_consume"
    assert rows[2]["battery_kw"] == -3.2  # the battery covers the house load
    assert rows[1]["battery_kw"] == 0.0
    assert rows[0]["soc_pct"] == 20.0 and rows[0]["soc_kwh"] == 2.0
    assert {r["action"] for r in rows} <= ACTIONS
    assert rows[0]["action"] == "charge"
    assert rows[0]["import_price"] == 0.25123


def test_the_entity_is_the_unrecorded_class_and_excludes_quarters():
    assert "quarters" in AlphaEmsUnrecordedSensor._unrecorded_attributes
    assert "quarters" in UNRECORDED_ATTRIBUTES
    assert issubclass(AlphaEmsUnrecordedSensor, AlphaEmsSensor)
    assert description().unrecorded is True
    entity = sensor_module.AlphaEmsUnrecordedSensor(
        MagicMock(entry=SimpleNamespace(entry_id="e", title="t")), description()
    )
    assert isinstance(entity, AlphaEmsUnrecordedSensor)


@pytest.mark.parametrize(("count", "total_limit"), [(192, 90000), (384, 180000)])
def test_recorded_attributes_fit_the_recorder_and_the_total_stays_bounded(
    count, total_limit
):
    full = attrs(make_view(count))
    recorded = {k: v for k, v in full.items() if k not in UNRECORDED_ATTRIBUTES}
    assert len(json.dumps(recorded, separators=(",", ":"))) < 16384
    assert len(json.dumps(full, separators=(",", ":"))) < total_limit
    assert full["plan_source"] == "lp" and full["basis"] == "lp_plan"
    assert full["step_minutes"] == 15
    assert "charging" in full["battery_kw_sign"]


def test_the_state_counts_the_quarters():
    assert description().value_fn(fake_coordinator(make_view(192))) == 192


def test_without_an_lp_view_the_state_is_unknown_and_quarters_empty():
    coord = fake_coordinator(None)
    assert description().value_fn(coord) is None
    assert description().attributes_fn(coord)["quarters"] == []


async def test_setup_creates_the_series_sensor_as_the_unrecorded_class(monkeypatch):
    # The steering texts need a real hass for the translation cache (#1248).
    monkeypatch.setattr(sensor_module, "async_load_steering_texts", AsyncMock())
    # The hass here is a mock with no registry; the orphan cleanup (#2075) is
    # tested elsewhere.
    monkeypatch.setattr(sensor_module, "remove_sensor_registry_entries", MagicMock())
    # Setup reads the entry's data and options for the shadow joint option
    # (#3597), as a real config entry always carries both.
    coord = MagicMock(
        entry=SimpleNamespace(entry_id="e", title="t", data={}, options={})
    )
    added: list = []
    await sensor_module.async_setup_entry(
        MagicMock(),
        SimpleNamespace(runtime_data=coord),
        lambda entities: added.extend(entities),
    )
    by_key = {e.entity_description.key: e for e in added}
    assert isinstance(by_key["lp_plan_series"], AlphaEmsUnrecordedSensor)
    assert type(by_key["control_state"]) is AlphaEmsSensor


def test_series_quarters_are_utc_with_offset_for_a_local_anchor():
    """#543: ``quarters[*].start`` is ISO UTC with +00:00 whatever the anchor zone."""
    import dataclasses
    import re
    from datetime import timedelta, timezone

    anchor = datetime(2030, 1, 10, 0, 0, tzinfo=timezone(timedelta(hours=2)))
    view = dataclasses.replace(make_view(8), anchor=anchor)
    rows = lp_series_rows(view, _Limits())
    assert len(rows) == 8
    pattern = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?\+00:00$")
    assert all(pattern.match(r["start"]) for r in rows)
    assert rows[0]["start"] == "2030-01-09T22:00:00+00:00"


def _reserve_coord(reserve) -> MagicMock:
    coord = fake_coordinator(make_view(8))
    coord.battery_plan = SimpleNamespace(
        state=SimpleNamespace(limits=_Limits()), reserve=reserve
    )
    return coord


@pytest.mark.parametrize(
    ("configured", "policy", "live", "write_floor", "source"),
    [
        (10.0, 11.0, 12.0, 13.0, "off"),
        (10.0, 14.0, 15.0, 16.0, "level"),
        (10.0, 17.0, 18.0, 30.0, "emergency"),
    ],
    ids=["reserve-off", "reserve-on-not-raised", "reserve-on-raised"],
)
def test_reserve_pct_is_the_write_floor_of_the_plan(
    configured, policy, live, write_floor, source
):
    """Three distinct values: only the write floor may reach the attribute."""
    reserve = SimpleNamespace(
        configured_min_soc_percent=configured,
        effective_min_soc_percent=policy,
        write_floor_percent=write_floor,
        rounded_write_floor_percent=write_floor + 1.0,
        source=source,
    )
    coord = _reserve_coord(reserve)
    # The live emergency-reserve decision (a fraction of capacity) differs too.
    coord.emergency_reserve = SimpleNamespace(current_reserve_frac=live / 100.0)
    out = description().attributes_fn(coord)
    assert out["reserve_pct"] == write_floor
    assert out["reserve_pct"] not in (policy, live)
    assert len(out["quarters"]) == 8


@pytest.mark.parametrize(
    ("configured", "effective", "discharge_floor", "source"),
    [
        (10.0, 10.0, None, "off"),
        (10.0, 10.0, 30.0, "level"),
        (10.0, 10.0, 24.0, "emergency"),
        (10.0, 24.0, 30.0, "emergency"),
    ],
    ids=["reserve-off", "reserve-on-not-raised", "reserve-on-raised", "floor-apart"],
)
def test_reserve_pct_is_the_floor_the_lp_plans_against(
    configured, effective, discharge_floor, source
):
    """With a real ``BatteryReserve``: the write floor, never the policy target."""
    reserve = BatteryReserve(
        configured_min_soc_percent=configured,
        effective_min_soc_percent=effective,
        source=source,
        discharge_floor_percent=discharge_floor,
    )
    expected = configured if discharge_floor is None else discharge_floor
    out = description().attributes_fn(_reserve_coord(reserve))
    assert out["reserve_pct"] == expected
    assert out["reserve_pct"] == reserve.write_floor_percent
    if discharge_floor is not None and discharge_floor != effective:
        assert out["reserve_pct"] != effective
    assert len(out["quarters"]) == 8


def test_reserve_pct_is_none_without_plan_or_reserve():
    coord = fake_coordinator(make_view(4))
    coord.battery_plan = None
    assert description().attributes_fn(coord)["reserve_pct"] is None
    assert description().attributes_fn(_reserve_coord(None))["reserve_pct"] is None
    assert attrs(make_view(4))["reserve_pct"] is None


def test_plan_reserve_attr_matches_the_emitted_key():
    from custom_components.alpha_ems_manager.dashboard import generator

    assert generator.PLAN_RESERVE_ATTR == "reserve_pct"
    assert generator.PLAN_RESERVE_ATTR in attrs(make_view(4))


def _plan_view(pattern: list[tuple[float, float, float]]) -> LpPlanView:
    """Steps from (charge, discharge, export) kWh triples."""
    steps = tuple(
        SimpleNamespace(
            step=i,
            import_kwh=c,
            export_kwh=e,
            charge_ac_kwh=c,
            discharge_ac_kwh=d,
            pv_used_kwh=0.0,
            grid_charge_kwh=c,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=3.0,
            stored_energy_value_eur_kwh=0.1,
        )
        for i, (c, d, e) in enumerate(pattern)
    )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        load_kwh=[0.5] * len(steps),
        pv_kwh=[0.0] * len(steps),
        import_price=[0.25] * len(steps),
        export_price=[0.05] * len(steps),
        soc0_kwh=3.0,
    )


def test_a_smoothed_hold_quarter_carries_zero_battery_power():
    # Charge / export / charge / export: dwell smoothing turns the middle two into
    # hold rows although the raw steps still move energy.
    rows = lp_series_rows(
        _plan_view([(1, 0, 0), (0, 1, 1), (1, 0, 0), (0, 1, 1)]), None
    )
    assert [r["action"] for r in rows] == ["charge", "hold", "hold", "export"]
    assert [r["battery_kw"] for r in rows] == [4.0, 0.0, 0.0, -4.0]


def test_self_consume_and_export_keep_their_power_while_hold_is_zero():
    rows = lp_series_rows(_plan_view([(0, 0.8, 0), (0, 0, 0), (0, 0.8, 0.5)]), None)
    assert [r["action"] for r in rows] == ["self_consume", "hold", "export"]
    assert [r["battery_kw"] for r in rows] == [-3.2, 0.0, -3.2]
    assert tuple(rows[0]) == LP_SERIES_KEYS
    assert rows[0]["soc_kwh"] == 3.0


def _advice_coordinator(view, *, own_mode=False, insight_action="discharge"):
    return SimpleNamespace(
        lp_plan_view=lambda: view,
        ems_live=SimpleNamespace(own_mode_active=own_mode),
        config=SimpleNamespace(allow_grid_charging=True),
        insight=SimpleNamespace(next_action=insight_action),
    )


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        ((0, 0.8, 0), "self_consume"),
        ((0, 0.8, 0.5), "discharge"),  # export row
        ((1, 0, 0), "charge"),
    ],
)
def test_next_action_follows_the_translated_head_row(head, expected, monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    coordinator = _advice_coordinator(_plan_view([head, (0, 0, 0)]))
    assert sensor_module._ng_next_action_value(coordinator) == expected


def test_next_action_reads_the_row_of_the_current_quarter(monkeypatch):
    # Head charges, quarter 1 is a smoothed hold (raw discharge), quarter 2
    # charges again and quarter 3 exports.
    view = _plan_view([(1, 0, 0), (0, 1, 1), (1, 0, 0), (0, 1, 1)])
    coordinator = _advice_coordinator(view, insight_action="charge")
    expected = {0: "charge", 20: "hold", 35: "hold", 50: "discharge"}
    for minute, action in expected.items():
        monkeypatch.setattr(
            sensor_module.dt_util, "utcnow", lambda m=minute: ANCHOR.replace(minute=m)
        )
        assert sensor_module._ng_next_action_value(coordinator) == action, minute
    # Past the horizon the last row holds; before the anchor the first row.
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR.replace(hour=5))
    assert sensor_module._ng_next_action_value(coordinator) == "discharge"
    monkeypatch.setattr(
        sensor_module.dt_util, "utcnow", lambda: ANCHOR.replace(year=2029)
    )
    assert sensor_module._ng_next_action_value(coordinator) == "charge"


def test_next_action_keeps_the_own_mode_guard_first():
    coordinator = _advice_coordinator(_plan_view([(1, 0, 0)]), own_mode=True)
    # While the LP does not steer the sensor reports ``native`` (#3565); the
    # plan row (charge here) never leaks through.
    assert sensor_module._ng_next_action_value(coordinator) == "native"


def test_next_action_falls_back_to_the_insight_without_a_plan_view():
    coordinator = _advice_coordinator(None, insight_action="charge")
    coordinator.insight = SimpleNamespace(next_action="charge")
    assert sensor_module._ng_next_action_value(coordinator) == "charge"


def test_current_row_action_reads_the_smoothed_row(monkeypatch):
    view = _plan_view([(1, 0, 0), (0, 1, 1), (1, 0, 0), (0, 1, 1)])
    coordinator = _advice_coordinator(view)
    monkeypatch.setattr(
        sensor_module.dt_util, "utcnow", lambda: ANCHOR.replace(minute=20)
    )
    # Step 1 is a discharge in the raw plan but a smoothed hold row.
    assert sensor_module._lp_current_row_action(coordinator) == "idle"
    monkeypatch.setattr(
        sensor_module.dt_util, "utcnow", lambda: ANCHOR.replace(minute=50)
    )
    assert sensor_module._lp_current_row_action(coordinator) == "export"


def _ceiling_view(kw: float, count: int = 4) -> LpPlanView:
    """Charge quarters at ``kw`` (an admitted charge), invented data."""
    view = make_view(count)
    steps = tuple(
        SimpleNamespace(
            **{**vars(s), "charge_ac_kwh": kw * 0.25, "discharge_ac_kwh": 0.0}
        )
        for s in view.plan.steps
    )
    return LpPlanView(
        **{
            **{f: getattr(view, f) for f in view.__dataclass_fields__},
            "plan": SimpleNamespace(steps=steps, simultaneous_steps=()),
        }
    )


def test_charge_ceiling_report_flags_quarters_at_or_above_the_ceiling():
    from custom_components.alpha_ems_manager.ems_plan_view import (
        charge_ceiling_report,
    )

    view = _ceiling_view(9.5)
    report = charge_ceiling_report(view, 9.5)
    assert report["quarters_at_ceiling"] == 4
    assert report["ceiling_kw"] == 9.5
    assert report["starts"][0] == "2030-01-10T00:00:00+00:00"
    assert charge_ceiling_report(view, 9.6)["quarters_at_ceiling"] == 0
    # A hold quarter carries no admitted charge, whatever its energy says.
    held = charge_ceiling_report(view, 9.5, allow_grid_charging=False)
    assert held["quarters_at_ceiling"] <= 4
    assert charge_ceiling_report(None, 9.5)["quarters_at_ceiling"] == 0
    assert charge_ceiling_report(view, None)["ceiling_kw"] is None


def test_series_rows_are_unchanged_and_feed_the_sensor_with_the_margin_applied():
    """AC-6: real ``lp_series_rows`` rows of a margin-capped plan reach the sensor."""
    view = _ceiling_view(9.5)
    rows = lp_series_rows(view, _Limits())
    assert all(tuple(r) == LP_SERIES_KEYS for r in rows)
    assert {r["battery_kw"] for r in rows} == {9.5}
    out = attrs(view)
    assert out["quarters"] == rows


# --- natural self-consumption quarters (#2483, after #2481) ---

_NATURAL_BAT = BatterySpec(
    capacity_kwh=10.0, bands=(EfficiencyBand(5.0, 0.95, 0.95),), standby_kw=0.04
)
#: (load, pv, SoC) kWh per quarter: deficit, surplus, then a hold at the floor.
_NATURAL_CASES = ((1.0, 0.2, 5.0), (0.1, 0.6, 5.0), (0.0, 0.0, 1.0))


def natural_view() -> LpPlanView:
    """A synthetic LP result whose quarters carry the natural flows (real model)."""
    steps = []
    for i, (load, pv, soc) in enumerate(_NATURAL_CASES):
        nat = natural_quarter(
            load_kwh=load,
            pv_kwh=pv,
            soc_kwh=soc,
            floor_kwh=1.0,
            ceiling_kwh=9.0,
            standby_kw=0.04,
            step_h=0.25,
            charge_segments=_NATURAL_BAT.charge_segments(0.25),
            discharge_segments=_NATURAL_BAT.discharge_segments(0.25),
        )
        steps.append(
            SimpleNamespace(
                step=i,
                import_kwh=nat.import_kwh,
                export_kwh=nat.export_kwh,
                charge_ac_kwh=nat.charge_ac_kwh,
                discharge_ac_kwh=nat.discharge_ac_kwh,
                pv_used_kwh=min(pv, load + nat.charge_ac_kwh),
                grid_charge_kwh=0.0,  # PV-sourced charge, never a grid purchase
                curtailed_kwh=0.0,
                spill_kwh=0.0,
                soc_kwh=nat.end_soc_kwh,
                stored_energy_value_eur_kwh=0.1,
            )
        )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=tuple(steps), simultaneous_steps=()),
        load_kwh=[c[0] for c in _NATURAL_CASES],
        pv_kwh=[c[1] for c in _NATURAL_CASES],
        import_price=[0.25] * 3,
        export_price=[0.05] * 3,
        soc0_kwh=5.0,
    )


def test_natural_deficit_quarter_is_self_consume_with_negative_power():
    deficit = lp_series_rows(natural_view(), None)[0]
    assert deficit["action"] == "self_consume"
    assert deficit["battery_kw"] < 0
    assert deficit["import_kw"] == 0.0


def test_natural_surplus_charges_without_import_and_floor_quarter_holds():
    _, surplus, floor = lp_series_rows(natural_view(), None)
    assert surplus["action"] == "charge"
    assert surplus["battery_kw"] > 0
    assert surplus["import_kw"] == 0.0
    assert floor["action"] == "hold"
    assert floor["battery_kw"] == 0.0


def _natural_coordinator(minute: int, monkeypatch):
    monkeypatch.setattr(
        sensor_module.dt_util, "utcnow", lambda: ANCHOR.replace(minute=minute)
    )
    coord = fake_coordinator(natural_view())
    coord.battery_plan = SimpleNamespace(state=SimpleNamespace(limits=_Limits()))
    return coord


def test_sensor_series_reads_the_natural_rows(monkeypatch):
    coord = _natural_coordinator(0, monkeypatch)
    rows = sensor_module._lp_series(coord)
    assert [r["action"] for r in rows] == ["self_consume", "charge", "hold"]
    assert all(r["soc_pct"] is not None for r in rows)
    assert description().attributes_fn(coord)["quarters"] == rows


def test_sensor_current_quarter_helpers_read_the_natural_rows(monkeypatch):
    # Deficit quarter: the display power is the real (negative) discharge.
    coord = _natural_coordinator(0, monkeypatch)
    assert sensor_module._self_consume_power_kw(coord) < 0
    # Surplus quarter (no command) and the hold at the floor: no self-consume power.
    for minute in (20, 35):
        coord = _natural_coordinator(minute, monkeypatch)
        assert sensor_module._self_consume_power_kw(coord) is None


def test_next_action_attribute_carries_the_planned_kw_of_a_self_consume_row(
    monkeypatch,
):
    # Real lp_series_rows output through the sensor description.
    coord = _natural_coordinator(0, monkeypatch)
    assert sensor_module._ng_next_action_value(coord) == "self_consume"
    attrs = sensor_module._ng_next_action_attributes(coord)
    assert attrs["planned_battery_kw"] < 0
    for minute in (20, 35):
        coord = _natural_coordinator(minute, monkeypatch)
        assert sensor_module._ng_next_action_value(coord) != "self_consume"
        assert sensor_module._ng_next_action_attributes(coord) == {
            "planned_battery_kw": None,
            "held_at_reserve": False,
            "recovery": False,
            "recovery_reason": None,
            "readback_age_s": None,
        }


def test_zero_power_actions_stay_hold_only():
    from custom_components.alpha_ems_manager import ems_plan_view

    assert {"hold"} == ems_plan_view._ZERO_POWER_ACTIONS


# --- P-1335: a hold row that is not executed is modelled as self_consume ---------


def _hold_view(load_kwh: float = 0.5, pv_kwh: float = 0.0) -> LpPlanView:
    """Three all-zero (hold) quarters with a chosen house load and PV."""
    view = _plan_view([(0, 0, 0)] * 3)
    view.load_kwh[:] = [load_kwh] * 3
    view.pv_kwh[:] = [pv_kwh] * 3
    return view


def _record(start: str, decision: str = "model_self_consume"):
    from custom_components.alpha_ems_manager.ems_plan_view import (
        HoldExecutionRecord,
    )

    return HoldExecutionRecord(quarter_start=start, decision=decision, reason="r")


START0 = "2030-01-10T00:00:00+00:00"


def test_modelled_hold_row_becomes_self_consume_with_native_discharge():
    # load 2.0 kW, pv 0.4 kW, cap 3 kW -> -1.6 ; cap 1 kW -> -1.0 ; pv > load -> 0
    for load, pv, cap, expected in [
        (0.5, 0.1, 3.0, -1.6),
        (0.5, 0.1, 1.0, -1.0),
        (0.1, 0.5, 3.0, 0.0),
    ]:
        rows = lp_series_rows(
            _hold_view(load, pv),
            None,
            hold_execution=_record(START0),
            max_discharge_kw=cap,
        )
        assert rows[0]["action"] == "self_consume"
        assert rows[0]["battery_kw"] == expected
        assert rows[0]["house_load_kw"] == round(load * 4, 3)


@pytest.mark.parametrize(
    "record",
    [
        None,
        _record(START0, "write_hold"),
        _record("2030-01-09T23:45:00Z"),
        _record("2030-01-10T00:15:00+00:00"),
    ],
)
def test_unmodelled_hold_row_stays_hold_at_zero_kw(record):
    rows = lp_series_rows(
        _hold_view(), None, hold_execution=record, max_discharge_kw=3.0
    )
    # The first quarter is never modelled by these records.
    assert rows[0]["action"] == "hold"
    assert rows[0]["battery_kw"] == 0.0
    if record is not None and record.quarter_start.endswith("00:15:00+00:00"):
        assert rows[1]["action"] == "self_consume"  # only the record's own quarter
    else:
        assert [r["action"] for r in rows] == ["hold"] * 3
        assert [r["battery_kw"] for r in rows] == [0.0] * 3


def test_only_the_current_quarter_is_modelled():
    rows = lp_series_rows(
        _hold_view(), None, hold_execution=_record(START0), max_discharge_kw=3.0
    )
    assert [r["action"] for r in rows] == ["self_consume", "hold", "hold"]
    assert [r["battery_kw"] for r in rows[1:]] == [0.0, 0.0]


@pytest.mark.parametrize("cap", [None, 0.0, -1.0, float("nan"), float("inf")])
def test_modelled_hold_without_a_usable_discharge_cap_stays_hold(cap):
    rows = lp_series_rows(
        _hold_view(), None, hold_execution=_record(START0), max_discharge_kw=cap
    )
    assert rows[0]["action"] == "hold"
    assert rows[0]["battery_kw"] == 0.0


def _modelled_coordinator(view, record, cap=3.0):
    coord = _advice_coordinator(view)
    coord.hold_execution_record = record
    coord.config = SimpleNamespace(
        allow_grid_charging=True, battery_max_discharge_kw=cap
    )
    coord.display_plan_view = lambda: view
    coord.battery_plan = None
    return coord


def test_next_action_and_planned_kw_follow_the_modelled_row(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    view = _hold_view(0.5, 0.1)
    coord = _modelled_coordinator(view, _record(START0))
    assert sensor_module._ng_next_action_value(coord) == "self_consume"
    attrs = sensor_module._ng_next_action_attributes(coord)
    assert attrs["planned_battery_kw"] == -1.6
    assert sensor_module._lp_series(coord)[0]["action"] == "self_consume"
    for record in (
        None,
        _record(START0, "write_hold"),
        _record("2030-01-09T23:45:00Z"),
    ):
        coord = _modelled_coordinator(view, record)
        assert sensor_module._ng_next_action_value(coord) == "hold"
        assert sensor_module._ng_next_action_attributes(coord) == {
            "planned_battery_kw": None,
            "held_at_reserve": False,
            "recovery": False,
            "recovery_reason": None,
            "readback_age_s": None,
        }


def test_sub_minimum_export_is_self_consume_with_its_reason():
    # (charge, discharge, export): 0.02 kWh export is below the 0.025 minimum.
    view = _plan_view([(0, 0.8, 0.02), (0, 0.8, 0.5), (0, 0.8, 0.025)])
    rows = lp_series_rows(view, None)
    assert [r["action"] for r in rows] == ["self_consume", "export", "export"]
    assert [r["reason"] for r in rows] == ["below_minimum_delivery", None, None]
    assert rows[0]["battery_kw"] == -3.2
    # Execution rows are unchanged.
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        plan_to_quarter_rows,
    )

    q = plan_to_quarter_rows(view.plan, view.anchor, True)
    assert (q[0].action, q[0].not_executable) == ("export", "below_minimum_delivery")
    assert (q[1].action, q[1].not_executable) == ("export", None)


def test_sub_minimum_export_current_quarter_gives_negative_self_consume_kw(
    monkeypatch,
):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    coord = fake_coordinator(_plan_view([(0, 0.8, 0.02)]))
    assert sensor_module._self_consume_power_kw(coord) == -3.2


def _charge_hold_charge_view(kwh: list[float]) -> LpPlanView:
    """A grid-charge plan whose LP SoC rises on every non-zero charge step."""
    soc = 3.0
    steps = []
    for i, c in enumerate(kwh):
        soc += c * 0.95
        steps.append(
            SimpleNamespace(
                step=i,
                import_kwh=c + 0.1,
                export_kwh=0.0,
                charge_ac_kwh=c,
                discharge_ac_kwh=0.0,
                pv_used_kwh=0.0,
                grid_charge_kwh=c,
                curtailed_kwh=0.0,
                spill_kwh=0.0,
                soc_kwh=soc,
                stored_energy_value_eur_kwh=0.1,
            )
        )
    n = len(steps)
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=tuple(steps), simultaneous_steps=()),
        import_price=(0.2,) * n,
        export_price=(0.05,) * n,
        load_kwh=(0.1,) * n,
        pv_kwh=(0.0,) * n,
        soc0_kwh=3.0,
    )


@pytest.mark.parametrize(
    "kwh",
    [
        [0, 2.5, 0, 2.5, 2.5, 0, 0, 2.5, 2.5],
        [2.5, 0, 2.5, 0, 2.5, 0, 2.5],
        [0, 0, 2.5, 0, 2.5, 2.5, 0, 2.5],
    ],
)
def test_rising_soc_hold_row_always_has_a_reason(kwh):
    """#2954: a planned SoC rise never shows as a 0 kW hold without a reason."""
    from custom_components.alpha_ems_manager.ems_plan_view import charge_ceiling_report

    view = _charge_hold_charge_view(kwh)
    rows = lp_series_rows(view, None)
    prev = view.soc0_kwh
    smoothed = 0
    for row in rows:
        if row["battery_kw"] == 0 and row["reason"] == "battery_dwell_smoothed":
            # #3058: the smoothed row is flat in SoC; the reason explains it.
            assert row["action"] == "hold"
            assert row["soc_kwh"] == pytest.approx(prev, abs=1e-3)
            smoothed += 1
        elif row["soc_kwh"] > prev + 1e-9 and row["battery_kw"] == 0:
            assert row["reason"] is not None
            assert row["action"] != "charge"
        prev = row["soc_kwh"]
    assert smoothed >= 1
    # The ceiling counts exactly the rows still shown as charge.
    report = charge_ceiling_report(view, 9.0)
    charge_starts = [r["start"] for r in rows if r["action"] == "charge"]
    assert report["starts"] == charge_starts


# --- #3058: rewritten rows stay internally consistent -----------------------------


def _flow_ok(row: dict, h: float = 0.25) -> None:
    net = row["house_load_kw"] - row["pv_kw"] + row["battery_kw"]
    assert row["import_kw"] == pytest.approx(max(net, 0.0), abs=2e-3)
    assert row["export_kw"] == pytest.approx(max(-net, 0.0), abs=2e-3)


def test_smoothed_hold_row_has_zero_battery_house_net_grid_and_flat_soc():
    view = _plan_view([(1, 0, 0), (0, 1, 1), (1, 0, 0), (0, 1, 1)])
    view = replace(view, soc0_kwh=3.0)
    rows = lp_series_rows(view, _Limits())
    assert rows[1]["action"] == "hold" and rows[1]["reason"] == "battery_dwell_smoothed"
    assert rows[1]["battery_kw"] == 0.0
    assert rows[1]["import_kw"] == 2.0  # load 2 kW, pv 0
    assert rows[1]["export_kw"] == 0.0
    assert rows[1]["soc_kwh"] == 3.0  # step 0 ends at 3.0
    assert rows[1]["soc_pct"] == 30.0
    _flow_ok(rows[1])
    # unrewritten rows keep the step values
    assert rows[0]["import_kw"] == 4.0 and rows[3]["export_kw"] == 4.0


def test_overlay_row_soc_and_grid_follow_the_modelled_discharge():
    view = _hold_view(0.5, 0.1)
    view = replace(view, soc0_kwh=5.0)
    rows = lp_series_rows(
        view, _Limits(), hold_execution=_record(START0), max_discharge_kw=3.0
    )
    r = rows[0]
    assert r["battery_kw"] == -1.6
    assert r["soc_kwh"] == round(5.0 - 1.6 * 0.25, 3)
    assert r["soc_pct"] == pytest.approx(46.0)
    assert r["import_kw"] == 0.0 and r["export_kw"] == 0.0
    _flow_ok(r)
    # capped discharge: the rest of the house load comes from the grid
    rows = lp_series_rows(
        view, _Limits(), hold_execution=_record(START0), max_discharge_kw=1.0
    )
    assert rows[0]["import_kw"] == 0.6
    _flow_ok(rows[0])


def test_overlay_wins_over_dwell_smoothing():
    view = _plan_view([(1, 0, 0), (0, 1, 1), (1, 0, 0), (0, 1, 1)])
    rows = lp_series_rows(
        view,
        _Limits(),
        hold_execution=_record("2030-01-10T00:15:00+00:00"),
        max_discharge_kw=3.0,
    )
    assert rows[1]["action"] == "self_consume"
    assert rows[1]["battery_kw"] == -2.0
    assert rows[1]["soc_kwh"] == round(3.0 - 2.0 * 0.25, 3)
    _flow_ok(rows[1])


def test_k0_overlay_never_ends_below_the_executed_floor():
    view = _hold_view(2.0, 0.0)  # 8 kW load, step soc 3.0 but soc0 4.0
    view = replace(view, soc0_kwh=1.5)
    rows = lp_series_rows(
        view,
        _Limits(),
        hold_execution=_record(START0),
        max_discharge_kw=10.0,
        executed_floor_percent=10.0,
    )
    assert rows[0]["action"] == "self_consume"
    assert rows[0]["soc_kwh"] >= 1.0 - 1e-6
    assert rows[0]["soc_kwh"] == pytest.approx(1.0, abs=1e-3)
    _flow_ok(rows[0])


def test_floor_hold_row_is_consistent_and_limits_none_gives_no_soc_pct():
    view = _hold_view(0.5, 0.0)
    view = replace(view, soc0_kwh=1.0)
    rows = lp_series_rows(
        view,
        _Limits(),
        hold_execution=_record(START0),
        max_discharge_kw=3.0,
        executed_floor_percent=10.0,
    )
    assert rows[0]["reason"] == "reserve_floor_hold"
    assert rows[0]["soc_kwh"] == 1.0 and rows[0]["import_kw"] == 2.0
    rows = lp_series_rows(
        _hold_view(0.5, 0.1), None, hold_execution=_record(START0), max_discharge_kw=3.0
    )
    assert rows[0]["soc_pct"] is None
    _flow_ok(rows[0])


def _golden_view() -> LpPlanView:
    """Charge, self_consume, plain hold, export, plain hold: no rewritten row."""
    base = _plan_view([(1, 0, 0), (0, 0.8, 0), (0, 0, 0), (0, 1, 0.9), (0, 0, 0)])
    socs = (3.4, 2.6, 2.6, 1.7, 1.7)
    steps = tuple(
        SimpleNamespace(**{**vars(st), "soc_kwh": soc, "import_kwh": imp})
        for st, soc, imp in zip(
            base.plan.steps, socs, (1.3, 0.1, 0.0, 0.0, 0.0), strict=True
        )
    )
    plan = SimpleNamespace(steps=steps, simultaneous_steps=())
    return replace(base, plan=plan)


def test_unrewritten_rows_are_identical_to_the_pre_change_output():
    """Golden values taken from the output before #3058 (same fixture)."""
    rows = lp_series_rows(_golden_view(), _Limits())
    assert [r["action"] for r in rows] == [
        "charge",
        "self_consume",
        "hold",
        "export",
        "hold",
    ]
    golden = [
        # soc_pct, soc_kwh, battery_kw, import_kw, export_kw
        (34.0, 3.4, 4.0, 5.2, 0.0),
        (26.0, 2.6, -3.2, 0.4, 0.0),
        (26.0, 2.6, 0.0, 0.0, 0.0),
        (17.0, 1.7, -4.0, 0.0, 3.6),
        (17.0, 1.7, 0.0, 0.0, 0.0),
    ]
    got = [
        (r["soc_pct"], r["soc_kwh"], r["battery_kw"], r["import_kw"], r["export_kw"])
        for r in rows
    ]
    assert got == golden
    assert [r["reason"] for r in rows] == [
        None,
        "lp_self_consume",
        "lp_no_charge",
        None,
        "lp_no_charge",
    ]


def _smoothed_and_overlaid_rows() -> list[dict]:
    view = _plan_view([(1, 0, 0), (0, 1, 1), (1, 0, 0), (0, 1, 1)])
    return lp_series_rows(
        view,
        _Limits(),
        hold_execution=_record("2030-01-10T00:30:00+00:00"),
        max_discharge_kw=3.0,
    )


def test_real_rows_with_a_smoothed_and_an_overlaid_quarter_are_consistent():
    rows = _smoothed_and_overlaid_rows()
    assert [r["action"] for r in rows] == ["charge", "hold", "self_consume", "export"]
    assert all(tuple(r) == LP_SERIES_KEYS for r in rows)
    assert rows[1]["reason"] == "battery_dwell_smoothed"
    for r in rows[1:3]:
        _flow_ok(r)


# --- #3107: reserve-covered hold and the SoC carry into the following rows ------


def _carry_view(socs=(3.0, 3.0, 3.5, 3.5, 4.0), soc0=5.0) -> LpPlanView:
    view = _plan_view([(0, 0, 0)] * len(socs))
    for step, soc in zip(view.plan.steps, socs, strict=True):
        step.soc_kwh = soc
    view.load_kwh[:] = [0.5] * len(socs)
    view.pv_kwh[:] = [0.1] * len(socs)
    return replace(view, soc0_kwh=soc0)


def _carry_rows(view, reserve, cap=3.0):
    return lp_series_rows(
        view,
        _Limits(),
        hold_execution=_record(START0),
        max_discharge_kw=cap,
        effective_reserve_percent=reserve,
    )


def test_reserve_at_or_above_the_start_soc_holds_row_zero_at_zero_kw():
    view = _carry_view()  # start 5.0 kWh = 50 %
    for reserve in (50.0, 60.0):
        rows = _carry_rows(view, reserve)
        r = rows[0]
        assert (r["action"], r["battery_kw"], r["reason"]) == (
            "hold",
            0.0,
            "reserve_hold",
        )
        assert r["soc_kwh"] == 5.0
        _flow_ok(r)
        # Rows 1..n: shift by the row-0 deviation from the LP step soc.
        for k in range(1, len(rows)):
            assert rows[k]["soc_kwh"] == round(view.plan.steps[k].soc_kwh + 2.0, 3)


def test_reserve_below_the_start_soc_keeps_the_modelled_discharge_and_carries():
    view = _carry_view()
    rows = _carry_rows(view, 49.0)
    assert (rows[0]["action"], rows[0]["reason"]) == (
        "self_consume",
        "self_consume_estimate",
    )
    assert rows[0]["battery_kw"] == -1.6
    end0 = 5.0 - 1.6 * 0.25
    delta = end0 - 3.0
    plain = lp_series_rows(view, _Limits())
    for k in range(1, len(rows)):
        assert rows[k]["soc_kwh"] == round(view.plan.steps[k].soc_kwh + delta, 3)
        # AC-1: the row-to-row SoC difference is the LP step's own.
        diff = rows[k]["soc_kwh"] - rows[k - 1]["soc_kwh"]
        lp_diff = view.plan.steps[k].soc_kwh - view.plan.steps[k - 1].soc_kwh
        assert diff == pytest.approx(lp_diff, abs=2e-3)
        for key in ("action", "battery_kw", "import_kw", "export_kw"):
            assert rows[k][key] == plain[k][key]
        assert rows[k]["action"] == "hold"


def test_no_reserve_keeps_the_overlay_and_only_adds_the_estimate_reason():
    rows = _carry_rows(_carry_view(), None)
    assert rows[0]["action"] == "self_consume"
    assert rows[0]["reason"] == "self_consume_estimate"


def test_series_without_a_rewrite_is_identical_with_or_without_a_reserve():
    view = _carry_view()
    plain = lp_series_rows(view, _Limits())
    assert lp_series_rows(view, _Limits(), effective_reserve_percent=80.0) == plain
    assert [r["soc_kwh"] for r in plain] == [3.0, 3.0, 3.5, 3.5, 4.0]


def test_a_shifted_row_is_limited_in_power_not_clamped_in_soc():
    # Row 0 raises the LP soc by a large offset; the later LP rise hits 100 %.
    view = _carry_view(socs=(1.0, 1.0, 5.0, 5.0, 5.0), soc0=9.0)
    rows = lp_series_rows(
        view,
        _Limits(),
        hold_execution=_record(START0),
        max_discharge_kw=0.0,  # no cap: row 0 stays hold, no shift
    )
    assert [r["soc_kwh"] for r in rows] == [1.0, 1.0, 5.0, 5.0, 5.0]
    rows = _carry_rows(view, 10.0)  # discharge -> delta = 9 - 0.4 - 1.0 = 7.6
    socs = [r["soc_kwh"] for r in rows]
    assert socs[1] == 8.6
    # LP soc 5.0 + 7.6 would pass the 10 kWh maximum with no power behind it:
    # the row keeps its 0 kW and the SoC follows the power, not the shift.
    assert socs == [8.6, 8.6, 8.6, 8.6, 8.6]
    assert all(r["battery_kw"] == 0.0 for r in rows[1:])
    for prev, row in pairwise(rows):
        assert row["soc_kwh"] - prev["soc_kwh"] == pytest.approx(
            row["battery_kw"] * 0.25, abs=2e-3
        )


def test_a_charge_row_is_limited_to_the_energy_up_to_the_maximum():
    view = _plan_view([(0, 0, 0), (1.0, 0, 0), (1.0, 0, 0)])
    for step, soc in zip(view.plan.steps, (1.0, 2.0, 3.0), strict=True):
        step.soc_kwh = soc
    view = replace(view, soc0_kwh=9.0)
    rows = lp_series_rows(
        view, _Limits(), hold_execution=_record(START0), max_discharge_kw=3.0
    )
    # Row 0 is the -2 kW overlay (soc 8.5, shift +7.5); row 1 charges 4 kW.
    assert [r["soc_kwh"] for r in rows] == [8.5, 9.5, 10.0]
    assert [r["battery_kw"] for r in rows] == [-2.0, 4.0, 2.0]
    for prev, row in pairwise([{"soc_kwh": 9.0}, *rows]):
        assert row["soc_kwh"] - prev["soc_kwh"] == pytest.approx(
            row["battery_kw"] * 0.25, abs=2e-3
        )
    _flow_ok(rows[2])  # the limited row


# --- #3300: SoC and battery_kw agree on every row -----------------------------

_FLOOR_CASES = [
    # (emergency reserve, policy floor, write floor, effective reserve)
    ("off", 15.0, 41.0, None),
    ("on-not-raised", 15.0, 41.0, 30.0),
    ("on-raised", 40.0, 60.0, 60.0),
]


def _pinned_view(write_floor: float):
    """A floor-hold row followed by four 1.6 kW LP discharge rows."""
    floor = write_floor * 0.1  # _Limits: 10 kWh
    view = _plan_view([(0, 0, 0)] + [(0, 0.4, 0)] * 4)
    lp_socs = (floor + 1.0, floor + 0.6, floor + 0.2, floor - 0.2, floor - 0.6)
    for step, soc in zip(view.plan.steps, lp_socs, strict=True):
        step.soc_kwh = soc
    return replace(view, soc0_kwh=floor + 0.1), floor


def _assert_chained(rows, soc0, h=0.25):
    prev = soc0
    for row in rows:
        assert row["soc_kwh"] - prev == pytest.approx(row["battery_kw"] * h, abs=2e-3)
        _flow_ok(row)
        prev = row["soc_kwh"]


@pytest.mark.parametrize(("emergency", "policy", "write", "reserve"), _FLOOR_CASES)
def test_soc_pinned_at_the_floor_never_shows_discharge(
    emergency, policy, write, reserve
):
    view, floor = _pinned_view(write)
    rows = lp_series_rows(
        view,
        _Limits(),
        hold_execution=_record(START0),
        max_discharge_kw=3.0,
        effective_reserve_percent=reserve,
        executed_floor_percent=write,  # never the policy floor
    )
    assert rows[0]["action"] == "hold" and rows[0]["reason"] == "reserve_floor_hold"
    _assert_chained(rows, view.soc0_kwh)
    for prev_soc, row in zip(
        [view.soc0_kwh] + [r["soc_kwh"] for r in rows], rows, strict=False
    ):
        assert row["soc_kwh"] >= floor - 2e-3
        if prev_soc <= floor + 2e-3:
            assert row["battery_kw"] >= 0.0
    # Row 1 still discharges the 0.1 kWh above the floor, limited from -1.6 kW.
    assert rows[1]["action"] == "self_consume"
    assert rows[1]["battery_kw"] == pytest.approx(-0.4, abs=2e-3)
    assert rows[1]["import_kw"] == pytest.approx(1.6, abs=2e-3)
    assert rows[1]["soc_kwh"] == pytest.approx(floor, abs=2e-3)
    # Rows at the floor are held at 0 kW, not self_consume with a negative power.
    for row in rows[2:]:
        assert (row["action"], row["battery_kw"]) == ("hold", 0.0)
        assert row["reason"] == "reserve_floor_hold"
        assert row["import_kw"] == pytest.approx(2.0)
    assert policy != write  # the floor test sets the two floors apart


def test_rows_without_a_rewrite_are_unchanged_by_the_limit():
    view = _carry_view(socs=(3.0, 3.0, 3.5, 3.5, 4.0), soc0=3.0)
    plain = lp_series_rows(view, _Limits(), executed_floor_percent=41.0)
    assert [r["soc_kwh"] for r in plain] == [3.0, 3.0, 3.5, 3.5, 4.0]
    assert [r["action"] for r in plain] == ["hold"] * 5


@pytest.mark.parametrize(("emergency", "policy", "write", "reserve"), _FLOOR_CASES)
def test_a_limited_row_matches_the_old_output_where_the_limit_does_not_bind(
    emergency, policy, write, reserve
):
    # Plenty of energy above the floor: every row keeps the LP power and the
    # shifted SoC, as before the change.
    floor = write * 0.1
    view = _plan_view([(0, 0, 0)] + [(0, 0.1, 0)] * 3)
    for step, soc in zip(view.plan.steps, (9.0, 8.9, 8.8, 8.7), strict=True):
        step.soc_kwh = soc
    view = replace(view, soc0_kwh=floor + 3.0)
    rows = lp_series_rows(
        view,
        _Limits(),
        hold_execution=_record(START0),
        max_discharge_kw=3.0,
        effective_reserve_percent=reserve,
        executed_floor_percent=write,
    )
    delta = rows[0]["soc_kwh"] - 9.0
    assert [r["battery_kw"] for r in rows[1:]] == [-0.4, -0.4, -0.4]
    assert [r["action"] for r in rows[1:]] == ["self_consume"] * 3
    assert [r["soc_kwh"] for r in rows[1:]] == pytest.approx(
        [8.9 + delta, 8.8 + delta, 8.7 + delta], abs=1e-3
    )


@pytest.mark.parametrize(
    ("emergency", "raised", "policy_floor", "target"),
    [
        ("off", False, 20.0, 15.0),
        ("on", False, 20.0, 30.0),
        ("on", True, 20.0, 60.0),
    ],
)
def test_the_sensor_reserve_reads_target_pct_not_the_policy_floor(
    monkeypatch, emergency, raised, policy_floor, target
):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    view = _carry_view()  # row 0 starts at 50 %
    coord = _modelled_coordinator(view, _record(START0))
    coord.battery_plan = SimpleNamespace(
        state=SimpleNamespace(limits=_Limits()),
        reserve=SimpleNamespace(
            effective_min_soc_percent=policy_floor,
            rounded_write_floor_percent=5.0,
        ),
    )
    coord.backup_reserve = SimpleNamespace(target_pct=target)
    assert sensor_module._realised_reserve_percent(coord) == target
    covered = target >= 50.0
    row = sensor_module._lp_series(coord)[0]
    assert row["reason"] == ("reserve_hold" if covered else "self_consume_estimate")
    power = sensor_module._self_consume_power_kw(coord)
    assert power == (None if covered else -1.6)
    # The policy floor alone (below the start soc) never covers the row.
    coord.backup_reserve = SimpleNamespace(target_pct=None)
    assert sensor_module._realised_reserve_percent(coord) is None
    assert sensor_module._lp_series(coord)[0]["reason"] == "self_consume_estimate"


@pytest.mark.parametrize(
    ("emergency", "write_floor"), [("off", 30.0), ("on", 30.0), ("raised", 45.0)]
)
@pytest.mark.parametrize(
    ("readback", "last_level", "target", "reason", "power"),
    [
        (60.0, 20.0, 20.0, "reserve_hold", None),  # read-back wins
        (None, 60.0, 20.0, "reserve_hold", None),  # last written level
        (None, None, 60.0, "reserve_hold", None),  # target_pct
        (20.0, 60.0, 60.0, "self_consume_estimate", -1.6),  # low read-back wins
    ],
)
def test_the_series_reason_reads_the_realised_reserve_in_every_reserve_state(
    monkeypatch, emergency, write_floor, readback, last_level, target, reason, power
):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    coord = _modelled_coordinator(_carry_view(), _record(START0))  # starts at 50 %
    coord.battery_plan = SimpleNamespace(
        state=SimpleNamespace(limits=_Limits()),
        reserve=SimpleNamespace(
            effective_min_soc_percent=15.0,
            rounded_write_floor_percent=write_floor,
        ),
    )
    coord.backup_reserve = SimpleNamespace(
        readback_pct=readback,
        _real=SimpleNamespace(last_level=last_level),
        target_pct=target,
    )
    assert sensor_module._lp_series(coord)[0]["reason"] == reason
    assert sensor_module._self_consume_power_kw(coord) == power


# --- #3102: the series is built once per distinct set of inputs ---------------


@pytest.fixture
def spy(monkeypatch):
    calls = []
    real = sensor_module.lp_series_rows

    def wrapper(*args, **kwargs):
        calls.append((args, kwargs))
        return real(*args, **kwargs)

    monkeypatch.setattr(sensor_module, "lp_series_rows", wrapper)
    return calls


def _read(coord):
    d = description()
    return d.value_fn(coord), d.attributes_fn(coord)


def test_repeated_reads_build_the_rows_once(spy):
    coord = fake_coordinator(make_view(8))
    for _ in range(3):
        _read(coord)
    assert len(spy) == 1


def test_a_new_plan_view_rebuilds_once_and_reflects_the_view(spy):
    coord = fake_coordinator(make_view(8))
    _read(coord)
    coord.display_plan_view.return_value = make_view(12)
    state, attributes = _read(coord)
    _read(coord)
    assert len(spy) == 2
    assert state == 12
    assert len(attributes["quarters"]) == 12


def _change_limits(coord):
    coord.battery_plan = SimpleNamespace(state=SimpleNamespace(limits=_Limits2()))


class _Limits2(_Limits):
    def soc_for_energy(self, energy_kwh: float) -> float:
        return 90.0 * energy_kwh / 10.0


def _change_grid(coord):
    coord.config = SimpleNamespace(allow_grid_charging=False)


def _change_hold(coord):
    coord.hold_execution_record = _record("2026-01-01T00:00:00+00:00")


def _change_max_kw(coord):
    coord.config = SimpleNamespace(allow_grid_charging=True, battery_max_discharge_kw=3)


def _change_floor(coord):
    coord.battery_plan = SimpleNamespace(
        state=coord.battery_plan.state,
        reserve=SimpleNamespace(rounded_write_floor_percent=33, write_floor_percent=33),
    )


def _change_reserve(coord):
    coord.backup_reserve = SimpleNamespace(target_pct=60.0)


@pytest.mark.parametrize(
    "change",
    [
        _change_limits,
        _change_grid,
        _change_hold,
        _change_max_kw,
        _change_floor,
        _change_reserve,
    ],
)
def test_a_change_in_each_other_input_rebuilds(spy, change):
    coord = fake_coordinator(make_view(8))
    _read(coord)
    change(coord)
    _read(coord)
    _read(coord)
    assert len(spy) == 2


def test_without_a_plan_view_nothing_is_cached():
    coord = fake_coordinator(None)
    assert description().value_fn(coord) is None
    assert sensor_module._lp_series(coord) == []
    assert coord not in sensor_module._LP_SERIES_MEMO


def test_published_series_equals_the_uncached_output():
    view = make_view(16)
    coord = fake_coordinator(view)
    state, attributes = _read(coord)
    direct = lp_series_rows(view, coord.battery_plan.state.limits, True)
    assert attributes["quarters"] == direct
    assert state == len(direct)
    assert json.dumps(attributes["quarters"]) == json.dumps(direct)


def test_the_memo_does_not_keep_a_coordinator_alive_or_share_entries(spy):
    import gc
    import weakref

    a, b = fake_coordinator(make_view(4)), fake_coordinator(make_view(6))
    a.hold_execution_record = b.hold_execution_record = None
    _read(a)
    _read(b)
    assert len(spy) == 2
    assert len(sensor_module._lp_series(a)) == 4
    assert len(sensor_module._lp_series(b)) == 6
    ref = weakref.ref(a)
    del a
    gc.collect()
    assert ref() is None
    assert ref not in sensor_module._LP_SERIES_MEMO.keyrefs()


def test_reserve_pct_still_reads_the_write_floor_beside_the_memo():
    coord = _reserve_coord(
        SimpleNamespace(
            write_floor_percent=30.0,
            rounded_write_floor_percent=30.0,
            effective_min_soc_percent=15.0,
        )
    )
    assert sensor_module._plan_reserve_pct(coord) == 30.0


def test_a_changed_backup_reserve_flips_the_cached_current_row():
    view = _carry_view()  # row 0 starts at 50 %
    coord = fake_coordinator(view)  # a memoising (weak-referenceable) coordinator
    coord.hold_execution_record = _record(START0)
    coord.config = SimpleNamespace(
        allow_grid_charging=True, battery_max_discharge_kw=3.0
    )
    coord.backup_reserve = SimpleNamespace(target_pct=30.0)
    assert sensor_module._lp_series(coord)[0]["reason"] == "self_consume_estimate"
    coord.backup_reserve.target_pct = 60.0
    rows = sensor_module._lp_series(coord)
    assert (rows[0]["action"], rows[0]["reason"]) == ("hold", "reserve_hold")
    coord.backup_reserve.target_pct = 30.0
    assert sensor_module._lp_series(coord)[0]["reason"] == "self_consume_estimate"


# --- #3348: the planned-power attributes read the memoised series ----------


def _memo_coordinator(view, record, cap=3.0):
    """A weak-referenceable coordinator, so the per-coordinator memo applies."""
    coord = fake_coordinator(view)
    coord.hold_execution_record = record
    coord.config = SimpleNamespace(
        allow_grid_charging=True, battery_max_discharge_kw=cap
    )
    coord.battery_plan = None
    return coord


def _spy_series_builders(monkeypatch):
    """Count the real ``lp_series_rows`` and ``plan_to_quarter_rows`` calls."""
    from custom_components.alpha_ems_manager.ems.execution import translate

    calls = {"rows": 0, "quarters": 0}
    real_rows = sensor_module.lp_series_rows
    real_quarters = translate.plan_to_quarter_rows

    def rows_spy(*args, **kwargs):
        calls["rows"] += 1
        return real_rows(*args, **kwargs)

    def quarters_spy(*args, **kwargs):
        calls["quarters"] += 1
        return real_quarters(*args, **kwargs)

    monkeypatch.setattr(sensor_module, "lp_series_rows", rows_spy)
    monkeypatch.setattr(translate, "plan_to_quarter_rows", quarters_spy)
    return calls


def test_repeated_attribute_updates_build_the_series_once(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    view = _hold_view(0.5, 0.1)
    coord = _memo_coordinator(view, _record(START0))
    reads = []
    coord.display_plan_view = lambda: reads.append(1) or view
    calls = _spy_series_builders(monkeypatch)
    for _ in range(5):
        assert sensor_module._self_consume_power_kw(coord) == -1.6
        assert (
            sensor_module._ng_next_action_attributes(coord)["planned_battery_kw"]
            == -1.6
        )
    assert calls["rows"] == 1
    assert calls["quarters"] <= 1


def test_self_consume_power_reads_the_display_view_once(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    view = _hold_view(0.5, 0.1)
    coord = _memo_coordinator(view, _record(START0))
    reads = []
    coord.display_plan_view = lambda: reads.append(1) or view
    sensor_module._self_consume_power_kw(coord)
    assert len(reads) == 1


def test_a_new_view_or_changed_input_rebuilds_the_series_once(monkeypatch):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    view = _hold_view(0.5, 0.1)
    coord = _memo_coordinator(view, _record(START0))
    calls = _spy_series_builders(monkeypatch)
    assert sensor_module._self_consume_power_kw(coord) == -1.6
    assert calls["rows"] == 1

    # A new solve: a new view object with other flows.
    view2 = _hold_view(0.7, 0.1)
    coord.display_plan_view = lambda: view2
    for _ in range(3):
        assert sensor_module._self_consume_power_kw(coord) == -2.4
    assert calls["rows"] == 2

    # A changed hold record.
    coord.hold_execution_record = _record(START0, "write_hold")
    for _ in range(3):
        assert sensor_module._self_consume_power_kw(coord) is None
    assert calls["rows"] == 3

    # A changed reserve and a changed floor.
    coord.hold_execution_record = _record(START0)
    sensor_module._self_consume_power_kw(coord)
    assert calls["rows"] == 4
    monkeypatch.setattr(sensor_module, "_realised_reserve_percent", lambda c: 42.0)
    for _ in range(2):
        sensor_module._self_consume_power_kw(coord)
    assert calls["rows"] == 5
    monkeypatch.setattr(
        sensor_module, "_plan_limits_and_executed_floor", lambda c: (None, 33.0)
    )
    for _ in range(2):
        sensor_module._self_consume_power_kw(coord)
    assert calls["rows"] == 6


@pytest.mark.parametrize(
    ("minute", "expected_action"),
    [(0, "self_consume"), (20, "charge"), (35, "hold")],
)
def test_planned_kw_equals_the_direct_series_for_natural_quarters(
    minute, expected_action, monkeypatch
):
    coord = _natural_coordinator(minute, monkeypatch)
    view = coord.display_plan_view()
    direct = lp_series_rows(
        view,
        coord.battery_plan.state.limits,
        True,
        hold_execution=coord.hold_execution_record,
        max_discharge_kw=getattr(coord.config, "battery_max_discharge_kw", None),
        executed_floor_percent=None,
        effective_reserve_percent=sensor_module._realised_reserve_percent(coord),
        financial_cap=sensor_module._financial_cap_active(coord),
    )
    k = sensor_module._lp_current_index(view)
    assert direct[k]["action"] == expected_action
    old = (
        round(direct[k]["battery_kw"], sensor_module.BATTERY_KW_PRECISION)
        if direct[k]["action"] == "self_consume"
        else None
    )
    assert sensor_module._self_consume_power_kw(coord) == old
    assert sensor_module._lp_series(coord) == direct


def test_planned_kw_equals_the_direct_series_for_a_modelled_hold_and_no_plan(
    monkeypatch,
):
    monkeypatch.setattr(sensor_module.dt_util, "utcnow", lambda: ANCHOR)
    view = _hold_view(0.5, 0.1)
    coord = _memo_coordinator(view, _record(START0))
    direct = lp_series_rows(
        view,
        None,
        True,
        hold_execution=coord.hold_execution_record,
        max_discharge_kw=3.0,
        executed_floor_percent=None,
        effective_reserve_percent=sensor_module._realised_reserve_percent(coord),
        financial_cap=sensor_module._financial_cap_active(coord),
    )
    assert direct[0]["action"] == "self_consume"
    assert sensor_module._self_consume_power_kw(coord) == round(
        direct[0]["battery_kw"], sensor_module.BATTERY_KW_PRECISION
    )
    empty = _memo_coordinator(None, None)
    assert sensor_module._self_consume_power_kw(empty) is None


def test_soc_start_is_measured_for_row_0_and_previous_end_after_that():
    view = make_view(16)
    rows = lp_series_rows(view, _Limits())
    assert rows[0]["soc_start_kwh"] == round(view.soc0_kwh, 3)
    assert rows[0]["soc_start_pct"] == round(_Limits().soc_for_energy(view.soc0_kwh), 3)
    for prev, row in pairwise(rows):
        assert row["soc_start_kwh"] == prev["soc_kwh"]
        assert row["soc_start_pct"] == prev["soc_pct"]


def test_soc_start_pct_is_none_without_limits():
    rows = lp_series_rows(make_view(4), None)
    assert all(r["soc_start_pct"] is None for r in rows)
    assert rows[0]["soc_start_kwh"] == round(make_view(4).soc0_kwh, 3)


def test_soc_basis_attribute_is_published():
    assert attrs(make_view(4))["soc_basis"] == "end_of_quarter_dc"


def test_soc_start_chain_holds_for_a_hold_overlay_row():
    view = _hold_view(0.5, 0.1)
    rows = lp_series_rows(
        view, _Limits(), hold_execution=_record(START0), max_discharge_kw=3.0
    )
    assert rows[0]["action"] == "self_consume"
    assert rows[0]["soc_start_kwh"] == round(view.soc0_kwh, 3)
    for prev, row in pairwise(rows):
        assert row["soc_start_kwh"] == prev["soc_kwh"]


def test_lp_series_rows_show_gap_filled_row_with_consistent_soc_and_flows():
    view = _plan_view([(1, 0, 0), (0, 0, 0), (1, 0, 0), (0, 0, 0), (0, 0, 0)])
    # LP SoC after each step: charge 1 kWh, hold, charge 1 kWh, hold, hold.
    socs = [4.0, 4.0, 5.0, 5.0, 5.0]
    view = replace(
        view,
        plan=SimpleNamespace(
            steps=tuple(
                replace_soc(s, v) for s, v in zip(view.plan.steps, socs, strict=True)
            ),
            simultaneous_steps=(),
        ),
    )
    rows = lp_series_rows(view, _Limits())
    gap = rows[1]
    assert gap["reason"] == "battery_dwell_gap_filled"
    assert gap["action"] == "charge"
    assert gap["battery_kw"] == pytest.approx(1.0 / 0.25)
    assert gap["soc_kwh"] == pytest.approx(5.0, abs=1e-3)
    _flow_ok(gap)
    # The second charge stays a smoothed hold; later rows keep the LP SoC.
    assert rows[2]["reason"] == "battery_dwell_smoothed"
    assert rows[2]["soc_kwh"] == pytest.approx(5.0, abs=1e-3)
    assert rows[4]["soc_kwh"] == pytest.approx(5.0, abs=1e-3)
    charged = sum(r["battery_kw"] * 0.25 for r in rows if r["battery_kw"] > 0)
    assert charged == pytest.approx(2.0, abs=1e-3)


def replace_soc(step, soc):
    new = SimpleNamespace(**vars(step))
    new.soc_kwh = soc
    return new


def test_not_executed_today_is_none_without_a_trace_ring():
    assert attrs(None)["not_executed_today"] is None


def test_not_executed_today_reads_the_trace_ring(monkeypatch):
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    now = datetime(2030, 1, 10, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now)
    traces = [
        QuarterTrace(now - timedelta(minutes=15 * i), 1.0, 0.0, 15, soc_start_pct=50.0)
        for i in (1, 2)
    ]
    spec = BatterySpec(capacity_kwh=10.0, bands=(EfficiencyBand(5.0, 0.9, 0.9),))
    coord = fake_coordinator(make_view(8))
    coord.ems_shadow = SimpleNamespace(
        plan_execution=SimpleNamespace(traces=traces, battery_spec=spec)
    )
    block = description().attributes_fn(coord)["not_executed_today"]
    assert block["day"] == "2030-01-10"
    assert block["charge"]["not_executed_quarters"] == 2
    assert block["charge"]["gap_kwh"] == 2.0
    # No battery known: the cap is unknown, never the raw sum.
    coord.ems_shadow = SimpleNamespace(plan_execution=SimpleNamespace(traces=traces))
    block = description().attributes_fn(coord)["not_executed_today"]
    assert block["charge"]["gap_kwh"] is None
    assert block["charge"]["gap_reason"] == "cap_unknown"


def _pve_coord(monkeypatch, traces):
    now = datetime(2030, 1, 10, 23, 59, tzinfo=UTC)
    monkeypatch.setattr(sensor_module.dt_util, "now", lambda: now)
    coord = fake_coordinator(make_view(8))
    coord.ems_shadow = SimpleNamespace(plan_execution=SimpleNamespace(traces=traces))
    return coord


def test_plan_vs_executed_is_none_without_a_trace_ring():
    assert attrs(None)["plan_vs_executed"] is None


def test_plan_vs_executed_lists_are_aligned_and_capped_at_96(monkeypatch):
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    start = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
    traces = [
        QuarterTrace(
            start + timedelta(minutes=10 * i),
            0.5,
            None if i % 2 else 0.25,
            15,
        )
        for i in range(100)
    ]
    block = description().attributes_fn(_pve_coord(monkeypatch, traces))[
        "plan_vs_executed"
    ]
    assert block["day"] == "2030-01-10"
    assert (
        len(block["quarter_start"])
        == len(block["planned_kwh"])
        == len(block["executed_kwh"])
        == 96
    )
    # the newest 96 are kept: the first four traces are dropped
    assert block["quarter_start"][0] == (start + timedelta(minutes=40)).isoformat()
    assert block["executed_kwh"][0] == 0.25 and block["executed_kwh"][1] is None
    assert set(block["planned_kwh"]) == {0.5}


def test_plan_vs_executed_keeps_only_the_local_day(monkeypatch):
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    today = datetime(2030, 1, 10, 12, 0, tzinfo=UTC)
    traces = [
        QuarterTrace(today - timedelta(days=1), 1.0, 1.0, 15),
        QuarterTrace(today, 2.0, 1.5, 15),
    ]
    block = description().attributes_fn(_pve_coord(monkeypatch, traces))[
        "plan_vs_executed"
    ]
    assert block["planned_kwh"] == [2.0] and block["executed_kwh"] == [1.5]


def test_plan_vs_executed_is_excluded_from_the_recorder():
    assert "plan_vs_executed" in AlphaEmsUnrecordedSensor._unrecorded_attributes
    assert "plan_vs_executed" in UNRECORDED_ATTRIBUTES


# --- per-quarter best alternative, benefit and reason (#4527, display only) ---

from custom_components.alpha_ems_manager.ems.insight.decision_benefit import (  # noqa: E402
    NO_COST_INPUT_REASON,
)
from custom_components.alpha_ems_manager.ems.insight.decision_text import (  # noqa: E402
    explain_decision,
)
from custom_components.alpha_ems_manager.ems.insight.explain import (  # noqa: E402
    Action,
)
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (  # noqa: E402
    TariffAssessment,
)
from custom_components.alpha_ems_manager.ems_plan_view import (  # noqa: E402
    advice_action,
)

WEAR = 0.05


def _mixed_step(
    i: int, *, charge=0.0, discharge=0.0, export=0.0, imp=0.1, soc=3.0
) -> SimpleNamespace:
    return SimpleNamespace(
        step=i,
        import_kwh=imp,
        export_kwh=export,
        charge_ac_kwh=charge,
        discharge_ac_kwh=discharge,
        pv_used_kwh=0.0,
        grid_charge_kwh=charge,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=soc,
        stored_energy_value_eur_kwh=0.1,
    )


def _benefit_view(**extra) -> LpPlanView:
    """Charge, export, hold and self_consume quarters; invented numbers."""
    steps = (
        _mixed_step(0, charge=1.0, imp=1.2, soc=4.0),
        _mixed_step(1, imp=0.1, soc=4.0),
        _mixed_step(2, imp=0.1, soc=4.0),
        _mixed_step(3, discharge=1.0, export=0.8, imp=0.0, soc=3.0),
        _mixed_step(4, discharge=1.0, export=0.8, imp=0.0, soc=2.0),
        _mixed_step(5, imp=0.1, soc=2.0),
        _mixed_step(6, imp=0.1, soc=2.0),
        _mixed_step(7, discharge=0.1, imp=0.0, soc=1.9),
    )
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=(0.10, 0.25, 0.25, 0.40, 0.40, 0.25, 0.25, 0.30),
        export_price=(0.05, 0.05, 0.05, 0.35, 0.35, 0.05, 0.05, 0.05),
        load_kwh=(0.1,) * 8,
        pv_kwh=(0.0,) * 8,
        soc0_kwh=3.0,
        wear_eur_per_ac_kwh=WEAR,
        tariff_assessment=TariffAssessment(True),
        **extra,
    )


def _plan_action(view: LpPlanView, k: int) -> str:
    from custom_components.alpha_ems_manager.ems.execution.translate import (
        plan_to_quarter_rows,
    )

    return plan_to_quarter_rows(view.plan, view.anchor, True)[k].action


def test_real_rows_cover_charge_export_hold_and_self_consume():
    rows = lp_series_rows(_benefit_view(), _Limits())
    assert [r["action"] for r in rows] == [
        "charge",
        "hold",
        "hold",
        "export",
        "export",
        "hold",
        "hold",
        "self_consume",
    ]
    for r in rows:
        assert tuple(r) == LP_SERIES_KEYS
        number = r["best_alternative_benefit_eur"]
        assert (number is None) == (r["benefit_reason"] is not None)
        if number is not None:
            assert round(number, 2) == number
    # hold has no rejected alternative: no number and a named reason
    assert rows[1]["best_alternative_benefit_eur"] is None
    assert rows[1]["benefit_reason"]
    # a charge and an export quarter name an alternative
    assert rows[0]["best_alternative"] and rows[3]["best_alternative"]


def test_first_row_equals_the_decision_explanation_for_the_same_inputs():
    view = _benefit_view()
    rows = lp_series_rows(view, _Limits())
    for k in range(8):
        expl = explain_decision(
            Action(advice_action(_plan_action(view, k))),
            view.plan.steps[k],
            view.tariff_assessment,
            soc0_kwh=rows[k]["soc_start_kwh"],
            import_price=view.import_price[k],
            export_price=view.export_price[k],
            wear_eur_per_ac_kwh=WEAR,
        )
        assert rows[k]["best_alternative"] == expl.best_alternative
        assert (
            rows[k]["best_alternative_benefit_eur"] == expl.best_alternative_benefit_eur
        )
        assert rows[k]["benefit_reason"] == (
            None
            if expl.best_alternative_benefit_eur is not None
            else expl.best_alternative_reason
        )


def test_unconfirmed_assessment_gives_the_tariff_code_not_a_number():
    view = replace(
        _benefit_view(), tariff_assessment=TariffAssessment(False, ("x_unconfirmed",))
    )
    for r in lp_series_rows(view, _Limits()):
        assert r["best_alternative_benefit_eur"] is None
        assert r["benefit_reason"] == "x_unconfirmed"


@pytest.mark.parametrize("missing", ["wear_eur_per_ac_kwh", "tariff_assessment"])
def test_view_without_cost_inputs_gives_no_cost_input(missing):
    view = replace(_benefit_view(), **{missing: None})
    for r in lp_series_rows(view, _Limits()):
        assert r["best_alternative"] is None
        assert r["best_alternative_benefit_eur"] is None
        assert r["benefit_reason"] == NO_COST_INPUT_REASON


def test_existing_row_values_do_not_depend_on_the_cost_inputs():
    with_inputs = lp_series_rows(_benefit_view(), _Limits())
    without = lp_series_rows(
        replace(_benefit_view(), wear_eur_per_ac_kwh=None, tariff_assessment=None),
        _Limits(),
    )
    keep = LP_SERIES_KEYS[:14]
    assert [{k: r[k] for k in keep} for r in with_inputs] == [
        {k: r[k] for k in keep} for r in without
    ]


def test_series_cache_holds_for_the_same_view_and_a_new_view_gives_new_rows():
    view = _benefit_view()
    coord = fake_coordinator(view)
    first = sensor_module._lp_series(coord)
    assert sensor_module._lp_series(coord) is first
    other = replace(view, wear_eur_per_ac_kwh=None)
    coord.display_plan_view.return_value = other
    rows = sensor_module._lp_series(coord)
    assert rows is not first
    assert rows[0]["benefit_reason"] == NO_COST_INPUT_REASON
    assert first[0]["benefit_reason"] != NO_COST_INPUT_REASON


# --- #5536: clamp_reason and battery_kwh_unclamped (diagnostics evidence) -----


def test_unmodified_rows_have_no_clamp_reason_and_no_unclamped_energy():
    rows = lp_series_rows(make_view(8), _Limits())
    assert rows
    assert all(r["clamp_reason"] is None for r in rows)
    assert all(r["battery_kwh_unclamped"] is None for r in rows)


def test_max_soc_clamp_row_names_its_reason_and_keeps_the_lp_energy():
    view = _plan_view([(0, 0, 0), (1.0, 0, 0), (1.0, 0, 0)])
    for step, soc in zip(view.plan.steps, (1.0, 2.0, 3.0), strict=True):
        step.soc_kwh = soc
    view = replace(view, soc0_kwh=9.0)
    rows = lp_series_rows(
        view, _Limits(), hold_execution=_record(START0), max_discharge_kw=3.0
    )
    assert rows[2]["battery_kw"] == 2.0  # cut from 4 kW by the 10 kWh maximum
    assert rows[2]["clamp_reason"] == "max_soc"
    assert rows[2]["battery_kwh_unclamped"] == 1.0


def test_dwell_shifted_row_names_dwell_shift():
    rows = lp_series_rows(
        _plan_view([(1, 0, 0), (0, 1, 1), (1, 0, 0), (0, 1, 1)]), _Limits()
    )
    assert rows[1]["reason"] == "battery_dwell_smoothed"
    assert rows[1]["clamp_reason"] == "dwell_shift"
    assert rows[1]["battery_kwh_unclamped"] == -1.0
    assert rows[0]["clamp_reason"] is None


def test_floor_hold_row_names_floor_hold():
    rows = lp_series_rows(
        replace(_hold_view(0.5, 0.0), soc0_kwh=1.0),
        _Limits(),
        hold_execution=_record(START0),
        max_discharge_kw=3.0,
        executed_floor_percent=10.0,
    )
    assert rows[0]["reason"] == "reserve_floor_hold"
    assert rows[0]["clamp_reason"] == "floor_hold"
    assert rows[0]["battery_kwh_unclamped"] == 0.0


def test_reserve_hold_and_financial_cap_rows_name_their_reason():
    view = replace(_hold_view(0.5, 0.0), soc0_kwh=5.0)
    held = lp_series_rows(
        view,
        _Limits(),
        hold_execution=_record(START0),
        max_discharge_kw=3.0,
        effective_reserve_percent=60.0,
    )
    assert held[0]["reason"] == "reserve_hold"
    assert held[0]["clamp_reason"] == "reserve_hold"
    capped = lp_series_rows(view, _Limits(), max_discharge_kw=3.0, financial_cap=True)
    assert capped[0]["reason"] == "financial_cap"
    assert capped[0]["clamp_reason"] == "financial_cap"


def test_new_keys_change_no_existing_row_value():
    view = _golden_view()
    rows = lp_series_rows(view, _Limits())
    old = [
        {
            k: v
            for k, v in r.items()
            if k not in ("clamp_reason", "battery_kwh_unclamped")
        }
        for r in rows
    ]
    assert all(tuple(r) == LP_SERIES_KEYS[:17] for r in old)
