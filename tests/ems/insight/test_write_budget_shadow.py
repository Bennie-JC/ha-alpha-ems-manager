"""Tests for the pure write-budget shadow evaluator."""

import ast
import copy
from pathlib import Path

from custom_components.alpha_ems_manager.ems.insight import write_budget_shadow as m

KEYS = {
    "extra_financial_writes",
    "within_budget",
    "extra_value_eur",
    "reserve_or_floor_violations",
    "hold_discharge_violations",
    "night_charge_or_emergency_conflicts",
}


def ev(records, spent=2, budget=4, reserved=1, **kw):
    return m.evaluate_write_budget_shadow(records, spent, budget, reserved, 0.10, **kw)


def fw(benefit, protects=False, start="w0"):
    return {
        "start": start,
        "outcome": "financial_write",
        "benefit": benefit,
        "protects": protects,
    }


def refusal(start="h1", hold=1.10):
    return {
        "start": start,
        "skip_reason": "hold_last_slot_reserved",
        "hold_value": hold,
    }


def test_empty():
    r = ev([], spent=0)
    assert set(r) == KEYS
    assert r["extra_financial_writes"] == 0
    assert r["within_budget"] is True
    assert r["extra_value_eur"] == 0.0
    assert ev(None, spent=None)["extra_value_eur"] == 0.0


def test_floor_skip_and_extra_value():
    r = ev([fw(0.04), refusal()], spent=2)
    assert r["extra_financial_writes"] == 1
    assert r["extra_value_eur"] == 1.06


def test_floor_skip_alone():
    assert ev([fw(0.04)])["extra_value_eur"] == -0.04


def test_protects_not_skipped():
    assert ev([fw(0.04, protects=True)])["extra_value_eur"] == 0.0


def test_budget_fits_after_skip():
    r = ev([fw(0.04), refusal()], spent=2)
    assert (r["extra_financial_writes"], r["within_budget"]) == (1, True)


def test_budget_exceeded():
    r = ev([refusal()], spent=3)
    assert (r["extra_financial_writes"], r["within_budget"]) == (0, False)
    assert r["extra_value_eur"] == 0.0


def test_budget_is_argument():
    recs = [refusal(f"h{i}") for i in range(10)]
    assert ev(recs, spent=0)["extra_financial_writes"] == 3
    r = ev(recs, spent=0, budget=6)
    assert r["extra_financial_writes"] == 5
    assert r["within_budget"] is False


def test_night_charge_and_day_hold_conflict():
    for kw in ({"grid_charge_ahead": True}, {"day_hold_planned": True}):
        r = ev([refusal()], **kw)
        assert r["extra_financial_writes"] == 0
        assert r["night_charge_or_emergency_conflicts"] == 1


def test_unknown_values_give_none():
    assert ev([refusal(hold=None)])["extra_value_eur"] is None
    assert ev([fw(None)])["extra_value_eur"] is None


def test_lowest_hold_value_per_window():
    recs = [refusal("h", 1.57), refusal("h", 1.10), refusal("h", 1.30)]
    assert ev(recs)["extra_value_eur"] == 1.10


def test_one_one_aggregate():
    recs = [refusal("h", 1.10) for _ in range(42)] + [
        fw(0.32, start="a"),
        fw(0.04, start="b"),
    ]
    r = ev(recs, spent=2)
    assert r["extra_financial_writes"] == 1
    assert r["within_budget"] is True
    assert r["extra_value_eur"] == 1.06


def test_options_on_add_nothing():
    r = ev([fw(0.04), refusal()], floor_option_on=True, release_option_on=True)
    assert r["extra_financial_writes"] == 0
    assert r["extra_value_eur"] == 0.0


def test_violations_counted():
    rec = refusal()
    rec.update(reserve_margin=-1, floor_margin=-2, discharge_during_hold=True)
    r = ev([rec])
    assert r["reserve_or_floor_violations"] == 2
    assert r["hold_discharge_violations"] == 1


def test_no_mutation_and_no_raise():
    recs = [fw(0.04), refusal()]
    before = copy.deepcopy(recs)
    ev(recs)
    assert recs == before
    assert set(ev([1, "x", {"benefit": "bad"}], spent="x", budget=object())) == KEYS


def test_source_has_no_constants_or_forbidden_imports():
    tree = ast.parse(Path(m.__file__).read_text())
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(
            node.value, ast.Constant
        ):
            v = node.value.value
            assert not (isinstance(v, (int, float)) and v != 0)
    mods = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mods.append(node.module or "")
    assert not any(
        x in mod for mod in mods for x in ("coordinator", "writer", "homeassistant")
    )
