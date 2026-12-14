"""resolve_device_demand and the coordinator wiring of the learned device demand."""

from __future__ import annotations

from types import SimpleNamespace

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
