"""Reserve-recovery status: pure helper, runner wiring and diagnostics block."""

from __future__ import annotations

import asyncio
import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.emergency_reserve.recovery_status import (
    recovery_status,
)
from custom_components.alpha_ems_manager.ems.optimizer.model import _recovery_open
from tests.ems.test_emergency_reserve_runtime import _off, _recovery_inputs
from tests.ems.test_recovery_unconfirmed_e2e import (
    MIN_KWH,
    RUNNER_NOW,
    SHORTFALL,
    SOC_KWH,
    _coord,
    _view_at,
)
from tests.test_ems_shadow_runner import no_registry_cache  # noqa: F401

# The LP plans against the rounded write floor: one percent of the pack above
# the configured minimum (#3627).
FLOOR_RAISE_KWH = 0.1
RUNNER_RAISE_KWH = 0.2  # the runner rig has a 20 kWh pack

KEYS = {
    "active",
    "charge_only",
    "budget_kwh",
    "measured_soc_kwh",
    "floor_kwh",
    "blocked_steps",
}


async def _status(**kw):
    out = await _off(_recovery_inputs(**kw))
    return out.problem, recovery_status(out.problem)


async def test_blocked_quarter_with_budget_is_active_and_charge_only():
    problem, status = await _status()
    assert set(status) == KEYS
    assert status["active"] is True
    assert status["charge_only"] is True
    assert status["budget_kwh"] == pytest.approx(1.1)
    assert status["measured_soc_kwh"] == pytest.approx(1.0)
    assert status["floor_kwh"] == pytest.approx(2.1)
    assert status["blocked_steps"] == problem.steps


@pytest.mark.parametrize("kw", [{"grid": False}, {"path": False}, {"soc": 2.1}])
async def test_no_permission_or_no_shortfall_is_inactive(kw):
    problem, status = await _status(**kw)
    assert status["active"] is False
    assert status["charge_only"] is False
    assert status["budget_kwh"] == 0.0
    assert status["active"] == _recovery_open(problem)


async def test_unblocked_shortfall_is_active_without_a_block():
    _, status = await _status(block=False)
    assert set(status) == KEYS
    assert status["active"] is True
    assert status["blocked_steps"] == 0
    assert status["budget_kwh"] == pytest.approx(1.1)


async def test_active_agrees_with_recovery_open_on_every_variant():
    problem, _ = await _status()
    mask = np.zeros(problem.steps, dtype=bool)
    mask[0] = True
    variants = [
        problem,
        dataclasses.replace(problem, recovery_grid_charge_kwh=0.0),
        dataclasses.replace(problem, block_arbitrage=False),
        dataclasses.replace(
            problem, block_arbitrage=False, block_arbitrage_steps=tuple(mask)
        ),
        dataclasses.replace(problem, allow_grid_charging=False),
        dataclasses.replace(problem, grid_charge_write_path=False),
    ]
    for p in variants:
        status = recovery_status(p)
        assert status["active"] == bool(_recovery_open(p))
    assert recovery_status(variants[3])["blocked_steps"] == 1


@pytest.mark.usefixtures("no_registry_cache")
def test_runner_publishes_the_status_through_diagnostics():
    coord = _coord()
    runner = coord.ems_shadow
    assert runner.recovery_status is None
    asyncio.run(runner.async_run(coord, RUNNER_NOW, _view_at(SOC_KWH)))
    block = runner.diagnostics()["reserve_recovery"]
    assert set(block) == KEYS | {
        "recovery_steps",
        "current_reason_key",
        "remaining_budget_kwh",
    }
    assert block["active"] is True and block["charge_only"] is True
    assert block["budget_kwh"] == pytest.approx(SHORTFALL + RUNNER_RAISE_KWH)
    assert block["measured_soc_kwh"] == pytest.approx(SOC_KWH)
    assert block["floor_kwh"] == pytest.approx(MIN_KWH + RUNNER_RAISE_KWH)
    assert isinstance(block["recovery_steps"], int)
    assert block["current_reason_key"] in ("reserve_recovery_buy", None)
    assert isinstance(block["remaining_budget_kwh"], float)
    for key, value in block.items():
        if key != "current_reason_key":
            assert isinstance(value, (bool, int, float))
    # A pack inside its window: recovery is closed, and the status follows it.
    asyncio.run(runner.async_run(coord, RUNNER_NOW, _view_at(MIN_KWH + 3.0)))
    block = runner.diagnostics()["reserve_recovery"]
    assert block["active"] is False and block["budget_kwh"] == 0.0


async def test_runner_context_from_the_problem():
    from custom_components.alpha_ems_manager.ems_runner import _recovery_context

    problem, status = await _status()
    ctx = _recovery_context(problem)
    assert ctx is not None
    assert ctx.floor_kwh == pytest.approx(status["floor_kwh"])
    assert ctx.shortfall_kwh == pytest.approx(1.1)
    assert ctx.soc_start_kwh == pytest.approx(1.0)


@pytest.mark.parametrize("kw", [{"grid": False}, {"path": False}, {"soc": 2.1}])
async def test_runner_context_is_none_without_shortfall(kw):
    from custom_components.alpha_ems_manager.ems_runner import _recovery_context

    problem, _ = await _status(**kw)
    assert _recovery_context(problem) is None


# -- steering status when the recovery expires (#1785) --------------------------


def _steering_coordinator(reason, *, own_mode_active=True, tariffs=None):
    from types import SimpleNamespace

    return SimpleNamespace(
        control_mode="active",
        entry=SimpleNamespace(data={}, options={}),
        ems_live=SimpleNamespace(
            own_mode_active=own_mode_active, reason=reason, blocked_reason=tariffs
        ),
        lp_plan_view=lambda: None,
    )


def _codes(coordinator, component):
    from custom_components.alpha_ems_manager import steering_status as ss

    return [b.code for b in ss.blockers_for(coordinator) if b.component == component]


COMPONENTS = ("battery", "ev", "boiler", "airco")


@pytest.mark.parametrize("component", COMPONENTS)
def test_recovery_timeout_shows_timed_out_not_recovering(component):
    codes = _codes(_steering_coordinator("recovery_timeout"), component)
    assert f"{component}.recovery_timed_out" in codes
    assert f"{component}.recovering" not in codes
    assert f"{component}.not_planned" not in codes


@pytest.mark.parametrize("component", COMPONENTS)
def test_lp_recovering_is_unchanged(component):
    codes = _codes(_steering_coordinator("lp_recovering"), component)
    assert f"{component}.recovering" in codes
    assert f"{component}.recovery_timed_out" not in codes


@pytest.mark.parametrize("component", COMPONENTS)
def test_gate_pending_still_shows_recovering(component):
    # A cold start (no valid marker) keeps the recovering status.
    coordinator = _steering_coordinator("lp_gate_pending")
    codes = _codes(coordinator, component)
    assert f"{component}.recovering" in codes
    assert f"{component}.recovery_timed_out" not in codes
    assert f"{component}.not_planned" not in codes
    assert "battery.startup_check" not in _codes(coordinator, "battery")


# -- battery start check after a restart with a valid marker (#3219) ------------

from datetime import UTC, datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from custom_components.alpha_ems_manager import steering_status as _ss  # noqa: E402

_ARMED = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)


def _marker_coordinator(
    *, marker=True, streak=3, recovery=None, armed_at=_ARMED, reason="lp_gate_pending"
):
    coordinator = _steering_coordinator(reason)
    coordinator.ems_live.marker_honoured = marker
    coordinator.ems_live.armed_at = armed_at
    coordinator.ems_live.chain = SimpleNamespace(
        ok_streak=streak, recovery_started_at=recovery
    )
    return coordinator


def _at(seconds):
    return patch.object(
        _ss.dt_util, "utcnow", return_value=_ARMED + timedelta(seconds=seconds)
    )


def _state(coordinator, seconds=1):
    with _at(seconds):
        return _ss.status_report(coordinator)["state"]


def test_marker_start_check_shows_startup_check_not_recovering():
    coordinator = _marker_coordinator()
    with _at(1):
        report = _ss.status_report(coordinator)
        facts = _ss.build_facts(coordinator)
    assert report["state"] == "battery.startup_check"
    assert "battery.recovering" not in [b["code"] for b in report["blockers"]]
    # The device facts keep the recovering fact for EV, boiler and airco.
    assert facts.lp_recovering is True and facts.lp_startup_check is True


@pytest.mark.parametrize("component", ["ev", "boiler", "airco"])
def test_start_check_keeps_recovering_for_the_other_components(component):
    with _at(1):
        codes = _codes(_marker_coordinator(), component)
    assert f"{component}.recovering" in codes
    assert not any("startup_check" in c for c in codes)


@pytest.mark.parametrize(
    "kw",
    [
        {"marker": False},
        {"marker": False, "streak": 0},
        {"streak": 2},
        {"recovery": _ARMED},
        {"armed_at": None},
        {"armed_at": "yesterday"},
    ],
    ids=["no-marker", "cold", "short-streak", "open-recovery", "no-arm", "bad-arm"],
)
def test_other_pending_gates_keep_recovering(kw):
    assert _state(_marker_coordinator(**kw)) == "battery.recovering"


def test_start_check_window_edges():
    coordinator = _marker_coordinator()
    limit = _ss.STARTUP_CHECK_MAX_SECONDS
    assert limit == 120
    assert _state(coordinator, 0) == "battery.startup_check"
    assert _state(coordinator, limit) == "battery.startup_check"
    assert _state(coordinator, limit + 1) == "battery.recovering"
    assert _state(coordinator, -1) == "battery.recovering"


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("lp_recovering", "battery.recovering"),
        ("recovery_timeout", "battery.recovery_timed_out"),
    ],
)
def test_other_reasons_never_show_the_start_check(reason, code):
    assert _state(_marker_coordinator(reason=reason)) == code


def test_startup_check_is_a_known_code():
    assert "battery.startup_check" in _ss.ALL_CODES
    assert "battery_startup_check" in _ss.STATE_OPTIONS


@pytest.mark.parametrize("component", COMPONENTS)
def test_outside_own_mode_neither_recovery_blocker_shows(component):
    coordinator = _steering_coordinator("recovery_timeout", own_mode_active=False)
    codes = _codes(coordinator, component)
    assert f"{component}.recovery_timed_out" not in codes
    assert f"{component}.recovering" not in codes


def test_the_state_is_the_timed_out_status_of_the_battery():
    from custom_components.alpha_ems_manager import steering_status as ss

    report = ss.status_report(_steering_coordinator("recovery_timeout"))
    assert report["state"] == "battery.recovery_timed_out"


def test_tariff_unconfirmed_keeps_its_precedence_for_the_battery():
    from custom_components.alpha_ems_manager.ems_runner import (
        BLOCKED_UNCONFIRMED_TARIFFS,
    )

    coordinator = _steering_coordinator(
        "recovery_timeout", tariffs=BLOCKED_UNCONFIRMED_TARIFFS
    )
    codes = _codes(coordinator, "battery")
    assert "battery.tariffs_unconfirmed" in codes
    assert "battery.recovery_timed_out" not in codes
    assert "battery.recovering" not in codes


@pytest.mark.parametrize("language", ["en", "nl"])
def test_every_timed_out_key_has_a_text_in_both_languages(language):
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "custom_components"
    data = json.loads(
        (root / "alpha_ems_manager" / "translations" / f"{language}.json").read_text(
            "utf-8"
        )
    )
    for component in (*COMPONENTS, "pv"):
        for kind in ("blocker", "step"):
            key = f"steering_status_{kind}_{component}_recovery_timed_out"
            assert data["exceptions"][key]["message"].strip()
        state = data["entity"]["sensor"]["steering_status"]["state"]
        assert state[f"{component}_recovery_timed_out"].strip()


def test_the_timed_out_texts_differ_from_the_recovering_texts():
    import json
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[2]
        / "custom_components/alpha_ems_manager/translations/en.json"
    )
    ex = json.loads(path.read_text("utf-8"))["exceptions"]
    for component in COMPONENTS:
        timed = ex[f"steering_status_blocker_{component}_recovery_timed_out"]
        recovering = ex[f"steering_status_blocker_{component}_recovering"]
        assert timed != recovering
        assert "timed out" in timed["message"]


# -- the timed-out text names the cause (#1785 step 4) --------------------------


def _texts(language):
    import json
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[2]
        / f"custom_components/alpha_ems_manager/translations/{language}.json"
    )
    ex = json.loads(path.read_text("utf-8"))["exceptions"]
    return {k: v["message"] for k, v in ex.items() if k.startswith("steering_status_")}


def _timed_out_coordinator(cause="default"):
    from types import SimpleNamespace

    coordinator = _steering_coordinator("recovery_timeout")
    if cause == "default":
        cause = SimpleNamespace(ok_solves=2, reloads=1, last_failure="infeasible")
    coordinator.ems_live.recovery_cause = cause
    # Permit the devices, so the recovery blocker is the one that shows. The EV
    # also needs the live stage, or its shadow gate blocker (#3578) shows first.
    coordinator.config = SimpleNamespace(control_execution_enabled=True, dry_run=False)
    coordinator.battery_owner = SimpleNamespace(state="automatic")
    coordinator.entry.options = {
        "ev_control_enabled": True,
        "ev_control_stage": "live",
        "permit_boiler": True,
        "airco_control_enabled": True,
    }
    return coordinator


def _reason(coordinator, component, texts):
    from custom_components.alpha_ems_manager import steering_status as ss

    report = ss.status_report(coordinator, texts)
    return next(b["reason"] for b in report["blockers"] if b["component"] == component)


@pytest.mark.parametrize("language", ["en", "nl"])
@pytest.mark.parametrize("component", COMPONENTS)
def test_timed_out_reason_names_the_cause(component, language):
    reason = _reason(_timed_out_coordinator(), component, _texts(language))
    assert "infeasible" in reason
    assert "2" in reason and "1" in reason
    assert "{" not in reason and "}" not in reason


@pytest.mark.parametrize("language", ["en", "nl"])
@pytest.mark.parametrize("component", [*COMPONENTS, "pv"])
def test_the_cause_text_has_the_same_placeholders_in_both_languages(
    component, language
):
    import re

    key = f"steering_status_blocker_{component}_recovery_timed_out_cause"
    found = set(re.findall(r"\{(\w+)\}", _texts(language)[key]))
    assert found == {"ok_solves", "reloads", "last_failure"}


def _incomplete_causes():
    from types import SimpleNamespace

    return {
        "no_cause": None,
        "no_failure": SimpleNamespace(ok_solves=2, reloads=1, last_failure=None),
        "blank_failure": SimpleNamespace(ok_solves=2, reloads=1, last_failure="  "),
        "no_solves": SimpleNamespace(ok_solves=None, reloads=1, last_failure="x"),
        "bool_reloads": SimpleNamespace(ok_solves=2, reloads=True, last_failure="x"),
        "empty_object": object(),
    }


@pytest.mark.parametrize("language", ["en", "nl"])
@pytest.mark.parametrize("name", list(_incomplete_causes()))
@pytest.mark.parametrize("component", COMPONENTS)
def test_unknown_cause_falls_back_to_the_generic_text(component, name, language):
    texts = _texts(language)
    coordinator = _timed_out_coordinator(_incomplete_causes()[name])
    reason = _reason(coordinator, component, texts)
    assert reason == texts[f"steering_status_blocker_{component}_recovery_timed_out"]
    assert reason.strip() and "{" not in reason and "None" not in reason


def test_missing_recovery_cause_attribute_is_the_generic_text():
    coordinator = _steering_coordinator("recovery_timeout")
    texts = _texts("en")
    assert (
        _reason(coordinator, "battery", texts)
        == texts["steering_status_blocker_battery_recovery_timed_out"]
    )


def test_cause_is_not_shown_while_only_recovering():
    coordinator = _timed_out_coordinator()
    coordinator.ems_live.reason = "lp_recovering"
    texts = _texts("en")
    for component in COMPONENTS:
        assert (
            _reason(coordinator, component, texts)
            == texts[f"steering_status_blocker_{component}_recovering"]
        )


@pytest.mark.parametrize("component", COMPONENTS)
def test_device_report_names_the_cause(component):
    from custom_components.alpha_ems_manager import steering_status as ss

    texts = _texts("en")
    device = ss.device_report(_timed_out_coordinator(), texts)[
        "airco_1" if component == "airco" else component
    ]
    assert device["blocker_code"] == f"{component}.recovery_timed_out"
    assert "infeasible" in device["blocker_text"]
    assert "{" not in device["blocker_text"]


@pytest.mark.parametrize("component", COMPONENTS)
def test_device_report_unknown_cause_is_generic(component):
    from custom_components.alpha_ems_manager import steering_status as ss

    texts = _texts("en")
    device = ss.device_report(_timed_out_coordinator(None), texts)[
        "airco_1" if component == "airco" else component
    ]
    assert (
        device["blocker_text"]
        == texts[f"steering_status_blocker_{component}_recovery_timed_out"]
    )


async def test_gap_inside_rounding_tolerance_reports_no_shortfall():
    # 0.06 kWh below the 2.1 kWh floor on a 10 kWh pack is 0.6 points: rounding.
    from custom_components.alpha_ems_manager.ems_runner import _recovery_context

    problem, status = await _status(soc=2.04)
    assert status["active"] is False
    assert status["budget_kwh"] == 0.0
    assert _recovery_context(problem) is None
