"""Guards: no fixed self-consumption or export priority in the 2027 optimizer.

Audit note (issue #4476). Self-consumption gets no automatic priority over
export (and the reverse): only price terms, losses, wear, the terminal value
and the safety limits may steer the choice. Two guards pin that:

1. A flip test with the real LP: the same physical scenario is solved twice and
   only the economics (the export price against the stored value) change. The
   plan must flip between holding for the evening load and exporting.
2. A static scan of the optimizer and execution packages for identifiers that
   name a pinned choice. It fails on a new one.

Related tests (not duplicated here): test_export_vs_self_consumption.py pins
the LP outcome around the export margin and the 2027 price shape;
test_natural_self_consumption.py and test_natural_hold.py pin how a plain hold
is read as the inverter self-consuming. Those tests fix prices and check the
outcome per case; this file adds the flip with identical physics and the scan.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import numpy as np
import pytest

import custom_components.alpha_ems_manager as _pkg
from tests.ems.optimizer.test_export_vs_self_consumption import (
    FLOORS,
    TOL,
    _solve_2027,
)

from ..integration.conftest import requires_solver

PKG_ROOT = Path(_pkg.__file__).parent
SCANNED = (PKG_ROOT / "ems" / "optimizer", PKG_ROOT / "ems" / "execution")

# Identifiers that would pin the choice between self-consumption and export.
PINNED_CHOICE = re.compile(
    r"(self_?consum\w*_(first|priority|bonus|only|always)"
    r"|(prefer|force|always|enforce)_(self|export)\w*"
    r"|(export|self_?use|self_?consum\w*)_(first|priority|bonus|boost)"
    r"|(priority|bonus)_(self|export)\w*)",
    re.IGNORECASE,
)

# Allow-list: (relative path, identifier) pairs reviewed as NOT pinning a choice.
# It is empty on purpose: the existing "self_consume" action labels in
# execution/translate.py describe the executed plan row (output), and do not
# match the pattern. Adding an entry needs a reason in a comment next to it.
ALLOW_LIST: frozenset[tuple[str, str]] = frozenset()


def _identifiers(source: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg) or (isinstance(node, ast.keyword) and node.arg):
            names.add(node.arg)
    return names


def _offenders(source: str, rel: str) -> list[str]:
    return sorted(
        n
        for n in _identifiers(source)
        if PINNED_CHOICE.search(n) and (rel, n) not in ALLOW_LIST
    )


def _scan() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for root in SCANNED:
        for path in sorted(root.rglob("*.py")):
            rel = path.relative_to(PKG_ROOT).as_posix()
            bad = _offenders(path.read_text(encoding="utf-8"), rel)
            if bad:
                found[rel] = bad
    return found


def test_scan_covers_the_optimizer_and_execution_packages() -> None:
    files = [p for root in SCANNED for p in root.rglob("*.py")]
    names = {p.name for p in files}
    assert {"model.py", "margins.py", "translate.py", "steering.py"} <= names


def test_no_pinned_choice_construct_in_optimizer_or_execution() -> None:
    assert _scan() == {}


@pytest.mark.parametrize(
    "snippet",
    [
        "SELF_CONSUMPTION_FIRST = True",
        "def prefer_self_consumption(x): ...",
        "cost -= self_consumption_bonus * used",
        "f(always_export=True)",
        "obj.export_first = 1",
    ],
)
def test_scan_catches_an_offending_sample(snippet: str) -> None:
    assert _offenders(snippet, "ems/optimizer/model.py")


def test_scan_ignores_the_executed_row_labels() -> None:
    src = 'ACTION_SELF_CONSUME = "self_consume"\nSELF_CONSUME = "lp_self_consume"\n'
    assert _offenders(src, "ems/execution/translate.py") == []


def test_allow_list_entry_is_honoured(monkeypatch) -> None:
    src = "prefer_self_x = 1"
    assert _offenders(src, "a.py") == ["prefer_self_x"]
    monkeypatch.setattr(
        "tests.ems.optimizer.test_no_fixed_priority_audit.ALLOW_LIST",
        frozenset({("a.py", "prefer_self_x")}),
    )
    assert _offenders(src, "a.py") == []


@requires_solver
@pytest.mark.parametrize("floor", FLOORS.values(), ids=FLOORS.keys())
def test_plan_flips_between_hold_and_export_when_only_the_economics_flip(
    floor,
) -> None:
    """Same battery, load, SoC and margin; only the step-0 price changes.

    Stored value 0.35 (evening import). Export 0.318 less margin 0.02 is below
    it: hold for the evening. Export 0.468 less margin 0.02 is above it: export.
    """
    hold = _solve_2027(0.30, 0.40, floor)
    export = _solve_2027(0.45, 0.60, floor)
    assert float(np.sum(hold.export_kwh)) == pytest.approx(0.0, abs=TOL)
    assert hold.discharge_ac_kwh[1] == pytest.approx(1.0, abs=TOL)
    assert float(np.sum(export.export_kwh)) > 0.5
    assert export.discharge_ac_kwh[1] < 0.5
