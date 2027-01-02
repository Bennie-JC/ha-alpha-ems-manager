"""Top net-return cards and the six-figure table read one source per figure.

A local Jinja helper renders the generated cards over one synthetic attribute
set (a January fixture, fixed 2027-01-15, never the real clock). The cash
result of a top card is the six-figure ``<scope>_net_return_eur``; the stored
value is a different, labelled definition and only feeds its own line and the
total.
"""

from __future__ import annotations

import re

import jinja2
import pytest

from custom_components.alpha_ems_manager.dashboard import generator as gen
from custom_components.alpha_ems_manager.dashboard import titles

from .test_six_cells_year_boundary import ENTITY as SIX
from .test_six_cells_year_boundary import _row

PERIOD_SENSOR = "sensor.ng_net_return_period"
SCOPES = ("today", "month", "year")
#: 2027-01-15: the month holds the same sealed days as the year.
JANUARY = {"today": -0.44, "month": -2.11, "year": -2.11}
SIX_JANUARY = {f"{s}_net_return_eur": v for s, v in JANUARY.items()}
STORED = {"today": 1.5, "month": 2.15, "year": 2.15}


def _t(lang):
    return lambda key: titles.TITLES[lang][key]


def _attrs(six: dict) -> dict:
    attrs = {SIX: {**six}}
    for scope in SCOPES:
        attrs[f"{PERIOD_SENSOR}_{scope}"] = {
            "soc_revaluation_eur": STORED[scope],
            "incomplete_minutes": 0,
        }
    return attrs


def _cards(lang):
    t = _t(lang)
    return {
        "today": gen._net_return_today_card(f"{PERIOD_SENSOR}_today", t, SIX),
        "month": gen._net_return_month_card(f"{PERIOD_SENSOR}_month", t, SIX),
        "year": gen._net_return_year_card(f"{PERIOD_SENSOR}_year", t, SIX),
    }


def _render(content, attrs):
    env = jinja2.Environment()
    return env.from_string(content).render(
        state_attr=lambda e, name: attrs.get(e, {}).get(name)
    )


def _lines(lang, scope, six):
    """``{label: amount}`` of one rendered top card."""
    text = _render(_cards(lang)[scope]["content"], _attrs(six))
    out = {}
    for line in text.splitlines():
        if ": " in line and not line.startswith("**"):
            label, amount = line.split(": ", 1)
            out[label] = amount.replace(" (voorlopig)", "").replace(
                " (provisional)", ""
            )
    return out


@pytest.mark.parametrize("lang", ["nl", "en"])
def test_january_month_card_equals_year_card(lang):
    month = _lines(lang, "month", SIX_JANUARY)
    year = _lines(lang, "year", SIX_JANUARY)
    assert len(month) == 3
    # Same figures, same labels (month and year titles share the wording).
    assert list(month.values()) == list(year.values())


def _num(amount: str) -> str:
    """Digits of an amount cell with the sign, for a locale-free comparison."""
    sign = "-" if amount.lstrip().startswith(("-", "\u2212")) else ""
    return sign + re.sub(r"[^0-9]", "", amount)


@pytest.mark.parametrize("lang", ["nl", "en"])
@pytest.mark.parametrize("scope", SCOPES)
def test_top_card_cash_equals_six_figure_table(lang, scope):
    six_attrs = dict(SIX_JANUARY)
    six_attrs |= {f"{s}_regime": "post_netting_2027" for s in SCOPES}
    cash_label = titles.TITLES[lang][f"net_return_{scope}_cash"]
    card_cash = _lines(lang, scope, six_attrs)[cash_label]
    idx = ("today", "yesterday", "month", "last_month", "year", "last_year")
    table = _row(lang, "net_return_eur", six_attrs)[idx.index(scope)]
    assert _num(card_cash) == _num(table.split(" (")[0])
    # The total is the cash figure plus the labelled stored value.
    total_label = titles.TITLES[lang][f"net_return_{scope}_total"]
    expected = round(JANUARY[scope] + STORED[scope], 2)
    total = _lines(lang, scope, six_attrs)[total_label]
    assert _num(total) == _num(f"{expected:.2f}")


def test_stored_value_is_its_own_labelled_line():
    lines = _lines("en", "month", SIX_JANUARY)
    stored = titles.TITLES["en"]["net_return_month_stored"]
    assert lines[stored].endswith("2.15")
    assert stored != titles.TITLES["en"]["net_return_month_cash"]


@pytest.mark.parametrize("lang", ["nl", "en"])
@pytest.mark.parametrize("scope", SCOPES)
def test_card_reads_no_second_attribute_family(lang, scope):
    content = _cards(lang)[scope]["content"]
    reads = set(re.findall(r"state_attr\('([^']+)', '([^']+)'\)", content))
    sensor = f"{PERIOD_SENSOR}_{scope}"
    assert reads == {
        (SIX, f"{scope}_net_return_eur"),
        (sensor, "soc_revaluation_eur"),
        (sensor, "incomplete_minutes"),
    }
    for old in ("cash_result_eur", "net_incl_stored_value_eur", "total_eur"):
        assert old not in content


def test_generated_dashboard_cards_use_the_six_figure_entity():
    from tests.dashboard.test_generator import (
        ENTRY_ID,
        FULL,
        _all_present,
        _net_return_card,
        build_dashboard,
        registry_resolver,
    )

    build_dashboard(FULL, registry_resolver(_all_present(), ENTRY_ID), "en")
    for period in ("today", "month", "year"):
        content = _net_return_card("en", period)["content"]
        assert (
            f"state_attr('sensor.reg_net_return_after_wear', '{period}_net_return_eur')"
            in content
        )
