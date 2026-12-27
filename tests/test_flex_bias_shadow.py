"""Flex-route shadow-versus-actual recorder and restart round trip (#3999)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from custom_components.alpha_ems_manager.ems_runtime_store import EmsRuntimeStore
from tests.test_bias_evidence_flex import _all_regret, _flex_coord, _run_days
from tests.test_ems_load_alignment import DAY, _close, _prepared, _refresh, _teach_day


def test_recorder_stores_real_alignment_rows_once() -> None:
    coord = _flex_coord(_all_regret(3))
    _run_days(coord, 3)
    rows = learned_mod.flex_shadow_days(coord)
    align = {r["day"]: r for r in learned_mod.load_alignment_rows(coord)}
    assert rows and {r["day"] for r in rows} <= set(align)
    for r in rows:
        a = align[r["day"]]
        assert r["lp_kwh"] == a["lp_load_kwh"]
        assert r["target_kwh"] == round(a["actual_base_kwh"] + a["addback_kwh"], 4)
    assert coord.runtime_store.sections["flex_bias_shadow"] == {"v": 1, "days": rows}
    before = [dict(r) for r in rows]
    learned_mod._record_shadow_rows(coord)
    learned_mod._record_shadow_rows(coord)
    assert learned_mod.flex_shadow_days(coord) == before


def test_recorder_skips_malformed_rows_and_never_raises(monkeypatch) -> None:
    coord = SimpleNamespace(runtime_store=None)
    bad = [
        {
            "day": "2027-01-01",
            "lp_load_kwh": None,
            "addback_kwh": 1,
            "actual_base_kwh": 1,
        },
        "junk",
        {
            "day": "2027-01-02",
            "lp_load_kwh": 5.0,
            "addback_kwh": 1.0,
            "actual_base_kwh": 3.0,
        },
    ]
    monkeypatch.setattr(learned_mod, "load_alignment_rows", lambda c: bad)
    learned_mod._record_shadow_rows(coord)
    assert [r["day"] for r in learned_mod.flex_shadow_days(coord)] == ["2027-01-02"]
    monkeypatch.setattr(learned_mod, "load_alignment_rows", lambda c: 1 / 0)
    learned_mod._record_shadow_rows(coord)  # must not raise


def test_recorder_keeps_at_most_thirty_rows(monkeypatch) -> None:
    coord = SimpleNamespace(runtime_store=None)
    rows = [
        {
            "day": (DAY + timedelta(days=i)).isoformat(),
            "lp_load_kwh": 10.0,
            "addback_kwh": 1.0,
            "actual_base_kwh": 9.0,
        }
        for i in range(40)
    ]
    monkeypatch.setattr(learned_mod, "load_alignment_rows", lambda c: rows)
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert len(stored) == 30
    assert stored[-1]["day"] == rows[-1]["day"]


def test_standard_route_stores_nothing() -> None:
    coord = _prepared(False)
    coord.runtime_store = SimpleNamespace(
        get=lambda k: None,
        set_section=lambda k, v: (_ for _ in ()).throw(AssertionError),
    )
    coord.evidence_store = SimpleNamespace(get_day=lambda d: None)
    coord.ems_store = SimpleNamespace(async_save=lambda state: None)
    _refresh(coord)
    _teach_day(coord, DAY)
    _close(coord, DAY)
    assert getattr(coord, "flex_bias_shadow_rows", []) == []
    assert learned_mod.flex_shadow_block(coord, flex=False)["days"] == []
    assert learned_mod.flex_shadow_block(coord, flex=False)["applied"] is False


async def test_restart_round_trip(hass) -> None:
    rows = [
        {
            "day": "2027-01-05",
            "factor": 0.95,
            "lp_kwh": 20.0,
            "shadow_kwh": 19.0,
            "target_kwh": 18.0,
            "improvement_kwh": 1.0,
        }
    ]
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    store.set_section("flex_bias_shadow", {"v": 1, "days": rows})
    await store.async_flush()
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("flex_bias_shadow") == {"v": 1, "days": rows}
    assert learned_mod.flex_shadow_days(SimpleNamespace(runtime_store=reloaded)) == rows


def test_block_carries_read_only_gate() -> None:
    coord = _flex_coord(_all_regret(3))
    _run_days(coord, 3)
    block = learned_mod.flex_shadow_block(coord, flex=True)
    assert block["applied"] is False
    assert block["gate"]["status"] in {"collecting", "passed", "blocked"}
    assert block["gate"]["required_days"] == 7
    assert learned_mod.flex_shadow_block(coord, flex=False)["gate"]["streak_days"] == 0


def test_recorder_stores_ratio_fields_once_per_day(monkeypatch) -> None:
    coord = SimpleNamespace(runtime_store=None)
    rows = [
        {
            "day": (DAY + timedelta(days=i)).isoformat(),
            "lp_load_kwh": 16.0,
            "addback_kwh": 2.0,
            "actual_base_kwh": 10.0,
        }
        for i in range(3)
    ]
    monkeypatch.setattr(learned_mod, "load_alignment_rows", lambda c: rows)
    learned_mod._record_shadow_rows(coord)
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert [r["day"] for r in stored] == [r["day"] for r in rows]
    assert stored[0]["ratio_factor"] == 1.0
    assert stored[1]["ratio_factor"] == round(10 / 14, 4)
    assert stored[1]["lp_base_kwh"] == 14.0
    assert all(r["factor"] == 1.0 for r in stored)


def test_old_rows_without_ratio_fields_load_and_are_skipped(monkeypatch) -> None:
    old = {
        "day": (DAY - timedelta(days=1)).isoformat(),
        "factor": 1.0,
        "lp_kwh": 20.0,
        "shadow_kwh": 20.0,
        "target_kwh": 18.0,
        "improvement_kwh": 0.0,
    }
    store = SimpleNamespace(get=lambda k: {"v": 1, "days": [old]})
    coord = SimpleNamespace(runtime_store=store)
    assert learned_mod.flex_shadow_days(coord) == [old]
    monkeypatch.setattr(
        learned_mod,
        "load_alignment_rows",
        lambda c: [
            {
                "day": DAY.isoformat(),
                "lp_load_kwh": 16.0,
                "addback_kwh": 2.0,
                "actual_base_kwh": 10.0,
            }
        ],
    )
    learned_mod._record_shadow_rows(coord)
    assert learned_mod.flex_shadow_days(coord)[-1]["ratio_factor"] == 1.0


def test_closed_flex_day_stores_base_quarters_and_metrics() -> None:
    coord = _flex_coord(_all_regret(3))
    _run_days(coord, 3)
    align = {r["day"]: r for r in learned_mod.load_alignment_rows(coord)}
    rows = learned_mod.flex_shadow_days(coord)
    assert rows
    for r in rows:
        pairs = align[r["day"]]["base_quarters"]
        assert pairs and all(len(p) == 2 for p in pairs)
        assert round(sum(p[1] for p in pairs), 1) == pytest.approx(
            align[r["day"]]["actual_base_kwh"], abs=0.5
        )
        for key in (
            "bias_raw_pct",
            "bias_corrected_pct",
            "wape_raw_pct",
            "wape_corrected_pct",
            "under_corrected_pct",
        ):
            assert key in r


def test_legacy_accumulator_closes_without_base_quarters() -> None:
    from datetime import UTC, datetime

    coord = _flex_coord(_all_regret(1))
    tz = UTC
    day = DAY
    state = learned_mod._alignment_for_basis(coord, "native")
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    for i in range(96):
        key = (start + timedelta(minutes=15 * i)).isoformat()
        state["buffer"][key] = [0.2, 0.05]
    acc = {"day": day.isoformat(), "n": 96, "actual_kwh": 9.6, "last": None}
    row = learned_mod._alignment_row(coord, state, acc, tz)
    assert row is not None and "base_quarters" not in row
    assert row["n_quarters"] == 96


def test_block_carries_read_only_promotion_on_both_routes() -> None:
    coord = _flex_coord(_all_regret(3))
    _run_days(coord, 3)
    for flex in (True, False):
        promo = learned_mod.flex_shadow_block(coord, flex=flex)["promotion"]
        assert promo["criterion_met"] is False
        assert promo["reason"] == "collecting_days"
        assert promo["thresholds"]["min_days"] == 7
    for flex in (True, False):
        block = learned_mod.flex_shadow_block(coord, flex=flex)
        for key in ("promotion_fast", "promotion_intraday"):
            assert block[key]["reason"] == "collecting_days"
            assert block[key]["criterion_met"] is False
            assert "indicative_eur" not in block[key]
        assert block["flagged_days"] == {"count": 0, "fast_better": 0, "days": []}
        assert block["applied"] is False
    standard = learned_mod.flex_shadow_block(coord, flex=False)["promotion"]
    assert standard["days"] == 0
    assert "promotion" not in learned_mod.flex_shadow_block(coord, flex=True).get(
        "bias_correction", {}
    )


def test_block_promotion_indicative_eur_aligned_with_window() -> None:
    coord = SimpleNamespace(runtime_store=None)
    days = [f"2027-01-{d:02d}" for d in range(1, 8)]
    coord.flex_bias_shadow_rows = [
        {
            "day": d,
            "day_type": "weekend" if i >= 5 else "workday",
            "actual_base_kwh": 10.0,
            "bias_raw_pct": 40.0,
            "bias_corrected_pct": 2.0,
            "wape_raw_pct": 45.0,
            "wape_corrected_pct": 20.0,
            "under_corrected_pct": 1.0,
            "lp_base_kwh": 20.0,
            "ratio_shadow_kwh": 14.0,
            "addback_kwh": 0.0,
        }
        for i, d in enumerate(days)
    ]
    eur = {days[-1]: 0.4, days[-2]: 0.4}
    block = learned_mod.flex_shadow_block(coord, flex=True, forecast_load_eur=eur)
    promo = block["promotion"]
    ind = promo["indicative_eur"]
    assert ind["label"] == "indicative, apportioned"
    assert [d["day"] for d in ind["days"]] == promo["window_days"] == days
    assert ind["days"][-1]["saving_eur"] == pytest.approx(0.24)
    assert ind["days"][0]["saving_eur"] is None
    assert ind["total_saving_eur"] == pytest.approx(0.48)
    bare = learned_mod.flex_shadow_block(coord, flex=True)
    assert bare["promotion"]["indicative_eur"]["total_saving_eur"] is None
    empty = learned_mod.flex_shadow_block(coord, flex=False)
    assert empty["promotion"]["indicative_eur"]["days"] == []


def test_recorder_stores_ratio2_fields_and_leaves_old_row_untouched(
    monkeypatch,
) -> None:
    old = {
        "day": (DAY - timedelta(days=1)).isoformat(),
        "factor": 1.0,
        "lp_kwh": 20.0,
        "shadow_kwh": 20.0,
        "target_kwh": 18.0,
        "improvement_kwh": 0.0,
    }
    snapshot = dict(old)
    store = SimpleNamespace(get=lambda k: {"v": 1, "days": [old]})
    coord = SimpleNamespace(runtime_store=store)
    monkeypatch.setattr(
        learned_mod,
        "load_alignment_rows",
        lambda c: [
            {
                "day": DAY.isoformat(),
                "lp_load_kwh": 16.0,
                "addback_kwh": 2.0,
                "actual_base_kwh": 10.0,
                "base_quarters": [[7.0, 5.0], [7.0, 5.0]],
            }
        ],
    )
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert stored[0] == snapshot
    assert "ratio2_factor" not in stored[0]
    assert stored[-1]["ratio2_factor"] == 1.0
    assert stored[-1]["ratio2_shadow_kwh"] == 16.0
    assert "ratio2_bias_corrected_pct" in stored[-1]
    assert not any(k.startswith("ratio2_") and "raw" in k for k in stored[-1])


def test_recorder_row_has_absence_fields_and_old_rows_load(monkeypatch) -> None:
    old = {"day": (DAY - timedelta(days=1)).isoformat(), "factor": 1.0}
    store = SimpleNamespace(get=lambda k: {"v": 1, "days": [old]})
    coord = SimpleNamespace(runtime_store=store)
    monkeypatch.setattr(
        learned_mod,
        "load_alignment_rows",
        lambda c: [
            {
                "day": DAY.isoformat(),
                "lp_load_kwh": 16.0,
                "addback_kwh": 2.0,
                "actual_base_kwh": 10.0,
            }
        ],
    )
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert "absence_flag" not in stored[0]
    assert stored[-1]["absence_flag"] is False
    assert stored[-1]["absence_days"] == 0
    assert stored[-1]["absence_ratio"] is None


def test_recorder_stores_intraday_fields_and_old_rows_load(monkeypatch) -> None:
    old = {"day": (DAY - timedelta(days=1)).isoformat(), "factor": 1.0}
    store = SimpleNamespace(get=lambda k: {"v": 1, "days": [old]})
    coord = SimpleNamespace(runtime_store=store)
    monkeypatch.setattr(
        learned_mod,
        "load_alignment_rows",
        lambda c: [
            {
                "day": DAY.isoformat(),
                "lp_load_kwh": 96.0,
                "addback_kwh": 0.0,
                "actual_base_kwh": 96.0,
                "base_quarters": [[1.0, 1.0]] * 96,
            },
            {
                "day": (DAY + timedelta(days=1)).isoformat(),
                "lp_load_kwh": 16.0,
                "addback_kwh": 2.0,
                "actual_base_kwh": 10.0,
                "base_quarters": [[7.0, 5.0], [7.0, 5.0]],
            },
        ],
    )
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert "intraday_wape_corrected_pct" not in stored[0]
    by_day = {r["day"]: r for r in stored}
    assert "intraday_wape_corrected_pct" in by_day[DAY.isoformat()]
    short = by_day[(DAY + timedelta(days=1)).isoformat()]
    assert not any(k.startswith("intraday_") for k in short)
