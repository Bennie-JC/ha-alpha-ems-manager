"""`tolerant_day_sums`: up to 4 missing role quarters are filled (unwired helper)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    MAX_MISSING_ROLE_QUARTERS,
    _day_sums,
    tolerant_day_sums,
)
from custom_components.alpha_ems_manager.storage import DayRecord

BOTH = frozenset({"airco", "boiler"})
AIRCO = frozenset({"airco"})


def _record(airco=None, boiler=None, measured=None) -> DayRecord:
    record = DayRecord(
        day=date(2026, 3, 19),
        tz_key="Europe/Amsterdam",
        interval_count=96,
        measured=measured or [0.5] * 96,
        ev=[None] * 96,
        ev_expected=[False] * 96,
    )
    roles = {}
    if airco is not None:
        roles["airco"] = airco
    if boiler is not None:
        roles["boiler"] = boiler
    record.role_kwh = roles
    return record


def _series(base: float, gaps=()) -> list[float | None]:
    out: list[float | None] = [base + 0.001 * i for i in range(96)]
    for g in gaps:
        out[g] = None
    return out


@pytest.mark.parametrize(
    ("flex", "boiler"),
    [(BOTH, True), (AIRCO, False)],
)
def test_no_gap_equals_day_sums(flex, boiler) -> None:
    record = _record(_series(0.02), _series(0.05) if boiler else None)
    day = tolerant_day_sums(record, flex)
    base, airco = _day_sums(record, flex)
    assert day is not None
    assert day.base_kwh == base and day.airco_kwh == airco
    assert day.filled_role_quarters == 0


def test_two_isolated_airco_gaps_are_filled_with_neighbour_mean() -> None:
    airco = _series(0.02, gaps=(10, 50))
    record = _record(airco, _series(0.05))
    assert _day_sums(record, BOTH) == (None, None)
    day = tolerant_day_sums(record, BOTH)
    assert day is not None and day.filled_role_quarters == 2
    full = _series(0.02)
    expected_airco = sum(
        (full[i - 1] + full[i + 1]) / 2 if i in (10, 50) else full[i]  # type: ignore[operator]
        for i in range(96)
    )
    assert day.airco_kwh == pytest.approx(expected_airco)
    # linear series: the neighbour mean equals the unbroken value
    complete = _day_sums(_record(full, _series(0.05)), BOTH)
    assert day.base_kwh == pytest.approx(complete[0])  # type: ignore[index]


@pytest.mark.parametrize(
    ("airco_gaps", "boiler_gaps", "valid"),
    [
        ((1, 3), (5, 7), True),
        ((1, 3, 5), (7, 9), False),
        (tuple(range(10, 20)), (), False),
        ((1, 3, 5, 7), (), True),
    ],
)
def test_cap_counts_roles_together(airco_gaps, boiler_gaps, valid) -> None:
    record = _record(_series(0.02, airco_gaps), _series(0.05, boiler_gaps))
    day = tolerant_day_sums(record, BOTH)
    assert (day is not None) is valid
    if day:
        assert day.filled_role_quarters == len(airco_gaps) + len(boiler_gaps)


def test_max_missing_parameter_and_default() -> None:
    assert MAX_MISSING_ROLE_QUARTERS == 4
    record = _record(_series(0.02, (1,)), _series(0.05))
    assert tolerant_day_sums(record, BOTH, max_missing=0) is None
    assert tolerant_day_sums(record, BOTH, max_missing=1) is not None


@pytest.mark.parametrize("edge", [0, 95])
def test_edge_gap_uses_single_neighbour(edge) -> None:
    airco = [0.1] * 96
    airco[edge] = None
    airco[1 if edge == 0 else 94] = 0.3
    record = _record(airco)
    day = tolerant_day_sums(record, AIRCO)
    assert day is not None and day.filled_role_quarters == 1
    assert day.airco_kwh == pytest.approx(0.1 * 94 + 0.3 + 0.3)


def test_role_without_series_is_none() -> None:
    assert tolerant_day_sums(_record(_series(0.02)), BOTH) is None


def test_role_all_missing_is_none() -> None:
    assert tolerant_day_sums(_record([None] * 96), AIRCO, max_missing=200) is None


def test_missing_household_reading_is_none() -> None:
    measured: list[float | None] = [0.5] * 96
    measured[4] = None
    assert tolerant_day_sums(_record(_series(0.02), measured=measured), AIRCO) is None


def test_helper_is_unwired() -> None:
    root = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"
    hits = {
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        if "tolerant_day_sums" in p.read_text(encoding="utf-8")
    }
    assert hits == {"ems_runtime/load_models.py"}


def test_tolerant_shadow_has_diagnostics_as_single_caller() -> None:
    root = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"
    hits = {
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        if "tolerant_shadow(" in p.read_text(encoding="utf-8")
    }
    assert hits == {"diagnostics.py", "ems_runtime/load_models.py"}
