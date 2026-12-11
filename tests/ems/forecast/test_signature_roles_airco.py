"""Tests for ``ems/forecast/signature_roles.learn_airco_signature``."""

from __future__ import annotations

import ast
import json
import random
from datetime import date, timedelta
from pathlib import Path

from custom_components.alpha_ems_manager.ems.forecast.signature_features import (
    DailyRow,
)
from custom_components.alpha_ems_manager.ems.forecast.signature_roles import (
    AircoDay,
    learn_airco_signature,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState

MODULE = (
    Path(__file__).resolve().parents[3]
    / "custom_components"
    / "alpha_ems_manager"
    / "ems"
    / "forecast"
    / "signature_roles.py"
)
K0, KH, KC = 0.4, 0.30, 0.50


def _days(n: int, seed: int = 7, gaps: frozenset[int] = frozenset()):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        temp = rng.uniform(-3.0, 32.0)
        hdd, cdd = max(15.0 - temp, 0.0), max(temp - 22.0, 0.0)
        kwh = K0 + KH * hdd + KC * cdd + rng.uniform(-0.05, 0.05)
        row = DailyRow(date(2026, 1, 1) + timedelta(days=i), kwh, temp, hdd, cdd)
        out.append(AircoDay(row, None if i in gaps else kwh))
    return out


def test_airco_signature_fit():
    sig = learn_airco_signature(_days(90))
    assert sig is not None and sig["status"] == "learned"
    assert abs(sig["k_h"] - KH) <= 0.1 * KH
    assert abs(sig["k_c"] - KC) <= 0.1 * KC
    assert abs(sig["k0"] - K0) <= 0.1 * K0


def test_no_role_no_model():
    assert learn_airco_signature([]) is None
    assert learn_airco_signature([AircoDay(r.row, None) for r in _days(30)]) is None


def test_role_gaps_excluded():
    full = _days(60)
    gaps = frozenset({5, 6, 17, 30, 31, 44})
    gapped = _days(60, gaps=gaps)
    subset = [d for i, d in enumerate(full) if i not in gaps]
    assert learn_airco_signature(gapped) == learn_airco_signature(subset)
    assert learn_airco_signature(gapped)["days"] == 54


def test_airco_signature_roundtrip():
    sig = learn_airco_signature(_days(60))
    state = LearnedState(thermal={"airco": sig})
    raw = json.loads(json.dumps(state.to_dict()))
    assert LearnedState.from_dict(raw).thermal["airco"] == sig


def test_airco_status_default_until_evidence():
    prior = {"k0": 1.0, "k_h": 0.1, "k_c": 0.2}
    few = learn_airco_signature(_days(10), prior)
    assert few["status"] == "default"
    assert (few["k0"], few["k_h"], few["k_c"]) == (1.0, 0.1, 0.2)
    assert learn_airco_signature(_days(60), prior)["status"] == "learned"


def test_signature_roles_module_is_pure():
    tree = ast.parse(MODULE.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)
