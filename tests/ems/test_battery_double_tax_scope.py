"""Pin the scope of the battery double energy tax correction (O-0144).

The correction is only an input of the contract comparison. The finance day
result (``net_return``) does not include it and the compare-contracts service
does not pass it yet.
"""

from __future__ import annotations

import ast
import dataclasses
from datetime import UTC, datetime
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight.accounting import (
    NetReturn,
    StepFlow,
    net_return,
)
from tests.ems.test_comparison_simulator import (
    _double_tax_profile,
    profile,
    run,
)

PKG = Path(__file__).resolve().parents[2] / "custom_components" / "alpha_ems_manager"
NAME = "battery_double_tax_correction_eur"
UPDATE_HINT = (
    "If the coordinator now wires the battery double energy tax correction "
    "into the service or the day result, this is the expected moment to "
    "update this pin and docs/en|nl/contract-comparison.md (Limits)."
)


def test_day_result_total_is_sum_of_parts_without_double_tax_term() -> None:
    t0 = datetime(2027, 3, 10, 18, tzinfo=UTC)
    flows = [
        # battery discharge: the house is served from the battery
        StepFlow(t0, 0.25, 0.5, 0.0, 0.0, 0.0, 0.4, 1.9, discharge_dc_kwh=0.4),
        StepFlow(t0, 0.25, 0.5, 0.0, 0.5, 0.0, 0.0, 1.9, discharge_dc_kwh=0.0),
    ]
    n = net_return(flows, [(0.30, 0.05), (0.30, 0.05)], 0.05, 2.0, 0.10)
    assert n.wear_eur < 0  # wear is stored negative
    assert n.total_eur == pytest.approx(
        n.import_saving_eur + n.export_gain_eur + n.wear_eur + n.soc_adjust_eur
    )
    names = [f.name for f in dataclasses.fields(NetReturn)]
    assert not [x for x in names if "double_tax" in x or "correction" in x]


def test_correction_only_named_under_comparison_package() -> None:
    offenders = [
        str(p.relative_to(PKG))
        for p in PKG.rglob("*.py")
        if NAME in p.read_text(encoding="utf-8")
        and p.relative_to(PKG).parts[:2] != ("ems", "comparison")
    ]
    assert not offenders, f"{offenders}: {UPDATE_HINT}"


def test_service_passes_no_correction_to_build_report() -> None:
    tree = ast.parse((PKG / "contract_comparison.py").read_text(encoding="utf-8"))
    calls = [
        c
        for c in ast.walk(tree)
        if isinstance(c, ast.Call)
        and getattr(c.func, "id", getattr(c.func, "attr", None)) == "build_report"
    ]
    assert calls
    for c in calls:
        assert NAME not in [k.arg for k in c.keywords], UPDATE_HINT


def test_zero_correction_unknown_range_is_only_the_bonus() -> None:
    kw = {
        "confirmed_conditions": {"batt"},
        "overlapping_conditions": {"batt"},
        NAME: 0.0,
    }
    base = run(profile()).total_low
    r = run(_double_tax_profile("unknown"), **kw)
    assert r.total_low - base == pytest.approx(0.0)  # yes outcome
    assert r.total_high - base == pytest.approx(60.0)  # no outcome: bonus
    assert r.total_high - r.total_low == pytest.approx(60.0)
