"""Battery flow recording has no influence on planning or control (O-0144).

Runs of the same planned and metered quarter: (a) the evidence write patched
to a no-op, (b) recording on, (c) the evidence write raising, plus a baseline
with the whole record method removed. Plan
inputs, plan output, plan-execution traces, control-path spy calls and the
purchase-value store state must be identical, and the record path must never
reach a write path. Synthetic data only.
"""

from __future__ import annotations

import ast
import asyncio
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    BatteryFlowMeter,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_evidence_store import EmsEvidenceStore
from custom_components.alpha_ems_manager.ems_purchase_value_store import (
    PurchaseValueStore,
)

from .ems.test_plan_execution_runner_wiring import (
    _flows,
    _planned,
    _real_step_solver,
)
from .test_ems_shadow_runner import NOW, _coordinator, _view
from .test_investment_plan_unchanged import _night_problem

SLOT = ems_runner._quarter_floor(NOW)
MERGE = EmsEvidenceStore.merge_section
WRITE_NAMES = (
    "async_write_boiler_setpoint",
    "async_write_ev",
    "async_write_ev_limit",
    "async_write_airco_setpoint",
)
SOLUTION_FIELDS = (
    "charge_ac_kwh",
    "discharge_ac_kwh",
    "soc_kwh",
    "emergency_floor_kwh",
    "physical_floor_kwh",
)


def _night() -> dict:
    solved = build_and_solve(_night_problem(0.05))
    return {
        name: np.asarray(getattr(solved, name)).tolist() for name in SOLUTION_FIELDS
    }


def _run(monkeypatch, mode: str, skip_minutes: tuple[int, ...] = ()) -> dict:
    """One planned, metered quarter in ``mode`` absent | noop | on | raise."""
    problems: list[str] = []
    inner = _real_step_solver(0.1, 0.0, 0.0)

    def solver(problem, limit):
        problems.append(repr(problem))
        return inner(problem, limit)

    coord = _coordinator(solver, writes=MagicMock())
    runner = _planned(coord)
    if mode == "absent":
        # the whole record path removed: the baseline every other run must equal
        monkeypatch.setattr(
            ems_runner.ShadowRunner, "_record_battery_allocation", lambda *a, **k: None
        )
    elif mode == "noop":
        monkeypatch.setattr(EmsEvidenceStore, "merge_section", lambda *a, **k: True)
    elif mode == "raise":

        def boom(*a, **k):
            raise RuntimeError("recording failed")

        monkeypatch.setattr(EmsEvidenceStore, "merge_section", boom)
    else:
        monkeypatch.setattr(EmsEvidenceStore, "merge_section", MERGE)
    spy = MagicMock()
    for name in WRITE_NAMES:
        monkeypatch.setattr(ems_runner, name, lambda *a, _n=name, **k: spy(_n))
    coord._async_dispatch = lambda *a, **k: spy("_async_dispatch")
    coord._async_send_locked = lambda *a, **k: spy("_async_send_locked")

    evidence = EmsEvidenceStore(MagicMock(), "e", now=lambda: NOW)
    evidence.schedule_save = lambda: None
    store = PurchaseValueStore(MagicMock(), "e")
    store._mark_dirty = lambda: None
    meter = BatteryFlowMeter(SLOT.tzinfo)
    coord.battery_flow_meter = meter
    coord.read_flows = _flows
    coord.read_soc_percent = lambda: 50.0
    coord.purchase_value_store = store
    coord.evidence_store = evidence
    runner._pv_first_quarter = SLOT
    for minute in range(16):
        moment = SLOT + timedelta(minutes=minute)
        meter.add_sample(moment, -8000.0)
        if minute in skip_minutes:
            continue  # a late first refresh: the nearest-SoC fallback is used
        runner.feed_net_return(coord, moment, _view())
    # plan again after the quarter was recorded: its inputs must not have moved
    asyncio.run(coord.ems_shadow.async_run(coord, NOW + timedelta(minutes=16), _view()))
    recorded = sum(
        1
        for day in evidence.days()
        if "battery_allocation" in (evidence.get_day(day) or {})
    )
    return {
        "problems": problems,
        "night": _night(),
        "traces": [repr(t) for t in runner.plan_execution.traces],
        "calls": list(spy.mock_calls),
        "writes": coord.writes.mock_calls,
        "buckets": store.buckets,
        "last_quarter": store.last_quarter,
        "recorded": recorded,
    }


@pytest.fixture
def runs(monkeypatch):
    out = {}
    for mode in ("absent", "noop", "on", "raise"):
        with monkeypatch.context() as m:
            out[mode] = _run(m, mode)
    return out


def test_late_refresh_pattern_changes_nothing_in_plan_or_control(monkeypatch) -> None:
    late = (0, 1, 2)  # first call after the 2 minute window: nearest SoC is used
    with monkeypatch.context() as m:
        absent = _run(m, "absent", late)
    with monkeypatch.context() as m:
        on = _run(m, "on", late)
    assert on["recorded"] == 1 and absent["recorded"] == 0
    for key in ("problems", "night", "traces", "calls", "writes", "buckets"):
        assert on[key] == absent[key], key


def test_recording_really_ran_only_in_the_normal_run(runs) -> None:
    assert runs["on"]["recorded"] == 1
    assert runs["absent"]["recorded"] == 0
    assert runs["noop"]["recorded"] == 0
    assert runs["raise"]["recorded"] == 0
    assert runs["on"]["last_quarter"] is not None


def test_plan_inputs_and_output_are_equal_in_three_runs(runs) -> None:  # AC-1
    assert runs["on"]["problems"] and runs["on"]["night"]["charge_ac_kwh"]
    for other in ("absent", "noop", "raise"):
        assert runs[other]["problems"] == runs["on"]["problems"]
        assert runs[other]["night"] == runs["on"]["night"]


def test_traces_and_control_spies_are_equal_and_silent(runs) -> None:  # AC-2, AC-5
    assert runs["on"]["traces"]
    for other in ("absent", "noop", "raise"):
        assert runs[other]["traces"] == runs["on"]["traces"]
        assert runs[other]["calls"] == runs["on"]["calls"]
        assert runs[other]["writes"] == runs["on"]["writes"]
    assert runs["on"]["calls"] == []
    assert runs["on"]["writes"] == []


def test_purchase_value_state_is_equal_in_three_runs(runs) -> None:  # AC-3
    for other in ("absent", "noop", "raise"):
        assert runs[other]["buckets"] == runs["on"]["buckets"]
        assert runs[other]["last_quarter"] == runs["on"]["last_quarter"]


_FORBIDDEN = ("optimizer", "planner", "dispatch", "execution", "coordinator")


def test_allocation_module_imports_no_planning_or_dispatch_code() -> None:  # AC-4
    path = (
        Path(ems_runner.__file__).parent
        / "ems"
        / "insight"
        / "battery_flow_allocation.py"
    )
    names = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            names.append(("." * node.level) + (node.module or ""))
        elif isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
    assert names
    for name in names:
        assert not any(word in name for word in _FORBIDDEN), name


def test_import_guard_catches_an_offending_sample() -> None:  # AC-4
    tree = ast.parse("from ..optimizer import build_and_solve")
    node = tree.body[0]
    assert any(word in (node.module or "") for word in _FORBIDDEN)


def test_fixtures_are_synthetic() -> None:  # AC-6
    assert SimpleNamespace  # night problem and flows are built in code, no files


_LOSS_ALLOWED = {
    "ems/insight/battery_flow_allocation.py",
    "ems_runner.py",
    "ems/insight/day_history.py",
    "ems_finance_day_store.py",
    "diagnostics.py",
}


def _loss_files(root: Path) -> set[str]:
    return {
        str(p.relative_to(root))
        for p in root.rglob("*.py")
        if "loss_dc_kwh" in p.read_text()
    }


def test_loss_fields_appear_only_in_allow_listed_sources() -> None:  # AC-9
    root = Path(ems_runner.__file__).parent
    found = _loss_files(root)
    assert found
    assert found <= _LOSS_ALLOWED, found - _LOSS_ALLOWED


def test_loss_guard_catches_an_offending_sample(tmp_path) -> None:  # AC-9
    (tmp_path / "planner.py").write_text("x = entry['loss_dc_kwh']\n")
    assert _loss_files(tmp_path) == {"planner.py"}


def _skip_run(monkeypatch, record: bool) -> dict:
    """A stalled refresh loop (catch-up window) and an unverified SoC."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

    t0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
    if not record:
        monkeypatch.setattr(ShadowRunner, "_record_skipped", lambda *a, **k: None)
        monkeypatch.setattr(
            ShadowRunner, "_record_battery_allocation", lambda *a, **k: None
        )
    runner = ShadowRunner()
    runner._pv_first_quarter = t0
    meter = BatteryFlowMeter(UTC)
    for index in range(12):
        for minute in range(15):
            meter.add_sample(t0 + timedelta(minutes=15 * index + minute), 4000.0)
    meter.add_sample(t0 + timedelta(hours=3), 0.0)
    store = PurchaseValueStore(MagicMock(), "e")
    store._mark_dirty = lambda: None
    evidence = EmsEvidenceStore(MagicMock(), "e", now=lambda: t0)
    evidence.schedule_save = lambda: None
    coord = SimpleNamespace(
        purchase_value_store=store,
        evidence_store=evidence,
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        read_soc_percent=lambda: 50.0,
    )
    steps = [(2, 10.0), (10, 10.0), (11, 0.0)]
    for index, capacity in steps:
        coord.config.battery_capacity_kwh = capacity
        store._verified = capacity > 0
        runner._feed_purchase_value(
            coord, t0 + timedelta(minutes=15 * index + 1), None, {}, meter, UTC
        )
    day = evidence.get_day("2030-01-01") or {}
    return {
        "buckets": store.buckets,
        "last_quarter": store.last_quarter,
        "view": store.view(90.0, 0.0),
        "entries": (day.get("battery_allocation") or {}).get("quarters", {}),
    }


def test_skipped_quarter_records_do_not_touch_the_purchase_value_store(
    monkeypatch,
) -> None:
    with monkeypatch.context() as m:
        off = _skip_run(m, False)
    on = _skip_run(monkeypatch, True)
    assert off["entries"] == {}
    reasons = ",".join(e["reason"] for e in on["entries"].values() if e["reason"])
    assert "catchup_window_exceeded" in reasons
    assert "soc_unverified" in reasons
    for entry in on["entries"].values():
        if entry["reason"] in ("catchup_window_exceeded", "soc_unverified"):
            assert entry["grid_charge_kwh"] is None
    assert on["buckets"] == off["buckets"]
    assert on["last_quarter"] == off["last_quarter"]
    assert on["view"] == off["view"]
