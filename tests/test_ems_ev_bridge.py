"""EV bridge in the shadow runner: charger entity to ``ev_reason``, no writes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_runner

from .test_ems_shadow_runner import NOW, _coordinator, _view

OPTS = {
    "ev_planning_enabled": True,
    "ev_charger_entity": "binary_sensor.stub_charger",
    "ev_departure_time": "07:00:00",
    "ev_required_energy_kwh": 10.0,
    "ev_power_min_w": 1400.0,
    "ev_power_max_w": 7000.0,
}


def _ev_coordinator(state: str | None, options=None):
    solved = []

    def solver(problem, seconds):
        solved.append(problem)
        return SimpleNamespace(steps=problem.steps)

    coord = _coordinator(solver)
    states = MagicMock()
    states.get.return_value = None if state is None else SimpleNamespace(state=state)
    coord.hass.states = states
    coord.hass.services = MagicMock()
    coord.entry = SimpleNamespace(data={}, options=OPTS if options is None else options)
    return coord, solved


def _run(coord):
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))


def test_read_ev_state_returns_plain_values():
    hass = MagicMock()
    for raw, want in (
        ("on", True),
        ("off", False),
        ("unavailable", None),
        ("unknown", None),
        ("weird", None),
    ):
        hass.states.get.return_value = SimpleNamespace(state=raw)
        assert ems_runner.read_ev_state(hass, OPTS).connected is want
    hass.states.get.return_value = None
    assert ems_runner.read_ev_state(hass, OPTS).connected is None
    assert ems_runner.read_ev_state(hass, {}).connected is None


def test_connected_charger_adds_the_ev_only_when_live_and_calls_no_service():
    coord, solved = _ev_coordinator("on", {**OPTS, "ev_control_stage": "live"})
    _run(coord)
    assert coord.ems_shadow.ev_reason is None
    assert len(solved[0].loads) == 1
    coord.hass.services.async_call.assert_not_called()


def test_shadow_keeps_the_ev_out_of_the_lp_and_plans_beside_it():
    coord, solved = _ev_coordinator("on")
    _run(coord)
    assert coord.ems_shadow.ev_reason is None
    assert all(p.loads == () for p in solved)
    assert coord.ems_shadow._ev_side is not None
    coord.hass.services.async_call.assert_not_called()


def test_reasons_are_recorded_and_no_ev_is_planned():
    for state, reason in (
        ("off", "not_connected"),
        ("unavailable", "state_unknown"),
        (None, "state_unknown"),
    ):
        coord, solved = _ev_coordinator(state)
        _run(coord)
        assert coord.ems_shadow.ev_reason == reason
        assert solved[0].loads == ()


def test_disabled_plan_is_identical_to_the_plan_without_ev_options():
    off, solved_off = _ev_coordinator("on", {**OPTS, "ev_planning_enabled": False})
    none, solved_none = _ev_coordinator("on", {})
    _run(off)
    _run(none)
    assert off.ems_shadow.ev_reason == "disabled"
    assert solved_off[0] == solved_none[0]
    assert solved_off[0].loads == ()


def _entity_states(mapping):
    def get(entity_id):
        raw = mapping.get(entity_id)
        return (
            None if raw is None else SimpleNamespace(state=raw[0], last_changed=raw[1])
        )

    return get


def test_read_ev_state_assesses_soc_health():
    from datetime import UTC, datetime, timedelta

    now = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
    opts = {**OPTS, "ev_soc_entity": "sensor.soc"}
    hass = MagicMock()
    for raw, changed, health, soc in (
        ("55", now, "ok", 55.0),
        ("55", now - timedelta(hours=3), "ok", 55.0),
        ("55", now - timedelta(hours=25), "stale", None),
        ("155", now, "implausible", None),
        ("unavailable", now, "unavailable", None),
    ):
        hass.states.get.side_effect = _entity_states(
            {"binary_sensor.stub_charger": ("on", now), "sensor.soc": (raw, changed)}
        )
        st = ems_runner.read_ev_state(hass, opts, now)
        assert (st.connected, st.soc_health, st.soc) == (True, health, soc)
    assert ems_runner.read_ev_state(hass, OPTS, now).soc_health is None


def test_import_limit_reaches_main_and_fallback_problem_only_when_set():
    for limit, want in ((3.5, 3.5), (None, None)):
        opts = {**OPTS, "ev_control_stage": "live"}
        if limit is not None:
            opts["ev_grid_import_limit_kw"] = limit
        coord, solved = _ev_coordinator("on", opts)
        _run(coord)
        assert solved[0].max_import_kw == want
        for problem in solved:
            assert problem.max_import_kw == want


def test_stale_soc_without_fallback_is_visible_in_the_shadow():
    from datetime import UTC, datetime

    opts = {**OPTS, "ev_soc_entity": "sensor.soc"}
    coord, solved = _ev_coordinator("on", opts)
    old = datetime(2020, 1, 1, tzinfo=UTC)
    coord.hass.states.get.side_effect = _entity_states(
        {"binary_sensor.stub_charger": ("on", old), "sensor.soc": ("50", old)}
    )
    _run(coord)
    assert coord.ems_shadow.ev_reason == "soc_stale"
    assert solved[0].loads == ()
    assert coord.ems_shadow.ev_plan.diagnostics()["plan_reason"] == "soc_stale"


def test_stale_soc_fallback_through_the_runner_after_the_wait():
    from datetime import UTC, datetime, timedelta

    def cycle(coord, at):
        asyncio.run(coord.ems_shadow.async_run(coord, at, _view()))

    old = datetime(2020, 1, 1, tzinfo=UTC)
    base = {
        **OPTS,
        "ev_soc_entity": "sensor.soc",
        "ev_battery_kwh": 50.0,
        "ev_unknown_soc_min_target": 0.5,
        "ev_unknown_soc_wait_min": 30.0,
    }
    for opts, want in (
        (base, "soc_fallback_min_target"),
        ({k: v for k, v in base.items() if "unknown" not in k}, "soc_stale"),
    ):
        coord, _ = _ev_coordinator("on", opts)
        coord.hass.states.get.side_effect = _entity_states(
            {"binary_sensor.stub_charger": ("on", old), "sensor.soc": ("50", old)}
        )
        cycle(coord, NOW)  # plug-in seen: the wait starts
        assert coord.ems_shadow.ev_reason == "soc_stale"
        cycle(coord, NOW + timedelta(minutes=31))
        assert coord.ems_shadow.ev_reason == want
        diag = coord.ems_shadow.ev_plan.diagnostics()
        assert diag["plan_reason"] == want
        if want != "soc_stale":
            assert diag["need_source"] == "unknown_soc_min_target"


def _suspended_run(monkeypatch, outage_state):
    """Run one cycle with the LP suspended; return the EV write and boiler spies."""
    from unittest.mock import AsyncMock

    coord, _ = _ev_coordinator("on", {**OPTS, "ev_control_stage": "live"})
    # The charger exposes its limit, so the live gate's read-back is available.
    coord.hass.states.get.return_value = SimpleNamespace(
        state="on",
        attributes={"current": 16.0},
    )
    coord.data = {"outage": {"state": outage_state}}
    coord.control_mode = "auto"
    coord.own_contexts = MagicMock()
    ev_write = AsyncMock()
    boiler = AsyncMock()
    monkeypatch.setattr(ems_runner, "lp_suspended_now", lambda c: True)
    monkeypatch.setattr(ems_runner, "async_write_ev_limit", ev_write)
    monkeypatch.setattr(ems_runner.ShadowRunner, "_write_boiler", boiler)
    _run(coord)
    return ev_write, boiler


def test_suspended_confirmed_outage_still_stops_the_ev(monkeypatch):
    for state in ("confirmed", "recovering"):
        ev_write, boiler = _suspended_run(monkeypatch, state)
        ev_write.assert_awaited_once()
        assert ev_write.await_args.args[1].on is False
        # Suspended: the boiler gets the TTL fallback only, never an intent.
        boiler.assert_awaited_once()
        assert boiler.await_args.kwargs["fallback_only"] is True


def test_suspended_without_outage_block_makes_no_ev_write(monkeypatch):
    for state in ("normal", None):
        ev_write, _ = _suspended_run(monkeypatch, state)
        ev_write.assert_not_awaited()


def _limit_run(limit_raw, unit, *, soc="50", extra=None):
    """One runner cycle with a car limit entity; return the shadow and its plan."""
    from datetime import UTC, datetime

    now = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
    opts = {
        **OPTS,
        "ev_soc_entity": "sensor.soc",
        "ev_charge_limit_entity": "number.car_limit",
        "ev_battery_kwh": 50.0,
        "ev_charge_efficiency": 1.0,
        **(extra or {}),
    }
    coord, _ = _ev_coordinator("on", opts)
    base = _entity_states(
        {
            "binary_sensor.stub_charger": ("on", now),
            "sensor.soc": (soc, now),
            "number.car_limit": (limit_raw, now),
        }
    )

    def get(entity_id):
        got = base(entity_id)
        if got is not None and entity_id == "number.car_limit" and unit:
            got.attributes = {"unit_of_measurement": unit}
        return got

    coord.hass.states.get.side_effect = get
    asyncio.run(coord.ems_shadow.async_run(coord, now, _view()))
    return coord.ems_shadow


def test_car_charge_limit_is_the_target_through_the_runner():
    # AC-1: limit 80 %, SoC 50 %, 50 kWh battery -> 15 kWh to 80 %.
    shadow = _limit_run("80", "%", extra={"ev_target_soc": 0.9})
    assert shadow._ev_spec.soft_target_kwh == pytest.approx(15.0)
    # A different limit moves the target: the wiring really reads the entity.
    assert _limit_run("60", "%")._ev_spec.soft_target_kwh == pytest.approx(5.0)


def test_car_charge_limit_fraction_and_clamp_through_the_runner():
    assert _limit_run("0.7", None)._ev_spec.soft_target_kwh == pytest.approx(10.0)
    # With a % unit, 1 is one percent (below the SoC: nothing to charge).
    assert _limit_run("1", "%")._ev_spec.soft_target_kwh == 0.0
    # Above 100 is clamped to 100 %.
    assert _limit_run("150", "%")._ev_spec.soft_target_kwh == pytest.approx(25.0)


def test_unreadable_car_charge_limit_falls_back_with_reason_through_the_runner():
    for raw in ("unavailable", "unknown", "abc", "0", "-5"):
        shadow = _limit_run(raw, "%", extra={"ev_target_soc": 0.6})
        assert shadow._ev_spec.soft_target_kwh == pytest.approx(5.0)  # stored 60 %
        assert shadow.ev_reason == "car_limit_unavailable"


def test_3947_runner_horizon_is_24h_from_plug_in_without_departure():
    from datetime import timedelta

    opts = {k: v for k, v in OPTS.items() if k != "ev_departure_time"}
    coord, _ = _ev_coordinator("on", {**opts, "ev_control_stage": "live"})
    runner = coord.ems_shadow
    _run(coord)  # first observed cycle at NOW: plug-in is NOW 10:07
    assert runner._ev_spec.departure_step == 97  # 24 h, rounded up to the quarter
    later = NOW + timedelta(hours=5)
    asyncio.run(runner.async_run(coord, later, _view()))
    # still the same plug-in: its 24 h end is 19 h 07 min from 15:00 -> 77.
    assert runner._ev_spec.departure_step == 77


# --- #3948: no car connected means no plan and no EV load -------------------


def _flip(coord, state):
    coord.hass.states.get.return_value = SimpleNamespace(state=state)


def test_3948_ac1_disconnected_has_empty_plan_and_lp_without_ev_load_rows():
    for stage in ("live", "shadow"):
        coord, solved = _ev_coordinator("off", {**OPTS, "ev_control_stage": stage})
        _run(coord)
        runner = coord.ems_shadow
        assert runner.ev_reason == "not_connected"
        assert runner._ev_spec is None and runner._ev_side is None
        assert runner._ev_plan is None
        assert all(p.loads == () for p in solved)  # the problem the bridge built


def test_3948_ac2_ac3_unplug_drops_plan_and_load_same_cycle_reconnect_is_fresh():
    from datetime import timedelta

    coord, solved = _ev_coordinator("on", {**OPTS, "ev_control_stage": "live"})
    runner = coord.ems_shadow
    _run(coord)
    assert len(solved[-1].loads) == 1
    assert runner._ev_device_plan(NOW, SimpleNamespace(plan=None)) is not None
    runner._ev_plan = (NOW, (4.0,) * 96)  # a stored plan from this session
    stale = runner._ev_plan
    _flip(coord, "off")
    asyncio.run(coord.ems_shadow.async_run(coord, NOW + timedelta(minutes=1), _view()))
    assert solved[-1].loads == ()  # no EV load in the LP in the cycle after unplug
    assert runner._ev_spec is None and runner._ev_plan is None
    assert runner.ev_reason == "not_connected"
    dp = runner._ev_device_plan(NOW + timedelta(minutes=1), SimpleNamespace(plan=None))
    assert dp.intent.on is False
    _flip(coord, "on")
    later = NOW + timedelta(hours=5)
    asyncio.run(coord.ems_shadow.async_run(coord, later, _view()))
    assert len(solved[-1].loads) == 1
    assert runner._ev_plan is None or runner._ev_plan != stale
    assert runner._ev_connected_since == later  # horizon restarts at reconnect


def test_4100_view_carries_target_and_need_source_through_the_runner():
    shadow = _limit_run("80", "%", extra={"ev_target_soc": 0.9})
    assert shadow.ev_view.target_source == "car_limit"
    assert shadow.ev_view.need_source == "soc"
    optioned = _limit_run("unavailable", "%", extra={"ev_target_soc": 0.6})
    assert optioned.ev_view.target_source == "option"
    assert optioned.ev_view.need_source == "soc"


BATTERY_COUNTER = "sensor.alphaess_today_s_energy_charge_battery"
CAR_ENERGY = "sensor.easee_session_energy"


@pytest.mark.parametrize(
    ("entity", "want"), [(BATTERY_COUNTER, None), (CAR_ENERGY, 4.5)]
)
def test_read_ev_state_ignores_battery_counter_energy(entity, want):
    """#4270 site read_ev_state: a rejected entity is not read, a genuine one is."""
    from datetime import UTC, datetime

    now = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
    hass = MagicMock()
    hass.states.get.side_effect = _entity_states(
        {
            "binary_sensor.stub_charger": ("on", now),
            entity: ("4.5", now),
        }
    )
    st = ems_runner.read_ev_state(hass, {**OPTS, "ev_energy_added_entity": entity}, now)
    assert st.energy_kwh == want
