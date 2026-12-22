"""Per-role sub-meter series in DayRecord (synthetic values, generic roles)."""

from __future__ import annotations

from datetime import date

from custom_components.alpha_ems_manager.storage import ROLE_KEYS, DayRecord

DAY = date(2026, 6, 1)


def _record() -> DayRecord:
    return DayRecord(day=DAY, tz_key="Europe/Amsterdam", interval_count=96)


def test_roles_round_trip_through_the_compact_keys() -> None:
    rec = _record()
    rec.record_interval(
        3,
        measured_kwh=1.0,
        ev_kwh=None,
        ev_expected=False,
        role_kwh={"airco": 0.25, "boiler": 0.5, "deferrable": 0.125},
    )
    rec.record_interval(
        4, measured_kwh=1.0, ev_kwh=None, ev_expected=False, role_kwh={"airco": None}
    )
    payload = rec.to_dict()
    assert {"ra", "rb", "rd"} <= payload.keys()
    assert payload["ra"][3] == 0.25 and payload["ra"][4] is None
    loaded = DayRecord.from_dict(DAY, payload, "Europe/Amsterdam")
    assert loaded is not None
    assert loaded.role_kwh == rec.role_kwh
    assert loaded.role_kwh["boiler"][3] == 0.5


def test_record_without_roles_serialises_without_the_keys() -> None:
    rec = _record()
    rec.record_interval(0, measured_kwh=1.0, ev_kwh=None, ev_expected=False)
    assert not set(ROLE_KEYS.values()) & rec.to_dict().keys()
    # An all-None role series is not written either.
    rec.record_interval(
        1, measured_kwh=1.0, ev_kwh=None, ev_expected=False, role_kwh={"airco": None}
    )
    assert "ra" not in rec.to_dict()


def test_old_records_load_without_error() -> None:
    old = {"tz": "Europe/Amsterdam", "n": 96, "m": [0.1] * 96}
    loaded = DayRecord.from_dict(DAY, old, "Europe/Amsterdam")
    assert loaded is not None and loaded.role_kwh == {}
    assert loaded.to_dict() == old


def test_damaged_role_series_degrades_to_missing_and_unknown_roles_are_ignored() -> (
    None
):
    raw = {"tz": "Europe/Amsterdam", "n": 96, "m": [0.1] * 96, "ra": [1, "x", None]}
    loaded = DayRecord.from_dict(DAY, raw, "Europe/Amsterdam")
    assert loaded is not None
    assert loaded.role_kwh["airco"][:3] == [1.0, None, None]
    assert len(loaded.role_kwh["airco"]) == 96
    loaded.record_interval(
        0, measured_kwh=1.0, ev_kwh=None, ev_expected=False, role_kwh={"ev": 1.0}
    )
    assert "ev" not in loaded.role_kwh


def test_boiler_temp_round_trips_and_rounds() -> None:
    rec = _record()
    rec.record_interval(
        5, measured_kwh=1.0, ev_kwh=None, ev_expected=False, boiler_temp_c=54.26
    )
    rec.record_interval(6, measured_kwh=1.0, ev_kwh=None, ev_expected=False)
    payload = rec.to_dict()
    assert payload["bt"][5] == 54.3 and payload["bt"][6] is None
    loaded = DayRecord.from_dict(DAY, payload, "Europe/Amsterdam")
    assert loaded is not None
    assert loaded.boiler_temp_c == rec.boiler_temp_c
    assert loaded.to_dict() == payload


def test_boiler_temp_omitted_without_value_and_old_records_unchanged() -> None:
    rec = _record()
    before = rec.to_dict()
    rec.record_interval(0, measured_kwh=1.0, ev_kwh=None, ev_expected=False)
    rec.record_interval(
        1, measured_kwh=1.0, ev_kwh=None, ev_expected=False, boiler_temp_c=None
    )
    assert "bt" not in rec.to_dict()
    assert set(rec.to_dict()) - set(before) == set()
    old = {"tz": "Europe/Amsterdam", "n": 96, "m": [0.1] * 96}
    loaded = DayRecord.from_dict(DAY, old, "Europe/Amsterdam")
    assert loaded is not None and loaded.to_dict() == old


def test_boiler_temp_zero_is_stored_but_damaged_entries_degrade_to_none() -> None:
    rec = _record()
    rec.record_interval(
        2, measured_kwh=1.0, ev_kwh=None, ev_expected=False, boiler_temp_c=0.0
    )
    assert rec.to_dict()["bt"][2] == 0.0
    raw = {"tz": "Europe/Amsterdam", "n": 96, "m": [0.1] * 96, "bt": [50, "x", None]}
    loaded = DayRecord.from_dict(DAY, raw, "Europe/Amsterdam")
    assert loaded is not None
    assert loaded.boiler_temp_c[:3] == [50.0, None, None]
