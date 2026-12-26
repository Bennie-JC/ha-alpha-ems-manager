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
    {"decision_row", "ems_runner", "performance_windows", "diagnostics"}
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


def test_encoded_settlement_is_schema_2_with_the_price_comparison_basis():
    raw = encode_settlement(settle_hold(_decision(), {"q1": 0.1, "q2": 0.3}, WEAR, RT))
    assert raw["schema"] == 2 == hs.SCHEMA
    assert raw["basis"] == "price_comparison"
    assert raw["leak_kwh"] is None and raw["leak_eur_indicative"] is None


def test_schema_1_decodes_with_the_leak_fields_none_and_schema_3_is_rejected():
    s = settle_hold(_decision(), {"q1": 0.10, "q2": 0.30}, WEAR, RT)
    old = {k: v for k, v in encode_settlement(s).items() if k in hs.FIELDS[:10]}
    old["schema"] = 1
    old.update(leak_kwh=9.0, leak_eur_indicative=9.0, leak_reason="x")
    got = decode_settlement(old)
    assert got == s
    assert (got.leak_kwh, got.leak_eur_indicative, got.leak_reason) == (None,) * 3
    assert decode_settlement({**old, "schema": 3}) is None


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
