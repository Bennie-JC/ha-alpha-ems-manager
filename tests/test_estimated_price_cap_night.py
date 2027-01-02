"""Estimated-price cap behind ``estimated_price_cap`` (#5663).

Mode: off by default (option estimated_price_cap). The snapshot build caps the
estimated quarters of the plan price series; the tariff assessment, the low
confidence flags and the fill detail still see the uncapped series.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_ems_shadow_runner import CONFIG_FIELDS, NOW, _view

HORIZON = 192
HIGH = 0.3285
_NEW_FIELDS = {"import_prices", "imports_uncapped", "estimated_cap_n"}
_UNSET = object()


def _snapshot(monkeypatch, cap=_UNSET, tail=None, days=2):
    """Snapshot with ``tail`` as the estimated quarters after the published ones."""
    opts = {} if cap is _UNSET else {"estimated_price_cap": cap}
    cfg = SimpleNamespace(**{**CONFIG_FIELDS, **opts})
    view = _view(prices_days=days)

    def extend(cfg_, view_, now, first, by_start, imports, exports, *a, **k):
        if tail is None:
            return [], []
        n = HORIZON - len(imports)
        values = tail(imports, n)
        return values, [0.05] * n

    monkeypatch.setattr(ems_runner, "_extend_prices", extend)
    return ems_runner.snapshot_from_refresh(SimpleNamespace(config=cfg), NOW, view)


def _flat(value):
    return lambda imports, n: [value] * n


def _same_as_day_earlier(imports, n):
    return [imports[len(imports) + i - 96] for i in range(n)]


def _plan(snap):
    result = ems_runner.build_problem_inputs(snap)
    assert result.reason == "ok"
    return build_and_solve(result.inputs.problem)


def _rows(plan):
    return (
        plan.charge_ac_kwh,
        plan.discharge_ac_kwh,
        plan.soc_kwh,
        plan.emergency_floor_kwh,
        plan.physical_floor_kwh,
    )


def _assert_rows_equal(a, b):
    for x, y in zip(_rows(a), _rows(b), strict=True):
        assert np.array_equal(x, y)


@pytest.mark.parametrize("cap", [_UNSET, False])
def test_off_is_the_uncapped_path(monkeypatch, cap) -> None:
    off = _snapshot(monkeypatch, cap, _flat(HIGH))
    assert off.estimated_cap_n == 0
    assert off.import_prices == off.imports_uncapped
    assert off.import_prices[-1] == HIGH
    base = _snapshot(monkeypatch, False, _flat(HIGH))
    assert off.import_prices == base.import_prices
    _assert_rows_equal(_plan(off), _plan(base))


def test_on_plans_no_more_grid_charge_than_day2_equals_day1(monkeypatch) -> None:
    same = _snapshot(monkeypatch, False, _same_as_day_earlier)
    high_off = _snapshot(monkeypatch, False, _flat(HIGH))
    high_on = _snapshot(monkeypatch, True, _flat(HIGH))
    assert high_on.estimated_cap_n > 0
    assert high_on.import_prices == same.import_prices
    on, ref = _plan(high_on), _plan(same)
    assert float(on.charge_ac_kwh.sum()) <= float(ref.charge_ac_kwh.sum())
    _assert_rows_equal(on, ref)
    assert high_off.import_prices != high_on.import_prices


def test_on_with_a_fully_published_series_equals_off(monkeypatch) -> None:
    off = _snapshot(monkeypatch, False, None)
    on = _snapshot(monkeypatch, True, None)
    assert len(on.import_prices) == 152  # every quarter is a supplier quarter
    assert on.estimated_cap_n == 0
    assert on.import_prices == off.import_prices
    _assert_rows_equal(_plan(on), _plan(off))


def test_assessment_and_fill_detail_do_not_depend_on_the_option(monkeypatch) -> None:
    off = _snapshot(monkeypatch, False, _flat(HIGH))
    on = _snapshot(monkeypatch, True, _flat(HIGH))
    assert on.estimated_cap_n > 0
    skip = _NEW_FIELDS | {"later_outlook"}
    for f in dataclasses.fields(off):
        if f.name in skip:
            continue
        assert getattr(on, f.name) == getattr(off, f.name), f.name
    assert on.tariffs_confirmed == off.tariffs_confirmed
    assert on.price_low_confidence == off.price_low_confidence
    assert sum(on.price_low_confidence) == HORIZON - 152


def test_snapshot_carries_uncapped_series_and_count(monkeypatch) -> None:
    off = _snapshot(monkeypatch, False, _flat(HIGH))
    on = _snapshot(monkeypatch, True, _flat(HIGH))
    assert on.imports_uncapped == off.import_prices
    assert len(on.imports_uncapped) == len(on.import_prices)
    lowered = sum(
        1 for a, b in zip(on.imports_uncapped, on.import_prices, strict=True) if b < a
    )
    assert lowered == on.estimated_cap_n == HORIZON - 152
    assert off.estimated_cap_n == 0


def test_only_the_guarded_call_reads_the_option() -> None:
    root = Path(ems_runner.__file__).parent
    hits = []
    for path in root.rglob("*.py"):
        for line in path.read_text().splitlines():
            if "estimated_price_cap" in line and path.name not in {
                "const.py",
                "config_keymap.py",
                "coordinator.py",
            }:
                hits.append((path.name, line.strip()))
    assert hits == [
        ("ems_runner.py", 'if getattr(cfg, "estimated_price_cap", False) is True:')
    ]
    src = (root / "ems_runner.py").read_text()
    assert re.search(
        r'estimated_price_cap", False\) is True:\n\s+imports, estimated_cap_n = '
        r"cap_estimated_prices\(",
        src,
    )
    assert src.count("cap_estimated_prices(") == 1
