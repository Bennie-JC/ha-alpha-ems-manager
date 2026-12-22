"""The saving_vs_baseline -> net_result bridge in the docs: fields exist and sum."""

import dataclasses
import re
from decimal import Decimal as D
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay

ROOT = Path(__file__).resolve().parent.parent
PAGES = ["docs/en/economics.md", "docs/nl/economics.md"]


def _bridge(page: str) -> str:
    text = (ROOT / page).read_text()
    start = text.index("`saving_vs_baseline_eur` (=")
    return text[start : text.index("### ", start)]


@pytest.mark.parametrize("page", PAGES)
def test_bridge_fields_exist_on_finance_day(page):
    names = {f.name for f in dataclasses.fields(FinanceDay)}
    quoted = set(re.findall(r"`((?:\w+_eur|soc_\w+_kwh|\w+_eur_kwh))`", _bridge(page)))
    quoted.discard("saving_vs_baseline_eur")
    assert {"baseline_gap_eur", "wear_eur", "stored_value_eur"} <= quoted
    assert quoted <= names


def test_worked_example_sums():
    assert D("1.20") + D("0.35") == D("1.55")
    assert D("1.55") + D("0.10") == D("1.65")
    assert D("1.65") - D("0.10") - D("0.30") + D("0.45") == D("1.70")
    assert D("1.20") + D("0.35") - D("0.30") + D("0.45") == D("1.70")


@pytest.mark.parametrize(
    ("page", "phrase"),
    [("docs/en/economics.md", "day boundary"), ("docs/nl/economics.md", "daggrens")],
)
def test_bridge_states_day_boundary_caveat(page, phrase):
    text = (ROOT / page).read_text()
    start = text.index("`saving_vs_baseline_eur` (=")
    section = " ".join(text[start : text.index("### ", start)].split())
    assert phrase in section
    assert "not verified in code" in section or "niet in code geverifieerd" in section
