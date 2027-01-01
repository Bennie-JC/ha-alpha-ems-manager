"""The saving_vs_baseline -> net_result bridge in the docs: fields exist and sum."""

import dataclasses
import re
from decimal import Decimal as D
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay

ROOT = Path(__file__).resolve().parent.parent
PAGES = ["docs/en/economics.md", "docs/nl/economics.md"]
HEADINGS = {
    "docs/en/economics.md": "### From `saving_vs_baseline_eur`",
    "docs/nl/economics.md": "### Van `saving_vs_baseline_eur`",
}
CAVEATS = {
    "docs/en/economics.md": ("day boundary", "not verified in code"),
    "docs/nl/economics.md": ("daggrens", "niet in code geverifieerd"),
}


def _bridge(page: str) -> str:
    text = (ROOT / page).read_text()
    start = text.index(HEADINGS[page])
    return text[start : text.index("\n### ", start + 4)]


def _rows(page: str) -> list[tuple[str, str, D]]:
    """(step label, field cell, amount) for each table row of the bridge."""
    rows = []
    for line in _bridge(page).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not line.startswith("|") or len(cells) != 4:
            continue
        amount = cells[3].replace("*", "").replace(",", ".")
        if re.fullmatch(r"[+-]?\d+\.\d+", amount):
            rows.append((cells[0], cells[1], D(amount)))
    return rows


@pytest.mark.parametrize("page", PAGES)
def test_bridge_fields_exist_on_finance_day(page):
    names = {f.name for f in dataclasses.fields(FinanceDay)}
    quoted = set(
        re.findall(
            r"`([a-z_]+_eur(?:_kwh)?|soc_\w+_kwh)", _bridge(page).split("\n\n", 1)[1]
        )
    )
    table = "\n".join(c for _, c, _ in _rows(page))
    assert {
        "baseline_gap_eur",
        "delta_basis_gap_eur",
        "wear_eur",
        "stored_value_eur",
    } <= quoted
    assert "conversion_loss_eur" in table and "gross_cash_saving_eur" in table
    assert quoted <= names | {
        "saving_vs_baseline_eur",
        "baseline_cost_eur",
        "realised_cost_eur",
        # Ledger and diagnostics figures the Dutch page names next to the bridge
        # (the savings_reconciliation term), not FinanceDay fields.
        "self_consumption_total_eur",
        "self_consumption_realized_eur",
        "baseline_soc_value_eur",
    }
    # every field named in the table cells exists on the row
    for field in re.findall(r"[a-z_]+_eur", table):
        assert field in names, field


@pytest.mark.parametrize("page", PAGES)
def test_worked_example_in_docs_sums(page):
    """Parse the amounts from the table itself, so editing the docs is tested."""
    rows = _rows(page)
    assert len(rows) == 9
    start, gap, cash, loss_in, gross, loss_out, wear, stored, net = (r[2] for r in rows)
    assert start + gap == cash
    assert cash + loss_in == gross
    # the table carries signed step amounts: the two costs are negative
    assert gross + loss_out + wear + stored == net
    assert start + gap + wear + stored == net
    assert loss_in == -loss_out


def test_en_and_nl_examples_match():
    assert [r[2] for r in _rows(PAGES[0])] == [r[2] for r in _rows(PAGES[1])]


@pytest.mark.parametrize("page", PAGES)
def test_bridge_states_the_real_definition_and_caveats(page):
    section = " ".join(_bridge(page).split())
    assert "plain_self_consumption_cost_eur" in section
    assert "cost_without_battery_eur" in section
    for phrase in CAVEATS[page]:
        assert phrase in section
    # the report figure is not equated with the row's measured saving
    assert "`saving_vs_baseline_eur` |" not in section
