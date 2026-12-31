"""Deviation entries of the learning journal (pure mapper and real seal hook)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    FinanceDay,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.insight.deviation_journal import (
    deviation_entries,
    record_entries,
)

DAY = "2026-12-29"
REGISTER = [
    {
        "fix_id": "5126",
        "version": "1.0.0-beta.120",
        "cause": "not_executed",
        "start_day": "2026-12-01",
    },
    {
        "fix_id": "9999",
        "version": "x",
        "cause": "not_executed",
        "start_day": "2027-01-01",
    },
]


class FakeStore:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def lines(self) -> list[dict[str, Any]]:
        return list(self.rows)

    def append_line(self, category: str, item: str, **kw: Any) -> bool:
        self.rows.append({"category": category, "item": item, **kw})
        return True


CASES = [
    (
        "missed_export",
        {"gap_counts": {"export_not_armed": 1}, "causes": {"not_commanded": 0.8}},
        "execution_error",
        "not_commanded",
        0.8,
    ),
    (
        "early_stop",
        {"gap_counts": {"early_stop": 2}, "causes": {"not_executed": 0.3}},
        "execution_error",
        "not_executed",
        0.3,
    ),
    (
        "power_above_band",
        {"power_above_band": True, "power_above_band_eur": 0.5},
        "planning_error",
        "power_above_achievable",
        0.5,
    ),
    (
        "replan_double_count",
        {"replan_double_count": True},
        "planning_error",
        "replan_double_count",
        None,
    ),
    (
        "savings_mismatch",
        {"sum_check": "failed", "diff": 9.9},
        "planning_error",
        "savings_mismatch",
        9.9,
    ),
]


@pytest.mark.parametrize(("kind", "args", "klass", "cause", "eur"), CASES)
def test_each_kind_gives_one_complete_entry(kind, args, klass, cause, eur) -> None:
    args = dict(args)
    day = FinanceDay(
        date=DAY,
        fault_causes=args.pop("causes", {}),
        sum_check=args.pop("sum_check", None),
        sum_check_diff_eur=args.pop("diff", None),
    )
    out = deviation_entries(day, register=REGISTER, **args)
    assert len(out) == 1
    (e,) = out
    assert (e["kind"], e["class"], e["cause"], e["eur_effect"]) == (
        kind,
        klass,
        cause,
        eur,
    )
    assert set(e) == {"key", "kind", "class", "cause", "eur_effect", "correction_ref"}
    if cause == "not_executed":
        assert e["correction_ref"] == {"issue": "5126", "version": "1.0.0-beta.120"}
    else:
        assert e["correction_ref"] is None


def test_eur_is_none_not_zero_when_not_computable() -> None:
    day = FinanceDay(date=DAY, fault_causes={})
    (e,) = deviation_entries(day, gap_counts={"early_stop": 1})
    assert e["eur_effect"] is None
    day = FinanceDay(date=DAY, sum_check="failed", sum_check_diff_eur=0.0)
    assert deviation_entries(day)[0]["eur_effect"] is None


def test_external_installation_is_class_external() -> None:
    day = FinanceDay(date=DAY, fault_causes={"external_installation": 1.2})
    (e,) = deviation_entries(day)
    assert e["class"] == "external"
    assert e["eur_effect"] == 1.2


def test_clean_day_has_no_entries() -> None:
    assert deviation_entries(FinanceDay(date=DAY)) == []


def test_record_is_idempotent_by_key() -> None:
    store = FakeStore()
    day = FinanceDay(date=DAY, fault_causes={"hold_leak": 0.4})
    entries = deviation_entries(day)
    assert record_entries(store, entries) == 1
    assert record_entries(store, entries) == 0
    assert len(store.rows) == 1


def test_seal_hook_writes_once_through_real_method() -> None:
    row = encode_row(FinanceDay(date=DAY, fault_causes={"external_installation": 2.0}))
    fin = SimpleNamespace(get_row=lambda d: row)
    dec = SimpleNamespace(get_row=lambda d: {"gap_counts": {"early_stop": 1}})
    journal = FakeStore()
    me = SimpleNamespace(learning_journal_store=journal, decision_day_store=dec)
    AlphaEmsCoordinator._journal_deviations(me, fin, DAY)
    AlphaEmsCoordinator._journal_deviations(me, fin, DAY)
    assert sorted(r["item"] for r in journal.rows) == [
        f"{DAY}:early_stop:not_executed",
        f"{DAY}:fault_cause:external_installation",
    ]
