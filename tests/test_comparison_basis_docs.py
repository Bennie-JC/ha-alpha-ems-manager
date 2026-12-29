"""The "Comparison basis" section of FINANCIAL_DEFINITIONS.md (order O-0114)."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / "docs/ems-ng/FINANCIAL_DEFINITIONS.md").read_text()
CODE = "\n".join(p.read_text() for p in (ROOT / "custom_components").rglob("*.py"))
FIGURES = (
    "savings_vs_no_battery",
    "savings_vs_self_consumption",
    "return_levels_*_realised_saving",
    "cost_without_battery_eur",
    "cash_saving_eur",
    "plain_self_consumption_cost_eur",
)


def _section() -> str:
    m = re.search(r"## Comparison basis\n(.*?)\n## ", DOC, re.S)
    assert m, "section missing"
    return m.group(1)


def test_table_covers_all_figures_with_columns():
    sec = _section()
    assert "| Figure | Baseline | Kind | Wear included | Stored value included |" in sec
    for fig in FIGURES:
        assert re.search(rf"^\| `{re.escape(fig)}`", sec, re.M), fig


def test_rule_and_bridge_and_order_cited():
    sec = " ".join(_section().split())
    assert "never subtracted from one another" in sec
    assert "`load_basis_offset_eur`" in sec
    assert "O-0114" in sec
    assert "defines no new formula" in sec


def test_quoted_fields_exist_in_code():
    for name in re.findall(
        r"`([a-z_]+_eur|baseline_meter_basis|baseline_step)`", _section()
    ):
        assert name in CODE, name
    assert 'f"return_levels_{scope}_realised_saving"' in CODE


def test_no_owner_measurements_in_section():
    assert not re.search(r"\d+(\.\d+)?\s*(kWh|kWp|EUR)", _section())


def test_economics_return_levels_row_agrees_with_comparison_basis():
    """The older four-figures tables must not contradict the new section."""
    for page, yes in (
        ("en", "| yes | included (net) |"),
        ("nl", "| ja | inbegrepen (netto) |"),
    ):
        text = (ROOT / f"docs/{page}/economics.md").read_text()
        rows = [
            ln
            for ln in text.splitlines()
            if ln.startswith("| `finance_days.return_levels`")
        ]
        assert len(rows) == 1 and yes in rows[0], page


def test_load_basis_offset_is_not_a_meter_difference():
    for rel in (
        "docs/en/economics.md",
        "docs/en/diagnostics.md",
        "docs/ems-ng/FINANCIAL_DEFINITIONS.md",
    ):
        text = " ".join((ROOT / rel).read_text().split())
        assert "`load_basis_offset_eur` is not a meter difference" in text or (
            "It is not a meter difference; see `meter_basis_diff_*`" in text
        ), rel
        assert "`meter_basis_source`" in text, rel
        assert "`counters`" in text, rel
        assert "`meter_basis_day_reason`" in text, rel
    for rel in ("docs/nl/economics.md", "docs/nl/diagnostics.md"):
        text = (ROOT / rel).read_text()
        assert "`load_basis_offset_eur` is geen meterverschil" in text, rel


def test_headline_per_period_table_has_exactly_three_headlines():
    m = re.search(r"### Headline per period\n(.*?)\n##", DOC, re.S)
    assert m, "subsection missing"
    heads = {}
    for ln in m.group(1).splitlines():
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if ln.startswith("| `") and cells[-1] != "none":
            heads[cells[-1]] = cells[0].split("`")[1]
    assert heads == {
        "day": "ng_net_return_today",
        "month": "ng_net_return_month",
        "total": "net_return_after_wear",
    }
    from custom_components.alpha_ems_manager.diagnostics import (
        SAVINGS_HEADLINE_PER_PERIOD,
    )

    assert heads == SAVINGS_HEADLINE_PER_PERIOD
    for page in ("en", "nl"):
        text = (ROOT / f"docs/{page}/entities.md").read_text()
        for name in heads.values():
            assert f"`{name}`" in text, (page, name)
