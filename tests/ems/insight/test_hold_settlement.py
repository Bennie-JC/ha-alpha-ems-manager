"""Hold settlement: hand-computed values and the import-graph guard."""

import ast
import math
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight import hold_settlement as hs
from custom_components.alpha_ems_manager.ems.insight.hold_settlement import (
    MAX_REASON_CHARS,
    HoldDecision,
    decode_settlement,
    encode_settlement,
    settle_hold,
    with_leak,
)

PKG = Path(hs.__file__).parents[2]  # custom_components/alpha_ems_manager
ALLOWED_READERS: frozenset[str] = frozenset(
    {
        "decision_row",
        "ems_runner",
        "performance_windows",
        "diagnostics",
        "hold_gate_comparison",
    }
)
STEERING = ("ems_runner", "coordinator", "backup_reserve")

RT = 81.0  # one-way efficiency 0.9
WEAR = 0.02


def _decision(**kw):
    base = {
        "start_quarter": "q1",
        "end_quarter": "q2",
        "soc_start_pct": 60.0,
        "soc_end_pct": 60.0,
        "hold_kwh": 2.0,
    }
    base.update(kw)
    return HoldDecision(**base)


def test_later_higher_price_gives_positive_settlement():
    # later: 2 * (0.30*0.9 - 0.02) = 0.50 ; now: 2 * (0.10*0.9 - 0.02) = 0.14
    s = settle_hold(_decision(), {"q1": 0.10, "q2": 0.30}, WEAR, RT)
    assert s.reason is None
    assert s.realised_eur == pytest.approx(0.50)
    assert s.counterfactual_eur == pytest.approx(0.14)
    assert s.settlement_eur == pytest.approx(0.36)


def test_later_lower_price_gives_negative_settlement():
    s = settle_hold(_decision(), {"q1": 0.30, "q2": 0.10}, WEAR, RT)
    assert s.settlement_eur == pytest.approx(-0.36)


@pytest.mark.parametrize(
    ("decision", "prices", "wear", "rt", "reason"),
    [
        (_decision(), {"q1": 0.1}, WEAR, RT, "no_end_price"),
        (_decision(), {"q2": 0.1}, WEAR, RT, "no_start_price"),
        (_decision(), {"q1": 0.1, "q2": math.nan}, WEAR, RT, "no_end_price"),
        (_decision(soc_end_pct=None), {"q1": 0.1, "q2": 0.2}, WEAR, RT, "no_soc"),
        (_decision(soc_start_pct=None), {"q1": 0.1, "q2": 0.2}, WEAR, RT, "no_soc"),
        (_decision(hold_kwh=None), {"q1": 0.1, "q2": 0.2}, WEAR, RT, "no_hold_kwh"),
        (_decision(), {"q1": 0.1, "q2": 0.2}, None, RT, "no_wear"),
        (_decision(), {"q1": 0.1, "q2": 0.2}, WEAR, None, "no_efficiency"),
    ],
)
def test_missing_data_gives_none_and_reason_never_zero(
    decision, prices, wear, rt, reason
):
    s = settle_hold(decision, prices, wear, rt)
    assert s.reason == reason
    assert len(s.reason) <= MAX_REASON_CHARS
    assert s.realised_eur is None
    assert s.counterfactual_eur is None
    assert s.settlement_eur is None


def test_round_trip_and_unknown_schema():
    s = settle_hold(_decision(), {"q1": 0.10, "q2": 0.30}, WEAR, RT)
    raw = encode_settlement(s)
    assert tuple(raw) == hs.FIELDS
    assert decode_settlement(raw) == s
    bad = settle_hold(_decision(), {}, WEAR, RT)
    assert decode_settlement(encode_settlement(bad)) == bad
    assert decode_settlement({**raw, "schema": hs.SCHEMA + 1}) is None
    assert decode_settlement("nope") is None


def test_encoded_settlement_is_schema_4_with_the_price_comparison_basis():
    raw = encode_settlement(settle_hold(_decision(), {"q1": 0.1, "q2": 0.3}, WEAR, RT))
    assert raw["schema"] == 4 == hs.SCHEMA
    assert raw["cash"] is False and raw["settled_kwh"] == 2.0
    assert raw["basis"] == "price_comparison"
    assert raw["leak_kwh"] is None and raw["leak_eur_indicative"] is None


def test_schema_1_decodes_with_the_leak_fields_none_and_schema_5_is_rejected():
    s = settle_hold(_decision(), {"q1": 0.10, "q2": 0.30}, WEAR, RT)
    old = {k: v for k, v in encode_settlement(s).items() if k in hs.FIELDS[:10]}
    old["schema"] = 1
    old.update(leak_kwh=9.0, leak_eur_indicative=9.0, leak_reason="x")
    got = decode_settlement(old)
    assert got.realised_eur == s.realised_eur
    assert (got.leak_kwh, got.leak_eur_indicative, got.leak_reason) == (None,) * 3
    assert (got.settled_kwh, got.cash) == (None, None)
    assert decode_settlement({**old, "schema": 5}) is None


PRICES = {"q1": 0.10, "q2": 0.30}


def test_cap_below_hold_kwh_settles_the_capped_volume():
    full = settle_hold(_decision(hold_kwh=2.0), PRICES, WEAR, RT)
    capped = settle_hold(
        _decision(hold_kwh=2.0), PRICES, WEAR, RT, max_dischargeable_kwh=0.5
    )
    assert capped.settled_kwh == 0.5 and capped.decision.hold_kwh == 2.0
    assert capped.cash is False
    assert capped.settlement_eur == pytest.approx(full.settlement_eur / 4, abs=1e-6)
    assert capped.realised_eur == pytest.approx(full.realised_eur / 4, abs=1e-6)
    assert capped.counterfactual_eur == pytest.approx(
        full.counterfactual_eur / 4, abs=1e-6
    )


@pytest.mark.parametrize("cap", [None, math.nan, math.inf, -1.0, 5.0, "x"])
def test_no_usable_cap_equals_the_uncapped_figures(cap):
    base = settle_hold(_decision(), PRICES, WEAR, RT)
    got = settle_hold(_decision(), PRICES, WEAR, RT, max_dischargeable_kwh=cap)
    assert got == base
    assert got.settled_kwh == 2.0
    assert got.settlement_eur == pytest.approx(0.2 * 0.9 * 2.0, abs=1e-6)


def test_cap_of_zero_settles_zero_never_none():
    s = settle_hold(_decision(), PRICES, WEAR, RT, max_dischargeable_kwh=0.0)
    assert s.settled_kwh == 0.0
    assert (s.realised_eur, s.counterfactual_eur, s.settlement_eur) == (0.0,) * 3
    assert s.reason is None


def test_schema_3_round_trip_keeps_cap_and_leak_fields():
    s = settle_hold(_decision(), PRICES, WEAR, RT, max_dischargeable_kwh=0.5)
    s = with_leak(s, [("q1", 0.1)], {"q1": 0.2})
    raw = encode_settlement(s)
    assert raw["settled_kwh"] == 0.5 and raw["cash"] is False
    assert raw["leak_kwh"] == 0.1 and raw["leak_eur_indicative"] == 0.02
    assert decode_settlement(raw) == s


def test_with_leak_copies_settled_kwh_and_cash():
    s = settle_hold(_decision(), PRICES, WEAR, RT, max_dischargeable_kwh=0.5)
    for leaks in (None, [], [("q1", 0.1)]):
        got = with_leak(s, leaks, {"q1": 0.2}, "r")
        assert (got.settled_kwh, got.cash) == (0.5, False)


def test_schema_2_row_keeps_its_leak_fields_and_has_no_cap_fields():
    s = settle_hold(_decision(), PRICES, WEAR, RT)
    row = {k: v for k, v in encode_settlement(s).items() if k in hs.FIELDS[:14]}
    row.update(
        schema=2, leak_reason="no_price", leak_kwh=0.25, leak_eur_indicative=0.05
    )
    row.update(settled_kwh=9.0, cash=True)  # not part of schema 2: ignored
    got = decode_settlement(row)
    assert (got.leak_reason, got.leak_kwh, got.leak_eur_indicative) == (
        "no_price",
        0.25,
        0.05,
    )
    assert (got.settled_kwh, got.cash) == (None, None)


def test_leak_round_trip_and_valuation_at_the_export_price_of_each_quarter():
    s = settle_hold(_decision(), {"q1": 0.10, "q2": 0.30}, WEAR, RT)
    filled = with_leak(s, [("a", 0.2), ("b", 0.5)], {"a": 0.10, "b": 0.30})
    assert filled.leak_kwh == pytest.approx(0.7)
    assert filled.leak_eur_indicative == pytest.approx(0.2 * 0.10 + 0.5 * 0.30)
    assert filled.leak_reason is None
    assert decode_settlement(encode_settlement(filled)) == filled
    # The price comparison figures are untouched (AC-9).
    assert (filled.realised_eur, filled.counterfactual_eur, filled.settlement_eur) == (
        s.realised_eur,
        s.counterfactual_eur,
        s.settlement_eur,
    )
    none = with_leak(s, [], {})
    assert (none.leak_kwh, none.leak_eur_indicative, none.leak_reason) == (
        0.0,
        0.0,
        None,
    )


def test_leak_without_a_price_or_a_window_is_none_with_a_reason_never_zero():
    s = settle_hold(_decision(), {"q1": 0.10, "q2": 0.30}, WEAR, RT)
    noprice = with_leak(s, [("a", 0.2), ("b", 0.5)], {"a": 0.1})
    assert noprice.leak_kwh == pytest.approx(0.7)
    assert noprice.leak_eur_indicative is None and noprice.leak_reason == "no_price"
    unknown = with_leak(s, None, {}, "window_unresolved")
    assert unknown.leak_kwh is None and unknown.leak_eur_indicative is None
    assert unknown.leak_reason == "window_unresolved"
    long = with_leak(s, None, {}, "x" * 80)
    assert len(long.leak_reason) == MAX_REASON_CHARS
    assert len(encode_settlement(long)["leak_reason"]) <= MAX_REASON_CHARS


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add("." * node.level + (node.module or ""))
            names.update(
                "." * node.level + (node.module or "") + "." + a.name
                for a in node.names
            )
    return names


def test_module_imports_no_ha_and_no_steering_code():
    for name in _imports(Path(hs.__file__)):
        parts = {p for p in name.split(".") if p}
        assert "homeassistant" not in parts, name
        assert not parts & set(STEERING), name


def test_only_allowed_modules_import_hold_settlement():
    readers = set()
    for path in PKG.rglob("*.py"):
        if path == Path(hs.__file__):
            continue
        if any(
            n.rsplit(".", 1)[-1] == "hold_settlement" or n.endswith("hold_settlement")
            for n in _imports(path)
        ):
            readers.add(path.stem)
    assert readers == set(ALLOWED_READERS)


# --- physical discharge cap (#4783) ------------------------------------------

Q0 = "2026-12-20T22:00:00+00:00"
Q1 = "2026-12-20T22:15:00+00:00"
Q2 = "2026-12-20T22:30:00+00:00"
Q3 = "2026-12-20T22:45:00+00:00"


def _cap(loads, power=5.0, limit=0.4, start=Q0, end=Q1):
    return hs.dischargeable_cap_kwh(start, end, loads, power, limit)


def test_cap_is_house_load_plus_export_limit_when_below_the_power_limit() -> None:
    # load 0.075 kWh + export 0.4 kW * 0.25 h = 0.175 kWh; power 5 kW = 1.25 kWh
    assert _cap({Q0: 0.075}) == (pytest.approx(0.175), None)


def test_cap_is_the_power_limit_when_load_and_export_are_large() -> None:
    assert _cap({Q0: 2.0}, power=2.0, limit=10.0) == (pytest.approx(0.5), None)


def test_cap_at_the_boundary_is_that_value() -> None:
    # load + export == power * 0.25
    assert _cap({Q0: 0.25}, power=2.0, limit=1.0) == (pytest.approx(0.5), None)


def test_cap_with_zero_load_is_the_export_limit_part() -> None:
    assert _cap({Q0: 0.0}) == (pytest.approx(0.1), None)


def test_cap_sums_the_quarters_of_the_window() -> None:
    loads = {Q0: 0.0, Q1: 0.1, Q2: 0.2}
    assert _cap(loads, start=Q0, end=Q3) == (pytest.approx(0.1 + 0.2 + 0.3), None)


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"loads": {}}, "cap_no_load"),
        ({"loads": {Q0: None}}, "cap_no_load"),
        ({"loads": {Q0: float("nan")}}, "cap_no_load"),
        ({"loads": {Q0: 0.1}, "power": None}, "cap_no_discharge_power"),
        ({"loads": {Q0: 0.1}, "limit": None}, "cap_no_export_limit"),
        ({"loads": {Q0: 0.1}, "start": Q1, "end": Q1}, "cap_no_window"),
        ({"loads": {Q0: 0.1}, "start": "x"}, "cap_no_window"),
    ],
)
def test_unknown_input_gives_no_cap_and_a_reason(kwargs, reason) -> None:
    assert _cap(**kwargs) == (None, reason)


def test_a_missing_quarter_in_the_window_gives_no_cap() -> None:
    assert _cap({Q0: 0.1, Q2: 0.1}, start=Q0, end=Q3) == (None, "cap_no_load")


def _s4():
    return settle_hold(_decision(), {"q1": 0.10, "q2": 0.30}, WEAR, RT)


def test_with_missed_hold_values_each_quarter_against_the_recharge_price():
    s = hs.with_missed_hold(
        _s4(), [("a", 0.3, 0.20), ("b", 0.1, 0.10)], 80.0, recharge_price_eur_kwh=0.30
    )
    assert s.missed_hold_kwh == pytest.approx(0.4)
    assert s.missed_hold_eur_indicative == pytest.approx(
        0.3 * (0.30 - 0.20 * 0.8) + 0.1 * (0.30 - 0.10 * 0.8)
    )
    assert s.missed_hold_reason is None
    base = _s4()
    assert (s.realised_eur, s.settlement_eur, s.leak_kwh) == (
        base.realised_eur,
        base.settlement_eur,
        base.leak_kwh,
    )
    assert decode_settlement(encode_settlement(s)) == s


def test_with_missed_hold_empty_window_is_zero_and_unknown_is_none():
    zero = hs.with_missed_hold(_s4(), [], None)
    assert (zero.missed_hold_kwh, zero.missed_hold_eur_indicative) == (0.0, 0.0)
    unknown = hs.with_missed_hold(_s4(), None, RT, "window_unresolved")
    assert unknown.missed_hold_kwh is None
    assert unknown.missed_hold_reason == "window_unresolved"


@pytest.mark.parametrize(
    ("quarters", "rt", "recharge", "reason"),
    [
        ([("a", 0.3, None)], 80.0, 0.3, "no_price"),
        ([("a", 0.3, 0.2)], 80.0, None, "no_end_price"),
        ([("a", 0.3, 0.2)], None, 0.3, "no_efficiency"),
    ],
)
def test_with_missed_hold_missing_price_keeps_kwh_and_drops_euro(
    quarters, rt, recharge, reason
):
    s = hs.with_missed_hold(_s4(), quarters, rt, recharge_price_eur_kwh=recharge)
    assert s.missed_hold_kwh == pytest.approx(0.3)
    assert s.missed_hold_eur_indicative is None and s.missed_hold_reason == reason


def test_stored_schema_3_row_keeps_cash_and_leak_and_reads_missed_as_none():
    raw = encode_settlement(_s4())
    old = {**raw, "schema": 3, "leak_kwh": 0.2, "missed_hold_kwh": 9.0}
    got = decode_settlement(old)
    assert (got.settled_kwh, got.cash, got.leak_kwh) == (2.0, False, 0.2)
    assert (got.missed_hold_kwh, got.missed_hold_eur_indicative) == (None, None)
    assert got.missed_hold_reason is None


def _early(planned_end, prices, **kw):
    s = settle_hold(_decision(planned_end=planned_end), prices, WEAR, RT, **kw)
    return hs.with_early_end(s, prices, WEAR, RT)


def test_early_end_counterfactual_uses_the_settlements_own_assumptions():
    prices = {"q1": 0.10, "q2": 0.30, "q3": 0.50}
    s = _early("q3", prices)
    longer = settle_hold(_decision(end_quarter="q3"), prices, WEAR, RT)
    assert s.early_end_reason is None
    assert s.early_end_missed_eur == pytest.approx(
        longer.settlement_eur - s.settlement_eur
    )
    assert s.early_end_missed_eur > 0
    raw = encode_settlement(s)
    assert raw["planned_end"] == "q3" and raw["actual_end"] == "q2"
    assert decode_settlement(raw) == s


def test_early_end_keeps_the_settlement_cap():
    prices = {"q1": 0.10, "q2": 0.30, "q3": 0.50}
    capped = _early("q3", prices, max_dischargeable_kwh=1.0)
    free = _early("q3", prices)
    assert capped.early_end_missed_eur == pytest.approx(free.early_end_missed_eur / 2)


@pytest.mark.parametrize("planned", ["q2", "q1"])
def test_hold_running_to_its_planned_end_is_not_early(planned):
    s = _early(planned, {"q1": 0.1, "q2": 0.3})
    assert s.early_end_missed_eur == 0.0 and s.early_end_reason == "not_early"


def test_missing_planned_end_is_none_with_a_reason():
    s = _early(None, {"q1": 0.1, "q2": 0.3})
    assert s.early_end_missed_eur is None and s.early_end_reason == "no_planned_end"


def test_unknown_price_at_planned_end_is_none_with_the_existing_reason():
    s = _early("q3", {"q1": 0.1, "q2": 0.3})
    assert s.early_end_missed_eur is None and s.early_end_reason == "no_end_price"


def test_older_settlement_decodes_with_the_early_end_fields_none():
    raw = encode_settlement(_early("q3", {"q1": 0.1, "q2": 0.3, "q3": 0.5}))
    for key in (
        "planned_end",
        "actual_end",
        "early_end_missed_eur",
        "early_end_reason",
    ):
        raw.pop(key)
    old = decode_settlement(raw)
    assert old.decision.planned_end is None
    assert old.early_end_missed_eur is None and old.early_end_reason is None
