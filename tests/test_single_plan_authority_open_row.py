# ruff: noqa: F811, E501
"""Night fixture and unit tests for ``execution_open_row_refresh`` (#4870).

The open quarter's schedule row of the frozen admitted schedule follows the
current LP plan view while no power is written. Default off; it also needs
``execution_single_authority``. Mode: off by default (option
execution_open_row_refresh). The night fixture reproduces the shape of a
05:00-06:15 charge night with synthetic figures only.
"""

from __future__ import annotations

import inspect
from dataclasses import replace
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView
from custom_components.alpha_ems_manager.execution import (
    QuarterRow,
    refresh_open_row,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import pub, refresh, setup, t

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: LP charge energy per quarter from 05:00 (synthetic, generic row shapes).
LP_CHARGE = [1.5, 1.451, 1.0, 0.5, 1.548, 0.0]


def _lp_view(anchor, charges=LP_CHARGE):
    steps = tuple(
        StepPlan(
            step=i,
            import_kwh=c,
            export_kwh=0.0,
            charge_ac_kwh=c,
            discharge_ac_kwh=0.0,
            pv_used_kwh=0.0,
            curtailed_kwh=0.0,
            spill_kwh=0.0,
            soc_kwh=2.0 + i,
            stored_energy_value_eur_kwh=0.0,
        )
        for i, c in enumerate(charges)
    )
    plan = PlanResult(
        status="optimal",
        objective_eur=0.0,
        breakdown=None,
        steps=steps,
        end_soc_kwh=1.0,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
    )
    n = len(steps)
    return LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=plan,
        import_price=[0.3] * n,
        export_price=[0.05] * n,
        load_kwh=[0.5] * n,
        pv_kwh=[0.0] * n,
        soc0_kwh=1.0,
    )


def _row(start, kwh, reason=None):
    return QuarterRow(
        start=start,
        end=start + timedelta(minutes=15),
        battery_kwh=kwh,
        grid_authorised_kwh=kwh,
        grid_export_target_kwh=0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=kwh * 4,
        not_executable=reason,
    )


# --- fixtures -----------------------------------------------------------------


def _export_view(anchor, kwh=(1.0, 1.2)):
    view = _lp_view(anchor, charges=[0.0] * len(kwh))
    steps = tuple(
        replace(s, export_kwh=e, discharge_ac_kwh=e, soc_kwh=5.0 - i)
        for i, (s, e) in enumerate(zip(view.plan.steps, kwh, strict=True))
    )
    return replace(view, plan=replace(view.plan, steps=steps))


async def _frozen(
    hass, config_data, frank, surface, *, refresh_opt, single=True, intent="grid_charge"
):
    """A frozen schedule A; the LP view (stubbed accessor) wants more per quarter."""
    c, box = await setup(hass, config_data, frank, surface, None)
    c.config = replace(
        c.config,
        execution_single_authority=single,
        execution_open_row_refresh=refresh_opt,
    )
    if intent == "grid_charge":
        a = pub(
            t(5, 0),
            t(6, 30),
            {t(5, 0): 1.629, t(5, 15): 0.729, t(5, 30): 1.547, t(5, 45): 0.097},
            "grid_charge",
            "A",
            campaign_id="camp-A",
        )
        c.lp_plan_view = lambda: _lp_view(t(5, 0))
    else:
        a = pub(
            t(5, 0),
            t(6, 30),
            {t(5, 0): 0.5, t(5, 30): 0.5},
            "net_export",
            "A",
            campaign_id="camp-A",
        )
        c.lp_plan_view = lambda: _export_view(t(5, 0))
    box["targets"] = (a,)
    box["completed"] = True
    return c, box


def _idle(c):
    """The dispatch of the previous quarter has ended: nothing written in this one."""
    c._applied_setpoint_kw = None
    c._last_setpoint_write = None
    c._last_own_stop = None
    c._recent_stops.clear()
    c._quarter_power_samples = 0
    c._quarter_battery_kwh = 0.0


def _hold(c):
    def decision(now=None):
        return QuarterDecision(
            start=now or t(5, 0),
            action="hold",
            power_kw=0.0,
            reason=None,
            purchase_class=None,
            floor_kwh=1.0,
            plan_id="x",
        )

    c.current_quarter_decision = decision


def _kwh(c, start):
    return {r.start: r.battery_kwh for r in c._plan.rows}[start]


def _identity(c):
    return (c._carried.run_id, c._carried.admission_key, c._plan.plan_id)


async def _to_quarter(hass, c, surface, start, *, idle=True):
    """Boundary refreshes up to the quarter ``start``; the previous dispatch ended."""
    await refresh(hass, c, surface, t(4, 45, 5))
    moment = t(5, 0, 5)
    while moment <= start + timedelta(seconds=5):
        if idle:
            _idle(c)
        await refresh(hass, c, surface, moment)
        moment += timedelta(minutes=15)


# --- AC-3: the takeover --------------------------------------------------------


async def test_takeover_of_the_open_row_keeps_the_identity(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-3: both options on, no power written: 0.729 becomes the LP row's 1.451."""
    c, _ = await _frozen(hass, config_data, frank, live_surface, refresh_opt=True)
    await refresh(hass, c, live_surface, t(4, 45, 5))
    await refresh(hass, c, live_surface, t(5, 0, 5))
    identity = _identity(c)
    admitted_at = c._plan.admitted_at
    _idle(c)
    await refresh(hass, c, live_surface, t(5, 15, 5))
    assert _kwh(c, t(5, 15)) == pytest.approx(1.451)
    assert _kwh(c, t(5, 0)) == pytest.approx(1.629)  # other rows stay
    assert _kwh(c, t(5, 30)) == pytest.approx(1.547)
    assert _identity(c) == identity and c._plan.admitted_at == admitted_at
    rec = c._splice_state["open_row_refresh"]
    assert rec["ran"] is True and rec["refused_reason"] is None
    assert rec["from_kwh"] == pytest.approx(0.729)
    assert rec["to_kwh"] == pytest.approx(1.451)
    assert rec["quarter_start"] == t(5, 15).isoformat()


# --- AC-4: every refusal of the pure function ----------------------------------


async def _plan_and_open_row(hass, config_data, frank, surface):
    c, _ = await _frozen(hass, config_data, frank, surface, refresh_opt=False)
    await refresh(hass, c, surface, t(4, 45, 5))
    await refresh(hass, c, surface, t(5, 0, 5))
    return c._plan


async def test_refresh_open_row_refusals_and_idempotence(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-4: each refused_reason has its own case; a second call is a no-op."""
    plan = await _plan_and_open_row(hass, config_data, frank, live_surface)
    now = t(5, 15, 5)
    better = _row(t(5, 15), 1.451)

    def go(lp_row=better, **kw):
        args = {
            "power_written": False,
            "lp_intent": plan.intent,
            "decision_hold": False,
        }
        args.update(kw)
        return refresh_open_row(plan, lp_row, now, **args)

    spliced, reason = go()
    assert reason is None and spliced.row_covering(now).battery_kwh == 1.451
    again, reason = refresh_open_row(
        spliced, better, now, power_written=False, lp_intent=plan.intent
    )
    assert reason == "not_better" and again is spliced

    assert go(power_written=True) == (plan, "power_written")
    assert refresh_open_row(plan, better, t(9, 0), power_written=False) == (
        plan,
        "no_open_row",
    )
    assert go(lp_row=None) == (plan, "no_lp_row")
    assert go(lp_row=_row(t(5, 30), 1.5)) == (plan, "no_lp_row")
    assert go(lp_row=_row(t(5, 15), 1.5, "lp_no_charge")) == (plan, "not_executable")
    assert go(lp_intent="net_export") == (plan, "intent_mismatch")
    assert go(lp_intent=None) == (plan, "intent_mismatch")
    assert go(decision_hold=True) == (plan, "quarter_decision_hold")
    assert go(lp_row=_row(t(5, 15), 0.729)) == (plan, "not_better")
    assert go(lp_row=_row(t(5, 15), 0.5)) == (plan, "not_better")


# --- AC-5: each power_written signal alone -------------------------------------

_SIGNALS = {
    "applied_setpoint": lambda c: setattr(c, "_applied_setpoint_kw", -4.0),
    "last_setpoint_write": lambda c: setattr(c, "_last_setpoint_write", t(5, 15, 2)),
    "recent_stop": lambda c: c._recent_stops.append(
        {"at": t(5, 15, 1).isoformat(), "reason": "restart"}
    ),
    "own_stop": lambda c: setattr(c, "_last_own_stop", ("restart", t(5, 15, 1))),
    "power_samples": lambda c: setattr(c, "_quarter_power_samples", 3),
    "battery_energy": lambda c: setattr(c, "_quarter_battery_kwh", -0.02),
}


@pytest.mark.parametrize("signal", sorted(_SIGNALS))
async def test_each_power_written_signal_alone_blocks_the_takeover(
    signal, hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """AC-5: with exactly one signal set the open row stays; without, it is taken."""
    c, _ = await _frozen(hass, config_data, frank, live_surface, refresh_opt=True)
    await refresh(hass, c, live_surface, t(4, 45, 5))
    await refresh(hass, c, live_surface, t(5, 0, 5))
    _idle(c)
    now = t(5, 15, 5)
    assert c._open_quarter_power_written(now) is False
    _SIGNALS[signal](c)
    assert c._open_quarter_power_written(now) is True
    # the signal is not cleared by the refresh (stub the quarter reset)
    await refresh(hass, c, live_surface, now)
    assert _kwh(c, t(5, 15)) == pytest.approx(0.729)
    rec = c._splice_state["open_row_refresh"]
    assert rec["refused_reason"] == "power_written" and rec["ran"] is False


async def test_a_stop_in_an_earlier_quarter_does_not_block(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """A stop and a setpoint write before the quarter start are not this quarter's."""
    c, _ = await _frozen(hass, config_data, frank, live_surface, refresh_opt=True)
    await refresh(hass, c, live_surface, t(4, 45, 5))
    await refresh(hass, c, live_surface, t(5, 0, 5))
    _idle(c)
    c._last_own_stop = ("done", t(5, 14, 59))
    c._last_setpoint_write = t(5, 14, 58)
    c._recent_stops.append({"at": t(5, 10).isoformat()})
    assert c._open_quarter_power_written(t(5, 15, 5)) is False


# --- AC-6: disagreement matrix --------------------------------------------------


@pytest.mark.parametrize("hold", [False, True], ids=["no_hold", "hold"])
@pytest.mark.parametrize("running", [False, True], ids=["fresh", "running"])
@pytest.mark.parametrize("intent", ["grid_charge", "net_export"])
async def test_disagreement_matrix(
    intent,
    running,
    hold,
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface,
):
    """AC-6: B acts only where A has no executable row, nothing is written and no hold."""
    c, _ = await _frozen(
        hass, config_data, frank, live_surface, refresh_opt=True, intent=intent
    )
    await refresh(hass, c, live_surface, t(4, 45, 5))
    await refresh(hass, c, live_surface, t(5, 0, 5))
    _idle(c)
    if hold:
        _hold(c)
    if running:
        c._applied_setpoint_kw = -3.0
    # the 05:15 quarter: charge A has 0.729, export A has a hold row (no energy)
    before = _kwh(c, t(5, 15))
    await refresh(hass, c, live_surface, t(5, 15, 5))
    after = _kwh(c, t(5, 15))
    rec = c._splice_state["open_row_refresh"]
    if running:
        assert after == before and rec["refused_reason"] == "power_written"
    elif hold:
        assert after == before and rec["refused_reason"] == "quarter_decision_hold"
    else:
        assert rec["refused_reason"] is None
        assert after == pytest.approx(1.451 if intent == "grid_charge" else 1.2)
        assert after > before
    # the running dispatch and every other row are untouched
    if intent == "grid_charge":
        assert _kwh(c, t(5, 0)) == pytest.approx(1.629)
    assert _kwh(c, t(5, 30)) == pytest.approx(1.547 if intent == "grid_charge" else 0.5)
    if running:
        assert c._applied_setpoint_kw == -3.0


# --- AC-7: night fixture, option off vs on, default vs absent -------------------


async def _night(hass, config_data, frank, surface, *, option):
    c, _ = await _frozen(hass, config_data, frank, surface, refresh_opt=option)
    await refresh(hass, c, surface, t(4, 45, 5))
    seen = {}
    moment = t(5, 0, 5)
    while moment <= t(6, 0, 5):
        _idle(c)
        await refresh(hass, c, surface, moment)
        row = c._plan.row_covering(moment)
        seen[row.start.astimezone(t(5, 0).tzinfo).time().strftime("%H:%M")] = (
            row.battery_kwh,
            row.not_executable,
        )
        moment += timedelta(minutes=15)
    return c, seen


_FROZEN_NIGHT = {
    "05:00": (1.629, None),
    "05:15": (0.729, None),
    "05:30": (1.547, None),
    "05:45": (0.097, None),
    "06:00": (0.0, "lp_other_intent"),
}


async def test_night_option_off_keeps_the_frozen_rows(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """AC-7: off gives 0.729 / 0.097 / no executable row at 06:00."""
    off, seen = await _night(hass, config_data, frank, live_surface, option=False)
    for key, (kwh, reason) in _FROZEN_NIGHT.items():
        assert seen[key][0] == pytest.approx(kwh) and seen[key][1] == reason
    assert "open_row_refresh" not in off._splice_state


async def test_night_option_on_follows_the_lp_view(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """AC-7: on gives 1.451 for 05:15 and 1.548 for 06:00 (executable)."""
    on, seen = await _night(hass, config_data, frank, live_surface, option=True)
    assert seen["05:15"][0] == pytest.approx(1.451)
    assert seen["06:00"][0] == pytest.approx(1.548) and seen["06:00"][1] is None
    assert on._splice_state["open_row_refresh"]["to_kwh"] == pytest.approx(1.548)


async def test_night_default_config_equals_option_absent(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """AC-7: with the default option value the night is the option-off night.

    The coordinator is built with the default configuration (no explicit option);
    rows, reserve and splice keys are those of a run that never heard of the option.
    """
    from custom_components.alpha_ems_manager.coordinator import SourceConfig

    field = SourceConfig.__dataclass_fields__["execution_open_row_refresh"]
    assert field.default is False
    c, _ = await _frozen(hass, config_data, frank, live_surface, refresh_opt=False)
    c.config = replace(c.config, execution_open_row_refresh=field.default)
    reserve = c.backup_reserve.target_pct
    await refresh(hass, c, live_surface, t(4, 45, 5))
    moment = t(5, 0, 5)
    while moment <= t(6, 0, 5):
        _idle(c)
        await refresh(hass, c, live_surface, moment)
        row = c._plan.row_covering(moment)
        key = row.start.astimezone(t(5, 0).tzinfo).time().strftime("%H:%M")
        assert row.battery_kwh == pytest.approx(_FROZEN_NIGHT[key][0]), key
        assert row.not_executable == _FROZEN_NIGHT[key][1], key
        moment += timedelta(minutes=15)
    assert set(c._splice_state) == {
        "ran",
        "from_plan_id",
        "from_revision",
        "at",
        "rows_changed",
    }
    assert c.backup_reserve.target_pct == reserve


# --- AC-8: the record -------------------------------------------------------------


async def test_record_on_takeover_and_refusal_and_absent_when_off(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """AC-8: record on takeover and refusal; the key is absent with the option off."""
    c, _ = await _frozen(hass, config_data, frank, live_surface, refresh_opt=True)
    await refresh(hass, c, live_surface, t(4, 45, 5))
    await refresh(hass, c, live_surface, t(5, 0, 5))
    rec = c._splice_state["open_row_refresh"]
    assert set(rec) == {
        "ran",
        "at",
        "quarter_start",
        "from_kwh",
        "to_kwh",
        "refused_reason",
    }
    assert rec["refused_reason"] == "not_better"  # 1.629 already beats the LP 1.5
    _idle(c)
    await refresh(hass, c, live_surface, t(5, 15, 5))
    assert c._splice_state["open_row_refresh"]["ran"] is True


# --- AC-11: single authority off ---------------------------------------------------


async def test_option_on_with_single_authority_off_changes_nothing(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """AC-11: frozen rows stay as with both off; no splice state, no record."""
    c, _ = await _frozen(
        hass, config_data, frank, live_surface, refresh_opt=True, single=False
    )
    await refresh(hass, c, live_surface, t(4, 45, 5))
    await refresh(hass, c, live_surface, t(5, 0, 5))
    _idle(c)
    await refresh(hass, c, live_surface, t(5, 15, 5))
    assert c.config.execution_single_authority is False
    assert c.config.execution_open_row_refresh is True
    assert _kwh(c, t(5, 15)) == pytest.approx(0.729)
    assert _kwh(c, t(5, 0)) == pytest.approx(1.629)
    # Any state is the one the setup refresh left before the option was set: it never
    # ran a splice and carries no open_row_refresh key.
    state = c._splice_state
    assert state is None or (state["ran"] is False and "open_row_refresh" not in state)


# --- AC-9: no write site -----------------------------------------------------------


def test_new_code_has_no_inverter_write_site():
    """AC-9: the new coordinator helpers write nothing and name no register."""
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    src = ""
    for name in (
        "_refresh_open_quarter_row",
        "_open_quarter_power_written",
        "_open_row_refresh_record",
    ):
        src += inspect.getsource(getattr(AlphaEmsCoordinator, name))
    for forbidden in (
        "async_call",
        "0x0850",
        "0x0712",
        "0x084F",
        "async_write",
        "write_register",
    ):
        assert forbidden not in src
