"""LP targets end their window at the first gap between executable rows."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec

NOW = datetime(2030, 1, 10, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def _row(offset: int, action: str, kwh: float = 0.5, **kw) -> RowSpec:
    start = NOW + timedelta(minutes=15 * offset)
    args = {
        "start": start,
        "end": start + timedelta(minutes=15),
        "action": action,
        "battery_kwh": kwh,
        "grid_authorised_kwh": kwh if action == "charge" else 0.0,
        "grid_export_target_kwh": kwh if action == "export" else 0.0,
        "grid_export_caused_kwh": 0.0,
        "desired_grid_kw": 0.4,
    }
    args.update(kw)
    return RowSpec(**args)


def _block(action: str, first: int, count: int = 4) -> list[RowSpec]:
    return [_row(first + i, action) for i in range(count)]


@pytest.mark.parametrize("action", ["export", "charge"])
def test_gap_ends_window_at_first_block(action):
    first = _block(action, 0)
    later = _block(action, 96)  # one day later: a gap in between
    fn = ems_runner.lp_export_target if action == "export" else _charge
    t = fn(first + later, NOW, 0.0)
    assert t["window_start"] == NOW.isoformat()
    assert t["window_end"] == (NOW + timedelta(hours=1)).isoformat()
    assert t["campaign_end"] == t["window_end"]
    assert t["average_power_kw"] == pytest.approx(2.0)
    assert len(t["quarter_schedule"]) == 4
    assert all(
        NOW <= datetime.fromisoformat(r["start"]) < NOW + timedelta(hours=1)
        for r in t["quarter_schedule"]
    )
    if action == "export":
        assert t["battery_target_kwh"] == pytest.approx(2.0)
        assert t["grid_target_kwh"] == pytest.approx(2.0)
    else:
        assert t["battery_target_kwh"] == pytest.approx(2.0)
    # identical to publishing the first block alone
    assert t == fn(first, NOW, 0.0)


def _charge(rows, now, floor):
    return ems_runner.lp_target(rows, now, floor)


def test_charge_gap_equals_first_block_alone():
    rows = _block("charge", 0) + _block("charge", 96)
    assert ems_runner.lp_target(rows, NOW, 0.0) == ems_runner.lp_target(
        _block("charge", 0), NOW, 0.0
    )


def test_export_contiguous_golden():
    t = ems_runner.lp_export_target(_block("export", 0, 8), NOW, 0.0)
    # Additive only (#4498): the recorded dict plus the two basis keys.
    assert t == {
        **GOLDEN_EXPORT,
        "battery_target_basis": "battery_ac_discharge_energy",
        "grid_target_basis": "net_meter_export_energy",
    }


def test_charge_contiguous_golden():
    t = ems_runner.lp_target(_block("charge", 0, 8), NOW, 0.0)
    assert t == {
        **GOLDEN_CHARGE,
        "battery_target_basis": "battery_ac_charge_energy",
        "grid_target_basis": "net_meter_import_energy",
    }


@pytest.mark.parametrize("action", ["export", "charge"])
def test_single_row(action):
    fn = ems_runner.lp_export_target if action == "export" else _charge
    t = fn([_row(0, action)], NOW, 0.0)
    assert t["window_end"] == (NOW + timedelta(minutes=15)).isoformat()
    assert len(t["quarter_schedule"]) == 1


def test_missing_quarter_breaks_run():
    rows = [*_block("export", 0, 2), *_block("export", 3, 2)]
    t = ems_runner.lp_export_target(rows, NOW, 0.0)
    assert t["window_end"] == (NOW + timedelta(minutes=30)).isoformat()


def test_row_of_other_action_between_is_no_gap():
    rows = [*_block("export", 0, 2), _row(2, "idle", 0.0), *_block("export", 3, 2)]
    t = ems_runner.lp_export_target(rows, NOW, 0.0)
    assert t["window_end"] == (NOW + timedelta(minutes=75)).isoformat()


# Recorded from the code before the gap change.
GOLDEN_EXPORT: dict = {
    "plan_id": "9593baf4109155f0",
    "campaign_id": "338bf580cc062952",
    "campaign_end": "2030-01-10T14:00:00+00:00",
    "intent": "net_export",
    "purpose": "net_export",
    "compelled_kwh": None,
    "window_start": "2030-01-10T12:00:00+00:00",
    "window_end": "2030-01-10T14:00:00+00:00",
    "issued_at": "2030-01-10T12:00:00+00:00",
    "stale_after": "2030-01-10T12:30:00+00:00",
    "battery_target_kwh": 4.0,
    "grid_target_kwh": 4.0,
    "desired_grid_kw": 0.4,
    "average_power_kw": 2.0,
    "first_power_kw": 2.0,
    "reserve_floor_kwh": 0.0,
    "charge_source": None,
    "quarter_schedule": [
        {
            "start": "2030-01-10T12:00:00+00:00",
            "end": "2030-01-10T12:15:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.0,
            "grid_export_target_kwh": 0.5,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T12:15:00+00:00",
            "end": "2030-01-10T12:30:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.0,
            "grid_export_target_kwh": 0.5,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T12:30:00+00:00",
            "end": "2030-01-10T12:45:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.0,
            "grid_export_target_kwh": 0.5,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T12:45:00+00:00",
            "end": "2030-01-10T13:00:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.0,
            "grid_export_target_kwh": 0.5,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T13:00:00+00:00",
            "end": "2030-01-10T13:15:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.0,
            "grid_export_target_kwh": 0.5,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T13:15:00+00:00",
            "end": "2030-01-10T13:30:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.0,
            "grid_export_target_kwh": 0.5,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T13:30:00+00:00",
            "end": "2030-01-10T13:45:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.0,
            "grid_export_target_kwh": 0.5,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T13:45:00+00:00",
            "end": "2030-01-10T14:00:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.0,
            "grid_export_target_kwh": 0.5,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
    ],
    "plan_source": "lp",
}

GOLDEN_CHARGE: dict = {
    "plan_id": "47a2e1028eac600e",
    "campaign_id": "6b908e69cdc8db19",
    "campaign_end": "2030-01-10T14:00:00+00:00",
    "intent": "grid_charge",
    "purpose": "grid_charge",
    "compelled_kwh": None,
    "window_start": "2030-01-10T12:00:00+00:00",
    "window_end": "2030-01-10T14:00:00+00:00",
    "issued_at": "2030-01-10T12:00:00+00:00",
    "stale_after": "2030-01-10T12:30:00+00:00",
    "battery_target_kwh": 4.0,
    "grid_target_kwh": None,
    "desired_grid_kw": 0.4,
    "average_power_kw": 2.0,
    "first_power_kw": 2.0,
    "reserve_floor_kwh": 0.0,
    "charge_source": "grid",
    "quarter_schedule": [
        {
            "start": "2030-01-10T12:00:00+00:00",
            "end": "2030-01-10T12:15:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.5,
            "grid_export_target_kwh": 0.0,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T12:15:00+00:00",
            "end": "2030-01-10T12:30:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.5,
            "grid_export_target_kwh": 0.0,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T12:30:00+00:00",
            "end": "2030-01-10T12:45:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.5,
            "grid_export_target_kwh": 0.0,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T12:45:00+00:00",
            "end": "2030-01-10T13:00:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.5,
            "grid_export_target_kwh": 0.0,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T13:00:00+00:00",
            "end": "2030-01-10T13:15:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.5,
            "grid_export_target_kwh": 0.0,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T13:15:00+00:00",
            "end": "2030-01-10T13:30:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.5,
            "grid_export_target_kwh": 0.0,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T13:30:00+00:00",
            "end": "2030-01-10T13:45:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.5,
            "grid_export_target_kwh": 0.0,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
        {
            "start": "2030-01-10T13:45:00+00:00",
            "end": "2030-01-10T14:00:00+00:00",
            "battery_kwh": 0.5,
            "grid_authorised_kwh": 0.5,
            "grid_export_target_kwh": 0.0,
            "grid_export_caused_kwh": 0.0,
            "desired_grid_kw": 0.4,
            "not_executable": None,
            "retention_authorised": False,
        },
    ],
    "plan_source": "lp",
    "purchase_class": "financial",
    "reason": "financial",
}


def test_export_row_after_a_one_quarter_gap_is_not_published():
    """Published stage (``_leading_run``): an executable export row after a stretch
    with no row at all is left out of the publication; only the first block is."""
    rows = [_row(0, "export"), _row(2, "export")]
    t = ems_runner.lp_export_target(rows, NOW, 0.0)
    assert t["window_end"] == (NOW + timedelta(minutes=15)).isoformat()
    assert [r["start"] for r in t["quarter_schedule"]] == [NOW.isoformat()]


def test_export_row_in_a_modelled_price_quarter_is_not_published():
    """Published stage (``mark_modelled_rows``): an export row in a modelled-price
    quarter is not executable, so nothing is published for it; a neighbour with an
    actual price is."""
    rows = _block("export", 0, 2)
    assert ems_runner.lp_export_target(rows, NOW, 0.0, frozenset({NOW})) is not None
    only = [_row(0, "export")]
    assert ems_runner.lp_export_target(only, NOW, 0.0, frozenset({NOW})) is None
