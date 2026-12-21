"""Contract comparison report: invented tariff values and flows only."""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import date
from pathlib import Path

from custom_components.alpha_ems_manager.ems.comparison import ContractCase
from custom_components.alpha_ems_manager.ems.comparison.report import (
    DISCLAIMERS,
    MAX_CONTRACTS,
    build_report,
    empty_report,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Source,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    ANNOUNCED,
    DUTCH_RULES,
    RuleValue,
)

N = 96
MARKET = [0.05 + 0.10 * ((i * 7) % 10) / 9 for i in range(N)]
YEARS = [2027] * N
IMP = [0.3] * N
EXP = [0.1] * N
FORBIDDEN = re.compile(
    r"best|recommend|switch|rank|beste|advies|aanbevel|overstap|ranglijst", re.I
)
PACKAGE = Path(__file__).parent.parent.parent / "custom_components/alpha_ems_manager"


def make_case(name: str, markup: float, confirmed: bool = True) -> ContractCase:
    comp = Component(
        "purchase_markup", markup, "eur_per_kwh", True, None, confirmed, None
    )
    prof = Profile(
        "demo",
        name,
        date(2027, 1, 1),
        None,
        1,
        Source("https://example.invalid", date(2027, 1, 5), date(2027, 1, 2)),
        "quarter",
        "no",
        (comp,),
    )
    return ContractCase(prof, IMP, EXP)


def report(cases, local_date=date(2027, 3, 1), **kw):
    return build_report(
        cases, own="a", local_date=local_date, market=MARKET, years=YEARS, **kw
    )


def test_report_has_range_status_reference_date_and_disclaimer() -> None:
    out = report({"a": make_case("a", 0.02), "b": make_case("b", 0.03)})
    assert out["rules_reference_date"] == "2027-03-01"
    assert out["disclaimer"] == DISCLAIMERS
    row = out["contracts"][0]
    assert row["own"] is True and out["contracts"][1]["own"] is False
    assert row["annual_cost_eur"]["low"] <= row["annual_cost_eur"]["high"]
    assert row["source_date"] == "2027-01-02"
    assert {c["status"] for c in row["components"]} <= {"confirmed", "unconfirmed"}


def test_unconfirmed_component_is_labeled_and_widens_the_range() -> None:
    ok = report({"a": make_case("a", 0.02, True)})["contracts"][0]
    bad = report({"a": make_case("a", 0.02, False)})["contracts"][0]
    status = {c["name"]: c["status"] for c in bad["components"]}
    assert status["purchase_markup"] == "unconfirmed"
    width = lambda r: r["annual_cost_eur"]["high"] - r["annual_cost_eur"]["low"]  # noqa: E731
    assert width(bad) > width(ok)


def test_energy_tax_2027_is_provisional_while_unconfirmed() -> None:
    # #3390: the bundled 2027 values are confirmed, so the provisional path is
    # exercised with a synthetic rule set whose 2027 values are announced.
    announced = dataclasses.replace(
        DUTCH_RULES,
        years=(
            DUTCH_RULES.years[0],
            dataclasses.replace(
                DUTCH_RULES.years[1],
                energy_tax_eur_kwh=RuleValue(0.08802, ANNOUNCED, "synthetic"),
            ),
        ),
    )
    row = report({"a": make_case("a", 0.02)}, rule_set=announced)["contracts"][0]
    tax = next(c for c in row["components"] if c["name"] == "energy_tax")
    assert tax["status"] == "unconfirmed" and tax["provisional"] is True
    assert row["provisional"] is True


def test_energy_tax_2027_is_confirmed_and_not_provisional() -> None:
    row = report({"a": make_case("a", 0.02)})["contracts"][0]
    tax = next(c for c in row["components"] if c["name"] == "energy_tax")
    assert tax["status"] == "confirmed" and tax["provisional"] is False
    assert DUTCH_RULES.years[1].energy_tax_eur_kwh.status == "confirmed"


def test_no_advice_or_ranking_words_in_rendered_text() -> None:
    out = report({"a": make_case("a", 0.02), "b": make_case("b", 0.03)})
    assert not FORBIDDEN.search(json.dumps(out, ensure_ascii=False))
    for lang in ("en", "nl"):
        assert not FORBIDDEN.search(DISCLAIMERS[lang])
    assert "per year" in out["contracts"][0]["summary"]["en"]
    assert "per jaar" in out["contracts"][0]["summary"]["nl"]


def test_report_holds_no_per_quarter_values_and_is_capped() -> None:
    cases = {f"c{i}": make_case(f"c{i}", 0.02) for i in range(MAX_CONTRACTS + 5)}
    out = report(cases)
    assert len(out["contracts"]) == MAX_CONTRACTS and out["truncated"] is True
    assert len(json.dumps(out)) < 60_000
    for row in out["contracts"]:
        assert not any(isinstance(v, list) and len(v) >= N for v in row.values())


def test_conflicts_are_reported_per_component() -> None:
    out = report(
        {"a": make_case("a", 0.02)}, conflicts={"a": {"purchase_markup": [0.05]}}
    )
    rows = out["contracts"][0]["conflicts"]
    assert rows[0]["label"] == "purchase_markup" and rows[0]["conflict"] is True


def test_empty_report_carries_disclaimer_and_reason() -> None:
    out = empty_report(date(2027, 1, 1), "no_flow_data")
    assert out["contracts"] == [] and out["disclaimer"] == DISCLAIMERS
    assert out["unavailable_reason"] == "no_flow_data"


def test_report_module_has_no_home_assistant_import() -> None:
    text = (PACKAGE / "ems/comparison/report.py").read_text()
    assert "homeassistant" not in text


def test_quarter_dates_reach_the_simulator_in_every_scenario() -> None:
    cases = {"a": make_case("a", 0.02)}
    kw = {"conflicts": {"a": {"purchase_markup": [0.03]}}}
    before = report(cases, quarter_dates=[date(2026, 12, 31)] * N, **kw)
    after = report(cases, quarter_dates=[date(2027, 1, 1)] * N, **kw)
    plain = report(cases, **kw)
    names = lambda r: [c["name"] for c in r["contracts"][0]["components"]]  # noqa: E731
    assert "netting_credit" in names(before)
    assert "netting_credit" not in names(after)
    assert after == plain
    for key in ("volatility", "conflicts"):
        if key in before:
            assert before[key] != after[key]
