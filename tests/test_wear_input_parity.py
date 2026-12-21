"""Parity: the planner wear and the settlement/diagnostics wear agree.

``wear_for_battery`` (snapshot path: planner, missed value) and
``resolved_wear_dc`` (coordinator path: settlement, comparison, diagnostics)
both call ``resolve_wear_dc`` with separately derived inputs. These tests build
the real snapshot with ``snapshot_from_coordinator`` and assert both paths give
the same rate and the same inputs.
"""

from __future__ import annotations

import ast
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import diagnostics, ems_runner
from custom_components.alpha_ems_manager import ems_bridge as b

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
CAPACITY = 10.0
# A stored AC throughput cost above the derived wear: the floor binds, so the
# efficiency input reaches the rate.
FLOOR = {"battery_throughput_cost_eur_per_kwh": 0.2}


def _exposure(n_days: int, throughput_kwh: float = 10.0) -> SimpleNamespace:
    days = {
        f"2026-01-{i + 1:02d}": {"step_quarters": 96, "throughput_kwh": throughput_kwh}
        for i in range(n_days)
    }
    return SimpleNamespace(days=days)


def _coordinator(*, exposure, learned_capacity=None, override_pct=None, options=None):
    cfg = SimpleNamespace(
        battery_capacity_kwh=CAPACITY,
        battery_min_soc_percent=20.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        battery_efficiency_override_percent=override_pct,
    )
    coord = SimpleNamespace(
        config=cfg,
        entry=SimpleNamespace(
            data={}, options={"battery_investment_eur": 5000.0, **(options or {})}
        ),
        soc_kwh=5.0,
        learned_battery=SimpleNamespace(
            capacity_kwh=learned_capacity, confidence={}, round_trip=None
        ),
    )
    if exposure is not None:
        coord.wear_exposure = exposure
    return coord


# (id, exposure, learned capacity): cpy known / unknown, learned in / out of range.
CASES = [
    ("cpy_known_no_learned", _exposure(30), None),
    ("cpy_known_learned_in_range", _exposure(30), 8.5),
    ("cpy_known_learned_out_of_range", _exposure(30), 1.0),
    ("cpy_unknown_no_learned", None, None),
    ("cpy_unknown_learned_in_range", None, 8.5),
    ("cpy_unknown_learned_out_of_range", None, 99.0),
]


def _both(coord):
    snap = b.snapshot_from_coordinator(coord, NOW)
    battery = b._battery(snap)
    assert battery is not None
    return snap, battery, b.wear_for_battery(snap, battery), b.resolved_wear_dc(coord)


@pytest.mark.parametrize("options", [{}, FLOOR], ids=["derived", "floor"])
@pytest.mark.parametrize("override", [None, 80.0])
@pytest.mark.parametrize(
    ("exposure", "learned"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
def test_planner_and_settlement_wear_agree(exposure, learned, override, options):
    coord = _coordinator(
        exposure=exposure,
        learned_capacity=learned,
        override_pct=override,
        options=options,
    )
    _snap, _battery, planner, settle = _both(coord)
    assert planner.eur_per_dc_kwh > 0
    assert planner.eur_per_dc_kwh == pytest.approx(settle.eur_per_dc_kwh, abs=1e-9)
    assert planner.inputs["used_capacity_kwh"] == pytest.approx(
        settle.inputs["used_capacity_kwh"]
    )
    assert planner.inputs["evidence_days"] == settle.inputs["evidence_days"]
    assert planner.inputs["marginal_factor"] == pytest.approx(
        settle.inputs["marginal_factor"]
    )
    assert planner.source == settle.source


def test_the_cases_cover_known_and_unknown_cpy_and_both_capacity_branches():
    seen = set()
    for _id, exposure, learned in CASES:
        coord = _coordinator(exposure=exposure, learned_capacity=learned)
        res = b.resolved_wear_dc(coord)
        seen.add((b.usage_ratio_for(coord) is not None, res.inputs["capacity_kwh"]))
    assert {k for k, _ in seen} == {True, False}
    assert {cap for _, cap in seen} == {CAPACITY, 8.5}


def _planner_wear(snap, battery):
    return b.wear_for_battery(snap, battery).eur_per_dc_kwh


@pytest.mark.parametrize("exposure", [_exposure(30), None], ids=["cpy", "no_cpy"])
def test_parity_detects_a_changed_capacity_input(exposure):
    coord = _coordinator(exposure=exposure, override_pct=80.0)
    snap, battery, planner, settle = _both(coord)
    assert planner.eur_per_dc_kwh == pytest.approx(settle.eur_per_dc_kwh, abs=1e-9)
    drifted = replace(battery, capacity_kwh=battery.capacity_kwh * 1.5)
    assert _planner_wear(snap, drifted) != pytest.approx(
        settle.eur_per_dc_kwh, abs=1e-9
    )
    assert b.wear_for_battery(snap, drifted).inputs[
        "used_capacity_kwh"
    ] != pytest.approx(settle.inputs["used_capacity_kwh"])


@pytest.mark.parametrize("exposure", [_exposure(30), None], ids=["cpy", "no_cpy"])
def test_parity_detects_a_changed_efficiency_input(exposure):
    coord = _coordinator(exposure=exposure, override_pct=80.0, options=FLOOR)
    snap, battery, planner, settle = _both(coord)
    assert planner.eur_per_dc_kwh == pytest.approx(settle.eur_per_dc_kwh, abs=1e-9)
    band = replace(battery.bands[0], eta_charge=0.99, eta_discharge=0.99)
    drifted = replace(battery, bands=(band,))
    assert _planner_wear(snap, drifted) != pytest.approx(
        settle.eur_per_dc_kwh, abs=1e-9
    )


# --- one apply_raise for every planner-rate resolved_wear_dc call -----------

RAISE = 1.5
PKG = Path(b.__file__).parent
# The one deliberate un-raised call: the provenance report shows the un-raised
# value on purpose (the provenance_report argument). (file, enclosing function)
UNRAISED_ALLOW_LIST = {("diagnostics.py", "async_get_config_entry_diagnostics")}


def _raised_coordinator():
    coord = _coordinator(exposure=_exposure(30))
    coord.read_flows = lambda: None
    return coord


def _rates(monkeypatch, module):
    """(raised, un-raised) rate of the real resolver with a capacity raise."""
    monkeypatch.setattr(b, "capacity_raise_for", lambda *_a, **_k: RAISE)
    coord = _raised_coordinator()
    raised = b.resolved_wear_dc(coord, apply_raise=True).eur_per_dc_kwh
    plain = b.resolved_wear_dc(coord, apply_raise=False).eur_per_dc_kwh
    assert raised != pytest.approx(plain)
    return coord, raised, plain


@pytest.mark.parametrize("flag", [True, False])
def test_configured_wear_dc_follows_the_shared_constant(monkeypatch, flag):
    coord, raised, plain = _rates(monkeypatch, ems_runner)
    monkeypatch.setattr(ems_runner, "WEAR_APPLY_RAISE", flag)
    assert ems_runner._configured_wear_dc(coord) == pytest.approx(
        raised if flag else plain
    )


@pytest.mark.parametrize("flag", [True, False])
def test_wear_cost_block_follows_the_shared_constant(monkeypatch, flag):
    coord, raised, plain = _rates(monkeypatch, diagnostics)
    monkeypatch.setattr(diagnostics, "WEAR_APPLY_RAISE", flag)
    block = diagnostics._wear_cost_block(coord)
    assert block["eur_per_dc_kwh_discharged"] == pytest.approx(
        raised if flag else plain
    )


@pytest.mark.parametrize("flag", [True, False])
def test_net_return_refresh_follows_the_shared_constant(monkeypatch, flag):
    coord, raised, plain = _rates(monkeypatch, ems_runner)
    monkeypatch.setattr(ems_runner, "WEAR_APPLY_RAISE", flag)
    coord.read_flows = MagicMock(return_value=SimpleNamespace())
    coord.read_soc_percent = MagicMock(return_value=50.0)
    coord.priced_quarters = MagicMock(return_value=[])
    runner = ems_runner.ShadowRunner.__new__(ems_runner.ShadowRunner)
    runner.net_return = MagicMock()
    runner.net_return.restored = True
    runner.net_return.add.return_value = (None, None)
    runner.net_return.no_soc_source = False
    runner.plan_execution = MagicMock()
    runner.pending_quarters = []
    runner.net_totals = (None, None)
    runner.soc_source_warned = False
    tz = UTC
    runner.feed_net_return(coord, NOW, SimpleNamespace(tz=tz))
    args = runner.net_return.add.call_args.args
    assert args[5] == pytest.approx(raised if flag else plain)


def _enclosing_functions(tree):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def _resolved_wear_dc_calls():
    """Yield (file name, function name, call node) for every call in the package."""
    for path in sorted(PKG.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = _enclosing_functions(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", None)
            if name != "resolved_wear_dc":
                continue
            owner = parents.get(node)
            while owner is not None and not isinstance(
                owner, ast.FunctionDef | ast.AsyncFunctionDef
            ):
                owner = parents.get(owner)
            yield path.name, getattr(owner, "name", None), node


def _violations(calls):
    bad = []
    for file, func, node in calls:
        kw = {k.arg: k.value for k in node.keywords}
        value = kw.get("apply_raise")
        if value is None:
            bad.append((file, func, "apply_raise omitted"))
        elif isinstance(value, ast.Constant):
            if (file, func) not in UNRAISED_ALLOW_LIST or value.value is not False:
                bad.append((file, func, f"literal {value.value!r}"))
        elif (file, func) in UNRAISED_ALLOW_LIST:
            bad.append((file, func, "allow-listed call must stay a literal False"))
    return bad


def test_every_resolved_wear_dc_call_passes_apply_raise():
    calls = list(_resolved_wear_dc_calls())
    assert len(calls) >= 5
    assert _violations(calls) == []
    # The allow-list entry exists (a stale entry would silently allow a new one).
    assert {(f, fn) for f, fn, _ in calls} >= UNRAISED_ALLOW_LIST


def test_the_guard_flags_an_omitted_or_literal_argument():
    def calls(src, file="ems_runner.py", func="f"):
        node = ast.parse(src).body[0].value
        return [(file, func, node)]

    assert _violations(calls("resolved_wear_dc(c)"))
    assert _violations(calls("resolved_wear_dc(c, apply_raise=True)"))
    assert _violations(calls("resolved_wear_dc(c, apply_raise=False)"))
    assert not _violations(calls("resolved_wear_dc(c, apply_raise=WEAR_APPLY_RAISE)"))
    assert not _violations(
        calls(
            "resolved_wear_dc(c, apply_raise=False)",
            "diagnostics.py",
            "async_get_config_entry_diagnostics",
        )
    )
