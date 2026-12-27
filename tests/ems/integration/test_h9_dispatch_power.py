# ruff: noqa: F811
"""H9 proof: export and charge quarters are delivered per the energy balance.

Drives the real ``admit_quarter``, ``AlphaEmsCoordinator._quarter_progress``,
``decide_export`` / ``decide_charge`` and ``lp_export_target`` /
``lp_target_classified`` (invented data only). The carried quarter is turned into
``QuarterProgress`` by the helper execution uses, never by hand-made numbers.

Covers AC-2 (export balance (a)-(f)), AC-3 (charge balance), AC-4 (gap), and,
through the real coordinator, AC-1 (same-start replan) and AC-5 (seamless
boundary). #4493 and #4500 were superseded by #4513, so AC-1 and AC-5 run
against its splice on the affirm path (``execution_single_authority``).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    DISPATCH_LIMIT_GRID_LIMIT,
    DISPATCH_LIMIT_INVERTER_AC,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.dispatch import (
    ChargeLimits,
    decide_charge,
    decide_export,
    net_grid_kw,
)
from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec
from custom_components.alpha_ems_manager.execution import (
    QuarterRow,
    admit_quarter,
)
from tests.conftest import (
    GRID_POWER,
    HOUSE_LOAD,
    set_absorbing_snapshot,
    set_sensor,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_surface,
)
from tests.test_execution_single_plan_authority import (
    pub,
    refresh,
    setup,
    t,
    tick,
)

START = datetime(2030, 1, 10, 12, 0, tzinfo=UTC)
TICK_S = 60
HOURS = 0.25
AC_MAX = 10.0


def _carried(intent: str, *, battery: float, grid: float):
    row = QuarterRow(
        start=START,
        end=START + timedelta(minutes=15),
        battery_kwh=battery,
        grid_authorised_kwh=grid if intent == EXECUTION_INTENT_GRID_CHARGE else 0.0,
        grid_export_target_kwh=grid if intent == EXECUTION_INTENT_NET_EXPORT else 0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=0.4,
    )
    return admit_quarter(
        row,
        intent=intent,
        run_id="run-h9",
        plan_id="plan-h9",
        revision=1,
        now=START,
        frozen_remaining_kwh=None,
    )


@dataclass
class Delivered:
    first_applied_kw: float
    first_net_kw: float
    first_limit: str | None
    grid_kwh: float
    battery_kwh: float


def _play_quarter(
    quarter,
    *,
    house: float,
    pv: float,
    grid_limit: float | None = None,
    ac_max: float | None = AC_MAX,
) -> Delivered:
    """Run one full quarter in 60 s ticks through the real progress helper."""
    state = SimpleNamespace(
        _quarter=quarter,
        _quarter_grid_export_kwh=0.0,
        _quarter_grid_import_kwh=0.0,
        _quarter_objective_kwh=0.0,
        _retainable_kwh=lambda _q: None,
    )
    export = quarter.intent == EXECUTION_INTENT_NET_EXPORT
    first = None
    grid_total = battery_total = 0.0
    last_applied = None
    now = quarter.quarter_start
    while now < quarter.quarter_end:
        progress = AlphaEmsCoordinator._quarter_progress(state, now)
        assert progress is not None
        if export:
            d = decide_export(
                progress=progress,
                house_load_kw=house,
                pv_kw=pv,
                max_discharge_kw=AC_MAX,
                reserve_headroom_kwh=None,
                grid_export_limit_kw=grid_limit,
                inverter_ac_max_kw=ac_max,
                last_applied_kw=last_applied,
            )
        else:
            d = decide_charge(
                progress=progress,
                house_load_kw=house,
                pv_kw=pv,
                limits=ChargeLimits(),
                last_applied_kw=last_applied,
            )
        net = net_grid_kw(
            house_load_kw=house,
            pv_kw=pv,
            battery_kw=d.applied_kw,
            ac_max_kw=ac_max,
        )
        if first is None:
            first = (d.applied_kw, net, getattr(d, "limited_by", None))
        last_applied = d.applied_kw
        dt = TICK_S / 3600.0
        battery_total += abs(d.applied_kw) * dt
        grid_total += abs(net) * dt
        state._quarter_objective_kwh += abs(d.applied_kw) * dt
        if export:
            state._quarter_grid_export_kwh += max(0.0, -net) * dt
        else:
            state._quarter_grid_import_kwh += max(0.0, net) * dt
        now += timedelta(seconds=TICK_S)
    assert first is not None
    return Delivered(first[0], first[1], first[2], grid_total, battery_total)


# --- AC-2: export balance, cases (a)-(f), each in a full carried quarter -------


def test_a_net_export_target_sets_the_setpoint_from_the_balance() -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=1.45, grid=1.2)
    out = _play_quarter(q, house=1.0, pv=0.0)
    assert out.first_applied_kw == pytest.approx(5.8, abs=1e-6)
    assert out.first_net_kw == pytest.approx(-4.8, abs=1e-3)
    assert out.grid_kwh == pytest.approx(1.2, abs=0.1)
    assert out.battery_kwh == pytest.approx(1.45, abs=0.1)
    assert out.first_applied_kw * HOURS == pytest.approx(1.45, abs=1e-3)


def test_b_optimum_above_the_ac_limit_nets_minus_nine_kw() -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=2.5, grid=2.25)
    out = _play_quarter(q, house=1.0, pv=3.0)
    assert out.first_limit == DISPATCH_LIMIT_INVERTER_AC
    assert out.first_applied_kw == pytest.approx(7.0, abs=1e-6)
    assert out.first_net_kw == pytest.approx(-9.0, abs=1e-3)
    assert out.grid_kwh == pytest.approx(9.0 * HOURS, abs=0.1)


def test_c_house_two_kw_dispatches_ten_and_nets_minus_eight() -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=2.5, grid=2.0)
    out = _play_quarter(q, house=2.0, pv=0.0)
    assert out.first_applied_kw == pytest.approx(10.0, abs=1e-6)
    assert out.first_net_kw == pytest.approx(-8.0, abs=1e-3)
    assert out.grid_kwh == pytest.approx(8.0 * HOURS, abs=0.1)


def test_d_binding_grid_limit_lowers_the_dispatch() -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=2.5, grid=0.75)
    out = _play_quarter(q, house=1.0, pv=0.5, grid_limit=3.0)
    assert out.first_limit == DISPATCH_LIMIT_GRID_LIMIT
    assert out.first_applied_kw == pytest.approx(3.0 + 1.0 - 0.5, abs=1e-6)
    assert out.first_net_kw == pytest.approx(-3.0, abs=1e-3)
    assert out.grid_kwh == pytest.approx(3.0 * HOURS, abs=0.1)


@pytest.mark.parametrize(
    ("house", "pv", "battery", "grid"),
    [(1.0, 0.0, 1.45, 1.2), (1.0, 3.0, 2.5, 2.25), (2.0, 0.5, 0.75, 0.5)],
)
def test_e_battery_plus_pv_minus_house_equals_net(house, pv, battery, grid) -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=battery, grid=grid)
    out = _play_quarter(q, house=house, pv=pv)
    # Sign convention: net < 0 is export, so net = house - pv - battery.
    assert out.first_net_kw == pytest.approx(
        house - pv - out.first_applied_kw, abs=1e-3
    )


def test_f_without_an_export_limit_house_1_3_nets_minus_8_7_kw() -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=2.5, grid=2.175)
    out = _play_quarter(q, house=1.3, pv=0.0, grid_limit=None)
    assert out.first_applied_kw == pytest.approx(10.0, abs=1e-6)
    assert out.first_net_kw == pytest.approx(-8.7, abs=1e-3)
    assert out.grid_kwh == pytest.approx(8.7 * HOURS, abs=0.1)


# --- AC-3: a replanned charge quarter is delivered per the balance --------------


def test_charge_quarter_is_delivered_per_the_balance() -> None:
    # The replanned row (1.0 kWh into the battery, 2.0 kWh import ceiling).
    q = _carried(EXECUTION_INTENT_GRID_CHARGE, battery=1.0, grid=2.0)
    out = _play_quarter(q, house=1.0, pv=0.5)
    charge_kw = abs(out.first_applied_kw)
    # grid = battery charge + house - PV
    assert out.first_net_kw == pytest.approx(charge_kw + 1.0 - 0.5, abs=1e-3)
    # The decision loop may finish a few percent short of the row (one tick).
    assert out.battery_kwh == pytest.approx(1.0, abs=0.2)
    assert out.grid_kwh == pytest.approx(
        out.battery_kwh + (1.0 - 0.5) * HOURS, abs=0.05
    )


# --- AC-4: the executable window stops at the first gap -------------------------

GAP = timedelta(days=1)


def _row(offset: int, action: str, kwh: float = 0.5) -> RowSpec:
    start = START + timedelta(minutes=15 * offset)
    return RowSpec(
        start=start,
        end=start + timedelta(minutes=15),
        action=action,
        battery_kwh=kwh,
        grid_authorised_kwh=kwh if action == "charge" else 0.0,
        grid_export_target_kwh=kwh if action == "export" else 0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=0.4,
    )


def _rows(action: str, first: int, count: int = 4) -> list[RowSpec]:
    return [_row(first + i, action) for i in range(count)]


def _starts(target) -> list[datetime]:
    return [datetime.fromisoformat(r["start"]) for r in target["quarter_schedule"]]


def test_export_window_ends_at_the_gap() -> None:
    rows = _rows("export", 0) + _rows("export", 96)  # one day later
    t = ems_runner.lp_export_target(rows, START, 0.0)
    end = START + timedelta(hours=1)
    assert datetime.fromisoformat(t["window_end"]) == end
    assert datetime.fromisoformat(t["campaign_end"]) == end
    assert len(_starts(t)) == 4
    assert all(s < end for s in _starts(t))
    assert not any(s >= START + GAP for s in _starts(t))


def test_charge_window_ends_at_the_gap() -> None:
    rows = _rows("charge", 0) + _rows("charge", 96)
    t, _klass = ems_runner.lp_target_classified(rows, START, 0.0)
    assert t is not None
    end = START + timedelta(hours=1)
    assert datetime.fromisoformat(t["window_end"]) == end
    assert all(s < end for s in _starts(t))
    assert not any(s >= START + GAP for s in _starts(t))


# --- AC-1, AC-3, AC-5: same-start replan through the real coordinator (#4513) ---
#
# #4493 and #4500 were superseded by #4513 (AC-8 and AC-9 there): a newer LP
# solution with the SAME plan id replaces the admitted rows from the next quarter
# boundary through ``splice_affirmed_plan`` on the affirm path, behind
# ``execution_single_authority``. These tests drive that path with the real
# coordinator, refresh and 60 s tick against the simulated inverter of
# ``tests/test_single_plan_authority_wiring.py``.

DISPATCH_HELPER = "input_boolean.alphaess_helper_dispatch"
DISPATCH_MODE_HELPER = "input_select.alphaess_helper_dispatch_mode"
DISPATCH_POWER_HELPER = "input_number.alphaess_helper_dispatch_power"


def _replan(intent: str, rows: dict, revision: int):
    """One LP solution of plan ``P`` opening at 18:00 (same start every time)."""
    return pub(
        t(18, 0),
        t(20, 0),
        rows,
        intent,
        "P",
        campaign_id="camp-P",
        revision=revision,
    )


#: A 10 kW pack and inverter, so a 2.5 kWh quarter is reachable (the shared
#: harness installation is 5 kW).
TEN_KW = {CONF_BATTERY_MAX_CHARGE_KW: 10.0, CONF_BATTERY_MAX_DISCHARGE_KW: 10.0}


async def _replanned(
    hass, config_data, frank, surface, *, option, intent, before, after
):
    """Run plan ``P`` from 18:00, then publish its replan at 18:07 (open quarter).

    Returns after the 18:15 boundary refresh, before the 18:30 row opens.
    """
    c, box = await setup(hass, {**config_data, **TEN_KW}, frank, surface, None)
    c.config = replace(c.config, execution_single_authority=option)
    box["targets"] = (_replan(intent, before, 1),)
    await refresh(hass, c, surface, t(17, 45, 5))
    await refresh(hass, c, surface, t(18, 0, 5))
    await tick(hass, c, surface, t(18, 1, 10))
    identity = (c._carried.run_id, c._plan.plan_id)
    # The replan: same plan id, same start, changed later rows.
    box["targets"] = (_replan(intent, after, 2),)
    await refresh(hass, c, surface, t(18, 7, 5))
    await refresh(hass, c, surface, t(18, 15, 5))
    return c, identity


def _row_kwh(c, start) -> tuple[float, bool]:
    row = {r.start: r for r in c._plan.rows}[start]
    return row.battery_kwh, row.executable


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
@pytest.mark.parametrize("option", [True, False])
async def test_same_start_replan_carries_the_new_row_before_opening(
    hass, config_data, source_entities, frank, live_surface: LiveSurface, option
):
    """AC-1: 1.451 -> 2.5 kWh with the same plan id and start (#4513 AC-8).

    Option ON: the admitted plan holds the 2.5 kWh row at 18:15, before the
    18:30 row opens, and the quarter opened at 18:30 is delivered per the energy
    balance. Option OFF keeps the beta.113 behaviour: the admitted 1.451 kWh row.
    """
    c, identity = await _replanned(
        hass,
        config_data,
        frank,
        live_surface,
        option=option,
        intent=EXECUTION_INTENT_NET_EXPORT,
        before={t(18, 0): 2.0, t(18, 30): 1.451},
        after={t(18, 0): 2.0, t(18, 30): 2.5},
    )
    expected = 2.5 if option else 1.451
    kwh, executable = _row_kwh(c, t(18, 30))
    assert executable
    assert kwh == pytest.approx(expected)
    # The run identity and the plan id stay those of the admitted plan.
    assert (c._carried.run_id, c._plan.plan_id) == identity
    await refresh(hass, c, live_surface, t(18, 30, 5))
    q = c._quarter
    assert q is not None
    assert q.quarter_start == t(18, 30)
    assert q.battery_target_kwh == pytest.approx(expected)
    assert q.grid_export_target_kwh == pytest.approx(expected)
    if option:
        # Delivered per the balance in the full carried quarter: house 2, PV 0.
        out = _play_quarter(q, house=2.0, pv=0.0)
        assert out.first_applied_kw == pytest.approx(10.0, abs=1e-6)
        assert out.first_net_kw == pytest.approx(2.0 - 0.0 - 10.0, abs=1e-3)
        assert out.battery_kwh == pytest.approx(2.5, abs=0.1)
        assert out.grid_kwh == pytest.approx(8.0 * HOURS, abs=0.1)


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
async def test_charge_quarter_after_a_same_start_replan_follows_the_balance(
    hass, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-3: a replanned charge row (0.5 -> 1.0 kWh, same plan id) is delivered
    per grid = charge + house - PV."""
    c, _identity = await _replanned(
        hass,
        config_data,
        frank,
        live_surface,
        option=True,
        intent=EXECUTION_INTENT_GRID_CHARGE,
        before={t(18, 0): 2.0, t(18, 30): 0.5},
        after={t(18, 0): 2.0, t(18, 30): 1.0},
    )
    await refresh(hass, c, live_surface, t(18, 30, 5))
    q = c._quarter
    assert q is not None
    assert q.quarter_start == t(18, 30)
    assert q.intent == EXECUTION_INTENT_GRID_CHARGE
    assert q.battery_target_kwh == pytest.approx(1.0)
    out = _play_quarter(q, house=1.0, pv=0.5)
    charge_kw = abs(out.first_applied_kw)
    assert out.first_net_kw == pytest.approx(charge_kw + 1.0 - 0.5, abs=1e-3)
    assert out.grid_kwh == pytest.approx(out.battery_kwh + (1.0 - 0.5) * HOURS, abs=0.1)


def _is_stop(call) -> bool:
    """A dispatch stop, a mode 0 select or a 0 kW power write."""
    data = dict(call.data)
    entity = data.get("entity_id")
    if call.service == "turn_off" and entity == DISPATCH_HELPER:
        return True
    if entity == DISPATCH_MODE_HELPER and "(0)" in str(data.get("option")):
        return True
    return entity == DISPATCH_POWER_HELPER and float(data.get("value", 1)) == 0.0


def _power(hass) -> float:
    return float(hass.states.get(DISPATCH_POWER_HELPER).state)


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
@pytest.mark.parametrize(
    "intent", [EXECUTION_INTENT_NET_EXPORT, EXECUTION_INTENT_GRID_CHARGE]
)
async def test_consecutive_same_direction_quarters_pass_the_boundary(
    hass, config_data, source_entities, frank, live_surface: LiveSurface, intent
):
    """AC-5: two replanned 2.5 kWh quarters (18:30, 18:45) run as one (#4513 AC-9).

    No stop, mode 0 or 0 kW write across the 18:45 boundary; the refresh 5 s
    after each boundary leaves the new quarter executing at its setpoint; the
    setpoint trace delivers each quarter's energy within tolerance.
    """
    set_absorbing_snapshot(hass)  # house 2 kW, PV 0: 10 kW export reaches 2.5 kWh
    if intent == EXECUTION_INTENT_GRID_CHARGE:
        # The row's grid authorisation (2.5 kWh) also pays the house, so with a
        # 2 kW house the balance leaves 2.0 kWh for the battery. Without a house
        # load the whole authorisation reaches the battery.
        set_sensor(hass, HOUSE_LOAD, 0, "W", "power")
        set_sensor(hass, GRID_POWER, 0, "W", "power")
    c, _identity = await _replanned(
        hass,
        config_data,
        frank,
        live_surface,
        option=True,
        intent=intent,
        before={t(18, 0): 2.0, t(18, 30): 1.451},
        after={t(18, 0): 2.0, t(18, 30): 2.5, t(18, 45): 2.5},
    )
    kwh, executable = _row_kwh(c, t(18, 45))
    assert executable
    assert kwh == pytest.approx(2.5)
    energy: dict[int, float] = {}
    seen = len(live_surface.calls)
    for minute in (30, 45):
        await refresh(hass, c, live_surface, t(18, minute, 5))
        # Within 5 s of the boundary the new quarter executes at its setpoint.
        assert c._quarter is not None
        assert c._quarter.quarter_start == t(18, minute)
        assert c._quarter.battery_target_kwh == pytest.approx(2.5)
        assert hass.states.get(DISPATCH_HELPER).state == "on"
        trace = [_power(hass)]
        for m in range(minute + 1, minute + 15):
            await tick(hass, c, live_surface, t(18, m, 10))
            trace.append(_power(hass))
        assert all(abs(p) > 0.0 for p in trace)
        assert len({p > 0 for p in trace}) == 1  # one direction throughout
        energy[minute] = sum(abs(p) for p in trace) / 60.0
    assert not [call for call in live_surface.calls[seen:] if _is_stop(call)]
    # 2.5 kWh per quarter, within 0.15 kWh: the charge setpoint is held at the
    # inverter charge limit (ChargeLimits.inverter_kw = 9.5 kW for a 10 kW pack),
    # so a charge quarter delivers 2.375 kWh.
    for minute, delivered in energy.items():
        assert delivered == pytest.approx(2.5, abs=0.15), minute
