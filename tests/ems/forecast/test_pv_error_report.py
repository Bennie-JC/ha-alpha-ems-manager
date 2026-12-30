"""PV error report helpers: arithmetic, day parts, class, euro sum, imports."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.forecast import pv_day_class as cls
from custom_components.alpha_ems_manager.ems.forecast import pv_error_report as rep
from custom_components.alpha_ems_manager.pv_forecast import pv_error_metrics

PKG = Path(rep.__file__).parent


def _day(pred, act, status=None, daylight=None, eur=None):
    n = len(pred)
    return {
        "day": "2026-12-01",
        "predicted": pred,
        "actual": act,
        "status": status or ["valid"] * n,
        "daylight": daylight or "1" * n,
        "missed_forecast_eur": eur,
    }


def test_day_totals_equal_pv_error_metrics() -> None:
    pred = [0.0, 0.5, 1.0, None, 2.0, 1.5, 0.3, 0.9]
    act = [0.0, 0.7, 0.8, 1.0, 1.5, None, 0.2, 1.1]
    st = ["valid", "valid", "valid", "valid", "valid", "valid", "night", "valid"]
    snap = SimpleNamespace(predicted=tuple(pred))
    out = SimpleNamespace(
        # the real outcome marks a quarter valid only when both sides exist
        scored_indices=tuple(
            i
            for i, s in enumerate(st)
            if s == "valid" and pred[i] is not None and act[i] is not None
        ),
        actual=tuple(act),
        status_counts=lambda: {},
        flags=(),
    )
    want = pv_error_metrics(snap, out)
    got = rep.day_stats(pred, act, st)
    assert got["signed_error_kwh"] == pytest.approx(want["signed_error_kwh"], abs=1e-3)
    assert 100 * got["wape"] == pytest.approx(want["wape_percent"], abs=0.01)
    assert got["n"] == want["scored_intervals"]


def test_per_quarter_skips_null_and_invalid_never_zero() -> None:
    days = [
        _day([1.0, None, 2.0], [0.5, 1.0, 2.0], ["valid", "valid", "valid"]),
        _day([1.5, 1.0, 9.0], [1.0, 1.0, 1.0], ["valid", "valid", "night"]),
    ]
    q = rep.per_quarter(days)
    assert q[0]["n"] == 2 and q[0]["days"] == 2
    assert q[0]["bias"] == pytest.approx(1.0 / 1.5)
    assert q[0]["mae"] == pytest.approx(0.5)
    assert q[0]["wape"] == pytest.approx(1.0 / 1.5)
    assert q[1]["n"] == 1  # the null predicted of day 1 is skipped, not 0
    assert q[1]["bias"] == 0.0
    assert q[2]["n"] == 1  # the night quarter of day 2 is skipped
    assert q[2]["bias"] == 0.0


def test_day_parts_use_bucket_of() -> None:
    assert rep.quarter_bucket(43) == "morning"  # 10:45
    assert rep.quarter_bucket(44) == "midday"  # 11:00
    assert rep.quarter_bucket(59) == "midday"  # 14:45
    assert rep.quarter_bucket(60) == "afternoon"  # 15:00
    n = 96
    day = _day([1.0] * n, [0.5] * n)
    parts = rep.per_day_part([day])
    assert [parts[b]["n"] for b in ("morning", "midday", "afternoon")] == [44, 16, 36]


def _shape(values):
    return values, "1" * len(values), ["valid"] * len(values)


def test_classify_clear_cloudy_unknown() -> None:
    smooth = [0, 1, 2, 3, 4, 5, 6, 6, 5, 4, 3, 2, 1, 0.5]
    jagged = [0, 5, 0.5, 6, 0.2, 5, 0.3, 6, 0.1, 5, 0.2, 6]
    a, d, s = _shape(smooth)
    assert cls.classify_day(a, [c == "1" for c in d], s) == "clear"
    a, d, s = _shape(jagged)
    assert cls.classify_day(a, [c == "1" for c in d], s) == "cloudy"
    a, d, s = _shape([1.0, 2.0, 3.0, 2.0])
    assert cls.classify_day(a, [c == "1" for c in d], s) == "unknown"


def test_classify_ignores_invalid_and_night_quarters() -> None:
    smooth = [1, 2, 3, 4, 5, 6, 6, 5, 4]
    actual = [*smooth, None, 99.0]
    daylight = [True] * 9 + [True, False]
    status = ["valid"] * 9 + ["valid", "valid"]
    assert cls.classify_day(actual, daylight, status) == "clear"


def test_missed_eur_null_is_not_zero() -> None:
    days = [
        _day([1.0], [1.0], eur=1.5),
        _day([1.0], [1.0], eur=None),
        _day([1.0], [1.0], eur=-0.5),
    ]
    assert rep.missed_eur_summary(days) == {
        "sum_eur": 1.0,
        "days_with_value": 2,
        "days_without_value": 1,
    }


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(("." * node.level) + (node.module or ""))
            found |= {a.name for a in node.names}
    return found


def test_helpers_import_nothing_that_writes() -> None:
    banned = ("homeassistant", "storage", "Store", "hass", "pv_forecast", "shutil")
    for name in ("pv_error_report.py", "pv_day_class.py"):
        mods = _imports(PKG / name)
        for m in mods:
            assert not any(b in m for b in banned), (name, m)
        assert "open" not in (PKG / name).read_text().replace("opened", "")


def test_night_plan_equal_with_pv_error_report() -> None:
    from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
    from tests.test_investment_plan_unchanged import _night_problem

    before = build_and_solve(_night_problem(0.021))
    rep.day_stats([0.0] * 6, [0.0] * 6, ["valid"] * 6)
    rep.per_class([_day([0.0] * 6, [0.0] * 6)])
    after = build_and_solve(_night_problem(0.021))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
