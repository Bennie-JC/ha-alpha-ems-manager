"""The finance_days.import_energy_check block (#4719). Invented data only."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import diagnostics as diag
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    FinanceDay,
    encode_row,
)

DAY = "2030-01-10"


def _row(import_kwh=43.27, ev_kwh=3.1):
    return encode_row(FinanceDay(date=DAY, import_kwh=import_kwh, ev_kwh=ev_kwh))


def _quarter(net, mean, source="p1_integral", samples=10):
    return {
        "grid_net_kwh": net,
        "grid_net_sample_mean_kwh": mean,
        "grid_net_source": source,
        "grid_net_samples": samples,
    }


class _Store:
    def __init__(self, quarters):
        self._q = quarters

    def get_day(self, day):
        return {"quarter_history": {"quarters": self._q}} if self._q else None


def _coord(quarters=None):
    return SimpleNamespace(hass=object(), evidence_store=_Store(quarters))


def _patch_pairs(monkeypatch, pairs):
    async def fake(hass, coord, day):
        return pairs

    monkeypatch.setattr(diag, "day_counter_pairs", fake)


async def _run(rows, coord):
    return await diag._import_energy_check_block(coord, {"rows": rows})


async def test_gap_of_five_kwh_is_listed_with_coverage_counts(monkeypatch):
    _patch_pairs(monkeypatch, {"p1_import": (100.0, 148.29), "reasons": {}})
    quarters = {
        "q00": _quarter(1.0, 1.0),
        "q01": _quarter(2.0, 0.5),
        "q02": _quarter(None, None, source=None, samples=0),
        "q03": _quarter(0.5, 0.5, source="sample_mean"),
    }
    block = await _run([_row()], _coord(quarters))
    (day,) = block["days"]
    assert day["row_import_kwh"] == 43.27
    assert day["p1_counter_delta_kwh"] == pytest.approx(48.29)
    assert day["difference_kwh"] == pytest.approx(-5.02)
    assert day["difference_reason"] is None
    assert day["ev_kwh"] == 3.1
    assert day["quarters_total"] == 4
    assert day["quarters_sampled"] == 3
    assert day["quarters_below_coverage"] == 2
    assert day["largest_gap_quarter_index"] == 1
    assert day["largest_gap_quarter_kwh"] == pytest.approx(1.5)


async def test_missing_counter_is_none_with_reason_never_zero(monkeypatch):
    _patch_pairs(
        monkeypatch, {"p1_import": None, "reasons": {"p1_import": "no_sensor"}}
    )
    (day,) = (await _run([_row()], _coord({"q": _quarter(1.0, 1.0)})))["days"]
    assert day["p1_counter_delta_kwh"] is None
    assert day["p1_counter_reason"] == "no_sensor"
    assert day["difference_kwh"] is None
    assert day["difference_reason"] == "no_sensor"


async def test_missing_row_value_and_missing_quarters_are_none(monkeypatch):
    _patch_pairs(monkeypatch, {"p1_import": (1.0, 2.0), "reasons": {}})
    (day,) = (await _run([_row(import_kwh=None)], _coord(None)))["days"]
    assert day["row_import_kwh"] is None
    assert day["row_import_reason"] == "no_row_value"
    assert day["difference_kwh"] is None
    assert day["difference_reason"] == "no_row_value"
    assert day["quarters_total"] is None
    assert day["quarters_reason"] == "no_quarter_history"


async def test_counter_read_failure_and_no_rows(monkeypatch):
    async def boom(hass, coord, day):
        raise RuntimeError("x")

    monkeypatch.setattr(diag, "day_counter_pairs", boom)
    (day,) = (await _run([_row()], _coord()))["days"]
    assert day["p1_counter_delta_kwh"] is None
    assert day["p1_counter_reason"] == "counter_read_failed"
    empty = await _run([], _coord())
    assert empty == {"days": [], "reason": "no_finance_rows"}


async def test_block_has_no_entity_ids_or_addresses(monkeypatch):
    _patch_pairs(monkeypatch, {"p1_import": (1.0, 2.0), "reasons": {}})
    text = json.dumps(await _run([_row()], _coord({"q": _quarter(1.0, 1.0)})))
    assert "sensor." not in text
    assert "entity" not in text
    assert "http" not in text


async def test_finance_days_sums_and_rows_are_unchanged(monkeypatch):
    # The new block is only attached by the caller; the finance_days block
    # itself (rows, aggregates, return levels) is computed before and untouched.
    rows = [_row()]
    store = SimpleNamespace(rows=lambda: list(rows), period_records=lambda: {})
    coord = SimpleNamespace(finance_day_store=store)
    before = json.dumps(diag._finance_days_block(coord), default=str, sort_keys=True)
    _patch_pairs(monkeypatch, {"p1_import": (1.0, 2.0), "reasons": {}})
    block = diag._finance_days_block(coord)
    await _run(block["rows"], _coord())
    assert json.dumps(block, default=str, sort_keys=True) == before
    assert block["rows"] == rows
    assert "import_energy_check" not in block
