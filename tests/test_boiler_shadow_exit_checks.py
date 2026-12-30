"""``boiler_shadow_exit_checks``: pure module, static no-write scan, payload."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.insight import boiler_exit_checks as m

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
MODULE = Path(m.__file__)


def _day(planned: float, measured: float, coverage: float | None = 1.0) -> dict:
    return {"planned_kwh": planned, "measured_kwh": measured, "coverage": coverage}


def _by_name(checks: list[dict]) -> dict[str, dict]:
    return {c["name"]: c for c in checks}


def test_settled_days_ok_missing_unknown() -> None:
    assert m.settled_days_check([_day(5, 5)] * 7)["status"] == "ok"
    low = m.settled_days_check([_day(5, 5)] * 6 + [_day(5, 5, None)])
    assert low["status"] == "missing"
    assert low["evidence"] == {"settled_days": 6, "required": 7}
    assert low["source"] == m.SRC_SETTLEMENT
    assert m.settled_days_check(None)["status"] == "unknown"


def test_plan_accuracy_ok_missing_unknown() -> None:
    ok = m.plan_accuracy_check([_day(5, 5.9)] * 7)
    assert ok["status"] == "ok"
    assert ok["evidence"]["share_within"] == 1.0
    off = m.plan_accuracy_check([_day(5, 5)] * 6 + [_day(5, 6.5)])
    assert off["status"] == "missing"
    assert off["evidence"]["days_within_tolerance"] == 6
    assert m.plan_accuracy_check([_day(5, 5)] * 3)["status"] == "missing"
    assert m.plan_accuracy_check([])["evidence"] == {"reason": "no_settled_days"}
    assert m.plan_accuracy_check("x")["status"] == "unknown"
    # A zero plan only matches a zero measurement.
    assert m.plan_accuracy_check([_day(0, 0.1)] * 7)["status"] == "missing"


def test_setpoint_readback_ok_missing_unknown() -> None:
    ok = m.setpoint_readback_check({"last_written_c": 55.0, "last_status": "written"})
    assert ok["status"] == "ok"
    assert ok["evidence"]["last_written_c"] == 55.0
    never = m.setpoint_readback_check({"last_written_c": None, "last_status": None})
    assert never["evidence"]["reason"] == "writer_never_ran"
    assert never["status"] == "missing"
    failed = m.setpoint_readback_check(
        {"last_written_c": None, "last_status": "verify_failed"}
    )
    assert failed["status"] == "missing"
    skipped = m.setpoint_readback_check(
        {"last_written_c": None, "last_status": "skipped"}
    )
    assert skipped["evidence"]["reason"] == "no_verified_write"
    assert m.setpoint_readback_check(None)["status"] == "unknown"
    assert m.setpoint_readback_check({"last_status": 3})["status"] == "unknown"


def test_other_writer_ok_missing_unknown() -> None:
    open_ = m.other_writer_check({"yield_until": NOW + timedelta(minutes=5)}, NOW)
    assert open_["status"] == "missing"
    assert open_["evidence"]["yield_window_open"] is True
    closed = m.other_writer_check({"yield_until": None}, NOW)
    assert closed["status"] == "unknown"
    assert closed["evidence"]["reason"] == "no_window_history"
    past = m.other_writer_check({"yield_until": NOW - timedelta(minutes=5)}, NOW)
    assert past["status"] == "unknown"
    clean = m.other_writer_check({"yield_until": None}, NOW, yield_windows_7d=0)
    assert clean["status"] == "ok"
    assert clean["evidence"]["yield_windows_7d"] == 0
    busy = m.other_writer_check({"yield_until": None}, NOW, yield_windows_7d=2)
    assert busy["status"] == "missing"
    assert busy["evidence"]["yield_windows_7d"] == 2
    bad = m.other_writer_check({"yield_until": None}, NOW, yield_windows_7d=-1)
    assert bad["status"] == "unknown"
    assert m.other_writer_check(None, NOW)["status"] == "unknown"
    assert m.other_writer_check({"yield_until": "x"}, NOW)["status"] == "unknown"


def test_legionella_ok_missing_unknown() -> None:
    recent = {"last_cycle": (NOW - timedelta(days=2)).isoformat()}
    ok = m.legionella_check(recent, NOW, planned_by_ems=True, due_in_horizon=False)
    assert ok["status"] == "ok"
    assert ok["evidence"]["planned_by_ems"] is True
    assert m.legionella_check(recent, NOW, planned_by_ems=False)["status"] == "missing"
    unattributed = m.legionella_check(recent, NOW)
    assert unattributed["status"] == "unknown"
    assert unattributed["evidence"]["reason"] == "attribution_not_recorded"
    stale = {"last_cycle": (NOW - timedelta(days=9)).isoformat()}
    assert m.legionella_check(stale, NOW, True)["evidence"]["reason"] == (
        "no_cycle_in_window"
    )
    none = m.legionella_check({"last_cycle": None}, NOW, True)
    assert none["evidence"]["reason"] == "no_cycle_completed"
    assert m.legionella_check(None, NOW)["status"] == "unknown"
    assert m.legionella_check({"last_cycle": "junk"}, NOW)["status"] == "unknown"


def test_comfort_minutes_unknown_no_source() -> None:
    check = m.comfort_check()
    assert check["status"] == "unknown"
    assert check["evidence"] == {"reason": "no_source"}


def _comfort_day(covered: float, below: float = 0.0, elapsed: float = 86400.0):
    return {"covered_s": covered, "below_s": below, "elapsed_s": elapsed}


def test_comfort_ok_missing_unknown() -> None:
    ok = m.comfort_check([_comfort_day(86400)] * 7)
    assert ok["status"] == "ok"
    assert ok["evidence"]["minutes_below_t_min"] == 0.0
    low = m.comfort_check([_comfort_day(86400, 600)] * 7)
    assert low["status"] == "missing"
    assert low["evidence"]["minutes_below_t_min"] == 70.0


def test_comfort_coverage_boundary_080() -> None:
    at = m.comfort_check([_comfort_day(80, 0, 100)])
    assert at["status"] == "ok"
    under = m.comfort_check([_comfort_day(79, 0, 100)])
    assert under["status"] == "unknown"
    assert under["evidence"]["reason"] == "insufficient_coverage"
    assert under["evidence"]["coverage"] == 0.79


def test_comfort_legacy_and_empty_days_are_insufficient() -> None:
    legacy = m.comfort_check([_comfort_day(None, None)])  # type: ignore[arg-type]
    assert legacy["evidence"]["reason"] == "insufficient_coverage"
    assert m.comfort_check([])["evidence"]["reason"] == "insufficient_coverage"
    assert m.comfort_check(None)["evidence"] == {"reason": "no_source"}


def test_build_fixed_order_and_json() -> None:
    checks = m.build_boiler_shadow_exit_checks(
        settlement_days=None,
        write_state=None,
        ownership=None,
        legionella_report=None,
        now=NOW,
    )
    assert [c["name"] for c in checks] == [
        "settled_days",
        "plan_accuracy",
        "setpoint_readback",
        "other_writer",
        "legionella_under_ems",
        "comfort_minutes_below_t_min",
    ]
    assert all(
        c["status"] in {"ok", "missing", "unknown"} and c["source"] for c in checks
    )
    json.dumps(checks)


def test_module_has_no_write_path() -> None:
    tree = ast.parse(MODULE.read_text())
    banned = {"async_call", "async_save", "async_delay_save", "async_update_entry"}
    calls = {
        n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    assert not calls & banned
    imports = {
        a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
    } | {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not any(i.startswith("homeassistant") for i in imports)


async def test_payload_through_real_diagnostics(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    options_before = dict(setup_integration.options)
    runner = setup_integration.runtime_data.ems_shadow
    runner.boiler_write.last_written_c = 55.0
    runner.boiler_ownership = type(runner.boiler_ownership)(
        yield_until=datetime.now(UTC) + timedelta(hours=1)
    )
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    checks = _by_name(payload["boiler_shadow_exit_checks"])
    assert len(checks) == 6
    assert checks["other_writer"]["status"] == "missing"
    assert checks["setpoint_readback"]["status"] == "missing"
    assert checks["comfort_minutes_below_t_min"]["evidence"] == {"reason": "no_source"}
    assert dict(setup_integration.options) == options_before
    json.dumps(payload["boiler_shadow_exit_checks"])


async def test_payload_unknown_when_runner_state_unreadable(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    runner = setup_integration.runtime_data.ems_shadow
    runner.boiler_ownership = None
    runner.boiler_write = None
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    checks = _by_name(payload["boiler_shadow_exit_checks"])
    assert checks["other_writer"]["status"] == "unknown"
    assert checks["setpoint_readback"]["status"] == "unknown"


async def test_payload_legionella_unknown_without_attribution(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """A recent cycle is reported unknown: the tracker records no planner."""
    coordinator = setup_integration.runtime_data
    tracker = getattr(coordinator, "legionella_tracker", None)
    assert tracker is not None
    tracker.last_cycle = datetime.now(UTC) - timedelta(days=1)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    check = _by_name(payload["boiler_shadow_exit_checks"])["legionella_under_ems"]
    assert check["status"] == "unknown"
    assert check["evidence"]["reason"] == "attribution_not_recorded"


def test_diagnostics_passes_report_attribution_to_the_check(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import diagnostics as d

    last = (NOW - timedelta(days=1)).isoformat()
    monkeypatch.setattr(d, "boiler_legionella_due_in_horizon", lambda *a: False)
    monkeypatch.setattr(d, "entry_options", lambda c: {})
    monkeypatch.setattr(d.dt_util, "utcnow", lambda: NOW)
    for planned, status in ((True, "ok"), (False, "missing"), (None, "unknown")):
        report = {"last_cycle": last, "planned_by_ems": planned}
        monkeypatch.setattr(d, "boiler_legionella_report", lambda *a, r=report: r)
        rows = d._boiler_shadow_exit_checks(None, None, {})
        assert _by_name(rows)["legionella_under_ems"]["status"] == status


def test_writer_never_ran_says_no_write_was_attempted() -> None:
    never = m.setpoint_readback_check({"last_written_c": None, "last_status": None})
    assert never["evidence"]["reason"] == "writer_never_ran"
    assert never["evidence"]["detail"] == "no write was attempted yet"
    written = m.setpoint_readback_check(
        {"last_written_c": 55.0, "last_status": "written"}
    )
    assert "detail" not in written["evidence"]


def test_other_writer_from_recorded_windows_0_1_and_repeated() -> None:
    """#4905: the status follows the recorded 7-day history."""
    own = {"yield_until": None}
    assert m.other_writer_check(own, NOW, 0)["status"] == "ok"
    one = m.other_writer_check(own, NOW, 1)
    assert (one["status"], one["evidence"]["yield_windows_7d"]) == ("missing", 1)
    many = m.other_writer_check(own, NOW, 5)
    assert (many["status"], many["evidence"]["yield_windows_7d"]) == ("missing", 5)
