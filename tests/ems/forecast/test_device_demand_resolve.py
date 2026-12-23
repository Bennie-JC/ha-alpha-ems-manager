"""resolve_device_demand and the coordinator wiring of the learned device demand."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.const import (
    DEFAULT_DEVICE_DEMAND_KWH_DAY,
    MAX_DEVICE_DEMAND_KWH_DAY,
)
from custom_components.alpha_ems_manager.const import (
    MIN_LEARNED_DEMAND_CONFIDENCE as GATE,
)
from custom_components.alpha_ems_manager.ems.forecast.device_demand_resolve import (
    resolve_device_demand,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runtime import load_models
from custom_components.alpha_ems_manager.storage import interval_start_utc


def test_no_data_is_default():
    r = resolve_device_demand("boiler", None, None, None)
    assert (r.value, r.source) == (DEFAULT_DEVICE_DEMAND_KWH_DAY["boiler"], "default")


@pytest.mark.parametrize("conf", [None, 0.0, GATE - 0.01, float("nan")])
def test_low_confidence_gives_default(conf):
    r = resolve_device_demand("ev", None, 12.0, conf)
    assert (r.value, r.source) == (DEFAULT_DEVICE_DEMAND_KWH_DAY["ev"], "default")


def test_learned_at_gate_and_clamped():
    assert resolve_device_demand("ev", None, 12.0, GATE).source == "learned"
    big = resolve_device_demand("ev", None, 1e6, 1.0)
    assert big.value == MAX_DEVICE_DEMAND_KWH_DAY["ev"]


def test_override_wins_even_at_low_confidence_and_is_clamped():
    r = resolve_device_demand("boiler", 4.5, 9.0, 1.0)
    assert (r.value, r.source) == (4.5, "override")
    assert resolve_device_demand("boiler", -3, None, None).value == 0.0
    assert resolve_device_demand("boiler", 1e6, None, None).value == 50.0


def test_non_numeric_override_means_none():
    assert resolve_device_demand("boiler", True, None, None).source == "default"
    assert resolve_device_demand("boiler", "x", 9.0, 1.0).source == "learned"


def _record(boiler: float, ev: float, rest: float = 0.1, n: int = 96):
    return SimpleNamespace(
        interval_count=n,
        measured=[boiler + ev + rest] * n,
        ev=[ev] * n,
        role_kwh={"boiler": [boiler] * n},
    )


def test_teach_device_demand_stores_value_share_confidence():
    coord = SimpleNamespace(ems_learned=LearnedState())
    records = [_record(0.05, 0.1) for _ in range(30)]
    load_models.teach_device_demand(coord, records, frozenset({"boiler"}))
    stored = coord.ems_learned.extra[load_models.DEVICE_DEMAND_KEY]
    assert set(stored) == {"boiler", "ev"}
    assert stored["boiler"]["kwh_per_day"] == pytest.approx(0.05 * 96)
    assert stored["ev"]["kwh_per_day"] == pytest.approx(9.6)
    assert stored["boiler"]["confidence"] > GATE
    assert sum(d["share_of_house_load"] for d in stored.values()) <= 1.0


def test_too_few_days_stores_unlearned_entries():
    coord = SimpleNamespace(ems_learned=LearnedState())
    load_models.teach_device_demand(coord, [_record(0.05, 0.1)], frozenset({"boiler"}))
    stored = coord.ems_learned.extra[load_models.DEVICE_DEMAND_KEY]
    assert stored["boiler"] == {
        "kwh_per_day": None,
        "share_of_house_load": None,
        "confidence": 0.0,
    }


def test_no_ev_samples_does_not_drop_the_boiler():
    coord = SimpleNamespace(ems_learned=LearnedState())
    records = []
    for _ in range(30):
        rec = _record(0.05, 0.0)
        rec.ev = [None] * 96
        records.append(rec)
    load_models.teach_device_demand(coord, records, frozenset({"boiler"}))
    stored = coord.ems_learned.extra[load_models.DEVICE_DEMAND_KEY]
    assert set(stored) == {"boiler"} and stored["boiler"]["kwh_per_day"] is not None


def test_flex_boiler_without_series_does_not_drop_the_ev():
    records = []
    for _ in range(30):
        rec = _record(0.0, 0.1)
        rec.role_kwh = {}
        records.append(rec)
    flows, roles = load_models.device_demand_flows(records, frozenset({"boiler"}))
    assert roles == {"ev": "ev"}
    assert all(q is not None for f in flows for q in f.base)
    coord = SimpleNamespace(ems_learned=LearnedState())
    load_models.teach_device_demand(coord, records, frozenset({"boiler"}))
    ev = coord.ems_learned.extra[load_models.DEVICE_DEMAND_KEY]["ev"]
    assert ev["kwh_per_day"] == pytest.approx(9.6)


def test_boiler_with_series_and_no_ev_unchanged():
    records = []
    for _ in range(30):
        rec = _record(0.05, 0.0)
        rec.ev = [None] * 96
        records.append(rec)
    _, roles = load_models.device_demand_flows(records, frozenset({"boiler"}))
    assert roles == {"boiler": "boiler"}


def test_no_device_with_data_gives_empty_flows_and_roles():
    rec = _record(0.0, 0.0)
    rec.ev = [None] * 96
    rec.role_kwh = {"boiler": [None] * 96}
    _, roles = load_models.device_demand_flows([rec], frozenset({"boiler"}))
    assert roles == {}
    coord = SimpleNamespace(ems_learned=LearnedState())
    load_models.teach_device_demand(coord, [rec], frozenset({"boiler"}))
    assert coord.ems_learned.extra[load_models.DEVICE_DEMAND_KEY] == {}


def test_device_demand_runs_once_per_day():
    coord = SimpleNamespace(ems_learned=LearnedState())
    records = [_record(0.05, 0.1) for _ in range(30)]
    flex = frozenset({"boiler"})
    load_models.teach_device_demand(coord, records, flex, "2026-03-01")
    first = coord.ems_learned
    records.append(_record(0.05, 0.2))
    load_models.teach_device_demand(coord, records, flex, "2026-03-01")
    assert coord.ems_learned is first
    load_models.teach_device_demand(coord, records, flex, "2026-03-02")
    assert coord.ems_learned is not first


def _window_records(days, tz):
    out = []
    for day in days:
        n = interval_count(day, tz)
        out.append(
            SimpleNamespace(
                day=day,
                interval_count=n,
                measured=[0.15] * n,
                ev=[0.0] * n,
                role_kwh={"boiler": [0.05] * n},
            )
        )
    return out


def interval_count(day, tz):
    from datetime import datetime, time, timedelta

    start = datetime.combine(day, time(0), tzinfo=tz).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz).astimezone(UTC)
    return int((end - start) / timedelta(minutes=15))


def _run_window(start, hours):
    return [
        {
            "start": start.isoformat(),
            "end": (start + timedelta(hours=hours)).isoformat(),
        }
    ]


def test_ac4_window_quarters_never_enter_learned_demand_on_a_dst_day():
    tz = ZoneInfo("Europe/Amsterdam")
    days = [date(2027, 3, 20) + timedelta(days=i) for i in range(10)]  # spans 03-28
    records = _window_records(days, tz)
    assert 92 <= min(r.interval_count for r in records) < 96
    # The run lies on the spring-forward day and carries a huge boiler spike.
    start = datetime(2027, 3, 28, 0, 0, tzinfo=UTC)
    dst = next(r for r in records if r.day == date(2027, 3, 28))
    for i in range(dst.interval_count):
        t = interval_start_utc(dst.day, i, tz)
        if start <= t <= start + timedelta(hours=4):
            dst.role_kwh["boiler"][i] = 1.0
            dst.measured[i] = 1.1
    flex = frozenset({"boiler"})
    spiked = SimpleNamespace(ems_learned=LearnedState())
    load_models.teach_device_demand(spiked, records, flex)
    masked = SimpleNamespace(
        ems_learned=LearnedState(),
        legionella_tracker=SimpleNamespace(windows=_run_window(start, 4)),
    )
    load_models.teach_device_demand(masked, records, flex, None, tz)
    key = load_models.DEVICE_DEMAND_KEY
    high = spiked.ems_learned.extra[key]["boiler"]["kwh_per_day"]
    low = masked.ems_learned.extra[key]["boiler"]["kwh_per_day"]
    assert high > low
    assert low == pytest.approx(0.05 * 96, rel=0.02)


def test_ac4_callers_without_the_parameter_are_unchanged():
    records = [_record(0.05, 0.1) for _ in range(30)]
    flex = frozenset({"boiler"})
    assert load_models.device_demand_flows(records, flex) == (
        load_models.device_demand_flows(records, flex, None, None)
    )
    windowed = SimpleNamespace(ems_learned=LearnedState())
    plain = SimpleNamespace(ems_learned=LearnedState())
    load_models.teach_device_demand(plain, records, flex)
    # Windows without a timezone cannot be mapped: no masking.
    load_models.teach_device_demand(windowed, records, flex, None, None)
    assert windowed.ems_learned.extra == plain.ems_learned.extra


def test_ac4_teach_load_models_passes_the_tracker_windows():
    """Real call site: ``teach_load_models`` masks the tracker's run windows."""
    from tests.ems.test_base_load import _teach_coord
    from tests.test_storage_reader import D0, TZ, _record

    now = datetime(2027, 1, 20, 12, 0, tzinfo=TZ)
    results = []
    for windows in (None, "run"):
        records = [_record(D0 + timedelta(days=n), seed=n) for n in range(12)]
        for rec in records:
            n = rec.interval_count
            rec.measured, rec.ev = [0.3] * n, [0.0] * n
            rec.role_kwh = {"airco": [0.05] * n, "boiler": [0.05] * n}
        target = next(r for r in records if r.is_learned)
        start = interval_start_utc(target.day, 8, TZ)
        for i in range(8, 24):
            target.role_kwh["boiler"][i] = 1.0
            target.measured[i] = 1.3
        coord = _teach_coord(records, None)
        coord.ems_store = MagicMock()
        coord.legionella_tracker = SimpleNamespace(
            windows=_run_window(start, 4) if windows else []
        )
        load_models.teach_load_models(coord, now, TZ)
        entry = coord.ems_learned.extra[load_models.DEVICE_DEMAND_KEY]["boiler"]
        results.append(entry["kwh_per_day"])
    assert results[0] > results[1]
