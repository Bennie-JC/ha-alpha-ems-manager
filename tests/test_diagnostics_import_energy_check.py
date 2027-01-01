"""The finance_days.import_energy_check block (#4719). Invented data only."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import diagnostics as diag
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    FinanceDay,
    encode_row,
)

DAY = "2030-01-10"


def _row(import_kwh=43.27, ev_kwh=3.1, export_kwh=None):
    return encode_row(
        FinanceDay(
            date=DAY, import_kwh=import_kwh, ev_kwh=ev_kwh, export_kwh=export_kwh
        )
    )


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


async def test_report_carries_the_block_and_leaves_finance_days_unchanged(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    """Through the real call site: the attach in the diagnostics report."""
    coordinator = setup_integration.runtime_data
    rows = [_row(import_kwh=43.27)]
    coordinator.finance_day_store = SimpleNamespace(
        rows=lambda: list(rows), period_records=lambda: {}
    )
    _patch_pairs(monkeypatch, {"p1_import": (100.0, 148.29), "reasons": {}})
    expected = diag._finance_days_block(coordinator)
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    finance = payload["finance_days"]
    (day,) = finance["import_energy_check"]["days"]
    assert day["date"] == DAY
    assert day["row_import_kwh"] == 43.27
    assert day["p1_counter_delta_kwh"] == pytest.approx(48.29)
    assert day["difference_kwh"] == pytest.approx(-5.02)
    rest = {
        k: v
        for k, v in finance.items()
        if k
        not in (
            "import_energy_check",
            "quarter_history_vs_day_row",
            "month_figures",
            "cash_saving_reproduction",
        )
    }
    assert json.dumps(rest, default=str, sort_keys=True) == json.dumps(
        expected, default=str, sort_keys=True
    )
    assert finance["rows"] == rows


async def test_export_difference_is_row_minus_p1(monkeypatch):  # AC-1, AC-3
    _patch_pairs(
        monkeypatch,
        {"p1_import": (0.0, 40.0), "p1_export": (10.0, 13.5), "reasons": {}},
    )
    (day,) = (await _run([_row(export_kwh=4.14)], _coord()))["days"]
    assert day["p1_export_delta_kwh"] == pytest.approx(3.5)
    assert day["row_export_kwh"] == 4.14
    assert day["export_difference_kwh"] == pytest.approx(0.64)
    assert day["export_reason"] is None


async def test_export_missing_values_are_none_with_reason(monkeypatch):  # AC-2
    _patch_pairs(
        monkeypatch,
        {"p1_import": (0.0, 1.0), "p1_export": None, "reasons": {"p1_export": "gap"}},
    )
    (day,) = (await _run([_row(export_kwh=4.14)], _coord()))["days"]
    assert day["p1_export_delta_kwh"] is None
    assert day["export_difference_kwh"] is None
    assert day["export_reason"] == "gap"
    _patch_pairs(monkeypatch, {"p1_export": (1.0, 2.0), "reasons": {}})
    (day,) = (await _run([_row(export_kwh=None)], _coord()))["days"]
    assert day["row_export_kwh"] is None
    assert day["export_difference_kwh"] is None
    assert day["export_reason"] == "no_row_value"
    _patch_pairs(monkeypatch, {"reasons": {}})
    (day,) = (await _run([_row(export_kwh=1.0)], _coord()))["days"]
    assert day["export_reason"] == "no_counter"


async def test_export_read_failure_is_a_reason(monkeypatch):  # AC-2
    async def boom(hass, coord, day):
        raise RuntimeError("x")

    monkeypatch.setattr(diag, "day_counter_pairs", boom)
    (day,) = (await _run([_row(export_kwh=1.0)], _coord()))["days"]
    assert day["p1_export_delta_kwh"] is None
    assert day["export_reason"] == "counter_read_failed"


async def test_import_fields_unchanged_by_export_fields(monkeypatch):  # AC-5
    base = {"p1_import": (100.0, 148.29), "reasons": {}}
    _patch_pairs(monkeypatch, base)
    (a,) = (await _run([_row()], _coord()))["days"]
    _patch_pairs(monkeypatch, {**base, "p1_export": (1.0, 2.0)})
    (b,) = (await _run([_row(export_kwh=2.0)], _coord()))["days"]
    export_keys = {
        "p1_export_delta_kwh",
        "row_export_kwh",
        "export_difference_kwh",
        "export_reason",
    }
    assert {k: v for k, v in b.items() if k not in export_keys} == {
        k: v for k, v in a.items() if k not in export_keys
    }
    assert a["difference_kwh"] == pytest.approx(-5.02)


async def test_export_read_runs_in_the_executor_not_the_loop(monkeypatch):  # AC-4
    """The real day_counter_pairs reads statistics via the recorder executor."""
    from custom_components.alpha_ems_manager.ems_runtime import finance_backfill as fb

    calls = []

    class _Rec:
        async def async_add_executor_job(self, fn, *args):
            calls.append(fn)
            return {}

    monkeypatch.setattr(
        "homeassistant.components.recorder.get_instance", lambda hass: _Rec()
    )
    monkeypatch.setattr(fb, "_factor", lambda hass, entity: 1.0)
    monkeypatch.setattr(
        fb,
        "_options",
        lambda coord: {
            fb.CONF_GRID_IMPORT_ENERGY_ENTITY: "x.a",
            fb.CONF_GRID_EXPORT_ENERGY_ENTITY: "x.b",
        },
    )
    hass = SimpleNamespace(config=SimpleNamespace(components={"recorder"}))
    block = await diag._import_energy_check_block(
        SimpleNamespace(hass=hass, evidence_store=None),
        {"rows": [_row(export_kwh=1.0)]},
    )
    assert calls == [fb.read_hourly_statistics]
    (day,) = block["days"]
    assert day["p1_export_delta_kwh"] is None
    assert day["export_reason"] == "statistics_gap"


async def test_night_fixture_export_fields_leave_the_plan_untouched(monkeypatch):
    """Shadow only: a night day's import check is equal with and without export."""
    night = {f"q{i:02d}": _quarter(0.1 * i, 0.1 * i) for i in range(8)}
    _patch_pairs(monkeypatch, {"p1_import": (0.0, 5.0), "reasons": {}})
    without = await _run([_row()], _coord(night))
    _patch_pairs(monkeypatch, {"p1_import": (0.0, 5.0), "p1_export": (0.0, 1.0)})
    with_export = await _run([_row(export_kwh=1.5)], _coord(night))
    for key in without["days"][0]:
        if not key.startswith(("p1_export", "row_export", "export_")):
            assert with_export["days"][0][key] == without["days"][0][key]


async def _day(monkeypatch, quarters, row=None, pairs=(100.0, 148.29)):
    _patch_pairs(monkeypatch, {"p1_import": pairs, "reasons": {}})
    (day,) = (await _run([row or _row()], _coord(quarters)))["days"]
    return day


async def test_no_sampled_quarters_is_not_independent(monkeypatch):  # AC-1
    day = await _day(monkeypatch, {"q00": _quarter(None, None, source=None, samples=0)})
    assert day["quarters_sampled"] == 0
    assert day["independent_check"] is False
    assert day["independent_check_reason"] == "no_sampled_quarters"


async def test_sampled_p1_integral_is_independent(monkeypatch):  # AC-2
    day = await _day(
        monkeypatch,
        {"q00": _quarter(1.0, 1.0), "q01": _quarter(0.5, 0.5, source="sample_mean")},
    )
    assert day["independent_check"] is True
    assert day["independent_check_reason"] is None


async def test_no_quarter_history_is_not_independent(monkeypatch):  # AC-1
    day = await _day(monkeypatch, None)
    assert day["independent_check"] is False
    assert day["independent_check_reason"] == "no_quarter_history"


async def test_sampled_without_p1_integral_is_not_independent(monkeypatch):  # AC-1
    day = await _day(
        monkeypatch,
        {
            "q00": _quarter(0.5, 0.5, source="sample_mean"),
            "q01": _quarter(0.2, 0.2, source="sample_mean"),
        },
    )
    assert day["quarters_sampled"] == 2
    assert day["independent_check"] is False
    assert day["independent_check_reason"] == "no_p1_integral"


async def test_difference_minus_ev_is_difference_less_ev(monkeypatch):  # AC-3
    day = await _day(monkeypatch, {"q": _quarter(1.0, 1.0)})
    assert day["difference_kwh"] == pytest.approx(-5.02)
    assert day["difference_minus_ev_kwh"] == pytest.approx(-5.02 - 3.1)


async def test_difference_minus_ev_none_when_ev_missing(monkeypatch):  # AC-3
    day = await _day(monkeypatch, {"q": _quarter(1.0, 1.0)}, row=_row(ev_kwh=None))
    assert day["difference_kwh"] is not None
    assert day["ev_kwh"] is None
    assert day["difference_minus_ev_kwh"] is None


async def test_difference_minus_ev_none_when_difference_missing(monkeypatch):  # AC-3
    day = await _day(monkeypatch, {"q": _quarter(1.0, 1.0)}, pairs=None)
    assert day["difference_kwh"] is None
    assert day["ev_kwh"] == 3.1
    assert day["difference_minus_ev_kwh"] is None
