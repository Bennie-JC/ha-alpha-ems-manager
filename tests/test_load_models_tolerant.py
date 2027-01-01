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


# --- live wiring: ``load_days`` / ``teach_load_models`` with the option (#5608) ----


def _gappy_coord(option, gaps_by_offset):
    """Teach coordinator over the healthy records with airco gaps punched in."""
    from types import SimpleNamespace

    from tests.ems.test_base_load import _teach_coord
    from tests.test_storage_reader import _healthy

    records = _healthy()
    learned = [
        r
        for r in records
        if r.interval_count == 96 and r.day.isoformat() < "2027-01-05"
    ]
    for offset, gaps in gaps_by_offset.items():
        for i in gaps:
            learned[offset].role_kwh["airco"][i] = None
    coord = _teach_coord(records, None)
    if option is not None:
        coord.config = SimpleNamespace(tolerate_role_gaps=option)
    return coord


def _teach(coord):
    from datetime import datetime
    from unittest.mock import MagicMock

    from custom_components.alpha_ems_manager.ems_runtime import load_models
    from tests.test_storage_reader import TZ

    coord.ems_store = MagicMock()
    load_models.teach_load_models(coord, datetime(2027, 1, 8, 12, 0, tzinfo=TZ), TZ)
    return coord


def _days(coord, option):
    from datetime import datetime

    from custom_components.alpha_ems_manager.ems.forecast.weather_obs import ObsBuffer
    from custom_components.alpha_ems_manager.ems_runtime import load_models
    from tests.test_storage_reader import TZ

    now = datetime(2027, 1, 8, 12, 0, tzinfo=TZ)
    records = coord.store.learned_days(before=now.date())
    obs = ObsBuffer.from_state(coord.ems_learned.weather.get("obs"))
    flex = frozenset({"airco", "boiler"})
    return load_models.load_days(records, obs, now, TZ, flex, option)


def test_load_days_option_fills_base_only_within_limit() -> None:
    coord = _gappy_coord(None, {0: (3, 40, 41), 1: (1, 2, 3, 4, 5)})
    off, on = _days(coord, False), _days(coord, True)
    assert [d.airco_kwh for d in off] == [d.airco_kwh for d in on]
    changed = [
        i
        for i, (a, b) in enumerate(zip(off, on, strict=True))
        if a.base_kwh != b.base_kwh
    ]
    assert len(changed) == 1  # 3 gaps filled, 5 gaps still excluded (AC-3)
    assert off[changed[0]].base_kwh is None and on[changed[0]].base_kwh is not None
    assert on[changed[0]].airco_kwh is None  # airco stays as _day_sums gives it
    assert sum(d.base_kwh is None for d in on) == 1


def test_teach_option_off_equals_no_gap_tolerance_and_is_default() -> None:
    gaps = {0: (3, 40, 41)}
    default = _teach(_gappy_coord(None, gaps)).ems_learned.thermal
    off = _teach(_gappy_coord(False, gaps)).ems_learned.thermal
    truthy = _teach(_gappy_coord("yes", gaps)).ems_learned.thermal  # only ``is True``
    assert default == off == truthy


def test_teach_option_on_differs_only_in_base_and_heating() -> None:
    gaps = {0: (3, 40, 41), 1: (1, 2, 3, 4, 5)}
    coord_off = _teach(_gappy_coord(False, gaps))
    coord_on = _teach(_gappy_coord(True, gaps))
    off, on = coord_off.ems_learned.thermal, coord_on.ems_learned.thermal
    for key in set(off) | set(on):
        if key not in ("base", "heating"):
            assert off.get(key) == on.get(key), key
    assert coord_off.ems_cop_samples == coord_on.ems_cop_samples
    # stored day records are untouched by learning
    assert [r.to_dict() for r in coord_off.store.days.values()] == [
        r.to_dict() for r in coord_on.store.days.values()
    ]
    days_off = (off.get("heating") or {}).get("days") or 0
    days_on = (on.get("heating") or {}).get("days") or 0
    assert (days_off, days_on) == (4, 5)  # only the 3-gap day is extra (AC-1/3)
    assert on["base"]["days"] == off["base"]["days"] + 1


def test_teach_switch_off_to_on_keeps_other_learned_keys() -> None:
    gaps = {0: (3, 40, 41)}
    coord = _teach(_gappy_coord(False, gaps))
    before = dict(coord.ems_learned.thermal)
    newest = before["base"]["last_day"]
    before["base"] = {**before["base"], "last_day": "1999-01-01"}  # force a refit
    coord.ems_learned = coord.ems_learned.__class__(
        thermal=before, weather=coord.ems_learned.weather
    )
    from types import SimpleNamespace

    coord.config = SimpleNamespace(tolerate_role_gaps=True)
    _teach(coord)
    after = coord.ems_learned.thermal
    assert after["base"]["last_day"] == newest
    for key in set(before) - {"base", "heating"}:
        assert after.get(key) == before[key], key
